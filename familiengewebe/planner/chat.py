"""Household family chat and member-private Butler queue domain logic.

Human chat is completely independent of AI. Butler turns stay strictly private
to the requesting member until explicitly shared into the household chat.
All write paths support stable client request IDs (including audio SHA-256)
for reload/retry idempotency, household-serialized monotonic message timestamps,
isolated chat photo copies, and visible-only monotonic read state updates.
"""
from datetime import timedelta
import hashlib
import json
import re
import unicodedata
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .changes import enqueue_change
from .documents import INLINE_IMAGES, MAX_DOCUMENT, delete_document, sniff, store_chat_photo
from .models import (
    ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChatMessage, ChatReadState, Document,
    Household, WidgetChatSettings,
)
from .services import OperationConflict

MAX_MESSAGE_LENGTH = 4000
MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_REPLY_AUDIO_BYTES = 1536 * 1024
MAX_WIDGET_MESSAGES = 6
MAX_WIDGET_BODY = 160
BUTLER_HEARTBEAT_TTL = timedelta(seconds=60)
BUTLER_CLARIFICATION_TTL = timedelta(minutes=5)
BUTLER_EXECUTION_TTL = timedelta(minutes=15)
BUTLER_REPLY_AUDIO_TTL = timedelta(minutes=15)
BUTLER_OUTAGE_DISCARD_MESSAGE = (
    "Anfrage verworfen, da der lokale Butler zwischenzeitlich nicht erreichbar war – "
    "sicherheitshalber wurde nichts nachträglich ausgeführt."
)


class ButlerUnavailableError(ValueError):
    """Raised when no authorized, recently polling Butler worker is reachable."""

    def __init__(self, message, *, state="offline"):
        super().__init__(message)
        self.state = state
BUTLER_EXPIRY_RULES = {
    ButlerTurn.Status.PENDING: ("created_at", "Anfrage abgelaufen, da der Butler nicht rechtzeitig erreichbar war – sicherheitshalber wurde nichts ausgeführt."),
    ButlerTurn.Status.NEEDS_CONFIRMATION: ("updated_at", "Vorschlag abgelaufen – sicherheitshalber wurde nichts ausgeführt."),
    ButlerTurn.Status.CONFIRMED: ("updated_at", "Bestätigte Aktion abgelaufen – sicherheitshalber wurde nichts ausgeführt."),
}
ALLOWED_AUDIO_MIMES = frozenset({
    "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav",
    "audio/x-wav", "audio/aac", "audio/flac", "video/webm", "application/octet-stream",
})
AUDIO_MIME_RE = re.compile(r"^[a-z0-9.+-]+/[a-z0-9.+-]+$", re.ASCII)
ROUTE_LABELS = {
    "local_intent": "Direktbefehl (lokal)",
    "local_proposal": "Lokaler Modellvorschlag",
    "local_strong": "Lokales Modell (keine Kalender-/Listenänderung)",
    "external_public": "Öffentliche Beratung (extern, keine Änderung)",
    "clarification": "Rückfrage (lokal)",
    "unavailable": "Diensthinweis",
}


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
    return data, subtype, hashlib.sha256(data).hexdigest()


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
    """Persist a household chat message idempotently with household-ordered timestamp.

    Never advances the sender's read cursor so concurrently arriving messages
    from other members remain unread until visibly rendered.
    """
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
            # Serialize household message commit order and stamp created_at monotonically
            # under the household lock so a slow transaction never commits with an old timestamp (M3).
            Household.objects.select_for_update().filter(pk=member.household_id).first()
            now = timezone.now()
            latest_ts = (
                ChatMessage.objects.filter(household_id=member.household_id)
                .order_by("-created_at")
                .values_list("created_at", flat=True)
                .first()
            )
            if latest_ts is not None and now <= latest_ts:
                now = latest_ts + timedelta(microseconds=1)
            photo = store_chat_photo(member, photo_info[0], photo_info[1]) if photo_info else None
            message = ChatMessage.objects.create(
                household_id=member.household_id,
                author=member,
                sender_kind=sender_kind,
                body=text,
                photo=photo,
                request_id=req_uuid,
                created_at=now,
            )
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
def remove_chat_photo(member, message_id):
    """Allow the author to remove a shared photo from a chat message safely."""
    msg = ChatMessage.objects.select_for_update().filter(
        pk=message_id, author=member, household_id=member.household_id
    ).first()
    if msg is None:
        return None
    if msg.photo_id is None:
        return msg
    doc_id = msg.photo_id
    doc = Document.objects.filter(pk=doc_id, owner=member).only("pk", "chat_copy").first()
    if doc is not None and doc.chat_copy:
        delete_document(member, doc.pk)
    else:
        updates = {"photo": None}
        if not msg.body:
            updates["body"] = "[Foto entfernt]"
        ChatMessage.objects.filter(pk=msg.pk).update(**updates)
    msg.refresh_from_db()
    return msg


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
    rows = ChatMessage.objects.filter(household_id=member.household_id).exclude(author=member)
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
        .defer("photo__data")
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
    """Read-only shared chat snapshot for an explicitly enabled widget device."""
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
        raise ValueError("Sprachaufnahme darf höchstens 2 MB groß sein.")
    data = upload.read(MAX_AUDIO_BYTES + 1)
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise ValueError("Sprachaufnahme leer oder größer als 2 MB.")
    raw_mime = (getattr(upload, "content_type", "") or "audio/webm").split(";", 1)[0].strip().lower()
    if not AUDIO_MIME_RE.fullmatch(raw_mime) or raw_mime not in ALLOWED_AUDIO_MIMES:
        raw_mime = "audio/webm"
    return data, raw_mime


