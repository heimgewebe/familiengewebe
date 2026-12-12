"""Personal widgets add own private tasks and, by device opt-in, own events."""
import base64
import binascii

from django.http import JsonResponse, Http404
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .calendar_devices import _id, authenticate_device
from .models import CalendarDevice, Owned, WidgetPrivateEvents
from .views import shared_snapshot
from .offline_sync import _parse, _uuid, _create, _update, InvalidOperation
from .services import OperationConflict, validated_presentation_changes, PRESENTATION_FIELDS
from .services import task_context, create_preparation, set_responsibility, by_responsibility
from .appearance import appearance_requested, definition_appearance


ASSISTANT_CREATE_FIELDS = {
    "event": {"title", "start", "end", "start_time", "end_time", "zone"},
    "task": {"title", "due"},
    "shopping": {"title", "quantity"},
}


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


@require_GET
def widget_snapshot(request):
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    login, secret = credentials
    member = authenticate_device(login, secret, scope=CalendarDevice.Scope.WIDGET)
    own_private_tasks = False
    if member is None:
        member = authenticate_device(login, secret, scope=CalendarDevice.Scope.PERSONAL_WIDGET)
        own_private_tasks = member is not None
    if member is None:
        return unauthorized()
    # A shared speaker must reject accidental use of personal credentials.
    if own_private_tasks and request.GET.get("scope") == "shared":
        return unauthorized()
    if (set(request.GET) - {"from", "days", "appearance", "scope"}
            or request.GET.get("scope", "shared") != "shared"
            or any(len(v) != 1 for _, v in request.GET.lists())
            or request.GET.get("appearance", "1") != "1"):
        return JsonResponse({"error": "invalid_query"}, status=400)
    own_private_events = own_private_tasks and WidgetPrivateEvents.objects.filter(
        device_id=_id(login), device__member=member, device__scope=CalendarDevice.Scope.PERSONAL_WIDGET,
        device__revoked_at__isnull=True, device__member__active=True, device__member__user__is_active=True,
    ).exists()
    return shared_snapshot(request, member, own_private_tasks=own_private_tasks,
                           own_private_events=own_private_events)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def assistant_access(request, personal=False):
    """Scope-bound credential; personal endpoint adds own private events only."""
    scope = CalendarDevice.Scope.PERSONAL_ASSISTANT if personal else CalendarDevice.Scope.ASSISTANT
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    if request.method == "GET":
        member = authenticate_device(*credentials, scope=scope)
        if member is None:
            return unauthorized()
        allowed = {"from", "days", "scope", "appearance"} if personal else {"from", "days", "appearance"}
        projection = request.GET.get("scope", "shared")
        if (set(request.GET) - allowed or any(len(v) != 1 for _, v in request.GET.lists())
                or projection not in ("shared", "visible") or request.GET.get("appearance", "1") != "1"):
            return JsonResponse({"error": "invalid_query"}, status=400)
        return shared_snapshot(request, member, own_private_events=personal and projection == "visible")
    # This is a server-to-server JSON endpoint, not an ambient browser
    # credential flow. Session/CSRF-protected web mutations remain separate.
    if request.headers.get("Origin") or request.COOKIES or request.GET:
        return JsonResponse({"error": "invalid_operation"}, status=400)
    try:
        with transaction.atomic():
            member = authenticate_device(*credentials, scope=scope, lock=True)
            if member is None:
                return unauthorized()
            raw = _parse(request)
            kind, action = raw.get("kind"), raw.get("action")
            if not isinstance(kind, str) or kind not in ASSISTANT_CREATE_FIELDS:
                raise InvalidOperation
            operation = _uuid(raw.get("operation_id"))
            private_event = action == "create_private_event"
            if private_event and (not personal or kind != "event"):
                raise InvalidOperation
            if action == "create" or private_event:
                # The external capability is narrower than offline sync.
                # A later expansion of offline fields must not expand it.
                fields = raw.get("fields")
                if (set(raw) != {"action", "kind", "operation_id", "fields"}
                        or not isinstance(fields, dict)
                        or set(fields) - ASSISTANT_CREATE_FIELDS[kind]):
                    raise InvalidOperation
                item_id = _create(member, kind, operation, {**raw, "action": "create"},
                                  visibility=Owned.Visibility.PRIVATE if private_event else Owned.Visibility.SHARED)
            elif action == "completion" and kind in ("task", "shopping"):
                if (set(raw) != {"action", "kind", "operation_id", "item_id", "revision", "done"}
                        or type(raw["done"]) is not bool
                        or type(raw["revision"]) is not int
                        or not 1 <= raw["revision"] < 2147483647):
                    raise InvalidOperation
                item_id = _update(member, kind, operation, raw)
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
    except Http404:
        return JsonResponse({"error": "not_available"}, status=404)
    except OperationConflict:
        return JsonResponse({"error": "conflict"}, status=409)
    except (InvalidOperation, ValidationError, ValueError, OverflowError):
        return JsonResponse({"error": "invalid_operation"}, status=400)

