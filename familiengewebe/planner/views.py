from dataclasses import replace
from datetime import date, time, timedelta
from urllib.parse import urlencode
from django.conf import settings
from django.urls import reverse
from django.db import transaction
from django.db.models import F, Case, When, Value
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse, Http404, HttpResponseNotAllowed
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from .models import Membership, Event, Task, ShoppingItem, ChangeNotice
from .forms import EventForm, TaskForm, ShoppingForm, CompletionForm, PreparationForm
from .services import create_preparation, task_context, by_responsibility, reply_deadlines
from .services import has_open_duplicate, shopping_suggestions
from .services import (assign_responsibility, set_responsibility, membership, visible, ordered_tasks, calendar, task_deadlines,
                       create_entry, completion, update_event, update_item, remove_item, OperationConflict,
                       occurrence_form, occurrence_form_changes, occurrence_changes, event_form_changes)
from .calendar_core import expand, local_instant, HOUSEHOLD_ZONE, SERIES_HORIZON, SeriesLimit
from .ical_export import serialize_calendar
from .pwa_views import offline_binding
from .appearance import appearance_requested, attach_plan_list_appearance
from .document_views import event_context
from .stale import stale_page
from .housing import IS_LEAD, leads, search_context
from .documents import can_view_event
from .chat import unread_count as chat_unread_count
from .chat_views import chat_section_context


# Fixed texts only: redirects carry a key, never entry data.
NOTICES = {
    "changed": "Der Eintrag wurde inzwischen geändert. Hier steht der aktuelle Stand.",
    "duplicate": "Der Artikel stand schon auf der Liste und ist jetzt doppelt. "
                 "Über das Stift-Symbol kannst du ihn ändern oder löschen.",
    "saved": "Gespeichert.",
    "uninvited": "Der Einladungscode gilt nicht mehr.",
    "password": "Dein Passwort ist geändert. Andere Browser sind abgemeldet.",
    "revoked": "Der Gerätezugang ist widerrufen.",
}


def private_responses(get_response):
    def middleware(request):
        response = get_response(request)
        response["Cache-Control"] = "no-store"
        # A stricter policy set by a view (e.g. sandboxed document files) wins.
        response.setdefault("Content-Security-Policy", (
            "default-src 'none'; style-src 'self'; img-src 'self'; "
            "script-src 'self'; worker-src 'self'; manifest-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; connect-src 'self'"))
        return response
    return middleware


def _window(request, *, snapshot=False):
    raw = request.GET.get("from")
    start = date.fromisoformat(raw) if raw is not None else timezone.localdate()
    if raw is not None and start.isoformat() != raw:
        raise ValueError("Invalid date")
    if snapshot:
        raw_days = request.GET.get("days", "7")
        if raw_days not in ("1", "7", "31"):
            raise ValueError("Invalid snapshot range")
        return start, start + timedelta(days=int(raw_days))
    mode = request.GET.get("view", "day" if request.GET.get("section") == "today" else "week")
    if mode == "day":
        return start, start + timedelta(days=1), mode
    if mode == "week":
        if raw is None and request.GET.get("section") != "calendar":
            start -= timedelta(days=start.weekday())
        return start, start + timedelta(days=7), mode
    if mode == "month":
        start = start.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        return start, end, mode
    raise ValueError("Invalid view")



def _section(request):
    section = request.GET.get("section", "")
    if section not in ("", "today", "calendar", "tasks", "shopping", "chat", "settings", "wohnungssuche"):
        raise ValueError("Invalid section")
    return section


def _list_query(request, section):
    if section not in ("tasks", "shopping", "wohnungssuche"):
        return {}
    query = request.GET.get("q", "").strip()
    if len(query) > 200 or any(ord(char) < 32 for char in query):
        raise ValueError("Invalid list query")
    result = {"q": query} if query else {}
    if section in ("tasks", "shopping") and "responsibility" in request.GET:
        role = request.GET["responsibility"]
        if role not in ("mine", "unassigned"):
            raise ValueError("Invalid responsibility")
        result["responsibility"] = role
    return result


def _navigation(start, mode, section="", query=None):
    params = {"view": mode, "from": start.isoformat()}
    if section:
        params["section"] = section
    if query and section in ("tasks", "shopping", "wohnungssuche"):
        params.update(query)
    return urlencode(params)


def _dashboard_url(household_id, start, mode, section="", query=None):
    return reverse("dashboard", kwargs={"household_id": household_id}) + "?" + _navigation(start, mode, section, query)


