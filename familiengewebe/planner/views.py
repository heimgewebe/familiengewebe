from datetime import date, timedelta
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse, Http404
from django.shortcuts import render, redirect
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from .models import Membership, Event, Task, ShoppingItem
from .forms import EventForm, TaskForm, ShoppingForm, CompletionForm
from .services import membership, visible, calendar, create_entry, completion


def private_responses(get_response):
    def middleware(request):
        response = get_response(request)
        response["Cache-Control"] = "no-store"
        response["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; img-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; connect-src 'self'")
        return response
    return middleware


def _window(request):
    raw = request.GET.get("from")
    start = date.fromisoformat(raw) if raw is not None else timezone.localdate()
    if raw is not None and start.isoformat() != raw:
        raise ValueError("Invalid date")
    return start, start + timedelta(days=7)


def _forms(start):
    return {"event": EventForm(auto_id="id_event_%s", initial={"start": start, "end": start + timedelta(days=1)}),
            "task": TaskForm(auto_id="id_task_%s"), "shopping": ShoppingForm(auto_id="id_shopping_%s")}


def _context(member, start, end, forms=None):
    events = list(calendar(member, start, end)[:201])
    days = [(start + timedelta(days=i), [e for e in events[:200]
             if e.start <= start + timedelta(days=i) < e.end]) for i in range(7)]
    tasks = list(visible(Task, member)[:201])
    shopping = list(visible(ShoppingItem, member)[:201])
    return {"household": member.household, "start": start, "end": end,
            "previous": start - timedelta(days=7), "next": end, "days": days,
            "tasks": tasks[:200], "shopping": shopping[:200],
            "truncated": max(len(events), len(tasks), len(shopping)) > 200,
            "forms": forms or _forms(start)}


@login_required
@require_GET
def home(request):
    memberships = Membership.objects.filter(user=request.user, active=True).select_related("household")
    return render(request, "planner/home.html", {"memberships": memberships})


@login_required
@require_GET
def dashboard(request, household_id):
    member = membership(request.user, household_id)
    try:
        start, end = _window(request)
        context = _context(member, start, end)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    return render(request, "planner/dashboard.html", context)


@login_required
@require_POST
def add(request, household_id, kind):
    member = membership(request.user, household_id)
    classes = {"event": EventForm, "task": TaskForm, "shopping": ShoppingForm}
    if kind not in classes:
        raise Http404
    form = classes[kind](request.POST, auto_id="id_" + kind + "_%s")
    if form.is_valid():
        create_entry(member, form)
        return redirect("dashboard", household_id=household_id)
    start = timezone.localdate()
    forms = _forms(start)
    forms[kind] = form
    return render(request, "planner/dashboard.html",
                  _context(member, start, start + timedelta(days=7), forms), status=400)


@login_required
@require_POST
def mark(request, household_id, kind, item_id):
    member = membership(request.user, household_id)
    model = {"task": Task, "shopping": ShoppingItem}.get(kind)
    if model is None:
        raise Http404
    form = CompletionForm(request.POST)
    if not form.is_valid():
        return HttpResponse("Ungültige Änderung", status=400)
    if not completion(member, model, item_id, form.cleaned_data["revision"],
                      form.cleaned_data["done"] == "true"):
        return HttpResponse("Eintrag wurde geändert. Bitte neu laden.", status=409)
    return redirect("dashboard", household_id=household_id)


def _project(rows, fields):
    rows = list(rows[:51])
    return {"items": [{key: (str(getattr(row, key)) if key == "id" else getattr(row, key))
                       for key in fields} for row in rows[:50]], "truncated": len(rows) > 50}


@login_required
@require_GET
def snapshot(request, household_id):
    """Shared-only versioned projection; NOT a native widget or NABU login flow."""
    member = membership(request.user, household_id)
    try:
        start, end = _window(request)
    except (ValueError, OverflowError):
        return JsonResponse({"error": "invalid_range"}, status=400)
    return JsonResponse({"schema_version": 1, "from": start, "to_exclusive": end,
        "events": _project(calendar(member, start, end, shared_only=True), ("id", "title", "start", "end")),
        "tasks": _project(visible(Task, member, shared_only=True).filter(done=False), ("id", "title", "due", "revision")),
        "shopping": _project(visible(ShoppingItem, member, shared_only=True).filter(done=False), ("id", "title", "quantity", "revision"))})
