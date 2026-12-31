"""Invitation intake for the personal Familienweber (scope personal_full).

The adapter sends one original RFC 5322 message as a multipart file plus a
small JSON request. The original and its attachments are stored privately
first; an event is only created on an explicit ``create``. Attachments are
shared with the household only by explicit selection.
"""
import json
from datetime import date, time

from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import documents as docs
from .calendar_devices import Scope, authenticate_device
from .document_views import EventInfoForm, _calendar_items, _prefill
from .forms import EventForm
from .models import CreationReceipt, Document, Event, EventInfo, Membership
from .operations import InvalidOperation, parse_uuid
from .services import OperationConflict, create_entry
from .widget_views import _credentials, unauthorized

MAX_REQUEST_JSON = 8192
EVENT_FIELDS = {"title", "start", "end", "start_time", "end_time", "open_end", "zone"}
INFO_FIELDS = {"location", "program", "description", "organizer", "participants", "reply", "reply_due"}
MAX_TEXT_EXCERPT = 4000


def _error(code, status=400):
    return JsonResponse({"error": code}, status=status)


def _read(request):
    if request.headers.get("Origin") or request.COOKIES or request.GET:
        raise InvalidOperation
    files = request.FILES.getlist("message")
    if set(request.FILES) != {"message"} or len(files) != 1 or set(request.POST) != {"request"}:
        raise InvalidOperation
    text = request.POST["request"]
    if len(text) > MAX_REQUEST_JSON:
        raise InvalidOperation
    try:
        raw = json.loads(text)
    except ValueError:
        raise InvalidOperation from None
    if not isinstance(raw, dict):
        raise InvalidOperation
    upload = files[0]
    if upload.size > docs.MAX_DOCUMENT:
        raise ValueError("too_large")
    data = upload.read(docs.MAX_DOCUMENT + 1)
    if docs.sniff(data, "einladung.eml")[0] != "eml":
        raise InvalidOperation
    return raw, data


def _attachments(parts):
    return [{"id": str(p.pk), "filename": p.filename, "kind": p.kind, "size": p.size} for p in parts]


def _event_summary(event):
    return {"event_id": str(event.pk), "title": event.title, "visibility": event.visibility}


def _known(member, original, mail, parts):
    """An already imported invitation (or a reply to it) joins its event, never a second one."""
    event, status = docs.resolve_mail(member, original, mail)
    if event is None:
        return None, ""
    docs.attach_mail(member, event, original, parts)
    return event, status


def _plain_value(value):
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return value.isoformat() if isinstance(value, date) else value


def _preview(member, data):
    with transaction.atomic():
        original, parts, mail = docs.store_mail(member, data, "einladung.eml")
        event, status = _known(member, original, mail, parts)
    result = {"schema_version": 1, "status": status or "new", "document_id": str(original.pk),
              "mail": {"subject": mail["subject"], "sender": mail["sender"], "date": mail["date"],
                       "text": mail["text"][:MAX_TEXT_EXCERPT],
                       "text_truncated": len(mail["text"]) > MAX_TEXT_EXCERPT},
              "attachments": _attachments(parts)}
    if event is not None:
        result.update(_event_summary(event))
        if mail["references"]:
            result["comparison"] = docs.mail_comparison(event, mail)
        return result
    ics = [item for p in parts if p.kind == "ics" for item in _calendar_items(bytes(p.data))]
    initial, hints = _prefill([mail["subject"] + "\n" + mail["text"]], ics)
    result["suggestions"] = {
        "fields": {k: _plain_value(v) for k, v in initial.items()},
        "info": hints["info"], "dates": hints["dates"], "times": hints["times"],
        "reply_due": hints["reply_due"]}
    return result


def _forms(member, raw, operation):
    fields, info = raw.get("fields"), raw.get("info", {})
    visibility = raw.get("visibility")
    if (not isinstance(fields, dict) or not isinstance(info, dict) or set(fields) - EVENT_FIELDS
            or set(info) - INFO_FIELDS or visibility not in ("shared", "private")
            or type(fields.get("open_end", False)) is not bool
            or any(not isinstance(v, str) for k, v in fields.items() if k != "open_end")
            or any(not isinstance(v, str) for v in info.values())):
        raise InvalidOperation
    data = {"title": "", "start": "", "end": "", "start_time": "", "end_time": "", "zone": "Europe/Berlin",
            **{k: v for k, v in fields.items() if k != "open_end"},
            "visibility": visibility, "frequency": "none", "repeat_count": 1, "operation_id": str(operation)}
    if not data["end"]:
        data["end"] = data["start"]
    if fields.get("open_end") is True:
        data["open_end"] = "on"
    form = EventForm(data, inclusive_dates=True, appearance_member=member)
    info_form = EventInfoForm({"reply": "open", **info})
    return form, info_form


