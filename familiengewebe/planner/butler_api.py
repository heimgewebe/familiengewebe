"""Scoped device API for the member-bound Butler adapter.

Requires BOTH a valid ``personal_full`` device credential over HTTPS Basic Auth
AND an explicit per-device ``ButlerDeviceGrant``. Existing ``personal_full``
credentials without that grant receive 403 and gain zero Butler privileges.
"""
from datetime import timedelta
import hashlib
import hmac
import io
import json
import re
from uuid import UUID
import wave

from django.db import transaction
from django.db.models import BooleanField, Case, Value, When
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .calendar_devices import _id, authenticate_device
from .chat import (
    BUTLER_HEARTBEAT_TTL, MAX_REPLY_AUDIO_BYTES, butler_expiry_message, clean_text,
    expire_locked_butler_turn, expire_stale_butler_turns,
    expire_unserved_butler_turns_on_reconnect, member_label,
)
from .models import ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChatMessage, CreationReceipt
from .operations import MAX_BODY, InvalidOperation, _reject_duplicate_keys, parse_json, parse_uuid
from .services import OperationConflict
from .widget_views import _ambient_browser_request, _credentials, _single_values, unauthorized

Scope = CalendarDevice.Scope

ALLOWED_RESULT_STATUSES = frozenset({
    ButlerTurn.Status.COMPLETED,
    ButlerTurn.Status.NEEDS_CLARIFICATION,
    ButlerTurn.Status.NEEDS_CONFIRMATION,
    ButlerTurn.Status.FAILED,
})
VOICE_REPLY_STATUSES = frozenset({
    ButlerTurn.Status.COMPLETED,
    ButlerTurn.Status.NEEDS_CLARIFICATION,
    ButlerTurn.Status.NEEDS_CONFIRMATION,
})
ALLOWED_RESULT_KEYS = frozenset({
    "status", "transcript", "reply_text", "route_kind",
    "pending_action", "executed_operation_id", "executed_summary",
    "reply_audio_sha256",
})
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
MAX_RESULT_MULTIPART_BYTES = MAX_REPLY_AUDIO_BYTES + 32 * 1024


def _butler_forbidden():
    return JsonResponse({"error": "butler_not_enabled"}, status=403)


def has_butler_grant(login, member):
    return ButlerDeviceGrant.objects.filter(
        device_id=_id(login),
        device__member=member,
        device__scope=Scope.FULL_ASSISTANT,
        device__revoked_at__isnull=True,
        device__member__active=True,
        device__member__user__is_active=True,
    ).exists()


def lock_butler_turn_for_write(request, login, member, operation_uuid, submitted_payload):
    """Atomically lock and validate a Butler turn inside _calendar_write's DB transaction."""
    raw_turn = (request.headers.get("X-Familiengewebe-Butler-Turn") or "").strip()
    if not raw_turn:
        return None
    turn_id = parse_uuid(raw_turn)
    if not has_butler_grant(login, member):
        raise OperationConflict
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).defer("audio_data", "reply_audio_data").first()
    if turn is None:
        raise Http404
    if butler_expiry_message(turn):
        raise OperationConflict
    if turn.status not in (
        ButlerTurn.Status.PENDING,
        ButlerTurn.Status.CONFIRMED,
        ButlerTurn.Status.EXECUTING,
    ):
        raise OperationConflict
    action = turn.pending_action
    payload = action.get("payload") if isinstance(action, dict) else None
    if not isinstance(payload, dict) or payload.get("operation_id") != str(operation_uuid):
        raise OperationConflict
    # The operation UUID identifies the receipt, not the action's content. Bind
    # the complete original payload before any domain effect, including on retry.
    if json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False) != json.dumps(
        submitted_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ):
        raise OperationConflict
    if action.get("mode") not in ("execute", "confirm"):
        raise OperationConflict
    if turn.status == ButlerTurn.Status.EXECUTING and (
        turn.executed_operation_id != operation_uuid
        or not CreationReceipt.objects.filter(
            member=member, operation_id=operation_uuid, kind=payload.get("kind")
        ).exists()
    ):
        # An already executing effect must have its authoritative receipt.
        # An inconsistent restored record cannot authorize a fresh POST.
        raise OperationConflict
    if action.get("mode") == "confirm" and turn.status not in (
        ButlerTurn.Status.CONFIRMED,
        ButlerTurn.Status.EXECUTING,
    ):
        raise OperationConflict
    return turn