def _definition(row, member, *, appearance=False):
    return {"id": str(row.pk), "title": row.title, "visibility": row.visibility,
            "owned": row.owner_id == member.pk, "revision": row.revision,
            "start": row.start, "end": row.end, "start_at": row.start_at,
            "end_at": row.end_at, "zone": row.zone, "all_day": row.start_at is None,
            "frequency": row.frequency, "repeat_count": row.repeat_count,
            "cancelled_dates": row.cancelled_dates, "occurrence_overrides": row.occurrence_overrides, "removed": row.removed,
            **({"appearance": definition_appearance(row, member)} if appearance else {})}


@csrf_exempt
@require_http_methods(["GET", "POST"])
def calendar_assistant(request):
    """Explicitly enrolled calendar capability, separate from legacy credentials."""
    from datetime import date, timedelta
    import hashlib
    import json
    from .models import Event, CreationReceipt, Task, ShoppingItem
    from .offline_sync import CREATE_FIELDS, _text, _appearance_fields
    from .services import (visible, update_event, event_form_changes, occurrence_changes,
                           occurrence_form, occurrence_form_changes, event_update_data)
    from .forms import EventForm
    from .calendar_core import occurrence_value

    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    scope = CalendarDevice.Scope.CALENDAR_ASSISTANT
    try:
        if request.method == "GET":
            member = authenticate_device(*credentials, scope=CalendarDevice.Scope.FULL_ASSISTANT)
            full = member is not None
            if not full:
                member = authenticate_device(*credentials, scope=scope)
            if member is None:
                return unauthorized()
            if any(len(v) != 1 for _, v in request.GET.lists()):
                raise InvalidOperation
            projection = request.GET.get("scope", "visible")
            if projection not in ("visible", "shared"):
                raise InvalidOperation
            if "plan" in request.GET:
                if (not full or request.GET["plan"] != "day"
                        or request.GET.get("days") != "1"
                        or set(request.GET) - {"from", "days", "scope", "plan"}):
                    raise InvalidOperation
                return shared_snapshot(request, member, own_private_events=projection == "visible",
                                       calendar_only=True, include_day_plan=True)
            if "operation_id" in request.GET:
                # The receipt is the member's operation history, not a row
                # projection or permission to access the current item.
                if set(request.GET) != {"operation_id", "kind"}:
                    raise InvalidOperation
                kind = request.GET["kind"]
                if kind not in (("event", "task", "shopping") if full else ("event",)):
                    raise InvalidOperation
                operation = _uuid(request.GET["operation_id"])
                receipt = CreationReceipt.objects.filter(
                    member=member, operation_id=operation, kind=kind).first()
                result = {"schema_version": 1, "kind": kind, "operation_id": str(operation),
                          "status": "committed" if receipt else "not_observed"}
                if receipt:
                    result["item_id"] = str(receipt.item_id)
                return JsonResponse(result)
            if "kind" in request.GET:
                if not full:
                    raise InvalidOperation
                return _list_read(request, member, projection)
            if "item_id" in request.GET:
                if set(request.GET) - {"item_id", "scope"}:
                    raise InvalidOperation
                row = visible(Event, member, shared_only=projection == "shared").get(
                    pk=_uuid(request.GET["item_id"]))
                if row.removed and row.owner_id != member.pk:
                    raise Http404
                return JsonResponse({"schema_version": 1, "event": _definition(
                    row, member, appearance=appearance_requested(request))})
            if set(request.GET) - {"from", "days", "scope", "q"}:
                raise InvalidOperation
            return shared_snapshot(request, member, own_private_events=projection == "visible",
                                   calendar_only=True, query=_text(request.GET.get("q", ""), 200),
                                   include_task_deadlines=full)
        if request.headers.get("Origin") or request.COOKIES or request.GET:
            raise InvalidOperation
        with transaction.atomic():
            member = authenticate_device(*credentials, scope=CalendarDevice.Scope.FULL_ASSISTANT, lock=True)
            full = member is not None
            if not full:
                member = authenticate_device(*credentials, scope=scope, lock=True)
            if member is None:
                return unauthorized()
            raw = _parse(request)
            operation = _uuid(raw.get("operation_id"))
            action = raw.get("action")
            supplied = raw.get("fields")
            styled = isinstance(supplied, dict) and bool(set(supplied) & PRESENTATION_FIELDS)
            with_appearance = full and (appearance_requested(request) or styled)
            if full and raw.get("kind") in ("task", "shopping"):
                return _list_write(member, raw, operation, appearance=with_appearance)
            if raw.get("kind") != "event":
                raise InvalidOperation
            base = {"action", "kind", "operation_id"}
            if action == "create":
                if set(raw) != base | {"fields", "visibility"}:
                    raise InvalidOperation
                visibility = raw["visibility"]
                if visibility not in Owned.Visibility.values or not isinstance(raw["fields"], dict):
                    raise InvalidOperation
                fields = dict(raw["fields"])
                if "end" not in fields:
                    start = date.fromisoformat(_text(fields.get("start"), 10))
                    fields["end"] = (start if fields.get("start_time") else start + timedelta(days=1)).isoformat()
                if fields.get("start_time"):
                    fields.setdefault("zone", "Europe/Berlin")
                item_id = _create(member, "event", operation, {**{k:raw[k] for k in base}, "fields": fields},
                                  visibility=visibility, allow_appearance=full)
                row = Event.objects.get(pk=item_id, owner=member)
                return JsonResponse({"schema_version": 1, "operation_id": str(operation), "event": _definition(row, member, appearance=with_appearance)})
            expected = {"update": {"fields"}, "remove": set(), "cancel": {"occurrence_date"},
                        "restore": {"occurrence_date"}, "edit_occurrence": {"fields", "occurrence_date"},
                        "reset_occurrence": {"occurrence_date"}}
            if not isinstance(action, str) or action not in expected:
                raise InvalidOperation
            required = base | {"item_id"} | expected[action]
            if not required <= set(raw) or set(raw) - required - {"revision"}:
                raise InvalidOperation
            item_id = _uuid(raw["item_id"])
            row = Event.objects.select_for_update().get(pk=item_id, owner=member)
            digest = hashlib.sha256(("calendar-assistant-update-v1:" + json.dumps(
                raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)).encode()).hexdigest()
            receipt = CreationReceipt.objects.filter(member=member, operation_id=operation).first()
            if receipt:
                if receipt.kind != "event" or receipt.item_id != row.pk or receipt.payload_digest != digest:
                    raise OperationConflict
                return JsonResponse({"schema_version": 1, "operation_id": str(operation), "event": _definition(row, member, appearance=with_appearance), "replayed": True})
            if row.removed:
                raise Http404
            revision = raw.get("revision", row.revision)
            if type(revision) is not int or not 1 <= revision < 2147483647:
                raise InvalidOperation
            if revision != row.revision:
                raise OperationConflict
            if action in ("update", "edit_occurrence"):
                fields = raw["fields"]
                allowed = (CREATE_FIELDS["event"] | {"visibility"} if action == "update"
                           else CREATE_FIELDS["event"] - {"frequency", "repeat_count"})
                style_fields = _appearance_fields("event") if full and action == "update" else set()
                if not isinstance(fields, dict) or not fields or set(fields) - allowed - style_fields:
                    raise InvalidOperation
                style = validated_presentation_changes({k: v for k, v in fields.items() if k in style_fields})
                fields = {k: v for k, v in fields.items() if k not in style_fields}
                for key, value in fields.items():
                    if key == "repeat_count":
                        if type(value) is not int or not 1 <= value <= 100:
                            raise InvalidOperation
                    else:
                        _text(value, 200)
                if action == "edit_occurrence":
                    day = _text(raw["occurrence_date"], 10)
                    concrete = occurrence_value(row, day)
                    form = occurrence_form(row, day, event_update_data(concrete, fields))
                    if not form.is_valid():
                        raise InvalidOperation
                    changes = occurrence_form_changes(row, day, form)
                else:
                    changes = {}
                    if fields:
                        form = EventForm(event_update_data(row, fields), instance=row)
                        if not form.is_valid():
                            raise InvalidOperation
                        changes = event_form_changes(form)
                    changes.update(style)
            elif action == "remove":
                changes = {"removed": True}
            else:
                changes = occurrence_changes(row, action, _text(raw["occurrence_date"], 10))
            receipt, created = CreationReceipt.objects.get_or_create(
                member=member, operation_id=operation,
                defaults={"kind":"event","item_id":item_id,"payload_digest":digest})
            if not created:
                raise OperationConflict
            if not update_event(member, item_id, revision, changes):
                raise OperationConflict
            row.refresh_from_db()
            return JsonResponse({"schema_version": 1, "operation_id": str(operation), "event": _definition(row, member, appearance=with_appearance)})
    except (Event.DoesNotExist, Task.DoesNotExist, ShoppingItem.DoesNotExist, Http404):
        return JsonResponse({"error": "not_available"}, status=404)
    except OperationConflict:
        return JsonResponse({"error": "conflict"}, status=409)
    except (InvalidOperation, ValidationError, ValueError, OverflowError):
        return JsonResponse({"error": "invalid_operation"}, status=400)

