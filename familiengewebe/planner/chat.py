"""Household family chat and member-private Butler queue domain logic.

Human chat is completely independent of AI. Butler turns stay strictly private
to the requesting member until explicitly shared into the household chat.
All write paths support stable client request IDs for reload/retry idempotency,
and read state advances monotonically only via explicit POST after display.
"""
import hashlib
import re
import unicodedata
from datetime import timedelta
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .changes import enqueue_change
from .documents import INLINE_IMAGES, MAX_DOCUMENT, sniff, store as store_document
from .models import (
    ButlerTurn, CalendarDevice, ChatMessage, ChatReadState, Document,
    WidgetChatSettings,
)
from .services import OperationConflict

MAX_MESSAGE_LENGTH = 4000
MAX_AUDIO_BYTES = 4 * 1024 * 1024
MAX_WIDGET_MESSAGES = 6
MAX_WIDGET_BODY = 160
ALLOWED_AUDIO_MIMES = frozenset({
    "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav",
    "audio/x-wav", "audio/aac", "audio/flac", "video/webm", "application/octet-stream",
})
AUDIO_MIME_RE = re.compile(r"^[a-z0-9.+-]+/[a-z0-9.+-]+$", re.ASCII)


def member_label(member):
    name = (member.user.first_name or "").strip()
    return name if name else "Familienmitglied"


def clean_text(raw, limit=MAX_MESSAGE_LENGTH):
    if not isinstance(raw, str):
        return ""
    cleaned = "".join(
        ch if ch == "\n" or not unicodedata.category(ch).startswith("C") else " "
        for ch in raw.replace("\r\n", "\n").replace("\r", "\n")
    )
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(text) > limit:
        raise ValueError(f"Text darf höchstens {limit} Zeichen lang sein.")
    return text


def parse_request_id(raw):
    if raw is None or raw == "":
        return None
    try:
        parsed = UUID(str(raw).strip())
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Ungültige Request-ID.") from None
    if str(parsed) != str(raw).strip().lower():
        raise ValueError("Ungültige Request-ID.")
    return parsed


def _read_chat_photo(upload):
    if upload.size > MAX_DOCUMENT:
        raise ValueError("Foto darf höchstens 10 MB groß sein.")
    data = upload.read(MAX_DOCUMENT + 1)
    if not data or len(data) > MAX_DOCUMENT:
        raise ValueError("Foto leer oder größer als 10 MB.")
    kind, subtype = sniff(data, upload.name or "foto")
    if kind != "image" or subtype not in INLINE_IMAGES:
        raise ValueError("Nur Bilder (PNG, JPEG, GIF, WebP) können im Gespräch geteilt werden.")
    return data, subtype, hashlib.sha256(data).hexdigest(), upload.name or f"foto.{subtype}"


def _store_chat_photo(member, data, filename):
    document, _ = store_document(member, data, filename)
    if document.visibility != Document.Visibility.SHARED:
        Document.objects.filter(pk=document.pk, owner=member).exclude(kind="eml").update(
            visibility=Document.Visibility.SHARED
        )
        document.visibility = Document.Visibility.SHARED
    return document


def _same_chat_payload(existing, text, photo_sha, sender_kind):
    existing_sha = existing.photo.sha256 if existing.photo_id else None
    return (
        existing.household_id is not None
        and existing.sender_kind == sender_kind
        and existing.body == text
        and existing_sha == photo_sha
    )


def _advance_read_state(member, created_at, message_id):
    state, created = ChatReadState.objects.select_for_update().get_or_create(
        member=member,
        defaults={"last_read_at": created_at, "last_read_message_id": message_id},
    )
    if created:
        return state
    if state.last_read_at is None or created_at > state.last_read_at or (
        created_at == state.last_read_at
        and (state.last_read_message_id is None or str(message_id) > str(state.last_read_message_id))
    ):
        state.last_read_at = created_at
        state.last_read_message_id = message_id
        state.save(update_fields=["last_read_at", "last_read_message_id"])
    return state


