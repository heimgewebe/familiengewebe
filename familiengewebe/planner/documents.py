"""Private documents for events and tasks, and invitation mail parsing.

Messages and attachments are data, never instructions: nothing is executed,
fetched or rendered as HTML. Mail bodies are reduced to plain text.
"""
import hashlib
import hmac
import re
from datetime import date, time, timedelta
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q

from .models import ChatMessage, Document, DocumentLink, Event, Task

MAX_DOCUMENT = 10 * 1024 * 1024
MAX_UPLOAD_REQUEST = 26 * 1024 * 1024
MAX_FILES = 5
MAX_PARTS = 20
MAX_TEXT = 20000
INLINE_IMAGES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}


def sniff(data, filename=""):
    """Classify by content, not by the client's claimed type."""
    head = data[:16]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image", "gif"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "webp"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc"):
        return "image", "heic"
    if head.startswith(b"%PDF-"):
        return "pdf", ""
    text = data[:4096].lstrip(b"\xef\xbb\xbf").lstrip()
    if text.upper().startswith(b"BEGIN:VCALENDAR"):
        return "ics", ""
    lowered = filename.lower()
    if lowered.endswith(".eml") or _looks_like_mail(text):
        return "eml", ""
    try:
        data[:65536].decode("utf-8")
    except UnicodeDecodeError:
        return "other", ""
    return "text", ""


def _looks_like_mail(head):
    names = {line.split(b":", 1)[0].strip().lower() for line in head.splitlines()[:40] if b":" in line}
    return len(names & {b"from", b"to", b"subject", b"date", b"message-id", b"mime-version"}) >= 3


def message_key(member, message_id):
    if not message_id:
        return ""
    secret = settings.SECRET_KEY.encode()
    # Bind to the member so equal Message-IDs never link different owners.
    return hmac.new(secret, f"{member.pk}\0{message_id.strip()}".encode(), hashlib.sha256).hexdigest()


class _Text(HTMLParser):
    SKIP = {"script", "style", "head", "title"}
    BREAK = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(html):
    parser = _Text()
    parser.feed(html)
    parser.close()
    return re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()


def _plain(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value or ""))


def _references(message):
    references = " ".join(str(message.get(h, "")) for h in ("In-Reply-To", "References"))
    return re.findall(r"<[^<>\s]+>", references)


def parse_mail(data):
    """Return headers, plain body and attachments of one RFC 5322 message."""
    message = BytesParser(policy=policy.default).parsebytes(data)
    body = message.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        try:
            content = body.get_content()
        except (LookupError, ValueError):
            content = body.get_payload(decode=True).decode("utf-8", "replace")
        text = html_text(content) if body.get_content_type() == "text/html" else content
    attachments = []
    for part in message.iter_attachments():
        if len(attachments) >= MAX_PARTS:
            break
        payload = part.get_payload(decode=True)
        if not payload or part.get_content_maintype() == "multipart":
            continue
        name = _plain(part.get_filename() or "anhang")[:200]
        attachments.append({"filename": name, "data": payload})
    # Inline images (e.g. a card pasted into the body) and calendar parts nested in
    # multipart/alternative are not yielded by iter_attachments(); keep them too.
    for part in message.walk():
        if len(attachments) >= MAX_PARTS:
            break
        inline = part.get_content_maintype() == "image" or part.get_content_type() == "text/calendar"
        if inline and part.get_content_disposition() != "attachment":
            payload = part.get_payload(decode=True)
            if payload and all(payload != a["data"] for a in attachments):
                default = "einladung.ics" if part.get_content_type() == "text/calendar" else "bild"
                attachments.append({"filename": _plain(part.get_filename() or default)[:200], "data": payload})
    return {
        "subject": _plain(message.get("Subject", ""))[:200],
        "sender": _plain(message.get("From", ""))[:300],
        "date": _plain(message.get("Date", ""))[:100],
        "message_id": str(message.get("Message-ID", "")).strip()[:998],
        "references": _references(message),
        "text": _plain(text)[:MAX_TEXT],
        "attachments": attachments,
    }


MONTHS = {name: i for i, name in enumerate(
    ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august",
     "september", "oktober", "november", "dezember"], start=1)}
MONTHS["maerz"] = 3
DATE_RE = re.compile(r"\b(\d{1,2})\.\s*(?:(\d{1,2})\.|(" + "|".join(MONTHS) + r"))\s*(\d{4})\b", re.IGNORECASE)
TIME_RE = re.compile(r"\b(?:um|ab|gegen)?\s*(\d{1,2})(?:[:.](\d{2}))?\s*Uhr\b", re.IGNORECASE)


