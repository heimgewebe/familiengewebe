"""Evaluate live, authorized entries at delivery time. No future jobs or private payloads."""
from datetime import time, timedelta, timezone

from itertools import islice

from django.db import transaction
from django.db.models import Q

from .calendar_core import HOUSEHOLD_ZONE, expand, local_instant, next_occurrence
from .models import Event, Membership, ShoppingItem, Task
from .services import visible


def alarms(target, minutes):
    # Days mean local calendar days. Minute offsets are elapsed time, even across DST.
    if minutes:
        yield target - timedelta(minutes=minutes)
        return
    yield target - timedelta(hours=1)
    local = target.astimezone(HOUSEHOLD_ZONE)
    for days in (1, 3):
        try:
            yield local_instant(local.date() - timedelta(days=days), local.time(), HOUSEHOLD_ZONE)
        except ValueError:
            # One nonexistent or ambiguous wall time must not suppress other alarms.
            continue


def targets(row, start, end):
    if isinstance(row, Event):
        if hasattr(row, "info") and row.info.reply == "no":
            return
        occurrences = list(expand(row, start, end))
        for occurrence in occurrences:
            yield occurrence.start_at or local_instant(occurrence.start, time(9), HOUSEHOLD_ZONE), "Termin", occurrence.title
        if (hasattr(row, "info") and row.info.reply == "open" and row.info.reply_due
                and start <= row.info.reply_due < end and next_occurrence(row, start)):
            yield local_instant(row.info.reply_due, time(9), HOUSEHOLD_ZONE), "Antwort", row.title
    else:
        yield local_instant(row.due, row.due_time or time(9), HOUSEHOLD_ZONE), (
            "Aufgabe" if isinstance(row, Task) else "Einkauf"), row.title


def matching(member, categories, after, now):
    start = after.astimezone(HOUSEHOLD_ZONE).date()
    # Custom warnings are bounded at seven days. Include foreign calendar dates.
    end = now.astimezone(HOUSEHOLD_ZONE).date() + timedelta(days=9)
    for model, category in ((Event, "events"), (Task, "tasks"), (ShoppingItem, "shopping")):
        if category not in categories:
            continue
        rows = visible(model, member).filter(reminder="auto", owner__active=True,
                                             owner__user__is_active=True).select_related("owner")
        if model is Event:
            rows = rows.filter(Q(series_start__lt=end + timedelta(days=2)) |
                               Q(series_start__isnull=True) | Q(info__reply_due__lt=end),
                               Q(series_end__isnull=True) | Q(series_end__gte=start - timedelta(days=2)),
                               removed=False).select_related("info")
        else:
            rows = rows.filter(done=False, due__gte=start, due__lt=end)
        for row in rows.iterator():
            since = max(after, row.created_at, row.reminder_since or row.created_at)
            try:
                for target, label, title in targets(row, start, end):
                    if target > now and any(since < alarm <= now for alarm in alarms(target, row.warning_minutes)):
                        yield label, title, target
            except (ValueError, OverflowError):
                continue


def due(member, categories, after, now):
    return next(matching(member, categories, after, now), None) is not None


def recent(member, now):
    """Explain a generic push only after login, with current visibility and state."""
    after = now - timedelta(hours=4)
    if not member.reminded_through or member.reminded_through <= after:
        return []
    categories = [k for k in ("events", "tasks", "shopping") if getattr(member, "notify_" + k)]
    return list(islice(matching(member, categories, after, now), 20))


@transaction.atomic
def claim(member_id, now):
    """One generic alert per recipient/tick. Never replay a possibly sent alert."""
    member = Membership.objects.select_for_update(of=("self",)).filter(
        pk=member_id, active=True, user__is_active=True).first()
    if not member:
        return False
    now = now.astimezone(timezone.utc)
    after = now - timedelta(minutes=2)
    if member.reminded_through:
        after = max(after, member.reminded_through)
    categories = [k for k in ("events", "tasks", "shopping") if getattr(member, "notify_" + k)]
    if after >= now or not due(member, categories, after, now):
        return False
    # Commit before the external POST. A transport failure can lose this tick,
    # but a restart or ambiguous timeout cannot trigger a duplicate push.
    member.reminded_through = now
    member.save(update_fields=["reminded_through"])
    return True