def _forms(start, member=None):
    return {"event": EventForm(auto_id="id_event_%s", inclusive_dates=True,
                               initial={"start": start, "end": None}, appearance_member=member),
            "task": TaskForm(auto_id="id_task_%s", appearance_member=member),
            "shopping": ShoppingForm(auto_id="id_shopping_%s", appearance_member=member)}


DONE_SHOPPING_SHOWN = 30


def _shopping_rows(member, search, role, section):
    """Open and completed items, each with one extra row when more exist."""
    items = visible(ShoppingItem, member).filter(title__icontains=search).select_related("owner", "assignee__user")
    if role:
        items = by_responsibility(items, member, role)
    waiting = items.filter(done=False)
    if section == "today":
        waiting = waiting.order_by("-important", "created_at", "id")
    # Completion sets reminder_since: newest first, older ones stay searchable.
    done = items.filter(done=True).order_by(F("reminder_since").desc(nulls_last=True), "-created_at", "id")
    return list(waiting[:201]), list(done[:(200 if search else DONE_SHOPPING_SHOWN) + 1])


def _context(member, start, end, forms=None, mode="week", section="", create="", query=None):
    query = query or {}
    search, role = query.get("q", ""), query.get("responsibility")
    invalid = []
    events = calendar(member, start, end, invalid_events=invalid)[:201] if section in ("", "today", "calendar") else []
    deadlines = (list(task_deadlines(member, start, end)[:201])
                 if section in ("", "today", "calendar") else [])
    by_due = {}
    for task in deadlines[:200]:
        by_due.setdefault(task.due, []).append(task)
    days = [(day, [e for e in events[:200] if e.start <= day < e.end],
             by_due.get(day, []))
            for day in (start + timedelta(days=i) for i in range((end-start).days))]
    # Only visible timed intervals; overlaps are hints, not person conflicts.
    timed = [e for e in events[:200] if not e.all_day]
    overlaps = set()
    for i, first in enumerate(timed):
        for second in timed[i+1:]:
            if first.start_at < second.end_at and second.start_at < first.end_at:
                overlaps.update((first.id, second.id))
    previous = ((start - timedelta(days=1)).replace(day=1) if mode == "month"
                else start - (end-start))
    tasks = []
    if section in ("", "today", "tasks"):
        rows = ordered_tasks(member).filter(title__icontains=search).select_related("assignee__user")
        if role:
            rows = by_responsibility(rows, member, role)
        if section == "today":
            # Rank before slicing: a late backlog must not bury an important deadline.
            priority = Case(When(important=True, due__lte=start, then=Value(0)),
                            When(due__lte=start, then=Value(1)),
                            When(important=True, then=Value(2)), default=Value(3))
            rows = rows.order_by("done", priority, F("due").asc(nulls_last=True), "created_at", "id")
        tasks = list(rows[:201])
    shopping, bought = [], []
    if section in ("", "today", "shopping"):
        shopping, bought = _shopping_rows(member, search, role, section)
    bought_limit = 200 if search else DONE_SHOPPING_SHOWN
    today = timezone.localdate()
    calendar_focus = today if section == "calendar" and start <= today < end else start
    return {"household": member.household, "member_id": member.pk, "start": start, "end": end,
            "notification_member": member, "push_host": settings.ALLOWED_HOSTS[0],
            "chat_unread": 0 if section == "chat" else chat_unread_count(member),
            "previous": previous, "next": end, "last": end - timedelta(days=1), "days": days,
            "mode": mode, "heading": {"day":"Unser Tag","week":"Unsere Woche","month":"Unser Monat"}[mode],
            "nav_query": _navigation(start, mode, section, query), "list_query": search,
            "task_role": role, "filter_url": _navigation(start, mode, section, {"q": search} if search else None),
            "task_open_more": len(tasks) > 200 and not tasks[200].done,
            "shopping_open_more": len(shopping) > 200,
            "task_done_more": len(tasks) > 200 and tasks[200].done,
            "shopping_done_more": len(bought) > bought_limit,
            "overlaps": overlaps, "month_padding": range(start.weekday()) if mode == "month" else [],
            "section": section, "today": today, "calendar_focus": calendar_focus, "create": create,
            "open_tasks": [row for row in tasks[:200] if not row.done],
            "done_tasks": [row for row in tasks[:200] if row.done],
            "open_shopping": shopping[:200],
            "done_shopping": bought[:bought_limit],
            "tasks": tasks[:200], "shopping": shopping[:200] + bought[:bought_limit],
            "shopping_suggestions": shopping_suggestions(member) if section in ("", "today", "shopping") else [],
            "truncated": max(len(events), len(deadlines), len(tasks), len(shopping), len(bought)) > 200,
            "invalid_event_count": len(invalid),
            "repairable_events": [e for e in invalid if e.owner_id == member.pk],
            "forms": forms or _forms(calendar_focus if section == "calendar" else today if start <= today < end else start,
                                     member=member)}


