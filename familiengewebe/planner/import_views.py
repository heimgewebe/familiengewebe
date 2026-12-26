"""Authenticated two-step calendar import, with a short-lived signed preview."""
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import resolve, Resolver404
from django.views.decorators.http import require_http_methods

from .ical_import import MAX_FILE, MAX_REQUEST, MAX_TOKEN, parse_calendar, import_events
from .services import membership, OperationConflict
from .documents import MAX_UPLOAD_REQUEST

SALT = "familiengewebe.ical-import.v1"


def bound_import_body(get_response):
    """Reject oversized requests before multipart/CSRF parsing."""
    def middleware(request):
        if request.method == "POST":
            try:
                match = resolve(request.path_info)
            except Resolver404:
                match = None
            limit = {"calendar_import": MAX_REQUEST, "invitation_import": MAX_UPLOAD_REQUEST,
                     "event_documents_upload": MAX_UPLOAD_REQUEST,
                     "invitation_assistant": MAX_UPLOAD_REQUEST}.get(match.url_name if match else "")
            if limit is not None:
                try:
                    size = int(request.META.get("CONTENT_LENGTH", ""))
                except ValueError:
                    size = -1
                if not 0 <= size <= limit:
                    response = HttpResponse("Import-Anfrage zu groß oder ohne Längenangabe.", status=413)
                    response["Cache-Control"] = "no-store"
                    return response
        return get_response(request)
    return middleware


@login_required
@require_http_methods(["GET", "POST"])
def calendar_import(request, household_id):
    member = membership(request.user, household_id)
    context = {"household": member.household, "section": "settings"}
    if request.method == "GET":
        return render(request, "planner/import.html", context)
    action = request.POST.get("action")
    if action == "preview":
        files = request.FILES.getlist("calendar")
        visibility = request.POST.get("visibility", "private")
        try:
            if len(files) != 1 or len(request.FILES) != 1 or files[0].size > MAX_FILE:
                raise ValueError("Genau eine ICS-Datei bis 64 KiB erforderlich.")
            items = parse_calendar(files[0].read(MAX_FILE + 1), visibility)
            token = signing.dumps({"member": member.pk, "items": items, "visibility": visibility}, salt=SALT)
            if len(token) > MAX_TOKEN:
                raise ValueError("Importvorschau zu groß.")
        except (ValueError, TypeError, KeyError, OverflowError, UnicodeError, ValidationError):
            context["error"] = ("Datei nicht importierbar. Unterstützt werden bis zu 100 Einzeltermine "
                                "mit UID, Titel, Beginn und Ende; keine Serien, Zusatzfelder, "
                                "Alarme, eigene Zeitzonendefinitionen oder unklaren Uhrzeiten. "
                                "Die Datei wurde nicht übernommen.")
            return render(request, "planner/import.html", context, status=400)
        context.update(items=items, visibility=visibility, token=token)
        return render(request, "planner/import.html", context)
    if action == "confirm":
        token = request.POST.get("token", "")
        try:
            if not token or len(token) > MAX_TOKEN:
                raise signing.BadSignature
            payload = signing.loads(token, salt=SALT, max_age=900)
            if payload["member"] != member.pk:
                raise signing.BadSignature
        except (signing.BadSignature, TypeError, KeyError, ValueError):
            context["error"] = "Vorschau ungültig oder abgelaufen. Bitte Datei erneut auswählen."
            return render(request, "planner/import.html", context, status=400)
        try:
            import_events(member, payload["items"], payload["visibility"])
        except (OperationConflict, ValidationError, ValueError):
            context["error"] = ("Eine Termin-UID steht im Konflikt mit einer früheren Übernahme "
                                "oder einem vorhandenen eigenen Termin. Nichts wurde übernommen; "
                                "bestehende Einträge bleiben unverändert.")
            return render(request, "planner/import.html", context, status=409)
        context["success"] = True
        return render(request, "planner/import.html", context)
    return HttpResponse("Ungültige Import-Aktion.", status=400)