def suggestions(text):
    """Conservative hints only: a single unambiguous date and time, else nothing."""
    days, deadlines = set(), set()
    for match in DATE_RE.finditer(text):
        day, month_num, month_name, year = match.groups()
        month = int(month_num) if month_num else MONTHS[month_name.lower()]
        try:
            value = date(int(year), month, int(day))
        except ValueError:
            continue
        # "bis 1. Mai", "Rückmeldung bis zum ..." name a reply deadline, not the occasion.
        before = text[max(0, match.start() - 16):match.start()].lower()
        (deadlines if re.search(r"\bbis\b", before) else days).add(value)
    times = set()
    for match in TIME_RE.finditer(text):
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        if hour < 24 and minute < 60:
            times.add(time(hour, minute))
    return {"dates": sorted(days), "times": sorted(times),
            "reply_due": next(iter(deadlines)) if len(deadlines) == 1 else None,
            "start": next(iter(days)) if len(days) == 1 else None,
            "start_time": next(iter(times)) if len(times) == 1 else None}


def mail_comparison(event, mail):
    """Private review hints, never instructions to change an event."""
    text = mail["subject"] + "\n" + mail["text"]
    hints = suggestions(text)
    flags = []
    changes = []
    if re.search(r"\b(?:abgesagt|absage|entfällt|fällt\s+aus|cancelled|canceled)\b", text, re.I):
        flags.append("Mögliche Absage im Text. Bitte den Zusammenhang prüfen.")
    if event.frequency != "none":
        flags.append("Terminserie. Bitte das betroffene Vorkommen prüfen.")
    if len(hints["dates"]) > 1 or len(hints["times"]) > 1:
        flags.append("Mehrere Daten oder Uhrzeiten im Text. Bitte einzeln prüfen.")

    def compare(field, label, old, new):
        if new and new != old:
            changes.append({"field": field, "label": label, "current": old, "mentioned": new})

    if event.frequency == "none":
        if hints["start"]:
            compare("start", "Datum", event.start.isoformat(), hints["start"].isoformat())
        if hints["start_time"]:
            # Unzoned text cannot reliably change a foreign-zone appointment.
            if event.start_at and event.zone not in ("", "Europe/Berlin"):
                flags.append("Abweichende Zeitzone. Uhrzeit im Original prüfen.")
            else:
                from .calendar_core import HOUSEHOLD_ZONE
                local = event.start_at.astimezone(HOUSEHOLD_ZONE) if event.start_at else None
                compare("start_time", "Beginn", local.strftime("%H:%M") if local else None,
                        hints["start_time"].strftime("%H:%M"))
    if hints["reply_due"]:
        due = getattr(getattr(event, "info", None), "reply_due", None)
        compare("reply_due", "Rückmeldefrist", due.isoformat() if due else None, hints["reply_due"].isoformat())
    return {"changes": changes, "warnings": flags, "event_revision": event.revision}


def calendar_preview(data):
    """First VEVENT of an invitation (METHOD:REQUEST allowed) as preview values only."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from icalendar import Calendar
    zone = ZoneInfo("Europe/Berlin")
    try:
        event = next(c for c in Calendar.from_ical(data).walk("VEVENT"))
        start = event.decoded("DTSTART")
        end = event.decoded("DTEND") if "DTEND" in event else None
        if end is None and "DURATION" in event:
            duration = event.decoded("DURATION")
            end = start + duration if isinstance(duration, timedelta) else None
    except (StopIteration, ValueError, KeyError, TypeError, OverflowError):
        return None
    values = {"title": _plain(event.get("SUMMARY", ""))[:200],
              "location": _plain(event.get("LOCATION", ""))[:300],
              "description": _plain(event.get("DESCRIPTION", ""))[:5000]}
    if isinstance(start, datetime):
        start = start.astimezone(zone) if start.tzinfo else start
        values.update(start=start.date(), start_time=start.time().replace(second=0, microsecond=0))
        if isinstance(end, datetime):
            end = end.astimezone(zone) if end.tzinfo else end
            values.update(end=end.date(), end_time=end.time().replace(second=0, microsecond=0))
    else:
        values["start"] = start
        if isinstance(end, date) and end > start:
            values["end"] = end - timedelta(days=1)  # exclusive all-day end → inclusive form date
    return values


def visible_documents(member):
    """Own documents plus shared documents of active members of the same household."""
    return Document.objects.filter(
        Q(owner=member) | (Q(visibility="shared", owner__household_id=member.household_id,
                            owner__active=True) & ~Q(kind="eml")))


def store(member, data, filename, *, source=None, key=""):
    """Create or reuse the owner's non-chat document for exactly these bytes."""
    if not data or len(data) > MAX_DOCUMENT:
        raise ValueError("Datei leer oder größer als 10 MB.")
    kind, _ = sniff(data, filename)
    digest = hashlib.sha256(data).hexdigest()
    existing = Document.objects.filter(owner=member, sha256=digest, chat_copy=False).first()
    if existing is not None:
        return existing, False
    try:
        with transaction.atomic():
            row = Document.objects.create(owner=member, kind=kind, filename=_plain(filename)[:200] or "datei",
                                          sha256=digest, size=len(data), data=data, source=source,
                                          message_key=key, chat_copy=False)
    except IntegrityError:
        # A concurrent identical upload won; reuse it instead of failing.
        return Document.objects.get(owner=member, sha256=digest, chat_copy=False), False
    return row, True