@login_required
@require_GET
def home(request):
    memberships = Membership.objects.filter(user=request.user, active=True).select_related("household")
    raw = request.GET.get("briefing_date")
    section = request.GET.get("section", "today")
    if section not in ("today", "calendar", "tasks", "shopping", "chat"):
        return HttpResponse("Ungültige Ansicht", status=400)
    params = {"section": section}
    butler = request.GET.get("butler")
    if section == "chat" and butler in ("1", "voice"):
        params["butler"] = butler
    query = urlencode(params)
    if raw is not None:
        try:
            day = date.fromisoformat(raw)
            if day.isoformat() != raw:
                raise ValueError
        except ValueError:
            return HttpResponse("Ungültiges Briefing-Datum", status=400)
        query = _navigation(day, "day", "today")
    # Only the unambiguous single-household case skips the chooser.
    if request.GET.get("choose") != "1":
        first = list(memberships[:2])
        if len(first) == 1:
            return redirect(reverse("dashboard", args=[first[0].household_id]) + "?" + query)
    return render(request, "planner/home.html", {"memberships": memberships, "household_query": query})


@login_required
@require_GET
def dashboard(request, household_id):
    member = membership(request.user, household_id)
    try:
        start, end, mode = _window(request)
        section = _section(request)
        context = _context(member, start, end, mode=mode, section=section,
                           create=request.GET.get("create", ""), query=_list_query(request, section))
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    if section == "wohnungssuche":
        context.update(search_context(member, context["list_query"], request.GET.get("page")))
    elif section == "chat":
        context.update(chat_section_context(member, request))
    elif section in ("today", "tasks"):
        context["has_housing"] = leads(member).exists()
    context["notice"] = NOTICES.get(request.GET.get("notice"))
    if section == "today" and start == timezone.localdate():
        from .reminders import recent
        context["reminders"] = recent(member, timezone.now())
    return render(request, "planner/dashboard.html", context)


@login_required
@require_POST
def add(request, household_id, kind):
    member = membership(request.user, household_id)
    try:
        start, end, mode = _window(request)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    try:
        section = _section(request)
        query = _list_query(request, section)
    except ValueError:
        return HttpResponse("Ungültige Ansicht", status=400)
    classes = {"event": EventForm, "task": TaskForm, "shopping": ShoppingForm}
    if kind not in classes:
        raise Http404
    options = {"inclusive_dates": request.POST.get("date_semantics") == "inclusive"} if kind == "event" else {}
    form = classes[kind](request.POST, auto_id="id_" + kind + "_%s", appearance_member=member, **options)
    if form.is_valid():
        try:
            item_id = create_entry(member, form)
        except OperationConflict:
            return stale_page(request, member, _dashboard_url(household_id, start, mode, section),
                              "Diese Anfrage wurde bereits mit anderem Inhalt gespeichert.")
        url = _dashboard_url(household_id, start, mode, section)
        if kind == "shopping" and has_open_duplicate(member, item_id, form.cleaned_data["title"]):
            url += "&notice=duplicate"
        return redirect(url)
    forms = _forms(timezone.localdate() if start <= timezone.localdate() < end else start, member=member)
    forms[kind] = form
    try:
        context = _context(member, start, end, forms, mode=mode, section=section, create=kind, query=query)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    return render(request, "planner/dashboard.html", context, status=400)


@login_required
@require_POST
def mark(request, household_id, kind, item_id):
    member = membership(request.user, household_id)
    try:
        start, end, mode = _window(request)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    try:
        section = _section(request)
        query = _list_query(request, section)
    except ValueError:
        return HttpResponse("Ungültige Ansicht", status=400)
    model = {"task": Task, "shopping": ShoppingItem}.get(kind)
    if model is None:
        raise Http404
    form = CompletionForm(request.POST)
    if not form.is_valid():
        return HttpResponse("Ungültige Änderung", status=400)
    try:
        success = completion(member, model, item_id, form.cleaned_data["revision"],
                             form.cleaned_data["done"] == "true")
    except (ValueError, OverflowError):
        return HttpResponse("Ungültige Wiederholungsfrist.", status=400)
    url = _dashboard_url(household_id, start, mode, section, query)
    # Someone else may already have reached the same goal: nothing left to report.
    if not success and not visible(model, member).filter(
            pk=item_id, done=form.cleaned_data["done"] == "true").exists():
        url += "&notice=changed"
    return redirect(url)