def butler_availability(member, *, now=None):
    """Member- and device-bound liveness derived strictly from authenticated Butler polling."""
    current = now or timezone.now()
    grants = list(
        ButlerDeviceGrant.objects.filter(
            device__member=member,
            device__scope=CalendarDevice.Scope.FULL_ASSISTANT,
            device__revoked_at__isnull=True,
            device__member__active=True,
            device__member__user__is_active=True,
        ).values_list("last_polled_at", flat=True)
    )
    if not grants:
        return {
            "available": False,
            "state": "not_configured",
            "last_polled_at": None,
            "label": "Kein Butler-Gerät freigegeben",
            "message": (
                "Für deinen Zugang ist kein aktiver Butler freigegeben – sicherheitshalber wurde "
                "keine Anfrage eingereiht. Familiengespräch, Kalender und Listen bleiben normal nutzbar."
            ),
        }
    polled = [ts for ts in grants if ts is not None]
    latest = max(polled) if polled else None
    cutoff = current - BUTLER_HEARTBEAT_TTL
    if latest is not None and latest >= cutoff:
        return {
            "available": True,
            "state": "online",
            "last_polled_at": latest.isoformat(),
            "label": "Lokaler Butler bereit",
            "message": "",
        }
    if latest is None:
        msg = (
            "Der freigegebene Butler-Zugang hat sich noch nicht gemeldet – sicherheitshalber wurde "
            "keine Anfrage eingereiht. Familiengespräch, Kalender und Listen bleiben normal nutzbar."
        )
    else:
        msg = (
            "Der lokale Butler ist gerade nicht erreichbar – sicherheitshalber wurde "
            "keine Anfrage eingereiht. Familiengespräch, Kalender und Listen bleiben normal nutzbar."
        )
    return {
        "available": False,
        "state": "offline",
        "last_polled_at": latest.isoformat() if latest else None,
        "label": "Lokaler Butler nicht erreichbar",
        "message": msg,
    }


def _butler_payload_digest(text, context_id, allow_external_public, audio_mime, audio_bytes, reply_to_id,
                           want_voice_reply=False):
    audio_sha = hashlib.sha256(audio_bytes).hexdigest() if audio_bytes is not None else ""
    payload = {
        "v": 1,
        "text": text,
        "context_id": str(context_id) if context_id else "",
        "external": bool(allow_external_public),
        "audio_mime": audio_mime if audio_bytes is not None else "",
        "audio_sha256": audio_sha,
        "reply_to": str(reply_to_id) if reply_to_id else "",
    }
    if want_voice_reply:
        payload["voice_reply"] = True
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _same_butler_payload(existing, digest):
    return bool(existing.payload_sha256) and existing.payload_sha256 == digest


