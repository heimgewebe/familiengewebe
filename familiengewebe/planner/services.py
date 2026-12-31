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
from .calendar_core import (expand, find_occurrence, next_occurrence, SeriesLimit, MAX_CANCELLED, MAX_CANDIDATES,
                            MAX_OVERRIDES, series_bounds, occurrence_value, event_zone, next_task_due)
from .appearance import normalize_color, MAX_WARNING_MINUTES
from .changes import enqueue_change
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


def ordered_tasks(member, *, shared_only=False):
    """Dated tasks first, consistently on SQLite and PostgreSQL, before any cap."""
    return visible(Task, member, shared_only=shared_only).select_related("owner").order_by(
        "done", F("due").asc(nulls_last=True), "created_at", "id")


def reply_deadlines(member, day, *, shared_only=False, overdue=False):
    """One response per invitation, even for recurring events. No generated tasks."""
    due = Q(info__reply_due__lte=day) if overdue else Q(info__reply_due=day)
    rows = visible(Event, member, shared_only=shared_only).filter(
        due, Q(series_end__isnull=True) | Q(series_end__gte=day - timedelta(days=2)),
        info__reply="open", removed=False, owner__active=True,
    ).select_related("owner", "info").order_by("-info__reply_due", "pk")
    for event in rows.iterator():
        # Use the calendar's actual exceptions and household-local dates.
        try:
            if next_occurrence(event, day) is not None:
                yield event
        except (ValueError, OverflowError):
            # One malformed series must not suppress the entire briefing.
            continue


def task_deadlines(member, start, end, *, shared_only=False, query=""):
    """Open due dates, projected from the existing task; never create events."""
    return visible(Task, member, shared_only=shared_only).filter(
        done=False, due__gte=start, due__lt=end, title__icontains=query
    ).select_related("owner").order_by("due", "created_at", "id")


def calendar(member, start, end, *, shared_only=False, invalid_events=None, important_only=False):
    # Local dates in foreign zones may differ from the display date by two days.
    candidates = visible(Event, member, shared_only=shared_only).filter(
        Q(series_start__lt=end + timedelta(days=2)) |
        Q(series_start__isnull=True, start__lt=end + timedelta(days=2)),
        Q(series_end__isnull=True) | Q(series_end__gte=start - timedelta(days=2)),
        removed=False).select_related("owner")
    if important_only:
        candidates = candidates.filter(important=True)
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


def by_responsibility(rows, member, role):
    if role not in ("mine", "unassigned"):
        raise ValueError("Invalid responsibility")
    return rows.filter(visibility="shared", assignee=member if role == "mine" else None)


def has_open_duplicate(member, item_id, title):
    """Hint only: another open, visible article of the same name. Never blocks or merges."""
    return visible(ShoppingItem, member).filter(done=False, title__iexact=title).exclude(pk=item_id).exists()


def shopping_suggestions(member, limit=50):
    """Names of recently bought visible articles that are not on the list already."""
    rows = visible(ShoppingItem, member)
    seen = {title.casefold() for title in rows.filter(done=False).values_list("title", flat=True)[:500]}
    result = []
    for title in rows.filter(done=True).order_by("-created_at", "id").values_list("title", flat=True)[:500]:
        if title.casefold() not in seen:
            seen.add(title.casefold())
            result.append(title)
            if len(result) == limit:
                break
    return result


def task_context(row, member):
    """Relative roles only. Never expose a member or parent identifier."""
    role = ("private" if row.visibility == "private" else
            "unassigned" if row.assignee_id is None else
            "mine" if row.assignee_id == member.pk else "other")
    return {"responsibility": role, **(
        {"preparation": row.preparation_for_id is not None} if isinstance(row, Task) else {})}


def create_preparation(member, event, data):
    """Both callers hold the event lock until the receipt is committed."""
    from .forms import TaskForm
    if event.revision != data["revision"]:
        raise OperationConflict
    due = event.start - timedelta(days=data["lead_days"])
    task = TaskForm({"title": data["title"], "operation_id": data["operation_id"],
                     "visibility": event.visibility, "due": due})
    if not task.is_valid():
        raise ValueError("Invalid preparation")
    return create_entry(member, task, preparation=(event, data["lead_days"]))


