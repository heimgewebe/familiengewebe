"""Session-bound, shared-only offline mutation replay; no new data authority."""
import hashlib
import json
import uuid

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_http_methods

from .forms import EventForm, ShoppingForm, TaskForm
from .models import CreationReceipt, Event, Membership, Owned, ShoppingItem, Task
from .pwa_views import offline_binding
from .services import (OperationConflict, completion, create_entry, update_event, visible,
                       validated_presentation_changes, PRESENTATION_FIELDS)

MODELS = {"event": Event, "task": Task, "shopping": ShoppingItem}
FORMS = {"event": EventForm, "task": TaskForm, "shopping": ShoppingForm}
CREATE_FIELDS = {
    "event": {"title", "start", "end", "start_time", "end_time", "zone", "frequency", "repeat_count"},
    "task": {"title", "due", "frequency"},
    "shopping": {"title", "quantity"},
}
MAX_BODY = 8192


class InvalidOperation(Exception):
    pass


def _uuid(value):
    if not isinstance(value, str):
        raise InvalidOperation
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise InvalidOperation from None
    if str(parsed) != value:
        raise InvalidOperation
    return parsed


def _text(value, maximum):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise InvalidOperation
    return value


def _title(value):
    title = _text(value, 200).strip()
    if not title:
        raise InvalidOperation
    return title


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidOperation
        result[key] = value
    return result


def _parse(request):
    if request.content_type != "application/json":
        raise InvalidOperation
    try:
        size = int(request.META.get("CONTENT_LENGTH") or "0")
        if not 0 < size <= MAX_BODY:
            raise InvalidOperation
        body = request.body
        if len(body) > MAX_BODY:
            raise InvalidOperation
        raw = json.loads(body, object_pairs_hook=_reject_duplicate_keys)
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidOperation from None
    if not isinstance(raw, dict):
        raise InvalidOperation
    return raw


def _appearance_fields(kind):
    return PRESENTATION_FIELDS - {"warning_minutes"} if kind == "shopping" else PRESENTATION_FIELDS


def _create(member, kind, operation, raw, *, visibility=Owned.Visibility.SHARED, allow_appearance=False):
    # Visibility is a trusted caller decision, never a free payload field.
    if visibility not in Owned.Visibility.values:
        raise InvalidOperation
    if set(raw) != {"action", "kind", "operation_id", "fields"}:
        raise InvalidOperation
    fields = raw["fields"]
    style_fields = _appearance_fields(kind) if allow_appearance else set()
    if not isinstance(fields, dict) or set(fields) - CREATE_FIELDS[kind] - style_fields:
        raise InvalidOperation
    style = validated_presentation_changes({k: v for k, v in fields.items() if k in style_fields})
    # Explicit primitive allowlist; never accept visibility, owner or arbitrary model fields.
    for key, value in fields.items():
        if key in style_fields:
            continue
        if key == "repeat_count":
            if type(value) is not int or not 1 <= value <= 100:
                raise InvalidOperation
        else:
            _text(value, 200)
    form = FORMS[kind]({**fields, **style, "visibility": visibility,
                        "operation_id": operation})
    if not form.is_valid():
        raise InvalidOperation
    return create_entry(member, form)


def _update(member, kind, operation, raw):
    action = raw["action"]
    field = "done" if action == "completion" else "title"
    if set(raw) != {"action", "kind", "operation_id", "item_id", "revision", field}:
        raise InvalidOperation
    item_id = _uuid(raw["item_id"])
    revision = raw["revision"]
    if type(revision) is not int or not 1 <= revision < 2147483647:
        raise InvalidOperation
    model = MODELS[kind]
    value = raw[field]
    rows = visible(model, member, shared_only=True).filter(pk=item_id)
    if action == "completion":
        if model not in (Task, ShoppingItem) or type(value) is not bool:
            raise InvalidOperation
    elif action == "rename":
        if model is not Event:
            raise InvalidOperation
        value = _title(value)
        rows = rows.filter(owner=member, removed=False)
    else:
        raise InvalidOperation
    if not rows.exists():
        raise Http404
    # Domain separate update receipts from the existing create digest. Store
    # only a digest and target identity, not a second copy of household data.
    canonical = json.dumps({**raw, field: value}, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(("offline-update-v1\\0" + canonical).encode()).hexdigest()
    receipt, created = CreationReceipt.objects.get_or_create(
        member=member, operation_id=operation,
        defaults={"kind": kind, "payload_digest": digest, "item_id": item_id})
    if not created:
        if receipt.kind != kind or receipt.payload_digest != digest or receipt.item_id != item_id:
            raise OperationConflict
        return item_id
    if action == "completion":
        success = completion(member, model, item_id, revision, value, shared_only=True)
    else:
        success = update_event(member, item_id, revision, {"title": value}, shared_only=True)
    if not success:
        # The surrounding transaction rolls back the receipt on a CAS conflict.
        raise OperationConflict
    return item_id


@login_required
@require_http_methods(["GET", "POST"])
def offline_sync(request, household_id):
    """Online bootstrap and single-operation replay; CSRF middleware stays active."""
    binding = offline_binding(request)
    supplied = request.headers.get("X-Familiengewebe-Offline-Binding", "")
    if not binding or len(supplied) != 64 or not constant_time_compare(binding, supplied):
        return JsonResponse({"error": "session_changed"}, status=403)
    try:
        with transaction.atomic():
            # Serialize replay for one membership and recheck revocation
            # within the same transaction as the mutation/receipt.
            # NO KEY UPDATE still serializes membership changes, but permits the
            # FK key-share lock of another member's recurring-task successor.
            member = Membership.objects.select_for_update(no_key=True).get(
                user=request.user, household_id=household_id, active=True)
            if not request.user.is_active:
                raise Http404
            if request.method == "GET":
                response = JsonResponse({"schema_version": 1, "csrf": get_token(request)})
            else:
                raw = _parse(request)
                kind, action = raw.get("kind"), raw.get("action")
                if not isinstance(kind, str) or kind not in MODELS:
                    raise InvalidOperation
                operation = _uuid(raw.get("operation_id"))
                if action == "create":
                    item_id = _create(member, kind, operation, raw)
                elif action in ("completion", "rename"):
                    item_id = _update(member, kind, operation, raw)
                else:
                    raise InvalidOperation
                response = JsonResponse({"schema_version": 1, "operation_id": str(operation),
                                         "item_id": str(item_id)})
    except (Membership.DoesNotExist, Http404):
        return JsonResponse({"error": "not_available"}, status=404)
    except OperationConflict:
        return JsonResponse({"error": "conflict"}, status=409)
    except (InvalidOperation, ValidationError, ValueError, OverflowError):
        return JsonResponse({"error": "invalid_operation"}, status=400)
    response["X-Familiengewebe-Offline-Binding"] = binding
    return response
