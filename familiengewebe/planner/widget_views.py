"""Widget credentials read shared data, or additionally their owner’s private tasks."""
import base64
import binascii

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .calendar_devices import authenticate_device
from .models import CalendarDevice
from .views import shared_snapshot


def unauthorized():
    response = JsonResponse({"error": "device_unauthorized"}, status=401)
    response["WWW-Authenticate"] = 'Basic realm="Familiengewebe widget"'
    return response


@require_GET
def widget_snapshot(request):
    # No browser session fallback, query credentials, household override or
    # caller-selected scope. The credential itself binds the membership.
    header = request.headers.get("Authorization", "")
    if len(header) > 160:
        return unauthorized()
    scheme, sep, encoded = header.partition(" ")
    if not sep or scheme.lower() != "basic":
        return unauthorized()
    try:
        login, colon, secret = base64.b64decode(encoded, validate=True).decode("ascii").partition(":")
    except (ValueError, UnicodeError, binascii.Error):
        return unauthorized()
    if not colon:
        return unauthorized()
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