def creation_digest(row):
    """Stable digest of a validated new entry, as stored in its creation receipt."""
    fields = {
        Event: ("start", "end", "start_at", "end_at", "zone", "frequency", "repeat_count", "cancelled_dates"),
        Task: ("due", "done"),
        ShoppingItem: ("quantity", "done"),
    }[type(row)]
    payload = {key: getattr(row, key) for key in ("title", "visibility", *fields)}
    if isinstance(row, Task) and row.preparation_for_id is not None:
        payload.update(preparation_for=row.preparation_for_id, lead_days=row.lead_days)
    # The ordinary-task digest stays exactly compatible with old receipts.
    if isinstance(row, Task) and row.frequency != "none":
        payload["frequency"] = row.frequency
    if isinstance(row, ShoppingItem) and row.due is not None:
        payload["due"] = row.due
    if getattr(row, "due_time", None) is not None:
        payload["due_time"] = row.due_time
    if getattr(row, "repeat_until", None) is not None:
        payload["repeat_until"] = row.repeat_until
    if row.reminder != "auto":
        payload["reminder"] = row.reminder
    # Preserve pre-0014 operation digests when style fields are absent/default.
    for field, default in (("color", ""), ("important", False), ("warning_minutes", None), ("open_end", False)):
        value = getattr(row, field, default)
        if value != default:
            payload[field] = value
    # Only imported series are created together with changed occurrences.
    if getattr(row, "occurrence_overrides", None):
        payload["occurrence_overrides"] = row.occurrence_overrides
    canonical = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@transaction.atomic
def create_entry(member, form, *, preparation=None):
    row = form.save(commit=False)
    if form.cleaned_data.get("theme") and form.appearance_member_id != member.pk:
        raise PermissionDenied
    row.owner = member
    if preparation is not None:
        event, lead_days = preparation
        if (not isinstance(row, Task) or event.owner_id != member.pk or event.removed
                or event.frequency != "none" or row.visibility != event.visibility
                or not 0 <= lead_days <= 365 or row.due != event.start - timedelta(days=lead_days)):
            raise ValueError("Invalid preparation")
        row.preparation_for, row.lead_days = preparation
    row.full_clean()
    kind = {Event: "event", Task: "task", ShoppingItem: "shopping"}[type(row)]
    digest = creation_digest(row)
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
    enqueue_change(member, type(row), action="added", entry_id=row.pk,
                   is_shared=row.visibility == "shared")
    return row.pk


@transaction.atomic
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
    if model is Task:
        # All clients share this transaction; a replay or stale revision can
        # never generate a second successor. Lock the concrete row only.
        row = rows.select_for_update(of=("self",)).first()
        if row is None:
            raise Http404
        if row.revision != revision:
            return False
        changes = {}
        if done and row.preparation_for_id:
            # Closed preparations never follow future moves, including after undo.
            changes.update(preparation_for=None, lead_days=None)
        successor = None
        undo = None
        if done and not row.done:
            changes["completed_at"] = timezone.now()
            if row.frequency != "none":
                successor = Task(owner=row.owner, title=row.title, visibility=row.visibility,
                                 due=next_task_due(row.due, row.frequency, timezone.localdate()),
                                 frequency=row.frequency, color=row.color,
                                 due_time=row.due_time, reminder=row.reminder,
                                 important=row.important, warning_minutes=row.warning_minutes)
                changes["next_task_id"] = successor.pk
        elif not done and row.done:
            changes["completed_at"] = None
            if row.frequency != "none":
                # Undo only the untouched, still-open direct successor. A
                # later edit, deletion or completion must not be overwritten.
                undo = Task.objects.select_for_update().filter(
                    pk=row.next_task_id, owner_id=row.owner_id, revision=1,
                    visibility=row.visibility, done=False, next_task_id__isnull=True).first()
                if undo is None:
                    return False
                changes["next_task_id"] = None
        if not target.update(done=done, reminder_since=timezone.now(), revision=F("revision") + 1, **changes):
            return False
        if successor is not None:
            successor.save(force_insert=True)
        if undo is not None:
            undo.delete()
        if row.done != done:
            enqueue_change(member, model, action="done" if done else "reopened",
                           entry_id=row.pk, is_shared=row.visibility == "shared")
        return True
    row = rows.select_for_update(of=("self",)).first()
    if row is None:
        raise Http404
    if row.revision != revision or not target.update(done=done, reminder_since=timezone.now(), revision=F("revision") + 1):
        return False
    if row.done != done:
        enqueue_change(member, model, action="done" if done else "reopened",
                           entry_id=row.pk, is_shared=row.visibility == "shared")
    return True


