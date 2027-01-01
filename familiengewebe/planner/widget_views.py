"""Device-credential JSON APIs: widget snapshots and assistant access.

Authorization is by the capabilities of the matched device scope
(``calendar_devices.CAPABILITIES``). Payload validation, digests and receipts
come from ``operations``; domain rules stay in ``services``.
"""
import base64
import binascii
from dataclasses import asdict
from datetime import date, timedelta

from django.http import Http404, JsonResponse
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .appearance import appearance_requested, definition_appearance
from .calendar_core import occurrence_value
from .calendar_devices import _id, authenticate_device
from .chat import chat_widget_payload
from .document_views import EventInfoForm
from .forms import EventForm, PreparationForm, ShoppingForm, TaskForm
from .models import CalendarDevice, CreationReceipt, Event, EventInfo, Owned, ShoppingItem, Task, WidgetPrivateEvents
from .operations import (CREATE_FIELDS, InvalidOperation, appearance_fields, bounded_text,
                         check_field_values, create_operation, json_api_errors, parse_json, parse_uuid,
                         payload_digest, record_receipt, revision_value, shared_update_operation,
                         split_presentation)
from .services import (OperationConflict, PRESENTATION_FIELDS, by_responsibility, completion,
                       create_preparation, event_form_changes, event_update_data, occurrence_changes,
                       occurrence_form, occurrence_form_changes, ordered_tasks, remove_item,
                       set_responsibility, task_context, update_event, update_item, visible)
from .views import shared_snapshot

Scope = CalendarDevice.Scope

ASSISTANT_CREATE_FIELDS = {
    "event": {"title", "start", "end", "start_time", "end_time", "zone"},
    "task": {"title", "due"},
    "shopping": {"title", "quantity"},
}
DETAIL_FIELDS = ("location", "program", "description", "organizer", "participants")
LIST_MODELS = {"task": (Task, TaskForm), "shopping": (ShoppingItem, ShoppingForm)}
BASE_KEYS = {"action", "kind", "operation_id"}
EVENT_ACTIONS = {"update": {"fields"}, "remove": set(), "cancel": {"occurrence_date"},
                 "restore": {"occurrence_date"}, "edit_occurrence": {"fields", "occurrence_date"},
                 "reset_occurrence": {"occurrence_date"}}
LIST_ACTIONS = {"update": {"fields"}, "remove": set(), "completion": {"done"},
                "claim": {"revision"}, "release": {"revision"}}


def unauthorized():
    response = JsonResponse({"error": "device_unauthorized"}, status=401)
    response["WWW-Authenticate"] = 'Basic realm="Familiengewebe widget"'
    return response


def _credentials(request):
    # No session fallback or query credentials.
    header = request.headers.get("Authorization", "")
    if len(header) > 160:
        return None
    scheme, sep, encoded = header.partition(" ")
    if not sep or scheme.lower() != "basic":
        return None
    try:
        login, colon, secret = base64.b64decode(encoded, validate=True).decode("ascii").partition(":")
    except (ValueError, UnicodeError, binascii.Error):
        return None
    if not colon:
        return None
    return login, secret


def _single_values(request):
    return all(len(v) == 1 for _, v in request.GET.lists())


def _ambient_browser_request(request):
    # These are server-to-server JSON endpoints, not ambient browser
    # credential flows. Session/CSRF-protected web mutations remain separate.
    return bool(request.headers.get("Origin") or request.COOKIES or request.GET)


def _invalid_query():
    return JsonResponse({"error": "invalid_query"}, status=400)


# --- Widget snapshot -------------------------------------------------------