def _selected_parts(raw, parts):
    share = raw.get("share", "none")
    ids = raw.get("share_ids", [])
    if share not in ("card", "none") or not isinstance(ids, list):
        raise InvalidOperation
    if share == "card":
        images = [p for p in parts if p.kind == "image"]
        if ids or len(images) != 1:
            raise InvalidOperation
        return images
    allowed = {p.pk: p for p in parts if p.kind != "eml"}
    selected = {parse_uuid(value) for value in ids}
    if len(selected) != len(ids) or not selected <= allowed.keys():
        raise InvalidOperation
    return [allowed[key] for key in sorted(selected)]


def _create(member, raw, data):
    if set(raw) - {"action", "operation_id", "fields", "visibility", "info", "share", "share_ids"}:
        raise InvalidOperation
    operation = parse_uuid(raw.get("operation_id"))
    form, info_form = _forms(member, raw, operation)
    if not (form.is_valid() and info_form.is_valid()):
        errors = {**form.errors.get_json_data(), **info_form.errors.get_json_data()}
        return JsonResponse({"error": "invalid_fields",
                             "fields": {k: [e["message"] for e in v] for k, v in errors.items()}}, status=400)
    with transaction.atomic():
        # Serialize this member's imports; two calls with one mail yield one event.
        Membership.objects.select_for_update(no_key=True).filter(pk=member.pk).first()
        original, parts, mail = docs.store_mail(member, data, "einladung.eml")
        event, status = _known(member, original, mail, parts)
        if event is None:
            # A known mail returned above. A used operation id here means a
            # different mail: never attach it to that earlier event.
            if CreationReceipt.objects.filter(member=member, operation_id=operation).exists():
                raise OperationConflict
            selected = _selected_parts(raw, parts)
            if selected and raw["visibility"] != "shared":
                raise InvalidOperation
            event = Event.objects.get(pk=create_entry(member, form), owner=member)
            status = "created"
            if not EventInfo.objects.filter(event=event).exists():
                info = info_form.save(commit=False)
                info.event = event
                info.save()
            docs.attach_mail(member, event, original, parts)
            for part in selected:
                if not docs.set_visibility(member, part.pk, "shared"):
                    raise OperationConflict
    # Report what is stored now, never a stale in-memory visibility.
    visible = dict(Document.objects.filter(pk__in=[d.pk for d in [original, *parts]])
                   .values_list("pk", "visibility"))
    return JsonResponse({"schema_version": 1, "status": status, "operation_id": str(operation),
                         **_event_summary(event),
                         "documents": [{"filename": d.filename, "kind": d.kind, "visibility": visible[d.pk]}
                                       for d in [original, *parts]]})


@csrf_exempt
@require_POST
def invitation_assistant(request):
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    try:
        # The credential row lock needs a transaction (PostgreSQL); the
        # actions below run as savepoints inside it.
        with transaction.atomic():
            return _dispatch(request, credentials)
    except OperationConflict:
        return _error("conflict", 409)
    except InvalidOperation:
        return _error("invalid_operation")
    except docs.AmbiguousInvitation as error:
        return JsonResponse({"error": "invalid_fields", "fields": {"references": [str(error)]}}, status=400)
    except ValueError as error:
        if str(error) == "too_large":
            return _error("too_large", 413)
        return _error("invalid_operation")


def _dispatch(request, credentials):
    member = authenticate_device(*credentials, scope=Scope.FULL_ASSISTANT, lock=True)
    if member is None or "invitations" not in member.capabilities:
        return unauthorized()
    raw, data = _read(request)
    action = raw.get("action")
    if action == "preview":
        if set(raw) != {"action"}:
            raise InvalidOperation
        return JsonResponse(_preview(member, data))
    if action == "create":
        return _create(member, raw, data)
    raise InvalidOperation