def mark_butler_turn_executing(turn, operation_uuid):
    """Commit turn transition to EXECUTING atomically alongside the domain write."""
    summary = ""
    if isinstance(turn.pending_action, dict):
        summary = str(turn.pending_action.get("summary") or "")[:400]
    turn.status = ButlerTurn.Status.EXECUTING
    turn.executed_operation_id = operation_uuid
    if summary and not turn.executed_summary:
        turn.executed_summary = summary
    turn.audio_data = None
    turn.reply_audio_data = None
    turn.reply_audio_mime = ""
    turn.save(update_fields=[
        "status", "executed_operation_id", "executed_summary",
        "audio_data", "reply_audio_data", "reply_audio_mime", "updated_at",
    ])


def _butler_member(request, *, lock=False):
    if _ambient_browser_request(request):
        return None, unauthorized()
    credentials = _credentials(request)
    if credentials is None:
        return None, unauthorized()
    login, secret = credentials
    member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=lock)
    if member is None:
        return None, unauthorized()
    if not has_butler_grant(login, member):
        return None, _butler_forbidden()
    return member, None


def _recent_private_turns(row):
    """Bounded same-member local conversation context, not a family-chat feed."""
    if row.status != ButlerTurn.Status.PENDING or row.allow_external_public:
        return []
    previous = list(ButlerTurn.objects.filter(
        member_id=row.member_id, household_id=row.household_id,
        status=ButlerTurn.Status.COMPLETED, allow_external_public=False, created_at__lt=row.created_at,
        created_at__gte=row.created_at - timedelta(minutes=15),
    ).exclude(route_kind="external_public").only(
        "transcript", "input_text", "reply_text"
    ).order_by("-created_at", "-id")[:3])
    return [{"question": (old.transcript or old.input_text)[:400], "reply": old.reply_text[:600]}
            for old in reversed(previous)]


def _serialize_pending_turn(row):
    ctx = None
    if row.context_message_id and row.context_message is not None:
        msg = row.context_message
        sender = "Butler" if msg.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(msg.author)
        ctx = {
            "id": str(msg.pk),
            "sender": sender,
            "sender_kind": msg.sender_kind,
            "body": msg.body,
            "has_photo": msg.photo_id is not None,
            "created_at": msg.created_at.isoformat(),
        }
    exposed_action = None
    if isinstance(row.pending_action, dict):
        mode = row.pending_action.get("mode")
        if (
            row.status in (ButlerTurn.Status.CONFIRMED, ButlerTurn.Status.EXECUTING)
            or mode in ("execute", "clarify_followup")
        ):
            exposed_action = row.pending_action
    has_audio = bool(row._has_audio) if hasattr(row, "_has_audio") else (row.audio_data is not None)
    return {
        "id": str(row.pk),
        "status": row.status,
        "input_text": row.input_text,
        "has_audio": has_audio,
        "audio_mime": row.audio_mime,
        "want_voice_reply": bool(row.want_voice_reply),
        "allow_external_public": bool(row.allow_external_public and ctx is None and not has_audio),
        "context_message": ctx,
        "recent_private_turns": _recent_private_turns(row),
        "pending_action": exposed_action,
        "executed_operation_id": str(row.executed_operation_id) if row.executed_operation_id else None,
        "created_at": row.created_at.isoformat(),
    }


def _pending_heartbeat_flag(request):
    if not request.GET:
        return False, None
    if set(request.GET) != {"heartbeat"} or not _single_values(request) or request.GET.get("heartbeat") != "1":
        return False, JsonResponse({"error": "invalid_query"}, status=400)
    return True, None


