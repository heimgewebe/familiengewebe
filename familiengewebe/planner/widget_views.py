"""Widget credentials read shared data, or additionally their owner’s private tasks."""
import base64
import binascii

from django.http import JsonResponse, Http404
from django.core.exceptions import ValidationError
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods

from .calendar_devices import authenticate_device
from .models import CalendarDevice
from .views import shared_snapshot
from .offline_sync import _parse, _uuid, _create, _update, InvalidOperation
from .services import OperationConflict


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
    if set(request.GET) - {"from", "days"} or any(len(v) != 1 for _, v in request.GET.lists()):
        return JsonResponse({"error": "invalid_query"}, status=400)
    return shared_snapshot(request, member, own_private_tasks=own_private_tasks)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def assistant_access(request):
    """Explicit device credential, shared only; no session authentication."""
    credentials = _credentials(request)
    if credentials is None:
        return unauthorized()
    if request.method == "GET":
        member = authenticate_device(*credentials, scope=CalendarDevice.Scope.ASSISTANT)
        if member is None:
            return unauthorized()
        if set(request.GET) - {"from", "days"} or any(len(v) != 1 for _, v in request.GET.lists()):
            return JsonResponse({"error": "invalid_query"}, status=400)
        return shared_snapshot(request, member)
    # This is a server-to-server JSON endpoint, not an ambient browser
    # credential flow. Session/CSRF-protected web mutations remain separate.
    if request.headers.get("Origin") or request.COOKIES or request.GET:
        return JsonResponse({"error": "invalid_operation"}, status=400)
    try:
        with transaction.atomic():
            member = authenticate_device(*credentials, scope=CalendarDevice.Scope.ASSISTANT, lock=True)
            if member is None:
                return unauthorized()
            raw = _parse(request)
            kind, action = raw.get("kind"), raw.get("action")
            if not isinstance(kind, str) or kind not in ASSISTANT_CREATE_FIELDS:
                raise InvalidOperation
            operation = _uuid(raw.get("operation_id"))
            if action == "create":
                # The external capability is narrower than offline sync.
                # A later expansion of offline fields must not expand it.
                fields = raw.get("fields")
                if (set(raw) != {"action", "kind", "operation_id", "fields"}
                        or not isinstance(fields, dict)
                        or set(fields) - ASSISTANT_CREATE_FIELDS[kind]):
                    raise InvalidOperation
                item_id = _create(member, kind, operation, raw)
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