# Lists use the same domain forms, receipt table and membership rules as the
# web UI. The explicitly enrolled full scope is the sole new authorization.
def _list_definition(row, member, *, appearance=False):
    from .models import Task
    value = {"id": str(row.pk), "title": row.title, "visibility": row.visibility,
             "owned": row.owner_id == member.pk, "revision": row.revision, "done": row.done}
    if isinstance(row, Task):
        value.update(task_context(row, member))
        value["due"] = row.due
        value["frequency"] = row.frequency
        value["completed_at"] = row.completed_at
    else:
        value["quantity"] = row.quantity
    if appearance:
        value["appearance"] = definition_appearance(row, member)
    return value


def _list_read(request, member, projection):
    from .models import Task, ShoppingItem
    from .services import visible, ordered_tasks
    from .offline_sync import _text
    kind = request.GET["kind"]
    appearance = appearance_requested(request)
    models = {"task": Task, "shopping": ShoppingItem}
    if kind not in models:
        raise InvalidOperation
    rows = (ordered_tasks(member, shared_only=projection == "shared") if kind == "task"
            else visible(models[kind], member, shared_only=projection == "shared"))
    if "item_id" in request.GET:
        if set(request.GET) - {"kind", "item_id", "scope"}:
            raise InvalidOperation
        row = rows.select_related("owner").get(pk=_uuid(request.GET["item_id"]))
        return JsonResponse({"schema_version": 1, "kind": kind, "item": _list_definition(
            row, member, appearance=appearance)})
    if set(request.GET) - {"kind", "q", "scope", "status", "responsibility"}:
        raise InvalidOperation
    if "responsibility" in request.GET:
        role = request.GET["responsibility"]
        if kind != "task":
            raise InvalidOperation
        rows = by_responsibility(rows, member, role)
    state = request.GET.get("status", "all")
    if state not in ("all", "open", "done"):
        raise InvalidOperation
    if state != "all":
        rows = rows.filter(done=state == "done")
    query = _text(request.GET.get("q", ""), 200)
    rows = list(rows.filter(title__icontains=query).select_related("owner")[:51])
    return JsonResponse({"schema_version": 1, "kind": kind,
                         "items": [_list_definition(row, member, appearance=appearance) for row in rows[:50]],
                         "truncated": len(rows) > 50})