def _record_authenticated_poll(login, secret):
    """Verify Butler grant under lock, handle true reconnect discard, and stamp last_polled_at."""
    with transaction.atomic():
        member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=True)
        if member is None:
            return None, unauthorized()
        grants = list(
            # Lock grants in device order without also taking other devices' locks.
            ButlerDeviceGrant.objects.select_for_update(of=("self",))
            .filter(
                device__member=member,
                device__scope=Scope.FULL_ASSISTANT,
                device__revoked_at__isnull=True,
                device__member__active=True,
                device__member__user__is_active=True,
            )
            .order_by("device_id")
        )
        device_id = _id(login)
        my_grant = next((g for g in grants if g.device_id == device_id), None)
        if my_grant is None:
            return None, _butler_forbidden()
        now = timezone.now()
        cutoff = now - BUTLER_HEARTBEAT_TTL
        was_online = any(g.last_polled_at is not None and g.last_polled_at >= cutoff for g in grants)
        expire_stale_butler_turns(member, now=now)
        if not was_online:
            expire_unserved_butler_turns_on_reconnect(member, now=now)
        my_grant.last_polled_at = now
        my_grant.save(update_fields=["last_polled_at"])
        return member, None


@require_GET
def butler_pending(request):
    if request.headers.get("Origin") or request.COOKIES:
        return unauthorized()
    heartbeat, query_err = _pending_heartbeat_flag(request)
    if query_err is not None:
        return query_err
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    member, denied = _record_authenticated_poll(*credentials)
    if denied is not None:
        return denied
    if heartbeat:
        return JsonResponse({"schema_version": 1, "heartbeat": True})
    rows = list(
        ButlerTurn.objects.filter(
            member=member,
            household_id=member.household_id,
            status__in=(
                ButlerTurn.Status.PENDING,
                ButlerTurn.Status.CONFIRMED,
                ButlerTurn.Status.EXECUTING,
            ),
        )
        .annotate(
            _has_audio=Case(
                When(audio_data__isnull=False, then=Value(True)),
                default=Value(False),
                output_field=BooleanField(),
            )
        )
        .select_related("context_message__author__user")
        .defer("audio_data", "reply_audio_data")
        .order_by("created_at", "id")[:10]
    )
    return JsonResponse({"schema_version": 1, "turns": [_serialize_pending_turn(row) for row in rows]})


@require_GET
def butler_turn_detail(request, turn_id):
    """Fresh status and bound payload readback."""
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
    expire_stale_butler_turns(member)
    turn = ButlerTurn.objects.filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).only("pk", "status", "pending_action", "executed_operation_id").first()
    if turn is None:
        return JsonResponse({"error": "not_found"}, status=404)
    exposed = turn.pending_action if (
        isinstance(turn.pending_action, dict)
        and (
            turn.status in (ButlerTurn.Status.CONFIRMED, ButlerTurn.Status.EXECUTING)
            or turn.pending_action.get("mode") == "execute"
        )
    ) else None
    return JsonResponse({
        "schema_version": 1,
        "id": str(turn.pk),
        "status": turn.status,
        "pending_action": exposed,
        "executed_operation_id": str(turn.executed_operation_id) if turn.executed_operation_id else None,
    })