def _find_bound_clarification(member, *, reply_to_turn_id=None, now=None):
    """Locate an active, non-expired clarification draft bound to this member."""
    current = now or timezone.now()
    cutoff = current - BUTLER_CLARIFICATION_TTL
    qs = ButlerTurn.objects.select_for_update().filter(
        member=member,
        household_id=member.household_id,
        status=ButlerTurn.Status.NEEDS_CLARIFICATION,
        updated_at__gte=cutoff,
        pending_action__isnull=False,
    ).defer("audio_data", "reply_audio_data")
    if reply_to_turn_id is not None:
        parent = qs.filter(pk=reply_to_turn_id).first()
    else:
        parent = qs.order_by("-updated_at", "-id").first()
    if parent is None or not isinstance(parent.pending_action, dict):
        return None, None
    if parent.pending_action.get("mode") != "clarify":
        return None, None
    draft = parent.pending_action.get("draft")
    if not isinstance(draft, dict):
        return None, None
    # The server binds an existing draft; interpreting a spoken or written
    # answer belongs to the single local model, never a second regex parser.
    return parent, draft


def reply_audio_available(turn, *, now=None):
    """True only when a turn's reply audio is present, status-eligible, and within TTL."""
    if not turn.reply_audio_mime:
        return False
    if turn.status not in (
        ButlerTurn.Status.COMPLETED,
        ButlerTurn.Status.NEEDS_CLARIFICATION,
        ButlerTurn.Status.NEEDS_CONFIRMATION,
    ):
        return False
    current = now or timezone.now()
    if turn.updated_at is None or turn.updated_at <= current - BUTLER_REPLY_AUDIO_TTL:
        return False
    return not butler_expiry_message(turn, now=current)


def butler_expiry_message(turn, *, now=None):
    """The single pre-effect deadline contract; executing turns never expire."""
    rule = BUTLER_EXPIRY_RULES.get(turn.status)
    if rule is not None:
        field, message = rule
        if getattr(turn, field) <= (now or timezone.now()) - BUTLER_EXECUTION_TTL:
            return message
    return ""


def _expired_butler_values(message):
    return {"status": ButlerTurn.Status.FAILED, "reply_text": message,
            "route_kind": "unavailable", "pending_action": None,
            "audio_data": None, "reply_audio_data": None, "reply_audio_mime": ""}


def expire_locked_butler_turn(turn, *, now=None):
    """Persist expiry only under the caller's row lock; never revive a turn."""
    message = butler_expiry_message(turn, now=now)
    if not message:
        return False
    values = _expired_butler_values(message)
    for field, value in values.items():
        setattr(turn, field, value)
    turn.save(update_fields=[*values, "updated_at"])
    return True


def expire_stale_butler_turns(member, *, now=None):
    """Scoped atomic conditional updates; committed effects stay recoverable."""
    current = now or timezone.now()
    rows = ButlerTurn.objects.filter(member=member, household_id=member.household_id)
    exec_cutoff = current - BUTLER_EXECUTION_TTL
    for status, (field, message) in BUTLER_EXPIRY_RULES.items():
        rows.filter(status=status, **{field + "__lte": exec_cutoff}).update(
            **_expired_butler_values(message), updated_at=current)
    # Removing a draft must leave the reply publication time intact for audio expiry.
    rows.filter(status=ButlerTurn.Status.NEEDS_CLARIFICATION,
                updated_at__lt=current - BUTLER_CLARIFICATION_TTL,
                pending_action__isnull=False).update(
        pending_action=None, audio_data=None)
    rows.filter(created_at__lte=exec_cutoff, audio_data__isnull=False).exclude(
        status=ButlerTurn.Status.EXECUTING).update(audio_data=None)
    rows.filter(updated_at__lte=current - BUTLER_REPLY_AUDIO_TTL,
                reply_audio_data__isnull=False).update(
        reply_audio_data=None, reply_audio_mime="")


def expire_unserved_butler_turns_on_reconnect(member, *, now=None):
    """Discard unexecuted queued turns after a Butler outage; never touch EXECUTING."""
    current = now or timezone.now()
    ButlerTurn.objects.filter(
        member=member,
        household_id=member.household_id,
        status__in=(ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED),
    ).update(**_expired_butler_values(BUTLER_OUTAGE_DISCARD_MESSAGE), updated_at=current)