def event_form_changes(form):
    return {key: getattr(form.instance, key) for key in
            ("title", "visibility", "start", "end", "start_at", "end_at",
             "zone", "open_end", "frequency", "repeat_count", "repeat_until", "cancelled_dates",
             *(name for name in sorted(PRESENTATION_FIELDS) if name in form.cleaned_data))}


def occurrence_changes(row, action, day):
    if row.frequency == "none":
        raise ValueError("Not a series")
    if action == "cancel" and find_occurrence(row, day) is not None:
        if len(row.cancelled_dates) >= MAX_CANCELLED:
            raise SeriesLimit(f"Höchstens {MAX_CANCELLED} ausgelassene Termine je Serie. Bitte eine neue Serie beginnen.")
        return {"cancelled_dates": sorted(set(row.cancelled_dates) | {day})}
    if action == "restore" and day in row.cancelled_dates:
        return {"cancelled_dates": sorted(set(row.cancelled_dates) - {day})}
    if action == "reset_occurrence" and day in row.occurrence_overrides:
        return {"occurrence_overrides": {k: v for k, v in row.occurrence_overrides.items() if k != day}}
    raise ValueError("Invalid occurrence")


def occurrence_form(row, day, data=None, *, inclusive_dates=False):
    """Reuse the ordinary single-event form, never store a separate event."""
    from django.forms import HiddenInput
    from .forms import EventForm
    concrete = occurrence_value(row, day)
    instance = Event(pk=row.pk, owner_id=row.owner_id, title=concrete.title,
        visibility=row.visibility, start=concrete.start, end=concrete.end,
        start_at=concrete.start_at, end_at=concrete.end_at, zone=concrete.zone,
        open_end=concrete.open_end, frequency="none", repeat_count=1)
    # This is an edit form, not a new domain identity or creation operation.
    instance._state.adding = False
    form = EventForm(data, instance=instance, inclusive_dates=inclusive_dates,
                     auto_id="id_occurrence_%s")
    for name in ("visibility", "frequency", "series_ends", "repeat_count", "repeat_until"):
        form.fields[name].disabled = True
        form.fields[name].widget = HiddenInput()
    return form


def occurrence_form_changes(row, day, form):
    concrete = form.instance
    if day not in row.occurrence_overrides and len(row.occurrence_overrides) >= MAX_OVERRIDES:
        raise SeriesLimit(f"Höchstens {MAX_OVERRIDES} einzeln geänderte Termine je Serie. Bitte eine neue Serie beginnen.")
    value = {"title": concrete.title, "start": concrete.start.isoformat(),
             "end": concrete.end.isoformat(), "zone": concrete.zone,
             "start_at": concrete.start_at.isoformat() if concrete.start_at else None,
             "end_at": concrete.end_at.isoformat() if concrete.end_at else None}
    if concrete.open_end:
        value["open_end"] = True
    return {"occurrence_overrides": {**row.occurrence_overrides, day: value}}


def _series_end_data(row, fields):
    """Keep the stored end of a series unless the caller chooses another one."""
    if row.frequency == "none" or {"series_ends", "repeat_count", "repeat_until"} & set(fields):
        return {}
    return {"series_ends": row.series_ends, "repeat_count": row.repeat_count, "repeat_until": row.repeat_until}


def event_update_data(row, fields):
    """Partial updates share date/time conversion for series and concrete occurrences."""
    from datetime import date, time
    from django.utils.dateparse import parse_time
    form_data = {key: getattr(row,key) for key in ("title","visibility","start","end","zone","frequency")}
    form_data.update(_series_end_data(row, fields))
    if row.start_at is not None:
        zone = event_zone(row.zone)
        form_data.update(start_time=row.start_at.astimezone(zone).strftime("%H:%M"),
                         end_time=row.end_at.astimezone(zone).strftime("%H:%M"))
        if (getattr(row, "open_end", False) or fields.get("open_end")) and "end_time" not in fields:
            # Keep an unknown end unknown on partial edits.
            form_data.update(open_end="on", end_time="")
    if "start" in fields and "end" not in fields:
        form_data["end"] = date.fromisoformat(fields["start"]) + (row.end-row.start)
    if (fields.get("open_end", form_data.get("open_end")) and "end" in fields
            and str(fields["end"]) != str(fields.get("start", row.start))):
        raise ValueError("Ein offener Termin hat kein separates Enddatum.")
    previous_end_time = form_data.get("end_time")
    form_data.update(fields)
    if "end" not in fields:
        first, last = form_data.get("start_time"), form_data.get("end_time")
        if row.start_at is None and first and last and parse_time(last) != time():
            form_data["end"] -= timedelta(days=1)
        elif row.start_at is not None and not first and not last and previous_end_time != "00:00":
            form_data["end"] += timedelta(days=1)
    if form_data.get("start_time") and not form_data.get("zone"):
        form_data["zone"] = "Europe/Berlin"
    return form_data


