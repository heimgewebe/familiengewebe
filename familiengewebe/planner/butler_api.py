"""Scoped device API for the member-bound Butler worker.

Requires BOTH a valid ``personal_full`` device credential over HTTPS Basic Auth
AND an explicit per-device ``ButlerDeviceGrant``. Existing ``personal_full``
credentials without that grant receive 403 and gain zero Butler privileges.
"""
import json
from uuid import UUID

from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .calendar_devices import _id, authenticate_device
from .chat import clean_text, member_label
from .models import ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChatMessage
from .operations import InvalidOperation, parse_json
from .widget_views import _ambient_browser_request, _credentials, unauthorized

Scope = CalendarDevice.Scope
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


def _has_butler_grant(login, member):
    return ButlerDeviceGrant.objects.filter(
        device_id=_id(login),
        device__member=member,
        device__scope=Scope.FULL_ASSISTANT,
        device__revoked_at__isnull=True,
        device__member__active=True,
        device__member__user__is_active=True,
    ).exists()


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
    if not _has_butler_grant(login, member):
        return None, _butler_forbidden()
    return member, None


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
    return {
        "id": str(row.pk),
        "status": row.status,
        "input_text": row.input_text,
        "has_audio": row.audio_data is not None,
        "audio_mime": row.audio_mime,
        "allow_external_public": bool(row.allow_external_public and ctx is None and row.audio_data is None),
        "context_message": ctx,
        "pending_action": row.pending_action if row.status == ButlerTurn.Status.CONFIRMED else None,
        "created_at": row.created_at.isoformat(),
    }


@require_GET
def butler_pending(request):
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
    rows = list(
        ButlerTurn.objects.filter(
            member=member,
            household_id=member.household_id,
            status__in=(ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED),
        )
        .select_related("context_message__author__user")
        .order_by("created_at", "id")[:10]
    )
    return JsonResponse({"schema_version": 1, "turns": [_serialize_pending_turn(row) for row in rows]})


@require_GET
def butler_turn_detail(request, turn_id):
    """Fresh status and confirmation check before the Butler executes any write."""
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
    turn = ButlerTurn.objects.filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).only("pk", "status", "pending_action", "executed_operation_id").first()
    if turn is None:
        return JsonResponse({"error": "not_found"}, status=404)
    return JsonResponse({
        "schema_version": 1,
        "id": str(turn.pk),
        "status": turn.status,
        "pending_action": turn.pending_action if turn.status == ButlerTurn.Status.CONFIRMED else None,
        "executed_operation_id": str(turn.executed_operation_id) if turn.executed_operation_id else None,
    })


@require_GET
def butler_turn_audio(request, turn_id):
    member, denied = _butler_member(request)
    if denied is not None:
        return denied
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
        if not isinstance(pending_action, dict) or len(json.dumps(pending_action, ensure_ascii=False)) > 4096:
            raise ValueError("Strukturierte Aktion für Bestätigung erforderlich.")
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
        if not _has_butler_grant(login, member):
            return _butler_forbidden()
        turn = ButlerTurn.objects.select_for_update().filter(
            pk=turn_id, member=member, household_id=member.household_id
        ).first()
        if turn is None:
            return JsonResponse({"error": "not_found"}, status=404)
        allowed_from = (
            (ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED)
            if values["status"] in (ButlerTurn.Status.COMPLETED, ButlerTurn.Status.FAILED)
            else (ButlerTurn.Status.PENDING,)
        )
        if turn.status not in allowed_from:
            return JsonResponse({"error": "invalid_transition", "status": turn.status}, status=409)
        for key, value in values.items():
            setattr(turn, key, value)
        # Drop audio bytes after processing so voice clips do not accumulate in DB.
        turn.audio_data = None
        turn.save(update_fields=[*values.keys(), "audio_data", "updated_at"])
    return JsonResponse({"schema_version": 1, "id": str(turn.pk), "status": turn.status})
