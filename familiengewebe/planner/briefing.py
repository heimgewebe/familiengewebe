"""Personal daily briefing: derived from the same authorized planner data."""
from datetime import datetime, time, timedelta
from .appearance import MAX_WARNING_MINUTES
from .calendar_core import HOUSEHOLD_ZONE, MAX_CANDIDATES, local_instant
from django.utils import timezone
from .models import Task, ShoppingItem
from .services import calendar, reply_deadlines, task_deadlines, visible


def important_attention(member, *, now, until, next_briefing=None):
    """Count authorized open entries whose warning begins before a horizon.

    No titles, colors, theme names, member identifiers or new scheduler state
    leave the planner. A timed appointment that has begun is no longer due.
    """
    day = now.astimezone(HOUSEHOLD_ZONE).date()
    horizon = (until + timedelta(minutes=MAX_WARNING_MINUTES)).astimezone(HOUSEHOLD_ZONE).date() + timedelta(days=1)
    invalid = []
    incomplete = False
    try:
        events = calendar(member, day, horizon, invalid_events=invalid, important_only=True)
    except (ValueError, OverflowError):
        events = []
        incomplete = True
    tasks = visible(Task, member).filter(important=True, done=False, due__isnull=False)
    upcoming = list(tasks.filter(due__gte=day, due__lt=horizon).select_related("owner")[:MAX_CANDIDATES+1])
    incomplete = incomplete or bool(invalid) or len(upcoming) > MAX_CANDIDATES

    result = {"events": 0, "tasks": 0,
              "overdue": tasks.filter(due__lt=day).count(), "incomplete": incomplete}
    if next_briefing is not None:
        result["soon"] = {"events": 0, "tasks": 0}
    for kind, entries in (("events", events), ("tasks", upcoming[:MAX_CANDIDATES])):
        for entry in entries:
            a = entry.appearance
            if not a["important"] or a["done"] or not a["attention_at"]:
                continue
            at = datetime.fromisoformat(a["attention_at"])
            begins = at - timedelta(minutes=a["warning_minutes"])
            if now < at and begins <= until:
                result[kind] += 1
                if next_briefing is not None and begins <= next_briefing:
                    result["soon"][kind] += 1
    return result


def build_briefing(member, period, *, today=None, now=None):
    """Only numeric summaries leave the planner via the notification channel."""
    if period not in ("morning", "evening"):
        raise ValueError("Invalid briefing period")
    if now is None:
        now = timezone.now() if today is None else local_instant(
            today, time(6 if period == "morning" else 20), HOUSEHOLD_ZONE)
    today = today or now.astimezone(HOUSEHOLD_ZONE).date()
    target = today if period == "morning" else today + timedelta(days=1)
    invalid = []
    events = calendar(member, target, target + timedelta(days=1),
                      invalid_events=invalid)
    tasks = visible(Task, member)
    open_tasks = tasks.filter(done=False)
    due = task_deadlines(member, target, target + timedelta(days=1)).count()
    overdue = open_tasks.filter(due__lt=today).count()
    shopping = visible(ShoppingItem, member).filter(done=False).count()
    if period == "morning":
        title = "Familiengewebe: Morgenbriefing"
        lines = [
            f"Heute ({target:%d.%m.}): {len(events)} Termine, {due} offene Fristen.",
            f"Überfällig: {overdue}; ohne Frist: {open_tasks.filter(due__isnull=True).count()}.",
            f"Offene Einkaufsartikel: {shopping}.",
        ]
    else:
        title = "Familiengewebe: Abendbriefing"
        lines = [
            f"Heute fällige Aufgaben: {tasks.filter(due=today, done=True).count()} erledigt, "
            f"{open_tasks.filter(due=today).count()} noch offen.",
            f"Morgen ({target:%d.%m.}): {len(events)} Termine, {due} offene Fristen.",
            f"Überfällig: {overdue}; offene Einkaufsartikel: {shopping}.",
        ]
    replies = late = 0
    for event in reply_deadlines(member, target, overdue=True):
        replies += 1
        if event.info.reply_due < today:
            late += 1
    if replies:
        lines.append(f"Offene Rückmeldungen bis {target:%d.%m.}: {replies}.")
        if late:
            lines.append(f"Davon bereits überfällig: {late}.")
    unclaimed = open_tasks.filter(visibility="shared", assignee__isnull=True, due__lte=target).count()
    if unclaimed:
        lines.append(f"Gemeinsame Aufgaben bis {target:%d.%m.} ohne Zusage: {unclaimed}.")
    if invalid:
        lines.append("Kalenderübersicht unvollständig (ungültige Terminreihe).")
    next_time = local_instant(today if period == "morning" else today + timedelta(days=1),
                              time(20 if period == "morning" else 6), HOUSEHOLD_ZONE)
    attention = important_attention(member, now=now, until=now + timedelta(hours=24),
                                    next_briefing=next_time)
    if attention["events"] or attention["tasks"] or attention["overdue"]:
        prefix = "Wichtig (mindestens)" if attention["incomplete"] else "Wichtig"
        lines.append(f"{prefix}: Vorwarnfenster jetzt oder binnen 24 Stunden – "
                     f"{attention['events']} Termine, {attention['tasks']} Aufgaben; "
                     f"{attention['overdue']} wichtige Aufgaben überfällig.")
    soon = attention["soon"]
    if soon["events"] or soon["tasks"]:
        lines.append(f"Bis zum nächsten Briefing beachten · Termine {soon['events']}, "
                     f"Aufgaben {soon['tasks']}.")
    if attention["incomplete"]:
        lines.append("Übersicht wichtiger Fristen unvollständig.")
    lines.append("Persönliche Details in Familiengewebe öffnen.")
    return {"title": title, "body": "\n".join(lines), "date": target.isoformat()}