def post_message(member, body="", *, photo_upload=None, sender_kind=ChatMessage.SenderKind.MEMBER,
                 request_id=None):
    """Persist a household chat message idempotently with optional stable request_id."""
    if sender_kind not in (ChatMessage.SenderKind.MEMBER, ChatMessage.SenderKind.BUTLER):
        raise ValueError("Ungültiger Absendertyp.")
    req_uuid = parse_request_id(request_id)
    text = clean_text(body, MAX_MESSAGE_LENGTH)
    photo_info = _read_chat_photo(photo_upload) if photo_upload is not None else None
    photo_sha = photo_info[2] if photo_info is not None else None
    if not text and photo_info is None:
        raise ValueError("Bitte eine Nachricht eingeben oder ein Foto auswählen.")
    try:
        with transaction.atomic():
            if req_uuid is not None:
                existing = ChatMessage.objects.select_related("photo").filter(
                    author=member, request_id=req_uuid
                ).first()
                if existing is not None:
                    if existing.household_id == member.household_id and _same_chat_payload(
                        existing, text, photo_sha, sender_kind
                    ):
                        return existing, False
                    raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.")
            photo = _store_chat_photo(member, photo_info[0], photo_info[3]) if photo_info else None
            message = ChatMessage.objects.create(
                household_id=member.household_id,
                author=member,
                sender_kind=sender_kind,
                body=text,
                photo=photo,
                request_id=req_uuid,
            )
            _advance_read_state(member, message.created_at, message.pk)
            enqueue_change(member, ChatMessage, is_shared=True, action="message", entry_id=message.pk)
            return message, True
    except IntegrityError:
        if req_uuid is None:
            raise
        existing = ChatMessage.objects.select_related("photo").filter(
            author=member, request_id=req_uuid
        ).first()
        if existing is not None and existing.household_id == member.household_id and _same_chat_payload(
            existing, text, photo_sha, sender_kind
        ):
            return existing, False
        raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.") from None


@transaction.atomic
def mark_read_through(member, message_id):
    """Monotonically advance read state up to one displayed message of this household."""
    try:
        msg_uuid = UUID(str(message_id))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Ungültige Nachrichten-ID.") from None
    message = ChatMessage.objects.filter(pk=msg_uuid, household_id=member.household_id).only(
        "pk", "created_at"
    ).first()
    if message is None:
        return None
    return _advance_read_state(member, message.created_at, message.pk)


def unread_count(member):
    state = ChatReadState.objects.filter(member=member).only("last_read_at", "last_read_message_id").first()
    rows = ChatMessage.objects.filter(household_id=member.household_id).exclude(
        author=member, sender_kind=ChatMessage.SenderKind.MEMBER
    )
    if state is not None and state.last_read_at is not None:
        if state.last_read_message_id is not None:
            rows = rows.filter(
                Q(created_at__gt=state.last_read_at)
                | Q(created_at=state.last_read_at, pk__gt=state.last_read_message_id)
            )
        else:
            rows = rows.filter(created_at__gt=state.last_read_at)
    return rows.count()


def recent_messages(member, *, limit=60):
    rows = list(
        ChatMessage.objects.filter(household_id=member.household_id)
        .select_related("author__user", "photo")
        .order_by("-created_at", "-id")[: limit + 1]
    )
    truncated = len(rows) > limit
    items = list(reversed(rows[:limit]))
    return items, truncated


def widget_chat_preview_mode(device_id, member):
    """Explicit opt-in only: absent row means OFF (no chat payload returned)."""
    row = WidgetChatSettings.objects.filter(
        device_id=device_id,
        device__member=member,
        device__scope__in=(CalendarDevice.Scope.WIDGET, CalendarDevice.Scope.PERSONAL_WIDGET),
        device__revoked_at__isnull=True,
        device__member__active=True,
        device__member__user__is_active=True,
    ).first()
    return row.preview_mode if row is not None else WidgetChatSettings.PreviewMode.OFF


@transaction.atomic
def set_widget_chat_mode(member, device_id, mode):
    if mode not in WidgetChatSettings.PreviewMode.values:
        raise ValueError("Ungültige Sichtbarkeit für das Gesprächs-Widget.")
    device = CalendarDevice.objects.select_for_update().filter(
        pk=device_id,
        member=member,
        scope__in=(CalendarDevice.Scope.WIDGET, CalendarDevice.Scope.PERSONAL_WIDGET),
        revoked_at__isnull=True,
        member__active=True,
        member__user__is_active=True,
    ).first()
    if device is None:
        return False
    WidgetChatSettings.objects.update_or_create(device=device, defaults={"preview_mode": mode})
    return True


def _compact_preview(text):
    compact = re.sub(r"\s+", " ", text or "").strip()
    if len(compact) <= MAX_WIDGET_BODY:
        return compact
    return compact[: MAX_WIDGET_BODY - 1].rstrip() + "…"


