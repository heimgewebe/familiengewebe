"""Scoped device API for the member-bound Butler adapter.

Requires BOTH a valid ``personal_full`` device credential over HTTPS Basic Auth
AND an explicit per-device ``ButlerDeviceGrant``. Existing ``personal_full``
credentials without that grant receive 403 and gain zero Butler privileges.
"""
from datetime import timedelta
import json
from uuid import UUID

from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .calendar_devices import _id, authenticate_device
from .chat import clean_text, member_label
from .models import ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChatMessage
from .operations import InvalidOperation, parse_json, parse_uuid
from .services import OperationConflict
from .widget_views import _ambient_browser_request, _credentials, unauthorized

Scope = CalendarDevice.Scope
BUTLER_EXECUTION_TTL = timedelta(minutes=15)
BUTLER_CLARIFICATION_TTL = timedelta(minutes=5)

ALLOWED_RESULT_STATUSES = frozenset({
    ButlerTurn.Status.COMPLETED,
    ButlerTurn.Status.NEEDS_CLARIFICATION,
    ButlerTurn.Status.NEEDS_CONFIRMATION,
    ButlerTurn.Status.FAILED,
})
ALLOWED_RESULT_KEYS = frozenset({
    "status", "transcript", "reply_text", "route_kind",
    "pending_action", "executed_operation_id", "executed_summary",
})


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


def expire_stale_butler_turns(member, *, now=None):
    """Expire stale unexecuted turns and scrub lingering audio bytes."""
    current = now or timezone.now()
    exec_cutoff = current - BUTLER_EXECUTION_TTL
    clarify_cutoff = current - BUTLER_CLARIFICATION_TTL
    ButlerTurn.objects.filter(
        member=member,
        household_id=member.household_id,
        status=ButlerTurn.Status.PENDING,
        created_at__lt=exec_cutoff,
    ).update(
        status=ButlerTurn.Status.FAILED,
        reply_text="Anfrage abgelaufen, da der Butler nicht rechtzeitig erreichbar war – sicherheitshalber wurde nichts ausgeführt.",
        route_kind="unavailable",
        pending_action=None,
        audio_data=None,
        updated_at=current,
    )
    ButlerTurn.objects.filter(
        member=member,
        household_id=member.household_id,
        status=ButlerTurn.Status.CONFIRMED,
        updated_at__lt=exec_cutoff,
    ).update(
        status=ButlerTurn.Status.FAILED,
        reply_text="Bestätigte Aktion abgelaufen – sicherheitshalber wurde nichts ausgeführt.",
        route_kind="unavailable",
        pending_action=None,
        audio_data=None,
        updated_at=current,
    )
    ButlerTurn.objects.filter(
        member=member,
        household_id=member.household_id,
        status=ButlerTurn.Status.NEEDS_CLARIFICATION,
        updated_at__lt=clarify_cutoff,
        pending_action__isnull=False,
    ).update(pending_action=None, audio_data=None, updated_at=current)
    ButlerTurn.objects.filter(
        member=member,
        household_id=member.household_id,
        created_at__lt=exec_cutoff,
        audio_data__isnull=False,
    ).exclude(status=ButlerTurn.Status.EXECUTING).update(audio_data=None)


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
    ).first()
    if turn is None:
        raise Http404
    now = timezone.now()
    if turn.status == ButlerTurn.Status.PENDING and turn.created_at < now - BUTLER_EXECUTION_TTL:
        raise OperationConflict
    if turn.status == ButlerTurn.Status.CONFIRMED and turn.updated_at < now - BUTLER_EXECUTION_TTL:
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
    turn.save(update_fields=["status", "executed_operation_id", "executed_summary", "audio_data", "updated_at"])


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
    ).exclude(route_kind="external_public").order_by("-created_at", "-id")[:3])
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
    return {
        "id": str(row.pk),
        "status": row.status,
        "input_text": row.input_text,
        "has_audio": row.audio_data is not None,
        "audio_mime": row.audio_mime,
        "allow_external_public": bool(row.allow_external_public and ctx is None and row.audio_data is None),
        "context_message": ctx,
        "recent_private_turns": _recent_private_turns(row),
        "pending_action": exposed_action,
        "executed_operation_id": str(row.executed_operation_id) if row.executed_operation_id else None,
        "created_at": row.created_at.isoformat(),
    }


@require_GET
def butler_pending(request):
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
    expire_stale_butler_turns(member)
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
        .select_related("context_message__author__user")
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
        ).first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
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
    ).only("audio_data", "audio_mime").first()
    if turn is None or not turn.audio_data:
        return JsonResponse({"error": "not_found"}, status=404)
    response = HttpResponse(bytes(turn.audio_data), content_type=turn.audio_mime or "application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    return response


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
    route_kind = str(payload.get("route_kind") or "")[:32]
    executed_summary = clean_text(payload.get("executed_summary") or "", 400)
    op_id = None
    raw_op = payload.get("executed_operation_id")
    if raw_op is not None and raw_op != "":
        try:
            op_uuid = UUID(str(raw_op))
            if str(op_uuid) != str(raw_op):
                raise ValueError
            op_id = op_uuid
        except (ValueError, TypeError):
            raise ValueError("Ungültige Operations-ID.") from None
    pending_action = payload.get("pending_action")
    if status == ButlerTurn.Status.NEEDS_CONFIRMATION:
        if not isinstance(pending_action, dict) or len(json.dumps(pending_action, ensure_ascii=False).encode("utf-8")) > 4096:
            raise ValueError("Strukturierte Aktion für Bestätigung erforderlich.")
        pending_action = {"mode": "confirm", **{k: v for k, v in pending_action.items() if k in ("summary", "payload")}}
    elif status == ButlerTurn.Status.NEEDS_CLARIFICATION and isinstance(pending_action, dict):
        if len(json.dumps(pending_action, ensure_ascii=False).encode("utf-8")) > 4096:
            raise ValueError("Rückfrage-Entwurf zu groß.")
        draft = pending_action.get("draft")
        pending_action = {"mode": "clarify", "draft": draft} if isinstance(draft, dict) else None
    else:
        pending_action = None
    return {
        "status": status,
        "transcript": transcript,
        "reply_text": reply_text,
        "route_kind": route_kind,
        "pending_action": pending_action,
        "executed_operation_id": op_id,
        "executed_summary": executed_summary,
    }


@csrf_exempt
@require_POST
def butler_turn_result(request, turn_id):
    if _ambient_browser_request(request):
        return unauthorized()
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    try:
        payload = parse_json(request)
        values = _validated_result(payload)
    except (InvalidOperation, ValueError) as exc:
        return JsonResponse({"error": "invalid_payload", "detail": str(exc)}, status=400)
    login, secret = credentials
    with transaction.atomic():
        member = authenticate_device(login, secret, scope=Scope.FULL_ASSISTANT, lock=True)
        if member is None:
            return unauthorized()
        if not has_butler_grant(login, member):
            return _butler_forbidden()
        turn = ButlerTurn.objects.select_for_update().filter(
            pk=turn_id, member=member, household_id=member.household_id
        ).first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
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
        # Clarification ownership was already transferred to this turn at creation.
        for key, value in values.items():
            setattr(turn, key, value)
        # Drop audio bytes after processing so voice clips do not accumulate in DB.
        turn.audio_data = None
        turn.save(update_fields=[*values.keys(), "audio_data", "updated_at"])
    return JsonResponse({"schema_version": 1, "id": str(turn.pk), "status": turn.status})
