"""Authenticated two-step calendar import, with a short-lived signed preview."""
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import resolve, Resolver404
from django.views.decorators.http import require_http_methods

from .chat import MAX_AUDIO_BYTES
from .documents import MAX_UPLOAD_REQUEST, store
from .ical_import import CONFLICT, DUPLICATE, KNOWN, NEW, UNSUPPORTED, import_events, plan_import
from .ical_source import MAX_FILE, parse_calendar
from .models import Document
from .services import membership, OperationConflict

SALT = "familiengewebe.ical-import.v2"
MAX_REQUEST = MAX_FILE + 64 * 1024
MAX_TOKEN = 8192
# One worker serves the whole household; longer imports continue on request.
MAX_SECONDS = 5
GROUPS = [(NEW, "Neu"), (CONFLICT, "Konflikt, wird nicht übernommen"), (UNSUPPORTED, "Nicht übernehmbar"),
          (DUPLICATE, "Schon vorhanden, wird ausgelassen"), (KNOWN, "Schon früher übernommen")]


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
                     "invitation_assistant": MAX_UPLOAD_REQUEST,
                     "chat_send": MAX_UPLOAD_REQUEST,
                     "butler_ask": MAX_AUDIO_BYTES + 256 * 1024}.get(match.url_name if match else "")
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


def _stored_calendar(member, document_id):
    document = Document.objects.filter(pk=document_id, owner=member).first()
    if document is None:
        raise ValueError("Die gespeicherte Kalenderdatei fehlt. Bitte erneut auswählen.")
    return bytes(document.data)


def _preview(request, member, context):
    files = request.FILES.getlist("calendar")
    visibility = request.POST.get("visibility", "private")
    if len(files) != 1 or len(request.FILES) != 1:
        raise ValueError("Bitte genau eine ICS-Datei auswählen.")
    raw = files[0].read(MAX_FILE + 1)
    rows = plan_import(member, parse_calendar(raw, visibility), visibility)
    groups = [(label, [row for row in rows if row.status == status], status) for status, label in GROUPS]
    context.update(visibility=visibility, total=len(rows), groups=[g for g in groups if g[1]],
                   new=sum(row.status == NEW for row in rows))
    if context["new"]:
        # Keep the private original: it also holds whatever the planner cannot represent.
        document, _ = store(member, raw, files[0].name or "kalender.ics")
        context["token"] = signing.dumps({"member": member.pk, "document": str(document.pk), "visibility": visibility,
                                          "new": "".join("1" if row.status == NEW else "0" for row in rows)}, salt=SALT)


def _confirm(request, member, context):
    token = request.POST.get("token", "")
    try:
        if not token or len(token) > MAX_TOKEN:
            raise signing.BadSignature
        payload = signing.loads(token, salt=SALT, max_age=900)
        if payload["member"] != member.pk:
            raise signing.BadSignature
    except (signing.BadSignature, TypeError, KeyError, ValueError):
        raise ValueError("Vorschau ungültig oder abgelaufen. Bitte Datei erneut auswählen.") from None
    entries = parse_calendar(_stored_calendar(member, payload["document"]), payload["visibility"])
    selected = {n for n, mark in enumerate(payload["new"]) if mark == "1"}
    created, remaining = import_events(member, entries, payload["visibility"], selected=selected, seconds=MAX_SECONDS)
    context.update(created=created, remaining=remaining, token=token if remaining else "", done=True)


@login_required
@require_http_methods(["GET", "POST"])
def calendar_import(request, household_id):
    member = membership(request.user, household_id)
    context = {"household": member.household, "section": "settings"}
    action = {"preview": _preview, "confirm": _confirm}.get(request.POST.get("action"))
    if request.method == "POST":
        if action is None:
            return HttpResponse("Ungültige Import-Aktion.", status=400)
        try:
            action(request, member, context)
        except (OperationConflict, ValidationError):
            context["error"] = ("Der Kalender hat sich während der Übernahme geändert. Bitte die Datei erneut auswählen; "
                                "bereits übernommene Termine werden erkannt.")
            return render(request, "planner/import.html", context, status=409)
        except UnicodeError:
            context["error"] = "Die Datei ist kein UTF-8-Text."
            return render(request, "planner/import.html", context, status=400)
        except ValueError as error:
            context["error"] = str(error)
            return render(request, "planner/import.html", context, status=400)
    return render(request, "planner/import.html", context)