def _assignment_members(member):
    return Membership.objects.filter(household_id=member.household_id, active=True,
        user__is_active=True).select_related("user").order_by("user__first_name", "pk")


@login_required
@require_http_methods(["GET", "POST"])
def responsibility(request, household_id, item_id, kind="task"):
    member = membership(request.user, household_id)
    model = {"task": Task, "shopping": ShoppingItem}.get(kind)
    if model is None:
        raise Http404
    try:
        start, _, mode = _window(request)
        section = _section(request)
        query = _list_query(request, section)
        url = _dashboard_url(household_id, start, mode, section, query)
        if request.method == "GET":
            # Read-only page for entries of other members, who alone may edit them.
            row = get_object_or_404(visible(model, member, shared_only=True).select_related("assignee__user"),
                                    pk=item_id, done=False)
            return render(request, "planner/item_responsibility.html", {
                "household": member.household, "member_id": member.pk, "item": row, "kind": kind,
                "nav_query": _navigation(start, mode, section, query), "section": section, "back_url": url,
                "assignment_members": _assignment_members(member)})
        action = request.POST.get("action")
        revision = int(request.POST.get("revision", ""))
        if action == "assign":
            ok = assign_responsibility(member, item_id, revision, int(request.POST.get("assignee", "")), model=model)
        elif action in ("claim", "release"):
            ok = set_responsibility(member, item_id, revision, action == "claim", model=model)
        else:
            raise ValueError
    except (ValueError, OverflowError):
        return HttpResponse("Ungültige Änderung", status=400)
    return redirect(url if ok else url + "&notice=changed")


@login_required
@require_POST
@transaction.atomic
def notification_preferences(request, household_id):
    member = membership(request.user, household_id)
    row = get_object_or_404(Membership.objects.select_for_update(no_key=True),
                           pk=member.pk, active=True, user=request.user)
    categories = ("notify_events", "notify_tasks", "notify_shopping", "notify_chat")
    fields = (*categories, "notify_entry_titles")
    for field in fields:
        setattr(row, field, request.POST.get(field) == "yes")
    row.save(update_fields=fields)
    ChangeNotice.objects.filter(member=row, category__in=[
        field.removeprefix("notify_") for field in categories if not getattr(row, field)]).delete()
    return redirect(reverse("dashboard", args=[household_id]) + "?section=settings&notice=saved")


@login_required
@require_POST
@transaction.atomic
def prepare_event(request, household_id, item_id):
    member = membership(request.user, household_id)
    event = get_object_or_404(Event.objects.select_for_update(), pk=item_id, owner=member,
                              removed=False, frequency="none")
    form = PreparationForm(request.POST)
    if not form.is_valid():
        return HttpResponse("Titel und Vorlauf von 0 bis 365 Tagen erforderlich.", status=400)
    data = form.cleaned_data
    if event.revision != data["revision"]:
        return stale_page(request, member, reverse("event_detail", args=[household_id, item_id]))
    try:
        start, _, mode = _window(request)
        nav = _navigation(start, mode, _section(request))
        create_preparation(member, event, data)
    except OperationConflict:
        return stale_page(request, member, reverse("event_detail", args=[household_id, item_id]),
                          "Diese Anfrage wurde bereits mit anderem Inhalt gespeichert.")
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiges Datum.", status=400)
    return redirect(reverse("event_detail", args=[household_id, item_id]) + "?" + nav)