PRESENTATION_FIELDS = {"color", "important", "warning_minutes", "reminder"}


def validated_presentation_changes(changes):
    """Style edits share existing owner/revision CAS; no permission expansion."""
    changes = dict(changes)
    if "color" in changes:
        changes["color"] = normalize_color(changes["color"])
    if "important" in changes and type(changes["important"]) is not bool:
        raise ValueError("Invalid importance")
    if changes.get("reminder", "auto") not in ("auto", "off"):
        raise ValueError("Invalid reminder setting")
    if "warning_minutes" in changes:
        n = changes["warning_minutes"]
        if n is not None and (type(n) is not int or not 1 <= n <= MAX_WARNING_MINUTES):
            raise ValueError("Invalid warning interval")
    return changes


@transaction.atomic
def set_responsibility(member, item_id, revision, take, *, model=Task):
    """Claim only for self. The author may also release an abandoned claim."""
    if model not in (Task, ShoppingItem) or type(take) is not bool or not 1 <= revision < 2147483647:
        raise ValueError("Invalid assignment")
    if not Membership.objects.filter(pk=member.pk, household_id=member.household_id,
                                     active=True, user__is_active=True).exists():
        return False
    eligible = Membership.objects.filter(household_id=member.household_id).values("pk")
    row = model.objects.filter(pk=item_id, owner_id__in=eligible, visibility="shared",
                              done=False, revision=revision)
    if take:
        row = row.filter(assignee=None)
    else:
        row = row.exclude(assignee=None).filter(Q(assignee=member) | Q(owner=member))
    if not row.update(assignee=member if take else None, revision=F("revision") + 1):
        return False
    enqueue_change(member, model, action="claimed" if take else "released",
                   entry_id=item_id, is_shared=True)
    return True


@transaction.atomic
def assign_responsibility(member, item_id, revision, target_id, *, model=Task):
    """Assign a shared open entry; the author or current assignee may reassign it."""
    if (model not in (Task, ShoppingItem) or not 1 <= revision < 2147483647
            or type(target_id) is not int or not 1 <= target_id < 9223372036854775807):
        raise ValueError("Invalid assignment")
    active = Membership.objects.filter(household_id=member.household_id,
                                       active=True, user__is_active=True)
    if not active.filter(pk=member.pk).exists() or not active.filter(pk=target_id).exists():
        return False
    row = model.objects.filter(pk=item_id, owner__household_id=member.household_id,
                              visibility="shared", done=False, revision=revision).filter(
                                  Q(assignee__isnull=True) | Q(assignee=member) | Q(owner=member))
    if row.filter(assignee_id=target_id).exists():
        return True
    if not row.update(assignee_id=target_id, revision=F("revision") + 1):
        return False
    enqueue_change(member, model, action="assigned", entry_id=item_id,
                   is_shared=True, assignee_id=target_id)
    return True


def _mark_rescheduled(previous, changes):
    schedule = {"start", "end", "start_at", "end_at", "zone", "frequency", "repeat_count",
                "cancelled_dates", "occurrence_overrides", "removed", "due", "due_time",
                "visibility", "warning_minutes", "reminder"}
    if any(getattr(previous, key) != changes[key] for key in schedule.intersection(changes)):
        changes["reminder_since"] = timezone.now()