def chat_widget_payload(member, device_id):
    """Read-only shared chat snapshot for an explicitly enabled widget device.

    Returns None when chat access has not been explicitly enabled for this
    device. Never includes private Butler turns.
    """
    mode = widget_chat_preview_mode(device_id, member)
    if mode == WidgetChatSettings.PreviewMode.OFF:
        return None
    unread = unread_count(member)
    rows = list(
        ChatMessage.objects.filter(household_id=member.household_id)
        .select_related("author__user")
        .order_by("-created_at", "-id")[: MAX_WIDGET_MESSAGES + 1]
    )
    latest = rows[0] if rows else None
    payload = {
        "schema_version": 1,
        "display_zone": "Europe/Berlin",
        "preview_mode": mode,
        "unread_count": unread,
        "latest_at": latest.created_at.isoformat() if latest else None,
        "latest_sender": "",
        "messages": [],
        "truncated": len(rows) > MAX_WIDGET_MESSAGES,
    }
    if latest and mode in (WidgetChatSettings.PreviewMode.SENDER, WidgetChatSettings.PreviewMode.PREVIEW):
        payload["latest_sender"] = (
            "Butler" if latest.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(latest.author)
        )
    if mode != WidgetChatSettings.PreviewMode.PREVIEW:
        return payload
    messages = []
    for row in reversed(rows[:MAX_WIDGET_MESSAGES]):
        sender = "Butler" if row.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(row.author)
        preview = _compact_preview(row.body)
        if not preview and row.photo_id is not None:
            preview = "[Foto]"
        messages.append({
            "id": str(row.pk),
            "sender": sender,
            "sender_kind": row.sender_kind,
            "body": preview,
            "has_photo": row.photo_id is not None,
            "created_at": row.created_at.isoformat(),
        })
    payload["messages"] = messages
    return payload


def _parse_audio(upload):
    if upload.size > MAX_AUDIO_BYTES:
        raise ValueError("Sprachaufnahme darf höchstens 4 MB groß sein.")
    data = upload.read(MAX_AUDIO_BYTES + 1)
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise ValueError("Sprachaufnahme leer oder größer als 4 MB.")
    raw_mime = (getattr(upload, "content_type", "") or "audio/webm").split(";", 1)[0].strip().lower()
    if not AUDIO_MIME_RE.fullmatch(raw_mime) or raw_mime not in ALLOWED_AUDIO_MIMES:
        raw_mime = "audio/webm"
    return data, raw_mime


def _same_butler_payload(existing, text, context_id, allow_external_public):
    return (
        existing.input_text == text
        and existing.context_message_id == context_id
        and existing.allow_external_public == allow_external_public
    )


def create_butler_turn(member, *, input_text="", audio_upload=None, context_message_id=None,
                       request_id=None, allow_external_public=False):
    req_uuid = parse_request_id(request_id)
    text = clean_text(input_text, MAX_MESSAGE_LENGTH)
    audio_bytes, audio_mime = _parse_audio(audio_upload) if audio_upload is not None else (None, "")
    if not text and audio_bytes is None:
        raise ValueError("Bitte eine Frage eingeben oder sprechen.")
    context_message = None
    if context_message_id:
        try:
            ctx_uuid = UUID(str(context_message_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Ungültige Kontext-Nachricht.") from None
        context_message = ChatMessage.objects.filter(
            pk=ctx_uuid, household_id=member.household_id
        ).first()
        if context_message is None:
            raise ValueError("Ausgewählte Nachricht nicht gefunden.")
    external_public = bool(allow_external_public)
    if external_public and (context_message is not None or audio_bytes is not None):
        raise ValueError("Externe öffentliche Freigabe ist nicht mit Chat-Kontext oder Sprachaufnahme zulässig.")
    ctx_pk = context_message.pk if context_message else None
    try:
        with transaction.atomic():
            if req_uuid is not None:
                existing = ButlerTurn.objects.filter(member=member, request_id=req_uuid).first()
                if existing is not None:
                    if existing.household_id == member.household_id and _same_butler_payload(
                        existing, text, ctx_pk, external_public
                    ):
                        return existing, False
                    raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.")
            turn = ButlerTurn.objects.create(
                household_id=member.household_id,
                member=member,
                context_message=context_message,
                request_id=req_uuid,
                allow_external_public=external_public,
                status=ButlerTurn.Status.PENDING,
                input_text=text,
                audio_data=audio_bytes,
                audio_mime=audio_mime,
            )
            return turn, True
    except IntegrityError:
        if req_uuid is None:
            raise
        existing = ButlerTurn.objects.filter(member=member, request_id=req_uuid).first()
        if existing is not None and existing.household_id == member.household_id and _same_butler_payload(
            existing, text, ctx_pk, external_public
        ):
            return existing, False
        raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.") from None


def member_butler_turns(member, *, limit=12):
    cutoff = timezone.now() - timedelta(days=7)
    return list(
        ButlerTurn.objects.filter(member=member, household_id=member.household_id, created_at__gte=cutoff)
        .select_related("context_message__author__user", "shared_message")
        .order_by("-created_at", "-id")[:limit]
    )


@transaction.atomic
def confirm_butler_turn(member, turn_id):
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).first()
    if turn is None:
        return None
    if turn.status == ButlerTurn.Status.NEEDS_CONFIRMATION and isinstance(turn.pending_action, dict):
        turn.status = ButlerTurn.Status.CONFIRMED
        turn.save(update_fields=["status", "updated_at"])
    return turn


@transaction.atomic
def cancel_butler_turn(member, turn_id):
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).first()
    if turn is None:
        return None
    if turn.status in (
        ButlerTurn.Status.PENDING,
        ButlerTurn.Status.NEEDS_CONFIRMATION,
        ButlerTurn.Status.NEEDS_CLARIFICATION,
        ButlerTurn.Status.CONFIRMED,
    ):
        turn.status = ButlerTurn.Status.CANCELLED
        turn.audio_data = None
        turn.save(update_fields=["status", "audio_data", "updated_at"])
    return turn


