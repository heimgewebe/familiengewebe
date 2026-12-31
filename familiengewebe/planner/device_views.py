"""Session-authenticated, CSRF-protected enrollment; credential displayed once."""
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_http_methods
from .calendar_devices import issue_device, revoke_device
from .chat import set_widget_chat_mode
from .models import ButlerDeviceGrant, CalendarDevice, WidgetChatSettings, WidgetPrivateEvents
from .services import membership
from .views import NOTICES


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
                "household": member.household, "section": "settings", "device_login": login, "device_password": secret,
                "calendar_assistant": calendar_assistant, "full_assistant": full_assistant, "is_widget": is_widget, "is_assistant": is_assistant, "personal_assistant": personal_assistant, "personal_widget": scope == CalendarDevice.Scope.PERSONAL_WIDGET,
                "dav_url": request.build_absolute_uri("/api/v1/calendar-assistant/" if calendar_assistant else "/api/v1/personal-assistant/" if personal_assistant else "/api/v1/assistant/" if is_assistant else "/api/v1/widget/snapshot/" if is_widget else "/dav/" + login + "/shared/"),
            })
        if action in ("revoke", "widget_private_events", "widget_chat_preview", "butler_grant"):
            from uuid import UUID
            try:
                device_id = UUID(request.POST.get("device_id", ""))
            except ValueError:
                raise Http404 from None
            if action == "butler_grant":
                if (request.POST.getlist("enabled") not in (["0"], ["1"])
                        or len(request.POST.getlist("device_id")) != 1):
                    return HttpResponse("Ungültige Geräteauswahl", status=400)
                with transaction.atomic():
                    device = get_object_or_404(
                        CalendarDevice.objects.select_for_update(), pk=device_id,
                        scope=CalendarDevice.Scope.FULL_ASSISTANT, revoked_at__isnull=True,
                        member=member, member__active=True, member__user__is_active=True,
                    )
                    if request.POST["enabled"] == "1":
                        ButlerDeviceGrant.objects.get_or_create(device=device)
                    else:
                        ButlerDeviceGrant.objects.filter(device=device).delete()
                return redirect(request.path + "?notice=saved")
            if action == "widget_chat_preview":
                if len(request.POST.getlist("device_id")) != 1:
                    return HttpResponse("Ungültige Geräteauswahl", status=400)
                mode = request.POST.get("preview_mode", "")
                try:
                    ok = set_widget_chat_mode(member, device_id, mode)
                except ValueError:
                    return HttpResponse("Ungültige Sichtbarkeit", status=400)
                if not ok:
                    raise Http404
                return redirect(request.path + "?notice=saved")
            if action == "widget_private_events":
                if (request.POST.getlist("enabled") not in (["0"], ["1"])
                        or len(request.POST.getlist("device_id")) != 1):
                    return HttpResponse("Ungültige Geräteauswahl", status=400)
                with transaction.atomic():
                    device = get_object_or_404(
                        CalendarDevice.objects.select_for_update(), pk=device_id,
                        scope=CalendarDevice.Scope.PERSONAL_WIDGET, revoked_at__isnull=True,
                        member=member, member__active=True, member__user__is_active=True,
                    )
                    if request.POST["enabled"] == "1":
                        WidgetPrivateEvents.objects.get_or_create(device=device)
                    else:
                        WidgetPrivateEvents.objects.filter(device=device).delete()
                return redirect(request.path + "?notice=saved")
            if request.POST.get("confirm") != "yes":
                return HttpResponse("Bestätigung erforderlich", status=400)
            row = get_object_or_404(CalendarDevice, pk=device_id, member=member)
            try:
                revoke_device(request.user, "device-" + row.pk.hex)
            except PermissionError:
                raise Http404 from None
            return redirect(request.path + "?notice=revoked")
        return HttpResponse("Ungültige Aktion", status=400)
    return render(request, "planner/devices.html", {
        "household": member.household, "section": "settings",
        "notice": NOTICES.get(request.GET.get("notice")),
        "devices": CalendarDevice.objects.filter(member=member).select_related(
            "private_events_grant", "chat_widget_settings", "butler_grant").order_by("-created_at"),
        "chat_preview_modes": WidgetChatSettings.PreviewMode.choices,
    })