@require_GET
def widget_snapshot(request):
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    login, secret = credentials
    member = authenticate_device(login, secret, scope=(Scope.WIDGET, Scope.PERSONAL_WIDGET))
    if member is None:
        return unauthorized()
    personal = "own_private_tasks" in member.capabilities
    # A shared speaker must reject accidental use of personal credentials.
    if personal and request.GET.get("scope") == "shared":
        return unauthorized()
    if (set(request.GET) - {"from", "days", "appearance", "scope", "assignment"}
            or request.GET.get("scope", "shared") != "shared"
            or not _single_values(request)
            or request.GET.get("appearance", "1") != "1"
            or request.GET.get("assignment", "1") != "1"):
        return _invalid_query()
    own_private_events = "private_events_opt_in" in member.capabilities and WidgetPrivateEvents.objects.filter(
        device_id=_id(login), device__member=member, device__scope=Scope.PERSONAL_WIDGET,
        device__revoked_at__isnull=True, device__member__active=True, device__member__user__is_active=True,
    ).exists()
    return shared_snapshot(request, member, own_private_tasks=personal,
                           own_private_events=own_private_events, include_assignment=request.GET.get("assignment") == "1",
                           omit_housing=True)


@require_GET
def widget_chat(request):
    """Read-only shared chat preview for an explicitly enabled conversation widget."""
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    login, secret = credentials
    member = authenticate_device(login, secret, scope=(Scope.WIDGET, Scope.PERSONAL_WIDGET))
    if member is None:
        return unauthorized()
    if request.GET or not _single_values(request):
        return _invalid_query()
    payload = chat_widget_payload(member, _id(login))
    if payload is None:
        return JsonResponse({"error": "chat_not_enabled"}, status=403)
    return JsonResponse(payload)


# --- Assistant (shared create/complete, optionally own private events) -----

@csrf_exempt
@require_http_methods(["GET", "POST"])
def assistant_access(request, personal=False):
    """Scope-bound credential; personal endpoint adds own private events only."""
    scope = Scope.PERSONAL_ASSISTANT if personal else Scope.ASSISTANT
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    if request.method == "GET":
        member = authenticate_device(*credentials, scope=scope)
        if member is None:
            return unauthorized()
        allowed = {"from", "days", "scope", "appearance"} if personal else {"from", "days", "appearance"}
        projection = request.GET.get("scope", "shared")
        if (set(request.GET) - allowed or not _single_values(request)
                or projection not in ("shared", "visible") or request.GET.get("appearance", "1") != "1"):
            return _invalid_query()
        private = "own_private_events" in member.capabilities and projection == "visible"
        return shared_snapshot(request, member, own_private_events=private)
    if _ambient_browser_request(request):
        return JsonResponse({"error": "invalid_operation"}, status=400)
    return _assistant_write(request, credentials, scope)


@json_api_errors
@transaction.atomic
def _assistant_write(request, credentials, scope):
    member = authenticate_device(*credentials, scope=scope, lock=True)
    if member is None:
        return unauthorized()
    raw = parse_json(request)
    kind, action = raw.get("kind"), raw.get("action")
    if not isinstance(kind, str) or kind not in ASSISTANT_CREATE_FIELDS:
        raise InvalidOperation
    operation = parse_uuid(raw.get("operation_id"))
    private_event = action == "create_private_event"
    if private_event and ("own_private_events" not in member.capabilities or kind != "event"):
        raise InvalidOperation
    if action == "create" or private_event:
        # The external capability is narrower than offline sync.
        # A later expansion of offline fields must not expand it.
        fields = raw.get("fields")
        if (set(raw) != BASE_KEYS | {"fields"} or not isinstance(fields, dict)
                or set(fields) - ASSISTANT_CREATE_FIELDS[kind]):
            raise InvalidOperation
        visibility = Owned.Visibility.PRIVATE if private_event else Owned.Visibility.SHARED
        item_id = create_operation(member, kind, operation, {**raw, "action": "create"}, visibility=visibility)
    elif action == "completion" and kind in LIST_MODELS:
        if (set(raw) != BASE_KEYS | {"item_id", "revision", "done"} or type(raw["done"]) is not bool):
            raise InvalidOperation
        revision_value(raw["revision"])
        item_id = shared_update_operation(member, kind, operation, raw)
    else:
        raise InvalidOperation
    result = {"schema_version": 1, "operation_id": str(operation), "item_id": str(item_id)}
    if private_event:
        result["visibility"] = "private"
    if action == "completion":
        # The CAS increments exactly once; a receipt replay reports the
        # original operation result, never a later item revision.
        result.update(revision=raw["revision"] + 1, done=raw["done"])
    return JsonResponse(result)