def create_butler_turn(member, *, input_text="", audio_upload=None, context_message_id=None,
                       request_id=None, allow_external_public=False, reply_to_turn_id=None,
                       want_voice_reply=False):
    req_uuid = parse_request_id(request_id)
    reply_uuid = parse_request_id(reply_to_turn_id) if reply_to_turn_id else None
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
    voice_reply = bool(want_voice_reply)
    ctx_pk = context_message.pk if context_message else None
    digest = _butler_payload_digest(
        text, ctx_pk, external_public, audio_mime, audio_bytes, reply_uuid, want_voice_reply=voice_reply
    )
    # A rejected request must not roll back expiry of older recordings.
    expire_stale_butler_turns(member)
    try:
        with transaction.atomic():
            if req_uuid is not None:
                existing = ButlerTurn.objects.filter(member=member, request_id=req_uuid).defer(
                    "audio_data", "reply_audio_data"
                ).first()
                if existing is not None:
                    if existing.household_id == member.household_id and _same_butler_payload(existing, digest):
                        return existing, False
                    raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.")
            avail = butler_availability(member)
            if not avail["available"]:
                raise ButlerUnavailableError(avail["message"], state=avail["state"])
            followup_action = None
            if context_message is None and not external_public:
                parent, draft = _find_bound_clarification(
                    member, reply_to_turn_id=reply_uuid
                )
                if parent is not None and draft is not None:
                    followup_action = {
                        "mode": "clarify_followup",
                        "parent_turn_id": str(parent.pk),
                        "draft": draft,
                    }
                    # Transfer the draft under the existing parent row lock for
                    # text AND audio. A second request cannot copy that draft.
                    parent.pending_action = None
                    parent.save(update_fields=["pending_action"])
            turn = ButlerTurn.objects.create(
                household_id=member.household_id,
                member=member,
                context_message=context_message,
                request_id=req_uuid,
                payload_sha256=digest,
                allow_external_public=external_public,
                status=ButlerTurn.Status.PENDING,
                input_text=text,
                audio_data=audio_bytes,
                audio_mime=audio_mime,
                want_voice_reply=voice_reply,
                pending_action=followup_action,
            )
            return turn, True
    except IntegrityError:
        if req_uuid is None:
            raise
        existing = ButlerTurn.objects.filter(member=member, request_id=req_uuid).defer(
            "audio_data", "reply_audio_data"
        ).first()
        if existing is not None and existing.household_id == member.household_id and _same_butler_payload(
            existing, digest
        ):
            return existing, False
        raise OperationConflict("Anfrage-ID wurde bereits mit anderem Inhalt verwendet.") from None


def member_butler_turns(member, *, limit=12):
    cutoff = timezone.now() - timedelta(days=7)
    return list(
        ButlerTurn.objects.filter(member=member, household_id=member.household_id, created_at__gte=cutoff)
        .select_related("context_message__author__user", "shared_message")
        .defer("audio_data", "reply_audio_data")
        .order_by("-created_at", "-id")[:limit]
    )


def confirm_butler_turn(member, turn_id):
    expire_stale_butler_turns(member)
    return _confirm_butler_turn(member, turn_id)


@transaction.atomic
def _confirm_butler_turn(member, turn_id):
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).defer("audio_data", "reply_audio_data").first()
    if turn is None:
        return None
    if expire_locked_butler_turn(turn):
        return turn
    if (turn.status == ButlerTurn.Status.NEEDS_CONFIRMATION and isinstance(turn.pending_action, dict)
            and turn.pending_action.get("mode") == "confirm"
            and isinstance(turn.pending_action.get("payload"), dict)):
        avail = butler_availability(member)
        if not avail["available"]:
            raise ButlerUnavailableError(avail["message"], state=avail["state"])
        turn.status = ButlerTurn.Status.CONFIRMED
        turn.reply_audio_data = None
        turn.reply_audio_mime = ""
        turn.save(update_fields=["status", "reply_audio_data", "reply_audio_mime", "updated_at"])
    return turn


@transaction.atomic
def cancel_butler_turn(member, turn_id):
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).defer("audio_data", "reply_audio_data").first()
    if turn is None:
        return None
    if turn.status in (
        ButlerTurn.Status.PENDING,
        ButlerTurn.Status.NEEDS_CONFIRMATION,
        ButlerTurn.Status.NEEDS_CLARIFICATION,
        ButlerTurn.Status.CONFIRMED,
    ):
        turn.status = ButlerTurn.Status.CANCELLED
        turn.pending_action = None
        turn.audio_data = None
        turn.reply_audio_data = None
        turn.reply_audio_mime = ""
        turn.save(update_fields=[
            "status", "pending_action", "audio_data", "reply_audio_data", "reply_audio_mime", "updated_at"
        ])
    return turn