@transaction.atomic
def update_event(member, item_id, revision, changes, *, shared_only=False):
    """Only the owner edits definitions; all edits check the target revision."""
    if not 1 <= revision < 2147483647:
        raise ValueError("Invalid revision")
    if set(changes) - {"title", "visibility", "start", "end", "start_at", "end_at",
                       "zone", "open_end", "frequency", "repeat_count", "repeat_until", "cancelled_dates",
                       "occurrence_overrides", "removed"} - PRESENTATION_FIELDS:
        raise ValueError("Invalid event change")
    changes = validated_presentation_changes(changes)
    rows = Event.objects.filter(pk=item_id, owner=member, removed=False)
    if shared_only:
        rows = rows.filter(visibility=Owned.Visibility.SHARED)
    previous = rows.select_for_update(of=("self",)).filter(revision=revision).first()
    if previous is None:
        if not rows.exists():
            raise Http404
        return False
    meaningful = any(getattr(previous, k) != v for k, v in changes.items())
    _mark_rescheduled(previous, changes)
    date_fields = {"start", "end", "frequency", "repeat_count", "occurrence_overrides"}
    if date_fields & set(changes):
        current = rows.filter(revision=revision).values(*sorted(date_fields)).first()
        if current is None:
            if not rows.exists():
                raise Http404
            return False
        values = {**current, **{k: changes[k] for k in date_fields if k in changes}}
        first, last = series_bounds(values["start"], values["end"], values["frequency"],
                                    values["repeat_count"], values["occurrence_overrides"])
        changes = {**changes, "series_start": first, "series_end": last}
    if rows.filter(revision=revision).update(**changes, revision=F("revision") + 1, updated_at=timezone.now()):
        if {"start", "visibility", "frequency", "removed"} & changes.keys():
            event = Event.objects.get(pk=item_id)
            linked = Task.objects.filter(owner=member, preparation_for=event, done=False)
            # Never publish a private task when its parent is shared. On withdrawal
            # retain the owner's task privately; an explicit personal edit detaches it.
            for task in linked.select_for_update().order_by("pk"):
                delta = {}
                if event.removed or event.frequency != "none" or task.visibility != event.visibility:
                    delta.update(preparation_for=None, lead_days=None)
                    if event.visibility == "private" or event.removed:
                        delta.update(visibility="private", assignee=None)
                    # Keep the note, but the removed event no longer sets a deadline.
                    if event.removed:
                        delta.update(due=None, due_time=None, important=False, warning_minutes=None)
                else:
                    try:
                        due = event.start - timedelta(days=task.lead_days)
                    except OverflowError:
                        transaction.set_rollback(True)
                        return False
                    if due != task.due:
                        delta["due"] = due
                if delta:
                    Task.objects.filter(pk=task.pk).update(**delta, reminder_since=timezone.now(), revision=F("revision") + 1)
                    enqueue_change(member, Task, entry_id=task.pk, was_shared=task.visibility == "shared",
                                   is_shared=delta.get("visibility", task.visibility) == "shared")
        if meaningful:
            enqueue_change(member, Event, entry_id=previous.pk,
                           action="removed" if changes.get("removed") else "updated",
                           was_shared=previous.visibility == "shared",
                           is_shared=changes.get("visibility", previous.visibility) == "shared")
        return True
    if not rows.exists():
        raise Http404
    return False

@transaction.atomic
def update_item(member, model, item_id, revision, changes):
    """Edit only one's own list entry; completion remains a shared action."""
    allowed = {Task: {"title", "visibility", "due", "frequency"},
               ShoppingItem: {"title", "visibility", "quantity"}}
    if model not in allowed or not 1 <= revision < 2147483647:
        raise ValueError("Invalid item change")
    fields = set(changes)
    # Ordinary edits still require their complete existing field set.
    # Presentation-only updates are an explicit bounded variant of the same CAS.
    time_fields = {"due_time"} if model is Task else {"due_time", "due"}
    if not fields or (fields - PRESENTATION_FIELDS and
                      fields - PRESENTATION_FIELDS - time_fields != allowed[model]):
        raise ValueError("Invalid item fields")
    changes = validated_presentation_changes(changes)
    if changes.get("visibility") == "private":
        changes["assignee"] = None
    if model is Task and "visibility" in changes:
        # A manual edit of an open preparation makes it independent.
        changes.update(preparation_for=None, lead_days=None)
    rows = model.objects.filter(pk=item_id, owner=member)
    previous = rows.select_for_update(of=("self",)).filter(revision=revision).first()
    if previous is None:
        if not rows.exists():
            raise Http404
        return False
    meaningful = any(getattr(previous, k) != v for k, v in changes.items())
    if changes.get("due", previous.due) is None:
        changes["due_time"] = None
    _mark_rescheduled(previous, changes)
    if rows.filter(revision=revision).update(**changes, revision=F("revision") + 1):
        if meaningful:
            enqueue_change(member, model, entry_id=previous.pk,
                           was_shared=previous.visibility == "shared",
                           is_shared=changes.get("visibility", previous.visibility) == "shared")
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
        shared = row.visibility == "shared"
        row.delete()
        enqueue_change(member, model, action="removed", was_shared=shared)
        return True
