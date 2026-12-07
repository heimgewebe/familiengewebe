"""Session-authenticated, CSRF-protected enrollment; credential displayed once."""
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_http_methods
from .calendar_devices import issue_device, revoke_device
from .models import CalendarDevice
from .services import membership


@login_required
@require_http_methods(["GET", "POST"])
def calendar_devices(request, household_id):
    member = membership(request.user, household_id)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "issue":
            scope = request.POST.get("scope", CalendarDevice.Scope.CALDAV)
            try:
                login, secret = issue_device(request.user, member.pk, request.POST.get("label"), scope=scope)
            except ValueError:
                return HttpResponse("Bitte einen gültigen Gerätenamen (maximal 100 Zeichen) und Zugriffstyp angeben.", status=400)
            except PermissionError:
                raise Http404 from None
            personal_assistant = scope == CalendarDevice.Scope.PERSONAL_ASSISTANT
            full_assistant = scope == CalendarDevice.Scope.FULL_ASSISTANT
            calendar_assistant = full_assistant or scope == CalendarDevice.Scope.CALENDAR_ASSISTANT
            is_assistant = personal_assistant or calendar_assistant or scope == CalendarDevice.Scope.ASSISTANT
            is_widget = scope in (CalendarDevice.Scope.WIDGET, CalendarDevice.Scope.PERSONAL_WIDGET)
            return render(request, "planner/device_issued.html", {
                "household": member.household, "device_login": login, "device_password": secret,
                "calendar_assistant": calendar_assistant, "full_assistant": full_assistant, "is_widget": is_widget, "is_assistant": is_assistant, "personal_assistant": personal_assistant, "personal_widget": scope == CalendarDevice.Scope.PERSONAL_WIDGET,
                "dav_url": request.build_absolute_uri("/api/v1/calendar-assistant/" if calendar_assistant else "/api/v1/personal-assistant/" if personal_assistant else "/api/v1/assistant/" if is_assistant else "/api/v1/widget/snapshot/" if is_widget else "/dav/" + login + "/shared/"),
            })
        if action == "revoke":
            from uuid import UUID
            try:
                device_id = UUID(request.POST.get("device_id", ""))
            except ValueError:
                raise Http404 from None
            row = get_object_or_404(CalendarDevice, pk=device_id, member=member)
            try:
                revoke_device(request.user, "device-" + row.pk.hex)
            except PermissionError:
                raise Http404 from None
            return redirect("calendar_devices", household_id=household_id)
        return HttpResponse("Ungültige Aktion", status=400)
    return render(request, "planner/devices.html", {
        "household": member.household,
        "devices": CalendarDevice.objects.filter(member=member).order_by("-created_at"),
    })
