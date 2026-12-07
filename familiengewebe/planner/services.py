"""Deterministic access and write rules; independent of UI and model providers."""
import hashlib
import json
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q, F
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from django.http import Http404
from .models import Membership, Event, Task, ShoppingItem, Owned, CreationReceipt
from .calendar_core import expand, MAX_CANDIDATES, series_end_date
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


def calendar(member, start, end, *, shared_only=False, invalid_events=None):
    # Local dates in foreign zones may differ from the display date by two days.
    candidates = visible(Event, member, shared_only=shared_only).filter(
        removed=False, start__lt=end + timedelta(days=2),
        series_end__gte=start - timedelta(days=2))
    rows = list(candidates[:MAX_CANDIDATES + 1])
    if len(rows) > MAX_CANDIDATES:
        raise ValueError("Zu viele Kalenderreihen für diese Abfrage.")
    occurrences = []
    for event in rows:
        try:
            # Expansion is a generator: do not expose a partial invalid series.
            expanded = list(expand(event, start, end))
        except (ValueError, OverflowError):
            if invalid_events is None:
                raise
            invalid_events.append(event)
            continue
        occurrences.extend(expanded)
    return sorted(occurrences, key=lambda o: (o.start, not o.all_day,
                    o.start_at.isoformat() if o.start_at else "", o.id))


class OperationConflict(Exception):
    """Same operation identity was submitted with a different validated payload."""


@transaction.atomic
def create_entry(member, form):
    row = form.save(commit=False)
    row.owner = member
    row.full_clean()
    fields = {
        Event: ("start", "end", "start_at", "end_at", "zone", "frequency", "repeat_count", "cancelled_dates"),
        Task: ("due", "done"),
        ShoppingItem: ("quantity", "done"),
    }[type(row)]
    kind = {Event: "event", Task: "task", ShoppingItem: "shopping"}[type(row)]
    payload = {key: getattr(row, key) for key in ("title", "visibility", *fields)}
    canonical = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    receipt, created = CreationReceipt.objects.get_or_create(
        member=member, operation_id=form.cleaned_data["operation_id"],
        defaults={"kind": kind, "payload_digest": digest, "item_id": row.pk})
    if not created:
        if receipt.kind != kind or receipt.payload_digest != digest:
            raise OperationConflict
        return receipt.item_id
    # A failed insert rolls back the receipt too. A concurrent duplicate waits
    # on the unique key and observes the committed result, never a partial one.
    row.save(force_insert=True)
    return row.pk


def completion(member, model, item_id, revision, done, *, shared_only=False):
    if model not in (Task, ShoppingItem) or type(done) is not bool or revision < 1:
        raise ValueError("Invalid completion")
    rows = visible(model, member, shared_only=shared_only).filter(id=item_id)
    # Keep revision on the outer UPDATE target. A joined Django update can
    # place it inside a snapshot-based PK subquery; PostgreSQL may then
    # update a row after a concurrent commit without rechecking the version.
    target = model.objects.filter(pk=item_id, revision=revision, pk__in=rows.values("pk"))
    if shared_only:
        target = target.filter(visibility=Owned.Visibility.SHARED)
    if target.update(done=done, revision=F("revision") + 1):
        return True
    if not rows.exists():
        raise Http404
    return False


def event_form_changes(form):
    return {key: getattr(form.instance, key) for key in
            ("title", "visibility", "start", "end", "start_at", "end_at",
             "zone", "frequency", "repeat_count", "cancelled_dates")}


def occurrence_changes(row, action, day):
    if row.frequency == "none":
        raise ValueError("Not a series")
    if action == "cancel" and day in {o.occurrence_date for o in expand(row)}:
        return {"cancelled_dates": sorted(set(row.cancelled_dates) | {day})}
    if action == "restore" and day in row.cancelled_dates:
        return {"cancelled_dates": sorted(set(row.cancelled_dates) - {day})}
    raise ValueError("Invalid occurrence")


def update_event(member, item_id, revision, changes, *, shared_only=False):
    """Only the owner edits definitions; all edits check the target revision."""
    if not 1 <= revision < 2147483647:
        raise ValueError("Invalid revision")
    if set(changes) - {"title", "visibility", "start", "end", "start_at", "end_at",
                       "zone", "frequency", "repeat_count", "cancelled_dates", "removed"}:
        raise ValueError("Invalid event change")
    rows = Event.objects.filter(pk=item_id, owner=member, removed=False)
    if shared_only:
        rows = rows.filter(visibility=Owned.Visibility.SHARED)
    date_fields = {"start", "end", "frequency", "repeat_count"}
    if date_fields & set(changes):
        current = rows.filter(revision=revision).values(*sorted(date_fields)).first()
        if current is None:
            if not rows.exists():
                raise Http404
            return False
        values = {**current, **{k: changes[k] for k in date_fields if k in changes}}
        changes = {**changes, "series_end": series_end_date(values["start"], values["end"],
                   values["frequency"], values["repeat_count"])}
    if rows.filter(revision=revision).update(**changes, revision=F("revision") + 1, updated_at=timezone.now()):
        return True
    if not rows.exists():
        raise Http404
    return False

def update_item(member, model, item_id, revision, changes):
    """Edit only one's own list entry; completion remains a shared action."""
    allowed = {Task: {"title", "visibility", "due"},
               ShoppingItem: {"title", "visibility", "quantity"}}
    if model not in allowed or not 1 <= revision < 2147483647:
        raise ValueError("Invalid item change")
    if set(changes) != allowed[model]:
        raise ValueError("Invalid item fields")
    rows = model.objects.filter(pk=item_id, owner=member)
    if rows.filter(revision=revision).update(**changes, revision=F("revision") + 1):
        return True
    if not rows.exists():
        raise Http404
    return False


def remove_item(member, model, item_id, revision):
    """Only the owner may remove a list entry, with a revision precondition."""
    if model not in (Task, ShoppingItem) or not 1 <= revision < 2147483647:
        raise ValueError("Invalid item removal")
    with transaction.atomic():
        row = model.objects.select_for_update().filter(pk=item_id, owner=member).first()
        if row is None:
            raise Http404
        if row.revision != revision:
            return False
        row.delete()
        return True