def _validated_bound_action(raw):
    if not isinstance(raw, dict) or set(raw) - {"pending_action"}:
        raise ValueError("Ungültige Bindungsanfrage.")
    action = raw.get("pending_action")
    if not isinstance(action, dict) or set(action) - {"mode", "summary", "payload"}:
        raise ValueError("Ungültige Aktionsstruktur.")
    if action.get("mode") != "execute":
        raise ValueError("Ungültiger Bindungsmodus.")
    summary = clean_text(action.get("summary") or "", 400)
    payload = action.get("payload")
    if not summary or not isinstance(payload, dict):
        raise ValueError("Zusammenfassung und Payload erforderlich.")
    op_raw = payload.get("operation_id")
    try:
        op_uuid = UUID(str(op_raw))
        if str(op_uuid) != str(op_raw):
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Ungültige Operations-ID.") from None
    encoded = json.dumps({"mode": "execute", "summary": summary, "payload": payload}, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > 4096:
        raise ValueError("Aktionspayload zu groß.")
    return {"mode": "execute", "summary": summary, "payload": payload}


@csrf_exempt
@require_POST
def butler_turn_bind(request, turn_id):
    """Persist canonical target & operation_id on a turn BEFORE the first write effect."""
    if _ambient_browser_request(request):
        return unauthorized()
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    try:
        action = _validated_bound_action(parse_json(request))
    except (InvalidOperation, ValueError) as exc:
        return JsonResponse({"error": "invalid_payload", "detail": str(exc)}, status=400)
    login, secret = credentials
    with transaction.atomic():
        member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=True)
        if member is None:
            return unauthorized()
        if not has_butler_grant(login, member):
            return _butler_forbidden()
        expire_stale_butler_turns(member)
        turn = ButlerTurn.objects.select_for_update().filter(
            pk=turn_id, member=member, household_id=member.household_id
        ).defer("audio_data", "reply_audio_data").first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
        expire_locked_butler_turn(turn)
        if turn.status not in (
            ButlerTurn.Status.PENDING,
            ButlerTurn.Status.CONFIRMED,
            ButlerTurn.Status.EXECUTING,
        ):
            return JsonResponse({"error": "invalid_transition", "status": turn.status}, status=409)
        existing = turn.pending_action
        existing_payload = existing.get("payload") if isinstance(existing, dict) else None
        if isinstance(existing_payload, dict) and existing_payload.get("operation_id"):
            return JsonResponse({
                "schema_version": 1,
                "id": str(turn.pk),
                "status": turn.status,
                "pending_action": existing,
                "replayed": True,
            })
        turn.pending_action = action
        turn.save(update_fields=["pending_action", "updated_at"])
    return JsonResponse({
        "schema_version": 1,
        "id": str(turn.pk),
        "status": turn.status,
        "pending_action": action,
        "replayed": False,
    })


@require_GET
def butler_turn_audio(request, turn_id):
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
    expire_stale_butler_turns(member)
    turn = ButlerTurn.objects.filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).only("status", "audio_data", "audio_mime", "created_at", "updated_at").first()
    if turn is None or not turn.audio_data or butler_expiry_message(turn):
        return JsonResponse({"error": "not_found"}, status=404)
    response = HttpResponse(bytes(turn.audio_data), content_type=turn.audio_mime or "application/octet-stream")
    response["Cache-Control"] = "no-store, private"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _validated_wav_bytes(raw, content_type):
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime not in ("audio/wav", "audio/x-wav"):
        raise ValueError("Antwortaudio muss audio/wav sein.")
    if not raw or len(raw) <= 44 or len(raw) > MAX_REPLY_AUDIO_BYTES:
        raise ValueError("Antwortaudio leer oder größer als das Größenlimit.")
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("Ungültiger WAV-Header.")
    try:
        with wave.open(io.BytesIO(raw), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.getnframes()
            comp = wf.getcomptype()
    except (wave.Error, EOFError, ValueError):
        raise ValueError("Ungültige WAV-Audiodaten.") from None
    if comp != "NONE" or channels not in (1, 2) or width not in (1, 2) or not (8000 <= rate <= 48000) or frames <= 0:
        raise ValueError("Unzulässige WAV-Parameter.")
    return raw


def _checked_content_length(request, limit):
    raw_len = request.META.get("CONTENT_LENGTH", "")
    if raw_len == "":
        return True
    try:
        size = int(raw_len)
    except ValueError:
        return False
    return 0 <= size <= limit


@csrf_exempt
@require_POST
def butler_turn_reply_audio(request, turn_id):
    """Stage private local WAV reply audio for an in-flight voice turn; published only by /result/."""
    if _ambient_browser_request(request):
        return unauthorized()
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    if not _checked_content_length(request, MAX_REPLY_AUDIO_BYTES):
        return JsonResponse({"error": "invalid_payload", "detail": "Antwortaudio überschreitet Größenlimit."}, status=400)
    try:
        wav_bytes = _validated_wav_bytes(request.body, request.headers.get("Content-Type", ""))
    except ValueError as exc:
        return JsonResponse({"error": "invalid_payload", "detail": str(exc)}, status=400)
    digest = hashlib.sha256(wav_bytes).hexdigest()
    login, secret = credentials
    with transaction.atomic():
        member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=True)
        if member is None:
            return unauthorized()
        if not has_butler_grant(login, member):
            return _butler_forbidden()
        turn = ButlerTurn.objects.select_for_update().filter(
            pk=turn_id, member=member, household_id=member.household_id
        ).defer("audio_data", "reply_audio_data").first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
        expire_locked_butler_turn(turn)
        if not turn.want_voice_reply or turn.status not in (
            ButlerTurn.Status.PENDING,
            ButlerTurn.Status.CONFIRMED,
            ButlerTurn.Status.EXECUTING,
        ):
            return JsonResponse({"error": "invalid_transition", "status": turn.status}, status=409)
        turn.reply_audio_data = wav_bytes
        turn.reply_audio_mime = ""
        turn.save(update_fields=["reply_audio_data", "reply_audio_mime", "updated_at"])
    return JsonResponse({
        "schema_version": 1,
        "id": str(turn.pk),
        "reply_audio_bytes": len(wav_bytes),
        "reply_audio_sha256": digest,
    })