# --- Calendar assistant and full personal assistant ------------------------

def _details(row):
    info = EventInfo.objects.filter(event_id=row.pk).first() or EventInfo()
    return {name: getattr(info, name) for name in DETAIL_FIELDS}


def _definition(row, member, *, appearance=False):
    return {"id": str(row.pk), "title": row.title, "visibility": row.visibility,
            "owned": row.owner_id == member.pk, "revision": row.revision,
            "start": row.start, "end": row.end, "start_at": row.start_at,
            "end_at": row.start_at if getattr(row, "open_end", False) else row.end_at, "zone": row.zone,
            "all_day": row.start_at is None,
            **({"open_end": True} if row.open_end else {}),
            "frequency": row.frequency, "repeat_count": row.repeat_count,
            "series_ends": row.series_ends, "repeat_until": row.repeat_until,
            "cancelled_dates": row.cancelled_dates, "occurrence_overrides": row.occurrence_overrides,
            "removed": row.removed,
            **({"info": _details(row)} if "event_details" in member.capabilities else {}),
            **({"appearance": definition_appearance(row, member)} if appearance else {})}


def _event_response(operation, row, member, appearance, **extra):
    return JsonResponse({"schema_version": 1, "operation_id": str(operation),
                         "event": _definition(row, member, appearance=appearance), **extra})


CALENDAR_SCOPES = (Scope.FULL_ASSISTANT, Scope.CALENDAR_ASSISTANT)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def calendar_assistant(request):
    """Explicitly enrolled calendar capability, separate from legacy credentials."""
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    if request.method == "GET":
        return _calendar_read(request, credentials)
    if _ambient_browser_request(request):
        return JsonResponse({"error": "invalid_operation"}, status=400)
    return _calendar_write(request, credentials)


@json_api_errors
def _calendar_read(request, credentials):
    member = authenticate_device(*credentials, scope=CALENDAR_SCOPES)
    if member is None:
        return unauthorized()
    caps = member.capabilities
    if not _single_values(request):
        raise InvalidOperation
    projection = request.GET.get("scope", "visible")
    if projection not in ("visible", "shared"):
        raise InvalidOperation
    if "plan" in request.GET:
        return _read_day_plan(request, member, projection)
    if "operation_id" in request.GET:
        return _read_operation(request, member)
    if "kind" in request.GET:
        if "lists" not in caps:
            raise InvalidOperation
        return _list_read(request, member, projection)
    if "item_id" in request.GET:
        return _read_event(request, member, projection)
    if set(request.GET) - {"from", "days", "scope", "q"}:
        raise InvalidOperation
    return shared_snapshot(request, member, own_private_events=projection == "visible",
                           calendar_only=True, query=bounded_text(request.GET.get("q", ""), 200),
                           include_task_deadlines="task_deadlines" in caps)


def _read_day_plan(request, member, projection):
    if ("day_plan" not in member.capabilities or request.GET["plan"] != "day"
            or request.GET.get("days") != "1"
            or set(request.GET) - {"from", "days", "scope", "plan"}):
        raise InvalidOperation
    return shared_snapshot(request, member, own_private_events=projection == "visible",
                           calendar_only=True, include_day_plan=True)


def _read_operation(request, member):
    # The receipt is the member's operation history, not a row
    # projection or permission to access the current item.
    if set(request.GET) != {"operation_id", "kind"}:
        raise InvalidOperation
    kind = request.GET["kind"]
    kinds = ("event", "task", "shopping") if "list_operations" in member.capabilities else ("event",)
    if kind not in kinds:
        raise InvalidOperation
    operation = parse_uuid(request.GET["operation_id"])
    receipt = CreationReceipt.objects.filter(member=member, operation_id=operation, kind=kind).first()
    result = {"schema_version": 1, "kind": kind, "operation_id": str(operation),
              "status": "committed" if receipt else "not_observed"}
    if receipt:
        result["item_id"] = str(receipt.item_id)
    return JsonResponse(result)