@login_required
def item_detail(request, household_id, kind, item_id):
    member = membership(request.user, household_id)
    classes = {"task": (Task, TaskForm), "shopping": (ShoppingItem, ShoppingForm)}
    if kind not in classes:
        raise Http404
    model, form_class = classes[kind]
    try:
        start, end, mode = _window(request)
        section = _section(request)
        query = _list_query(request, section)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültige Ansicht", status=400)
    row = get_object_or_404(model, pk=item_id, owner=member)
    nav = _navigation(start, mode, section, query)
    context = {"household": member.household, "member_id": member.pk, "item": row, "kind": kind,
               "nav_query": nav, "section": section, "assignment_members": _assignment_members(member),
               # Finished repetitions are history and keep their date.
               "can_clear_due": row.due is not None and not (
                   kind == "task" and row.done and row.frequency != "none"),
               "back_url": _dashboard_url(household_id, start, mode, section, query)}
    if request.method == "GET":
        context["form"] = form_class(instance=row, appearance_member=member, edit_appearance=True)
        return render(request, "planner/item_detail.html", context)
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    try:
        revision = int(request.POST.get("revision", ""))
        if not 1 <= revision < 2147483647:
            raise ValueError
    except ValueError:
        return HttpResponse("Ungültige Revision", status=400)
    if revision != row.revision:
        return stale_page(request, member, request.get_full_path())
    action = request.POST.get("action", "edit")
    if action == "remove":
        if request.POST.get("confirm") != "yes":
            return HttpResponse("Bestätigung erforderlich", status=400)
        if not remove_item(member, model, item_id, revision):
            return stale_page(request, member, request.get_full_path())
        return redirect(context["back_url"])
    if action != "edit":
        return HttpResponse("Ungültige Aktion", status=400)
    data = request.POST
    if data.get("clear_due") == "1":
        # The button names both, see item_detail.html. Everything else is an ordinary edit.
        data = data.copy()
        data["due"] = data["due_time"] = ""
        if kind == "task" and row.frequency != "none":
            data["frequency"] = "none"
    form = form_class(data, instance=row, appearance_member=member,
                      edit_appearance=request.POST.get("appearance_edit") == "1")
    if not form.is_valid():
        context["form"] = form
        return render(request, "planner/item_detail.html", context, status=400)
    fields = (("title", "visibility", "due", "frequency") if kind == "task"
              else ("title", "visibility", "quantity"))
    fields += tuple(name for name in ("color", "important", "warning_minutes", "reminder", "due", "due_time")
                    if name in form.cleaned_data and name not in fields)
    if not update_item(member, model, item_id, revision,
                       {field: getattr(form.instance, field) for field in fields}):
        return stale_page(request, member, request.get_full_path())
    return redirect(context["back_url"])


def _project(rows, fields):
    rows = list(rows[:51])
    return {"items": [{key: (str(getattr(row, key)) if key == "id" else getattr(row, key))
                       for key in fields} for row in rows[:50]], "truncated": len(rows) > 50}


def _list_projection(rows, fields, include_assignment):
    if include_assignment:
        rows = rows.select_related("assignee__user")
        fields += ("assignment",)
    return _project(rows, fields)


@login_required
@require_GET
def snapshot(request, household_id):
    """Shared-only versioned projection for the authenticated web UI."""
    member = membership(request.user, household_id)
    response = shared_snapshot(request, member, offline_editing=True)
    if response.status_code == 200:
        response["X-Familiengewebe-Offline-Binding"] = offline_binding(request)
    return response


def _daily_plan(member, start, end, events, projection, *, shared_only):
    """Read-only day view from the same authorized sources, without copied state."""
    result = {}
    groups = (
        ("tasks", ordered_tasks(member, shared_only=shared_only).filter(done=False),
         ("id", "title", "due", "frequency", "visibility", "revision", "done")),
        ("shopping", visible(ShoppingItem, member, shared_only=shared_only).filter(done=False),
         ("id", "title", "quantity", "visibility", "revision", "done")),
    )
    for key, query, fields in groups:
        rows = list(query[:51])
        section = _project(rows, fields)
        for item, row in zip(section["items"], rows, strict=False):
            item["owned"] = row.owner_id == member.pk
            item.update(task_context(row, member))
            if key == "tasks":
                item["due_state"] = ("undated" if row.due is None else
                                     "before_day" if row.due < start else
                                     "on_day" if row.due == start else "later")
        result[key] = section
    from itertools import islice
    due = list(islice(reply_deadlines(member, start, shared_only=shared_only, overdue=True), 51))
    result["reply_deadlines"] = {
        "items": [{"event_id": str(row.pk), "title": row.title, "visibility": row.visibility,
                   "due": row.info.reply_due, "due_state": "before_day" if row.info.reply_due < start else "on_day"}
                  for row in due[:50]],
        "truncated": len(due) > 50,
    }
    # A missing or truncated calendar cannot prove even a gap in its visible
    # timed entries. All-day entries and other people's private events do not
    # imply personal availability. Compare UTC instants across DST boundaries.
    gaps = overlaps = None
    if not projection["truncated"]:
        first = local_instant(start, time.min, HOUSEHOLD_ZONE)
        last = local_instant(end, time.min, HOUSEHOLD_ZONE)
        # An open end ("Ende offen") occupies the rest of the window for gaps,
        # but is never reported as a collision with what follows.
        intervals = sorted((max(first, event.start_at),
                            last if getattr(event, "open_end", False) else min(last, event.end_at),
                            min(last, event.end_at))
                           for event in events if not event.all_day
                           and event.start_at < last and (event.end_at > first or getattr(event, "open_end", False)))
        gaps = []
        overlaps = []
        cursor = known = first
        for begin, finish, known_finish in intervals:
            if begin > cursor:
                gaps.append({"start_at": cursor, "end_at": begin})
            elif begin < known:
                # Union of actual collisions, including nested and triple bookings.
                until = min(known_finish, known)
                if overlaps and overlaps[-1]["end_at"] >= begin:
                    overlaps[-1]["end_at"] = max(overlaps[-1]["end_at"], until)
                else:
                    overlaps.append({"start_at": begin, "end_at": until})
            cursor = max(cursor, finish)
            known = max(known, known_finish)
        if cursor < last:
            gaps.append({"start_at": cursor, "end_at": last})
    result["unoccupied_timed_intervals"] = gaps
    result["overlapping_timed_intervals"] = overlaps
    return result