def _parse_optional_op_id(raw_op):
    if raw_op is None or raw_op == "":
        return None
    try:
        op_uuid = UUID(str(raw_op))
        if str(op_uuid) != str(raw_op):
            raise ValueError
        return op_uuid
    except (ValueError, TypeError):
        raise ValueError("Ungültige Operations-ID.") from None


def _parse_optional_audio_sha(raw_sha):
    if raw_sha is None or raw_sha == "":
        return ""
    if not isinstance(raw_sha, str) or not SHA256_HEX_RE.fullmatch(raw_sha):
        raise ValueError("Ungültige Antwortaudio-Prüfsumme.")
    return raw_sha


def _validated_result_action(status, pending_action):
    if status == ButlerTurn.Status.NEEDS_CONFIRMATION:
        if not isinstance(pending_action, dict) or len(json.dumps(pending_action, ensure_ascii=False).encode("utf-8")) > 4096:
            raise ValueError("Strukturierte Aktion für Bestätigung erforderlich.")
        return {"mode": "confirm", **{k: v for k, v in pending_action.items() if k in ("summary", "payload")}}
    if status == ButlerTurn.Status.NEEDS_CLARIFICATION and isinstance(pending_action, dict):
        if len(json.dumps(pending_action, ensure_ascii=False).encode("utf-8")) > 4096:
            raise ValueError("Rückfrage-Entwurf zu groß.")
        draft = pending_action.get("draft")
        return {"mode": "clarify", "draft": draft} if isinstance(draft, dict) else None
    return None


def _validated_result(payload):
    if not isinstance(payload, dict) or set(payload) - ALLOWED_RESULT_KEYS:
        raise ValueError("Ungültige Antwortfelder.")
    status = payload.get("status")
    if status not in ALLOWED_RESULT_STATUSES:
        raise ValueError("Ungültiger Zielstatus.")
    transcript = clean_text(payload.get("transcript") or "", 4000)
    reply_text = clean_text(payload.get("reply_text") or "", 8000)
    if not reply_text:
        raise ValueError("Antworttext erforderlich.")
    return {
        "status": status,
        "transcript": transcript,
        "reply_text": reply_text,
        "route_kind": str(payload.get("route_kind") or "")[:32],
        "pending_action": _validated_result_action(status, payload.get("pending_action")),
        "executed_operation_id": _parse_optional_op_id(payload.get("executed_operation_id")),
        "executed_summary": clean_text(payload.get("executed_summary") or "", 400),
    }, _parse_optional_audio_sha(payload.get("reply_audio_sha256"))