@transaction.atomic
def share_butler_turn(member, turn_id):
    """Explicitly share a completed private Butler reply into the household chat (idempotent)."""
    turn = ButlerTurn.objects.select_for_update().filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).defer("audio_data", "reply_audio_data").first()
    if turn is None:
        return None, None
    if turn.shared_message_id is not None:
        return turn, turn.shared_message
    if turn.status != ButlerTurn.Status.COMPLETED or not turn.reply_text.strip():
        raise ValueError("Nur fertige Butler-Antworten können geteilt werden.")
    shared, _ = post_message(member, turn.reply_text, sender_kind=ChatMessage.SenderKind.BUTLER)
    turn.shared_message = shared
    # For published replies updated_at anchors the private audio TTL. Sharing only links text.
    turn.save(update_fields=["shared_message"])
    return turn, shared


def serialize_message(row, household_id, *, member=None):
    sender = "Butler" if row.sender_kind == ChatMessage.SenderKind.BUTLER else member_label(row.author)
    sender_meta = f"über {member_label(row.author)}" if row.sender_kind == ChatMessage.SenderKind.BUTLER else ""
    own = member is not None and row.author_id == member.pk
    return {
        "id": str(row.pk),
        "sender": sender,
        "sender_meta": sender_meta,
        "sender_kind": row.sender_kind,
        "mine": own and row.sender_kind == ChatMessage.SenderKind.MEMBER,
        "can_remove_photo": bool(own and row.photo_id is not None),
        "body": row.body,
        "photo_id": str(row.photo_id) if row.photo_id else None,
        "photo_name": row.photo.filename if row.photo_id else "",
        "created_at": row.created_at.isoformat(),
    }


def serialize_butler_turn(turn, *, now=None, availability=None, reply_audio_url=""):
    current = now or timezone.now()
    effective_status = turn.status
    reply_text = turn.reply_text
    route_kind = turn.route_kind
    deadline_passed = bool(butler_expiry_message(turn, now=current))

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
    has_active_clarify = False
    has_confirm = False
    if isinstance(turn.pending_action, dict):
        action_summary = str(turn.pending_action.get("summary") or "")[:300]
        if (
            effective_status == ButlerTurn.Status.NEEDS_CLARIFICATION
            and turn.pending_action.get("mode") == "clarify"
            and isinstance(turn.pending_action.get("draft"), dict)
            and turn.updated_at >= current - BUTLER_CLARIFICATION_TTL
        ):
            has_active_clarify = True
        if (effective_status == ButlerTurn.Status.NEEDS_CONFIRMATION and not deadline_passed
                and turn.pending_action.get("mode") == "confirm"
                and isinstance(turn.pending_action.get("payload"), dict)):
            has_confirm = True
    route_label = ROUTE_LABELS.get(route_kind, "")
    status_note = ""
    if deadline_passed:
        status_note = "Frist erreicht – der gespeicherte Status wird noch abgeglichen."
    elif (
        effective_status in (ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED)
        and availability is not None
        and not availability.get("available")
    ):
        status_note = availability.get("message") or "Der lokale Butler ist gerade nicht erreichbar."
    has_reply_audio = reply_audio_available(turn, now=current)
    return {
        "id": str(turn.pk),
        "status": effective_status,
        "status_note": status_note,
        "input_text": turn.input_text,
        "transcript": turn.transcript,
        "reply_text": reply_text,
        "route_kind": route_kind,
        "route_label": route_label,
        "allow_external_public": turn.allow_external_public,
        "want_voice_reply": bool(turn.want_voice_reply),
        "has_reply_audio": has_reply_audio,
        "reply_audio_url": reply_audio_url if has_reply_audio else "",
        "executed_operation_id": str(turn.executed_operation_id) if turn.executed_operation_id else None,
        "executed_summary": turn.executed_summary,
        "pending_summary": action_summary,
        "can_confirm": has_confirm,
        "can_reply_clarify": has_active_clarify,
        "can_cancel": effective_status in (
            ButlerTurn.Status.PENDING,
            ButlerTurn.Status.NEEDS_CLARIFICATION,
            ButlerTurn.Status.NEEDS_CONFIRMATION,
            ButlerTurn.Status.CONFIRMED,
        ),
        "can_share": effective_status == ButlerTurn.Status.COMPLETED and bool(reply_text.strip()) and turn.shared_message_id is None,
        "shared": turn.shared_message_id is not None,
        "context_message": ctx,
        "created_at": turn.created_at.isoformat(),
        "updated_at": turn.updated_at.isoformat(),
    }
