"""Deterministic access and write rules; independent of UI and model providers."""
from django.db.models import Q, F
from django.core.exceptions import PermissionDenied
from django.http import Http404
from .models import Membership, Event, Task, ShoppingItem, Owned
from .calendar_core import expand, MAX_CANDIDATES
from datetime import timedelta


def membership(user, household_id):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    try:
        return Membership.objects.select_related("household").get(
            user=user, household_id=household_id, active=True)
    except Membership.DoesNotExist:
        raise Http404 from None


def visible(model, member, *, shared_only=False):
    rows = model.objects.filter(owner__household=member.household)
    allowed = Q(visibility=Owned.Visibility.SHARED)
    if not shared_only:
        allowed |= Q(owner=member, visibility=Owned.Visibility.PRIVATE)
    return rows.filter(allowed)


def calendar(member, start, end, *, shared_only=False):
    # Local dates in foreign zones may differ from the display date by two days.
    candidates = visible(Event, member, shared_only=shared_only).filter(
        removed=False, start__lt=end + timedelta(days=2)).filter(
        ~Q(frequency="none") | Q(end__gte=start - timedelta(days=2)))
    rows = list(candidates[:MAX_CANDIDATES + 1])
    if len(rows) > MAX_CANDIDATES:
        raise ValueError("Zu viele Kalenderreihen für diese Abfrage.")
    occurrences = [o for event in rows for o in expand(event, start, end)]
    return sorted(occurrences, key=lambda o: (o.start, not o.all_day,
                    o.start_at.isoformat() if o.start_at else "", o.id))


def create_entry(member, form):
    row = form.save(commit=False)
    row.owner = member
    row.full_clean()
    row.save()
    return row


def completion(member, model, item_id, revision, done):
    if model not in (Task, ShoppingItem) or type(done) is not bool or revision < 1:
        raise ValueError("Invalid completion")
    rows = visible(model, member).filter(id=item_id)
    # Keep revision on the outer UPDATE target. A joined Django update can
    # place it inside a snapshot-based PK subquery; PostgreSQL may then
    # update a row after a concurrent commit without rechecking the version.
    target = model.objects.filter(pk=item_id, revision=revision, pk__in=rows.values("pk"))
    if target.update(done=done, revision=F("revision") + 1):
        return True
    if not rows.exists():
        raise Http404
    return False


def update_event(member, item_id, revision, changes):
    """Only the owner edits definitions; all edits check the target revision."""
    if not 1 <= revision < 2147483647:
        raise ValueError("Invalid revision")
    if set(changes) - {"title", "visibility", "start", "end", "start_at", "end_at",
                       "zone", "frequency", "repeat_count", "cancelled_dates", "removed"}:
        raise ValueError("Invalid event change")
    rows = Event.objects.filter(pk=item_id, owner=member, removed=False)
    if rows.filter(revision=revision).update(**changes, revision=F("revision") + 1):
        return True
    if not rows.exists():
        raise Http404
    return False