def _parse_result_request(request):
    """Parse either bounded JSON or atomic multipart (JSON + optional WAV) result."""
    ctype = (request.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
    if ctype == "multipart/form-data":
        if not _checked_content_length(request, MAX_RESULT_MULTIPART_BYTES):
            raise ValueError("Antwort überschreitet Größenlimit.")
        if set(request.POST) != {"result"} or set(request.FILES) - {"reply_audio"}:
            raise ValueError("Ungültige Multipart-Felder.")
        raw_result = request.POST.get("result", "")
        if not raw_result or len(raw_result.encode("utf-8")) > MAX_BODY:
            raise ValueError("Antwort-JSON leer oder zu groß.")
        try:
            payload = json.loads(raw_result, object_pairs_hook=_reject_duplicate_keys)
        except ValueError:
            raise ValueError("Ungültiges Antwort-JSON.") from None
        values, reply_audio_sha256 = _validated_result(payload)
        wav_bytes = None
        if "reply_audio" in request.FILES:
            upload = request.FILES["reply_audio"]
            raw_wav = upload.read(MAX_REPLY_AUDIO_BYTES + 1)
            wav_bytes = _validated_wav_bytes(raw_wav, getattr(upload, "content_type", "") or "audio/wav")
            if reply_audio_sha256 and not hmac.compare_digest(
                hashlib.sha256(wav_bytes).hexdigest(), reply_audio_sha256
            ):
                raise ValueError("Antwortaudio-Prüfsumme stimmt nicht überein.")
        return values, wav_bytes, reply_audio_sha256
    payload = parse_json(request)
    values, reply_audio_sha256 = _validated_result(payload)
    return values, None, reply_audio_sha256


def _apply_result_reply_audio(turn, values, wav_bytes, reply_audio_sha256):
    """Atomically attach matching voice reply audio or clear any stale audio."""
    voice_ok = bool(turn.want_voice_reply) and values["status"] in VOICE_REPLY_STATUSES
    if wav_bytes is not None:
        if not voice_ok:
            return False
        turn.reply_audio_data = wav_bytes
        turn.reply_audio_mime = "audio/wav"
        return True
    if (
        voice_ok
        and reply_audio_sha256
        and turn.reply_audio_data
        and hmac.compare_digest(hashlib.sha256(bytes(turn.reply_audio_data)).hexdigest(), reply_audio_sha256)
    ):
        turn.reply_audio_mime = "audio/wav"
        return True
    turn.reply_audio_data = None
    turn.reply_audio_mime = ""
    return True


@csrf_exempt
@require_POST
def butler_turn_result(request, turn_id):
    if _ambient_browser_request(request):
        return unauthorized()
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    try:
        values, wav_bytes, reply_audio_sha256 = _parse_result_request(request)
    except (InvalidOperation, ValueError) as exc:
        return JsonResponse({"error": "invalid_payload", "detail": str(exc)}, status=400)
    login, secret = credentials
    with transaction.atomic():
        member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=True)
        if member is None:
            return unauthorized()
        if not has_butler_grant(login, member):
            return _butler_forbidden()
        qs = ButlerTurn.objects.select_for_update().filter(
            pk=turn_id, member=member, household_id=member.household_id
        )
        if wav_bytes is not None or not reply_audio_sha256:
            qs = qs.defer("audio_data", "reply_audio_data")
        else:
            qs = qs.defer("audio_data")
        turn = qs.first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
        # The worker may have fetched this turn before the deadline. The
        # locked row is authoritative; a late result cannot revive it.
        expire_locked_butler_turn(turn)
        allowed_from = (
            (ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED, ButlerTurn.Status.EXECUTING)
            if values["status"] in (ButlerTurn.Status.COMPLETED, ButlerTurn.Status.FAILED)
            else (ButlerTurn.Status.PENDING,)
        )
        if turn.status not in allowed_from:
            return JsonResponse({"error": "invalid_transition", "status": turn.status}, status=409)
        if turn.status == ButlerTurn.Status.EXECUTING:
            if values["executed_operation_id"] not in (None, turn.executed_operation_id):
                return JsonResponse({"error": "operation_mismatch"}, status=409)
            values["executed_operation_id"] = turn.executed_operation_id
        if not _apply_result_reply_audio(turn, values, wav_bytes, reply_audio_sha256):
            return JsonResponse({"error": "invalid_transition", "status": turn.status}, status=409)
        # Clarification ownership was already transferred to this turn at creation.
        for key, value in values.items():
            setattr(turn, key, value)
        # Drop audio bytes after processing so voice clips do not accumulate in DB.
        turn.audio_data = None
        turn.save(update_fields=[
            *values.keys(), "audio_data", "reply_audio_data", "reply_audio_mime", "updated_at",
        ])
    return JsonResponse({"schema_version": 1, "id": str(turn.pk), "status": turn.status})
