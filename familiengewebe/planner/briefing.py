"""Personal daily briefing: derived from the same authorized planner data."""
from datetime import timedelta
from django.utils import timezone
from .models import Task, ShoppingItem
from .services import calendar, task_deadlines, visible


def build_briefing(member, period, *, today=None):
    """Only numeric summaries leave the planner via the notification channel."""
    if period not in ("morning", "evening"):
        raise ValueError("Invalid briefing period")
    today = today or timezone.localdate()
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
    if invalid:
        lines.append("Kalenderübersicht unvollständig (ungültige Terminreihe).")
    lines.append("Persönliche Details in Familiengewebe öffnen.")
    return {"title": title, "body": "\n".join(lines), "date": target.isoformat()}