def _read_event(request, member, projection):
    if set(request.GET) - {"item_id", "scope"}:
        raise InvalidOperation
    row = visible(Event, member, shared_only=projection == "shared").get(pk=parse_uuid(request.GET["item_id"]))
    if row.removed and row.owner_id != member.pk:
        raise Http404
    return JsonResponse({"schema_version": 1, "event": _definition(
        row, member, appearance=appearance_requested(request))})


@json_api_errors
@transaction.atomic
def _calendar_write(request, credentials):
    from .butler_api import lock_butler_turn_for_write, mark_butler_turn_executing
    member = authenticate_device(*credentials, scope=CALENDAR_SCOPES, lock=True)
    if member is None:
        return unauthorized()
    full = "lists" in member.capabilities
    raw = parse_json(request)
    if raw.get("action") == "proposal":
        return _calendar_proposal(request, member, raw)
    operation = parse_uuid(raw.get("operation_id"))
    butler_turn = lock_butler_turn_for_write(request, credentials[0], member, operation, raw)
    supplied = raw.get("fields")
    styled = isinstance(supplied, dict) and bool(set(supplied) & PRESENTATION_FIELDS)
    with_appearance = "appearance_write" in member.capabilities and (appearance_requested(request) or styled)
    if full and raw.get("kind") in LIST_MODELS:
        response = _list_write(member, raw, operation, appearance=with_appearance)
    elif raw.get("kind") != "event":
        raise InvalidOperation
    elif raw.get("action") == "create":
        response = _event_create(member, raw, operation, with_appearance)
    else:
        response = _event_change(member, raw, operation, with_appearance)
    if butler_turn is not None:
        mark_butler_turn_executing(butler_turn, operation)
    return response


def _calendar_proposal(request, member, raw):
    """One read-only typed proposal contract shared with external assistants.

    This branch cannot create a receipt, bind an execution turn or alter any
    family row. Exact confirmation and authorization remain at the real write.
    """
    from ..butler_intents import model_proposal_to_intent

    if (set(raw) != {"action", "schema_version", "reference_day", "proposal"}
            or type(raw["schema_version"]) is not int or raw["schema_version"] != 1
            or request.headers.get("X-Familiengewebe-Butler-Turn")):
        raise InvalidOperation
    day = bounded_text(raw["reference_day"], 10)
    reference = date.fromisoformat(day)
    if reference.isoformat() != day:
        raise InvalidOperation
    intent = model_proposal_to_intent(raw["proposal"], today=reference)
    if intent.mode == "action" and intent.kind in LIST_MODELS and "lists" not in member.capabilities:
        raise InvalidOperation
    return JsonResponse({"schema_version": 1, "proposal": asdict(intent), "write_authorized": False})


def _split_details(member, raw):
    """Take the descriptive notes out of the event fields; they never notify anyone."""
    fields = raw.get("fields")
    if not isinstance(fields, dict) or "info" not in fields:
        return None, raw
    info = fields["info"]
    if ("event_details" not in member.capabilities or not isinstance(info, dict) or not info
            or set(info) - set(DETAIL_FIELDS) or not all(isinstance(v, str) for v in info.values())):
        raise InvalidOperation
    return info, {**raw, "fields": {k: v for k, v in fields.items() if k != "info"}}


def _save_details(row, info):
    """Change only the given notes; an empty text clears one."""
    current = EventInfo.objects.filter(event=row).first() or EventInfo(event=row)
    form = EventInfoForm({**{name: getattr(current, name) for name in EventInfoForm.Meta.fields}, **info}, instance=current)
    if not form.is_valid():
        raise InvalidOperation
    form.save()