def store_chat_photo(member, data, subtype):
    """Store an isolated shared image copy with a neutral filename; never touches private documents."""
    if not data or len(data) > MAX_DOCUMENT:
        raise ValueError("Foto leer oder größer als 10 MB.")
    ext = "jpg" if subtype == "jpeg" else subtype
    digest = hashlib.sha256(data).hexdigest()
    return Document.objects.create(
        owner=member,
        visibility=Document.Visibility.SHARED,
        kind="image",
        filename=f"foto.{ext}",
        sha256=digest,
        size=len(data),
        data=data,
        chat_copy=True,
    )


def link(document, *, event=None, task=None):
    DocumentLink.objects.get_or_create(document=document, event=event, task=task)


def store_mail(member, data, filename):
    """Store the original .eml privately and each attachment as its own private document."""
    mail = parse_mail(data)
    original, _ = store(member, data, filename or "einladung.eml", key=message_key(member, mail["message_id"]))
    parts = []
    for item in mail["attachments"]:
        if len(item["data"]) <= MAX_DOCUMENT:
            parts.append(store(member, item["data"], item["filename"], source=original)[0])
    return original, parts, mail


class AmbiguousInvitation(ValueError):
    def __init__(self, reason="Die Mail verweist auf mehrere Termine."):
        super().__init__(reason + " Bitte den richtigen Termin öffnen und die Mail dort gezielt hinzufügen.")


def resolve_mail(member, original, mail=None):
    """Match only this member's active events, considering every referenced original."""
    direct = Q(pk=original.pk)
    if original.message_key:
        direct |= Q(message_key=original.message_key)
    # Confirmation may follow a concurrent import. Read headers again without
    # decoding the body or attachments while the membership row is locked.
    refs = mail["references"] if mail is not None else _references(
        BytesParser(policy=policy.default).parsebytes(bytes(original.data), headersonly=True))
    if len(refs) > 512:
        raise AmbiguousInvitation("Zu viele Mailverweise für die automatische Zuordnung.")
    references = {message_key(member, ref) for ref in refs} - {""}
    candidates = Document.objects.filter(owner=member).filter(direct | Q(message_key__in=references))
    # Duplicate links to the same event are harmless. Never select by link order.
    matches = list(Event.objects.filter(owner=member, removed=False,
                                       document_links__document__in=candidates).order_by().distinct()[:2])
    if len(matches) > 1:
        raise AmbiguousInvitation
    if not matches:
        return None, ""
    event = matches[0]
    known = candidates.filter(direct, links__event=event).exists()
    return event, "known" if known else "followup"


@transaction.atomic
def attach_mail(member, event, original, parts):
    """Link the original and all its parts; re-importing fills in missing parts only."""
    for document in (original, *parts):
        link(document, event=event)


def event_documents(member, event):
    """Documents linked to an event that this member may see (private ones only for their owner)."""
    return visible_documents(member).filter(links__event=event).select_related("owner").distinct()


def can_view_event(member, event):
    return event.owner_id == member.pk or (
        event.visibility == "shared" and event.owner.household_id == member.household_id and event.owner.active)


def _detach_chat_messages(document_ids):
    """Atomically replace empty photo-only chat messages with a placeholder before unlinking/deleting."""
    ChatMessage.objects.filter(photo_id__in=document_ids, body="").update(photo=None, body="[Foto entfernt]")
    ChatMessage.objects.filter(photo_id__in=document_ids).update(photo=None)


@transaction.atomic
def set_visibility(member, document_id, visibility):
    if visibility not in ("shared", "private"):
        raise ValueError("Invalid visibility")
    own = Document.objects.select_for_update().filter(pk=document_id, owner=member)
    if visibility == "shared":
        own = own.exclude(kind="eml")
    doc = own.first()
    if doc is None:
        return False
    if visibility == "private":
        _detach_chat_messages([doc.pk])
    doc.visibility = visibility
    doc.save(update_fields=["visibility"])
    return True


@transaction.atomic
def delete_document(member, document_id):
    """Delete an own document and its extracted parts, unless a part is used elsewhere.

    A part (e.g. the same card image in two mails) is shared by content; it stays
    while it is linked to an event or task that this document is not linked to.
    """
    document = Document.objects.select_for_update().filter(pk=document_id, owner=member).first()
    if document is None:
        return False
    events = set(document.links.exclude(event=None).values_list("event_id", flat=True))
    tasks = set(document.links.exclude(task=None).values_list("task_id", flat=True))
    deleting_ids = [document.pk]
    parts_to_delete = []
    for part in document.parts.all():
        elsewhere = part.links.exclude(event_id__in=events, task=None).exclude(
            task_id__in=tasks, event=None).exists()
        if not elsewhere:
            deleting_ids.append(part.pk)
            parts_to_delete.append(part)
    _detach_chat_messages(deleting_ids)
    for part in parts_to_delete:
        part.delete()
    document.delete()
    return True


def unlink(member, document_id, *, event=None, task=None):
    target = Event if event is not None else Task
    owner_rows = target.objects.filter(pk=(event or task).pk, owner=member)
    if not owner_rows.exists():
        return False
    return DocumentLink.objects.filter(document_id=document_id, document__owner=member,
                                       event=event, task=task).delete()[0] > 0