def _list_write(member, raw, operation, *, appearance=False):
    import hashlib
    import json
    from .models import Task, ShoppingItem, CreationReceipt
    from .forms import TaskForm, ShoppingForm
    from .offline_sync import CREATE_FIELDS, _text, _appearance_fields
    from .services import visible, update_item, completion, remove_item
    kind, action = raw["kind"], raw.get("action")
    model, form_class = {"task": (Task, TaskForm), "shopping": (ShoppingItem, ShoppingForm)}[kind]
    base = {"action", "kind", "operation_id"}
    if action == "create":
        if set(raw) != base | {"fields", "visibility"} or raw["visibility"] not in Owned.Visibility.values:
            raise InvalidOperation
        item_id = _create(member, kind, operation, {k: raw[k] for k in base | {"fields"}},
                          visibility=raw["visibility"], allow_appearance=True)
        row = model.objects.get(pk=item_id, owner=member)
        return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                             "item": _list_definition(row, member, appearance=appearance)})
    if action == "prepare":
        from .models import Event
        from .forms import PreparationForm
        if (kind != "task" or set(raw) != base | {"event_id", "revision", "visibility", "fields"}
                or not isinstance(raw["fields"], dict) or set(raw["fields"]) != {"title", "lead_days"}
                or type(raw["revision"]) is not int or type(raw["fields"]["lead_days"]) is not int
                or raw["visibility"] not in Owned.Visibility.values):
            raise InvalidOperation
        _text(raw["fields"]["title"], 200)
        form = PreparationForm({**raw["fields"], "revision": raw["revision"], "operation_id": operation})
        if not form.is_valid():
            raise InvalidOperation
        event = Event.objects.select_for_update().get(
            pk=_uuid(raw["event_id"]), owner=member, removed=False, frequency="none")
        if event.visibility != raw["visibility"]:
            raise OperationConflict
        item_id = create_preparation(member, event, form.cleaned_data)
        row = Task.objects.get(pk=item_id, owner=member)
        if row.preparation_for_id != event.pk or row.visibility != event.visibility:
            raise OperationConflict
        return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                             "item": _list_definition(row, member, appearance=appearance)})
    expected = {"update": {"fields"}, "remove": set(), "completion": {"done"}}
    if kind == "task":
        expected.update(claim={"revision"}, release={"revision"})
    if not isinstance(action, str) or action not in expected:
        raise InvalidOperation
    required = base | {"item_id"} | expected[action]
    if not required <= set(raw) or set(raw) - required - {"revision"}:
        raise InvalidOperation
    item_id = _uuid(raw["item_id"])
    if "revision" in raw and (type(raw["revision"]) is not int or not 1 <= raw["revision"] < 2147483647):
        raise InvalidOperation
    digest = hashlib.sha256(("personal-list-v1:" + json.dumps(
        raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)).encode()).hexdigest()
    receipt = CreationReceipt.objects.filter(member=member, operation_id=operation).first()
    if receipt and (receipt.kind != kind or receipt.item_id != item_id or receipt.payload_digest != digest):
        raise OperationConflict
    # Match UI rights: shared completion by household members, definition
    # updates/deletion by owner only, no other member's private entries.
    rows = visible(model, member)
    if action in ("claim", "release"):
        rows = rows.filter(visibility="shared")
    elif action != "completion":
        rows = rows.filter(owner=member)
    # Lock only the concrete target, not its household or owner join.
    row = rows.select_for_update(of=("self",)).filter(pk=item_id).first()
    if receipt:
        if action == "remove":
            return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                                 "item_id": str(item_id), "removed": True, "replayed": True})
        if row is None:
            raise Http404
        return JsonResponse({"schema_version": 1, "kind": kind, "operation_id": str(operation),
                             "item": _list_definition(row, member, appearance=appearance), "replayed": True})
    if row is None:
        raise Http404
    revision = raw.get("revision", row.revision)
    if revision != row.revision:
        raise OperationConflict
    if action == "update":
        fields = raw["fields"]
        style_fields = _appearance_fields(kind)
        if not isinstance(fields, dict) or not fields or set(fields) - CREATE_FIELDS[kind] - {"visibility"} - style_fields:
            raise InvalidOperation
        style = validated_presentation_changes({k: v for k, v in fields.items() if k in style_fields})
        fields = {k: v for k, v in fields.items() if k not in style_fields}
        for value in fields.values():
            _text(value, 200)
        names = (("title", "visibility", "due", "frequency") if kind == "task"
                 else ("title", "visibility", "quantity"))
        form = form_class({**{k: getattr(row, k) for k in names}, **fields}, instance=row)
        if not form.is_valid():
            raise InvalidOperation
        changes = {**{k: getattr(form.instance, k) for k in names}, **style} if fields else style
    elif action == "completion" and type(raw["done"]) is not bool:
        raise InvalidOperation
    receipt, created = CreationReceipt.objects.get_or_create(
        member=member, operation_id=operation,
        defaults={"kind": kind, "item_id": item_id, "payload_digest": digest})
    if not created:
        raise OperationConflict
    if action == "update":
        success = update_item(member, model, item_id, revision, changes)
    elif action == "completion":
        success = completion(member, model, item_id, revision, raw["done"])
    elif action in ("claim", "release"):
        success = set_responsibility(member, item_id, revision, action == "claim")
    else:
        success = remove_item(member, model, item_id, revision)
    if not success:
        raise OperationConflict
    result = {"schema_version": 1, "kind": kind, "operation_id": str(operation)}
    if action == "remove":
        result.update(item_id=str(item_id), removed=True)
    else:
        row.refresh_from_db()
        result["item"] = _list_definition(row, member, appearance=appearance)
    return JsonResponse(result)