def _event_create(member, raw, operation, with_appearance):
    info, raw = _split_details(member, raw)
    if set(raw) != BASE_KEYS | {"fields", "visibility"}:
        raise InvalidOperation
    visibility = raw["visibility"]
    if visibility not in Owned.Visibility.values or not isinstance(raw["fields"], dict):
        raise InvalidOperation
    fields = dict(raw["fields"])
    if "end" not in fields:
        start = date.fromisoformat(bounded_text(fields.get("start"), 10))
        fields["end"] = (start if fields.get("start_time") else start + timedelta(days=1)).isoformat()
    if fields.get("start_time"):
        fields.setdefault("zone", "Europe/Berlin")
    replayed = CreationReceipt.objects.filter(member=member, operation_id=operation).exists()
    item_id = create_operation(member, "event", operation, {**{k: raw[k] for k in BASE_KEYS}, "fields": fields},
                               visibility=visibility, allow_appearance="appearance_write" in member.capabilities)
    row = Event.objects.get(pk=item_id, owner=member)
    if info and not replayed:
        _save_details(row, info)
    return _event_response(operation, row, member, with_appearance)


def _event_change(member, raw, operation, with_appearance):
    action = raw.get("action")
    if not isinstance(action, str) or action not in EVENT_ACTIONS:
        raise InvalidOperation
    required = BASE_KEYS | {"item_id"} | EVENT_ACTIONS[action]
    if not required <= set(raw) or set(raw) - required - {"revision"}:
        raise InvalidOperation
    item_id = parse_uuid(raw["item_id"])
    row = Event.objects.select_for_update().get(pk=item_id, owner=member)
    digest = payload_digest("calendar-assistant-update-v1:", raw)
    receipt = CreationReceipt.objects.filter(member=member, operation_id=operation).first()
    if receipt:
        if receipt.kind != "event" or receipt.item_id != row.pk or receipt.payload_digest != digest:
            raise OperationConflict
        return _event_response(operation, row, member, with_appearance, replayed=True)
    if row.removed:
        raise Http404
    revision = revision_value(raw.get("revision", row.revision))
    if revision != row.revision:
        raise OperationConflict
    info, raw = _split_details(member, raw) if action == "update" else (None, raw)
    # Notes alone still advance the revision, so concurrent edits are noticed.
    changes = _event_changes(member, row, raw, action) if raw.get("fields") != {} or info is None else {}
    record_receipt(member, operation, "event", item_id, digest)
    if not update_event(member, item_id, revision, changes):
        raise OperationConflict
    if info:
        _save_details(row, info)
    row.refresh_from_db()
    return _event_response(operation, row, member, with_appearance)


def _event_changes(member, row, raw, action):
    if action == "remove":
        return {"removed": True}
    if action not in ("update", "edit_occurrence"):
        return occurrence_changes(row, action, bounded_text(raw["occurrence_date"], 10))
    fields = raw["fields"]
    allowed = (CREATE_FIELDS["event"] | {"visibility"} if action == "update"
               else CREATE_FIELDS["event"] - {"frequency", "series_ends", "repeat_count", "repeat_until"})
    style_fields = (appearance_fields("event")
                    if "appearance_write" in member.capabilities and action == "update" else set())
    if not isinstance(fields, dict) or not fields or set(fields) - allowed - style_fields:
        raise InvalidOperation
    style, fields = split_presentation(fields, style_fields)
    check_field_values(fields)
    if action == "edit_occurrence":
        day = bounded_text(raw["occurrence_date"], 10)
        form = occurrence_form(row, day, event_update_data(occurrence_value(row, day), fields))
        if not form.is_valid():
            raise InvalidOperation
        return occurrence_form_changes(row, day, form)
    changes = {}
    if fields:
        form = EventForm(event_update_data(row, fields), instance=row)
        if not form.is_valid():
            raise InvalidOperation
        changes = event_form_changes(form)
    changes.update(style)
    return changes


# --- Lists for the full personal assistant ---------------------------------
# Lists use the same domain forms, receipt table and membership rules as the
# web UI. The explicitly enrolled full scope is the sole new authorization.