@transaction.atomic
def share_butler_turn(member, turn_id):
    """Explicitly share a completed private Butler reply into the household chat (idempotent)."""
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).first()
    if turn is None:
        return None, None
    if turn.shared_message_id is not None:
        return turn, turn.shared_message
    if turn.status != ButlerTurn.Status.COMPLETED or not turn.reply_text.strip():
        raise ValueError("Nur fertige Butler-Antworten können geteilt werden.")
    shared, _ = post_message(member, turn.reply_text, sender_kind=ChatMessage.SenderKind.BUTLER)
    turn.shared_message = shared
    turn.save(update_fields=["shared_message", "updated_at"])
    return turn, shared


def serialize_message(row, household_id, *, member=None):
    sender = "Butler" if row.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(row.author)
    sender_meta = f"über {member_label(row.author)}" if row.sender_kind == ChatMessage.SenderKind.BUTLER else ""
    return {
        "id": str(row.pk),
        "sender": sender,
        "sender_meta": sender_meta,
        "sender_kind": row.sender_kind,
        "mine": member is not None and row.author_id == member.pk and row.sender_kind == ChatMessage.SenderKind.MEMBER,
        "body": row.body,
        "photo_id": str(row.photo_id) if row.photo_id else None,
        "photo_name": row.photo.filename if row.photo_id else "",
        "created_at": row.created_at.isoformat(),
    }


def serialize_butler_turn(turn):
    ctx = None
    if turn.context_message_id and turn.context_message is not None:
        ctx_msg = turn.context_message
        ctx_sender = (
            "Butler" if ctx_msg.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(ctx_msg.author)
        )
        ctx = {
            "id": str(ctx_msg.pk),
            "sender": ctx_sender,
            "body": _compact_preview(ctx_msg.body or "[Foto]"),
        }
    action_summary = ""
    if isinstance(turn.pending_action, dict):
        action_summary = str(turn.pending_action.get("summary") or "")[:300]
    return {
        "id": str(turn.pk),
        "status": turn.status,
        "input_text": turn.input_text,
        "transcript": turn.transcript,
        "reply_text": turn.reply_text,
        "allow_external_public": turn.allow_external_public,
        "executed_operation_id": str(turn.executed_operation_id) if turn.executed_operation_id else None,
        "executed_summary": turn.executed_summary,
        "pending_summary": action_summary,
        "can_confirm": turn.status == ButlerTurn.Status.NEEDS_CONFIRMATION and isinstance(turn.pending_action, dict),
        "can_cancel": turn.status in (ButlerTurn.Status.PENDING, ButlerTurn.Status.NEEDS_CONFIRMATION, ButlerTurn.Status.CONFIRMED),
        "can_share": turn.status == ButlerTurn.Status.COMPLETED and bool(turn.reply_text.strip()) and turn.shared_message_id is None,
        "shared": turn.shared_message_id is not None,
        "context_message": ctx,
        "created_at": turn.created_at.isoformat(),
        "updated_at": turn.updated_at.isoformat(),
    }