def shared_snapshot(request, member, *, offline_editing=False, own_private_tasks=False, own_private_events=False, calendar_only=False, query="", include_task_deadlines=False, include_day_plan=False, include_assignment=False, omit_housing=False):
    """Shared projection with separately authorized, opt-in personal categories."""
    try:
        start, end = _window(request, snapshot=True)
        invalid = []
        events = calendar(member, start, end, shared_only=not own_private_events, invalid_events=invalid)
    except (ValueError, OverflowError):
        return JsonResponse({"error": "invalid_range"}, status=400)
    # An open end is shown as a point in time; the technical minute is never projected.
    events = [replace(e, end_at=e.start_at) if e.open_end else e for e in events]
    event_fields = ("id", "event_id", "title", "start", "end", "start_at", "end_at", "zone", "all_day", "occurrence_date", "revision")
    if own_private_events:
        event_fields += ("visibility",)
    # Explicit read opt-in only; do not extend the existing offline cache
    # or legacy exact projections. Never serialize the member's theme palette.
    appearance_fields = ("appearance",) if not offline_editing and appearance_requested(request) else ()
    event_fields += appearance_fields
    if calendar_only:
        events = [event for event in events if query.casefold() in event.title.casefold()]
    projected = _project(events, event_fields)
    for item, occurrence in zip(projected["items"], events, strict=False):
        if occurrence.open_end:
            item["open_end"] = True
    projected["invalid_count"] = len(invalid)
    projected["truncated"] = projected["truncated"] or bool(invalid)
    if calendar_only:
        result = {"schema_version": 1, "from": start, "to_exclusive": end,
                  "display_zone": "Europe/Berlin", "events": projected}
        if include_day_plan:
            result.update(_daily_plan(member, start, end, events, projected,
                                      shared_only=not own_private_events))
        elif include_task_deadlines:
            rows = list(task_deadlines(member, start, end,
                        shared_only=not own_private_events, query=query)[:51])
            result["task_deadlines"] = {
                "items": [{"id": str(row.pk), "title": row.title, "due": row.due,
                           "visibility": row.visibility, "owned": row.owner_id == member.pk,
                           "done": row.done, "revision": row.revision,
                           **({"appearance": row.appearance} if appearance_fields else {})} for row in rows[:50]],
                "truncated": len(rows) > 50,
            }
        if appearance_fields:
            attach_plan_list_appearance(result, member, shared_only=not own_private_events)
        return JsonResponse(result)
    tasks = ordered_tasks(member, shared_only=not own_private_tasks).filter(done=False)
    if omit_housing:
        # Before the cap: many housing entries must not displace the everyday tasks.
        tasks = tasks.exclude(IS_LEAD)
    shopping = visible(ShoppingItem, member, shared_only=True).filter(done=False).select_related("owner")
    response = JsonResponse({"schema_version": 1, "from": start, "to_exclusive": end, "display_zone": "Europe/Berlin",
        "events": projected,
        "tasks": _list_projection(tasks, ("id", "title", "due", "revision") + appearance_fields,
                                  include_assignment and not offline_editing),
        "shopping": _list_projection(shopping, ("id", "title", "quantity", "revision") + appearance_fields,
                                     include_assignment and not offline_editing)})
    if offline_editing:
        # Web-only capability hint, without changing the exact shared JSON contract.
        response["X-Familiengewebe-Offline-Editable"] = ",".join(sorted({
            event.event_id for event in events[:50] if event.owner_id == member.pk}))
    return response