def _list_definition(row, member, *, appearance=False):
    value = {"id": str(row.pk), "title": row.title, "visibility": row.visibility,
             "owned": row.owner_id == member.pk, "revision": row.revision, "done": row.done}
    value.update(task_context(row, member))
    if isinstance(row, Task):
        value["due"] = row.due
        value["frequency"] = row.frequency
        value["completed_at"] = row.completed_at
    else:
        value["quantity"] = row.quantity
    if appearance:
        value["appearance"] = definition_appearance(row, member)
    return value


def _list_response(kind, operation, row, member, appearance, **extra):
    return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                         "item": _list_definition(row, member, appearance=appearance), **extra})


def _list_read(request, member, projection):
    kind = request.GET["kind"]
    appearance = appearance_requested(request)
    if kind not in LIST_MODELS:
        raise InvalidOperation
    shared_only = projection == "shared"
    rows = (ordered_tasks(member, shared_only=shared_only) if kind == "task"
            else visible(ShoppingItem, member, shared_only=shared_only))
    if "item_id" in request.GET:
        if set(request.GET) - {"kind", "item_id", "scope"}:
            raise InvalidOperation
        row = rows.select_related("owner").get(pk=parse_uuid(request.GET["item_id"]))
        return JsonResponse({"schema_version": 1, "kind": kind, "item": _list_definition(
            row, member, appearance=appearance)})
    if set(request.GET) - {"kind", "q", "scope", "status", "responsibility", "from", "days"}:
        raise InvalidOperation
    if "from" in request.GET or "days" in request.GET:
        if kind != "task" or not {"from", "days"} <= set(request.GET):
            raise InvalidOperation
        raw_day, raw_days = request.GET["from"], request.GET["days"]
        if len(raw_day) != 10 or raw_days not in {str(n) for n in range(1, 32)}:
            raise InvalidOperation
        try:
            start = date.fromisoformat(raw_day)
            if start.isoformat() != raw_day:
                raise InvalidOperation
            end = start + timedelta(days=int(raw_days))
        except (ValueError, OverflowError):
            raise InvalidOperation from None
        # Apply the due interval to the already authorized rows before the cap.
        rows = rows.filter(due__gte=start, due__lt=end)
    if "responsibility" in request.GET:
        rows = by_responsibility(rows, member, request.GET["responsibility"])
    state = request.GET.get("status", "all")
    if state not in ("all", "open", "done"):
        raise InvalidOperation
    if state != "all":
        rows = rows.filter(done=state == "done")
    query = bounded_text(request.GET.get("q", ""), 200)
    rows = list(rows.filter(title__icontains=query).select_related("owner")[:51])
    return JsonResponse({"schema_version": 1, "kind": kind,
                         "items": [_list_definition(row, member, appearance=appearance) for row in rows[:50]],
                         "truncated": len(rows) > 50})


def _list_write(member, raw, operation, *, appearance=False):
    kind, action = raw["kind"], raw.get("action")
    model = LIST_MODELS[kind][0]
    if action == "create":
        if set(raw) != BASE_KEYS | {"fields", "visibility"} or raw["visibility"] not in Owned.Visibility.values:
            raise InvalidOperation
        item_id = create_operation(member, kind, operation, {k: raw[k] for k in BASE_KEYS | {"fields"}},
                                   visibility=raw["visibility"], allow_appearance=True)
        return _list_response(kind, operation, model.objects.get(pk=item_id, owner=member), member, appearance)
    if action == "prepare":
        return _list_prepare(member, raw, operation, appearance)
    return _list_change(member, raw, operation, appearance)


