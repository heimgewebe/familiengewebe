"""Shared JSON write primitives for offline replay and device APIs.

One place validates operation payloads, digests and receipts, so the PWA
offline sync, the assistant APIs and future clients cannot drift apart.
Domain rules (visibility, ownership, revision CAS) stay in ``services``.
"""
import functools
import hashlib
import json
import uuid

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.http import Http404, JsonResponse

from .forms import EventForm, ShoppingForm, TaskForm
from .models import CreationReceipt, Event, Owned, ShoppingItem, Task
from .services import (OperationConflict, completion, create_entry, update_event, visible,
                       validated_presentation_changes, PRESENTATION_FIELDS)

MODELS = {"event": Event, "task": Task, "shopping": ShoppingItem}
FORMS = {"event": EventForm, "task": TaskForm, "shopping": ShoppingForm}
CREATE_FIELDS = {
    "event": {"title", "start", "end", "start_time", "end_time", "open_end", "zone", "frequency",
              "series_ends", "repeat_count", "repeat_until"},
    "task": {"title", "due", "frequency"},
    "shopping": {"title", "quantity"},
}
MAX_BODY = 8192
MAX_REVISION = 2147483647
MAX_REPEAT_COUNT = 100


class InvalidOperation(Exception):
    pass


def json_api_errors(view):
    """Map domain exceptions of a JSON endpoint to stable error responses."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except (ObjectDoesNotExist, Http404):
            return JsonResponse({"error": "not_available"}, status=404)
        except OperationConflict:
            return JsonResponse({"error": "conflict"}, status=409)
        except (InvalidOperation, ValidationError, ValueError, OverflowError):
            return JsonResponse({"error": "invalid_operation"}, status=400)
    return wrapper


def parse_uuid(value):
    if not isinstance(value, str):
        raise InvalidOperation
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise InvalidOperation from None
    if str(parsed) != value:
        raise InvalidOperation
    return parsed


def bounded_text(value, maximum):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise InvalidOperation
    return value


def title_text(value):
    title = bounded_text(value, 200).strip()
    if not title:
        raise InvalidOperation
    return title


def revision_value(value):
    if type(value) is not int or not 1 <= value < MAX_REVISION:
        raise InvalidOperation
    return value


def check_field_values(fields, *, skip=()):
    """Explicit primitive allowlist for untrusted field values."""
    for key, value in fields.items():
        if key in skip:
            continue
        if key == "open_end":
            if type(value) is not bool:
                raise InvalidOperation
        elif key == "repeat_count":
            if type(value) is not int or not 1 <= value <= MAX_REPEAT_COUNT:
                raise InvalidOperation
        else:
            bounded_text(value, 200)
    check_series_end(fields)


def check_series_end(fields):
    """Machine clients must not send alternatives that would silently be ignored."""
    given = {"repeat_count", "repeat_until"} & set(fields)
    if "series_ends" in fields:
        expected = {"never": set(), "until": {"repeat_until"}, "count": {"repeat_count"}}
        if given != expected.get(fields["series_ends"]) or fields.get("frequency") == "none":
            raise InvalidOperation
    elif len(given) == 2:
        raise InvalidOperation


def split_presentation(fields, style_fields):
    """Return (validated presentation changes, remaining domain fields)."""
    style = validated_presentation_changes({k: v for k, v in fields.items() if k in style_fields})
    return style, {k: v for k, v in fields.items() if k not in style_fields}


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidOperation
        result[key] = value
    return result


def parse_json(request):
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


def appearance_fields(kind):
    return PRESENTATION_FIELDS - {"warning_minutes"} if kind == "shopping" else PRESENTATION_FIELDS


def payload_digest(domain, raw):
    """Domain-separated digest of a canonical JSON payload; never stores the payload."""
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((domain + canonical).encode()).hexdigest()


def record_receipt(member, operation, kind, item_id, digest):
    """Claim the operation id for this mutation; a second claim is a conflict."""
    _, created = CreationReceipt.objects.get_or_create(
        member=member, operation_id=operation,
        defaults={"kind": kind, "item_id": item_id, "payload_digest": digest})
    if not created:
        raise OperationConflict


def create_operation(member, kind, operation, raw, *, visibility=Owned.Visibility.SHARED, allow_appearance=False):
    # Visibility is a trusted caller decision, never a free payload field.
    if visibility not in Owned.Visibility.values:
        raise InvalidOperation
    if set(raw) != {"action", "kind", "operation_id", "fields"}:
        raise InvalidOperation
    fields = raw["fields"]
    style_fields = appearance_fields(kind) if allow_appearance else set()
    if not isinstance(fields, dict) or set(fields) - CREATE_FIELDS[kind] - style_fields:
        raise InvalidOperation
    style, _ = split_presentation(fields, style_fields)
    # Never accept visibility, owner or arbitrary model fields.
    check_field_values(fields, skip=style_fields)
    form = FORMS[kind]({**fields, **style, "visibility": visibility,
                        "operation_id": operation})
    if not form.is_valid():
        raise InvalidOperation
    return create_entry(member, form)


def shared_update_operation(member, kind, operation, raw):
    """Shared-only completion or event rename, as replayed by offline clients."""
    action = raw["action"]
    field = "done" if action == "completion" else "title"
    if set(raw) != {"action", "kind", "operation_id", "item_id", "revision", field}:
        raise InvalidOperation
    item_id = parse_uuid(raw["item_id"])
    revision = revision_value(raw["revision"])
    model = MODELS[kind]
    value = raw[field]
    rows = visible(model, member, shared_only=True).filter(pk=item_id)
    if action == "completion":
        if model not in (Task, ShoppingItem) or type(value) is not bool:
            raise InvalidOperation
    elif action == "rename":
        if model is not Event:
            raise InvalidOperation
        value = title_text(value)
        rows = rows.filter(owner=member, removed=False)
    else:
        raise InvalidOperation
    if not rows.exists():
        raise Http404
    # Domain separate update receipts from the existing create digest. Store
    # only a digest and target identity, not a second copy of household data.
    digest = payload_digest("offline-update-v1\\0", {**raw, field: value})  # literal backslash-zero, stable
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