def schedule_text(item):
    """Full, honest duration of an event or occurrence: multi-day ends shown, open ends never invented."""
    from django.utils.formats import date_format
    if item.start_at is None:
        last = item.end - timedelta(days=1)
        text = date_format(item.start, "D, j. F Y")
        if last > item.start:
            text += " – " + date_format(last, "D, j. F Y")
        return text + " (ganztägig)"
    begin = item.start_at.astimezone(HOUSEHOLD_ZONE)
    text = date_format(begin, "D, j. F Y, H:i")
    if getattr(item, "open_end", False):
        return date_format(begin, "D, j. F Y") + ", ab " + date_format(begin, "H:i") + " (Ende offen)"
    finish = item.end_at.astimezone(HOUSEHOLD_ZONE)
    return text + " – " + date_format(finish, "H:i" if finish.date() == begin.date() else "D, j. F Y, H:i")


@login_required
def event_detail(request, household_id, item_id):
    member = membership(request.user, household_id)
    try:
        start, end, mode = _window(request)
    except (ValueError, OverflowError):
        return HttpResponse("Ungültiger Zeitraum", status=400)
    try:
        section = _section(request)
    except ValueError:
        return HttpResponse("Ungültige Ansicht", status=400)
    nav = _navigation(start, mode, section)
    row = get_object_or_404(Event.objects.select_related("owner"), pk=item_id, removed=False)
    if row.owner_id != member.pk:
        # Household members read a shared event with its shared documents; nothing else.
        if request.method != "GET" or not can_view_event(member, row):
            raise Http404
        series = _series_context(request, row)
        if series["invalid_series"]:
            raise Http404
        occurrences = [(schedule_text(o), o.title) for o in series["occurrences"]] if row.frequency != "none" else []
        return render(request, "planner/event_view.html", {"household": member.household, "event": row,
                      "nav_query": nav, **series, "occurrences": occurrences, "schedule": schedule_text(row),
                      **event_context(member, row)})
    if request.method == "GET":
        return _event_detail_page(request, member, row, nav)
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])
    try:
        revision = int(request.POST.get("revision", ""))
        if not 1 <= revision < 2147483647:
            raise ValueError
    except ValueError:
        return HttpResponse("Ungültige Revision", status=400)
    if revision != row.revision:
        return stale_page(request, member, request.get_full_path())
    action = request.POST.get("action")
    changes = _event_detail_changes(request, member, row, nav, action)
    if isinstance(changes, HttpResponse):
        return changes
    if not update_event(member, item_id, revision, changes):
        return stale_page(request, member, request.get_full_path())
    if action == "remove":
        return redirect(_dashboard_url(household_id, start, mode, section))
    return redirect(reverse("event_detail", kwargs={"household_id": household_id, "item_id": item_id})
                    + "?" + nav + _series_position(request))


# Days per page in the occurrence list of a series without end.
SERIES_PAGE = {"daily": 14, "weekly": 84, "monthly": 366, "yearly": 3653}


def _series_from(request, name="series_from"):
    try:
        return date.fromisoformat(request.GET.get(name, ""))
    except ValueError:
        return None


def _series_position(request):
    """Stay on the same page of an endless series after changing one occurrence."""
    chosen = _series_from(request)
    return f"&series_from={chosen.isoformat()}" if chosen else ""


def _series_context(request, row):
    """Occurrences for display. Finite series are listed completely, endless ones page by page."""
    context = {"occurrences": [], "skipped": row.cancelled_dates, "invalid_series": False}
    try:
        if row.repeat_count is not None:
            return {**context, "occurrences": list(expand(row))}
        span = timedelta(days=SERIES_PAGE[row.frequency])
        earliest = row.series_start or row.start
        # Without a chosen page, begin with the calendar period the user came from.
        chosen = _series_from(request) or _series_from(request, "from") or timezone.localdate()
        start = min(max(chosen, earliest), SERIES_HORIZON - span)
        end = start + span
        return {**context, "occurrences": list(expand(row, start, end)),
                "skipped": [day for day in row.cancelled_dates if start.isoformat() <= day < end.isoformat()],
                "series_page": {"start": start, "last": end - timedelta(days=1),
                                "previous": max(start - span, earliest) if start > earliest else None,
                                "next": end if end < SERIES_HORIZON else None}}
    except (ValueError, OverflowError):
        return {**context, "invalid_series": True}