def _list_prepare(member, raw, operation, appearance):
    if (raw["kind"] != "task" or set(raw) != BASE_KEYS | {"event_id", "revision", "visibility", "fields"}
            or not isinstance(raw["fields"], dict) or set(raw["fields"]) != {"title", "lead_days"}
            or type(raw["revision"]) is not int or type(raw["fields"]["lead_days"]) is not int
            or raw["visibility"] not in Owned.Visibility.values):
        raise InvalidOperation
    bounded_text(raw["fields"]["title"], 200)
    form = PreparationForm({**raw["fields"], "revision": raw["revision"], "operation_id": operation})
    if not form.is_valid():
        raise InvalidOperation
    event = Event.objects.select_for_update().get(
        pk=parse_uuid(raw["event_id"]), owner=member, removed=False, frequency="none")
    if event.visibility != raw["visibility"]:
        raise OperationConflict
    item_id = create_preparation(member, event, form.cleaned_data)
    row = Task.objects.get(pk=item_id, owner=member)
    if row.preparation_for_id != event.pk or row.visibility != event.visibility:
        raise OperationConflict
    return _list_response("task", operation, row, member, appearance)


def _list_target(member, model, action, item_id):
    # Match UI rights: shared completion by household members, definition
    # updates/deletion by owner only, no other member's private entries.
    rows = visible(model, member)
    if action in ("claim", "release"):
        rows = rows.filter(visibility="shared")
    elif action != "completion":
        rows = rows.filter(owner=member)
    # Lock only the concrete target, not its household or owner join.
    return rows.select_for_update(of=("self",)).filter(pk=item_id).first()


def _list_change(member, raw, operation, appearance):
    kind, action = raw["kind"], raw.get("action")
    model = LIST_MODELS[kind][0]
    if not isinstance(action, str) or action not in LIST_ACTIONS:
        raise InvalidOperation
    required = BASE_KEYS | {"item_id"} | LIST_ACTIONS[action]
    if not required <= set(raw) or set(raw) - required - {"revision"}:
        raise InvalidOperation
    item_id = parse_uuid(raw["item_id"])
    if "revision" in raw:
        revision_value(raw["revision"])
    digest = payload_digest("personal-list-v1:", raw)
    receipt = CreationReceipt.objects.filter(member=member, operation_id=operation).first()
    if receipt and (receipt.kind != kind or receipt.item_id != item_id or receipt.payload_digest != digest):
        raise OperationConflict
    row = _list_target(member, model, action, item_id)
    if receipt:
        if action == "remove":
            return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                                 "item_id": str(item_id), "removed": True, "replayed": True})
        if row is None:
            raise Http404
        return _list_response(kind, operation, row, member, appearance, replayed=True)
    if row is None:
        raise Http404
    revision = raw.get("revision", row.revision)
    if revision != row.revision:
        raise OperationConflict
    if action == "update":
        changes = _list_update_changes(kind, row, raw["fields"])
    elif action == "completion" and type(raw["done"]) is not bool:
        raise InvalidOperation
    record_receipt(member, operation, kind, item_id, digest)
    if action == "update":
        success = update_item(member, model, item_id, revision, changes)
    elif action == "completion":
        success = completion(member, model, item_id, revision, raw["done"])
    elif action in ("claim", "release"):
        success = set_responsibility(member, item_id, revision, action == "claim", model=model)
    else:
        success = remove_item(member, model, item_id, revision)
    if not success:
        raise OperationConflict
    if action == "remove":
        return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                             "item_id": str(item_id), "removed": True})
    row.refresh_from_db()
    return _list_response(kind, operation, row, member, appearance)


def _list_update_changes(kind, row, fields):
    form_class = LIST_MODELS[kind][1]
    style_fields = appearance_fields(kind)
    if not isinstance(fields, dict) or not fields or set(fields) - CREATE_FIELDS[kind] - {"visibility"} - style_fields:
        raise InvalidOperation
    style, fields = split_presentation(fields, style_fields)
    for value in fields.values():
        bounded_text(value, 200)
    names = (("title", "visibility", "due", "frequency") if kind == "task"
             else ("title", "visibility", "quantity"))
    form = form_class({**{k: getattr(row, k) for k in names}, **fields}, instance=row)
    if not form.is_valid():
        raise InvalidOperation
    return {**{k: getattr(form.instance, k) for k in names}, **style} if fields else style
