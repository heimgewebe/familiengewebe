"""Session-bound, shared-only offline mutation replay; no new data authority."""
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.utils.crypto import constant_time_compare
from django.views.decorators.http import require_http_methods

from .models import Membership
from .operations import (MODELS, InvalidOperation, create_operation, json_api_errors, parse_json,
                         parse_uuid, shared_update_operation)
from .pwa_views import offline_binding


@login_required
@require_http_methods(["GET", "POST"])
def offline_sync(request, household_id):
    """Online bootstrap and single-operation replay; CSRF middleware stays active."""
    binding = offline_binding(request)
    supplied = request.headers.get("X-Familiengewebe-Offline-Binding", "")
    if not binding or len(supplied) != 64 or not constant_time_compare(binding, supplied):
        return JsonResponse({"error": "session_changed"}, status=403)
    response = _replay(request, household_id)
    if response.status_code == 200:
        response["X-Familiengewebe-Offline-Binding"] = binding
    return response


@json_api_errors
@transaction.atomic
def _replay(request, household_id):
    # Serialize replay for one membership and recheck revocation
    # within the same transaction as the mutation/receipt.
    # NO KEY UPDATE still serializes membership changes, but permits the
    # FK key-share lock of another member's recurring-task successor.
    member = Membership.objects.select_for_update(no_key=True).get(
        user=request.user, household_id=household_id, active=True)
    if not request.user.is_active:
        raise Http404
    if request.method == "GET":
        return JsonResponse({"schema_version": 1, "csrf": get_token(request)})
    raw = parse_json(request)
    kind, action = raw.get("kind"), raw.get("action")
    if not isinstance(kind, str) or kind not in MODELS:
        raise InvalidOperation
    operation = parse_uuid(raw.get("operation_id"))
    if action == "create":
        item_id = create_operation(member, kind, operation, raw)
    elif action in ("completion", "rename"):
        item_id = shared_update_operation(member, kind, operation, raw)
    else:
        raise InvalidOperation
    return JsonResponse({"schema_version": 1, "operation_id": str(operation), "item_id": str(item_id)})