def _event_heading(row, invalid):
    """What the owner reads before editing; an invalid stored event has no honest date."""
    return {"invalid_event": invalid, "schedule": "" if invalid else schedule_text(row)}


def _event_detail_page(request, member, row, nav):
    invalid = False
    selected = request.GET.get("occurrence_date")
    selected_form = None
    try:
        form = EventForm(instance=row, inclusive_dates=True, appearance_member=member, edit_appearance=True)
    except (ValueError, OverflowError):
        form = None
        invalid = True
    series = _series_context(request, row)
    if selected is not None:
        try:
            selected_form = occurrence_form(row, selected, inclusive_dates=True)
        except (ValueError, OverflowError):
            return HttpResponse("Ungültiges Serienvorkommen", status=400)
    return render(request, "planner/event.html", {"household": member.household, "event": row, "nav_query": nav,
                  "form": form, **series, **_event_heading(row, invalid or series["invalid_series"]),
                  "preparation": PreparationForm(auto_id="prep_%s", initial={"revision": row.revision}),
                  "linked": row.preparations.filter(owner=member, done=False),
                  "selected_occurrence": selected, "occurrence_form": selected_form,
                  "import_status": request.GET.get("import", ""), **event_context(member, row)})


def _event_detail_changes(request, member, row, nav, action):
    """Validated changes for one POSTed action, or an error response."""
    if action == "remove":
        if request.POST.get("confirm") != "yes":
            return HttpResponse("Bestätigung erforderlich", status=400)
        return {"removed": True}
    inclusive = request.POST.get("date_semantics") == "inclusive"
    if action in ("cancel", "restore", "reset_occurrence"):
        try:
            return occurrence_changes(row, action, request.POST.get("occurrence_date"))
        except SeriesLimit as error:
            return HttpResponse(str(error), status=400)
        except (ValueError, OverflowError):
            return HttpResponse("Ungültiges Serienvorkommen", status=400)
    if action == "edit_occurrence":
        selected = request.POST.get("occurrence_date")
        try:
            selected_form = occurrence_form(row, selected, request.POST, inclusive_dates=inclusive)
            if not selected_form.is_valid():
                return render(request, "planner/event.html", {"household": member.household,
                    "event": row, "nav_query": nav,
                    "form": EventForm(instance=row, inclusive_dates=True, appearance_member=member,
                                      edit_appearance=True),
                    **_series_context(request, row), "selected_occurrence": selected,
                    "occurrence_form": selected_form, **_event_heading(row, False)}, status=400)
            return occurrence_form_changes(row, selected, selected_form)
        except SeriesLimit as error:
            return HttpResponse(str(error), status=400)
        except (ValueError, OverflowError):
            return HttpResponse("Ungültiges Serienvorkommen", status=400)
    if action == "edit":
        form = EventForm(request.POST, instance=row, inclusive_dates=inclusive,
                         appearance_member=member, edit_appearance=request.POST.get("appearance_edit") == "1")
        if not form.is_valid():
            # ModelForm mutates its instance; render occurrence list from persisted row.
            persisted = get_object_or_404(Event, pk=row.pk, owner=member, removed=False)
            series = _series_context(request, persisted)
            return render(request, "planner/event.html", {"household": member.household,
                "event": persisted, "nav_query": nav, "form": form, **series,
                **_event_heading(persisted, series["invalid_series"])}, status=400)
        return event_form_changes(form)
    return HttpResponse("Ungültige Aktion", status=400)


@login_required
@require_GET
def calendar_export(request, household_id):
    member = membership(request.user, household_id)
    try:
        raw = request.GET.get("from", timezone.localdate().isoformat())
        start = date.fromisoformat(raw)
        if start.isoformat() != raw:
            raise ValueError("Invalid date")
        days = request.GET.get("days", "31")
        if days not in ("1", "7", "31", "366"):
            raise ValueError("Invalid range")
        scope = request.GET.get("scope", "shared")
        if scope not in ("shared", "visible"):
            raise ValueError("Invalid scope")
        end = start + timedelta(days=int(days))
        invalid = []
        events = calendar(member, start, end, shared_only=scope == "shared", invalid_events=invalid)
        if invalid:
            return HttpResponse("Kalenderexport unvollständig: ungültige Termine bitte zuerst korrigieren oder entfernen.",
                                status=409)
        payload = serialize_calendar(events)
    except (ValueError, OverflowError):
        return HttpResponse("Kalenderexport nicht möglich: Zeitraum oder Umfang ungültig.", status=400)
    response = HttpResponse(payload, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="familiengewebe.ics"'
    return response
