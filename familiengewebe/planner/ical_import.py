"""Calendar import: compare a parsed file with the household and create only what is new.

Identity is the source UID: every entry gets the same operation id on each run,
so its creation receipt makes repeated or interrupted imports safe.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from itertools import islice
from time import monotonic
from uuid import UUID, uuid5

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404

from .calendar_core import (HOUSEHOLD_ZONE, MAX_CANDIDATES, MAX_COUNT, MAX_PROJECTED, SERIES_HORIZON, event_zone,
                            expand, find_occurrence, occurrence_value, projection_window, series_contains, series_days)
from .forms import EventForm
from .models import CreationReceipt, Event, EventInfo, Membership
from .services import create_entry, creation_digest, occurrence_form, occurrence_form_changes, visible

BATCH = 100
MAX_SIMILAR = 100
DENSITY = ("daily", "weekly", "monthly", "yearly")
NAMESPACE = UUID("a4862921-ecf2-4c1a-9690-6a83c1eaa921")
OWN_UID = re.compile(r"([0-9a-f-]{36})(?::(\d{4}-\d{2}-\d{2}))?@familiengewebe\.invalid")
NEW, KNOWN, DUPLICATE, CONFLICT, UNSUPPORTED = "new", "known", "duplicate", "conflict", "unsupported"


@dataclass
class Row:
    entry: dict
    status: str
    reason: str = ""
    form: object = None


def operation_id(entry):
    # A UID cannot contain a line break, so parts never collide with other UIDs.
    return uuid5(NAMESPACE, entry["uid"] + ("\n" + entry["part"] if entry["part"] else ""))


def _message(error):
    if isinstance(error, ValidationError):
        return " ".join(error.messages)
    return str(error)


def _form(member, entry, visibility):
    """A validated creation form including exclusions and changed occurrences."""
    fields = {**entry["fields"], "visibility": visibility, "frequency": entry["frequency"],
              "operation_id": str(operation_id(entry))}
    if entry["frequency"] != "none":
        count = entry["repeat_count"]
        fields.update({"series_ends": "never"} if count is None else {"series_ends": "count", "repeat_count": count})
    form = EventForm(fields, instance=Event(owner=member, cancelled_dates=entry["cancelled"]))
    if not form.is_valid():
        raise ValueError(" ".join(message for messages in form.errors.values() for message in messages))
    row = form.instance
    for day, changed in entry["overrides"].items():
        occurrence = occurrence_form(row, day, changed)
        if not occurrence.is_valid():
            raise ValueError(f"Der geänderte Serientermin vom {day} ist nicht abbildbar.")
        row.occurrence_overrides = occurrence_form_changes(row, day, occurrence)["occurrence_overrides"]
    if entry["overrides"]:
        row.clean()
    return form


# --- Comparison ------------------------------------------------------------

@lru_cache(maxsize=2048)
def _normal(title):
    return " ".join(title.split()).casefold()


def _span(event):
    return (event.start, event.end) if event.start_at is None else (event.start_at, event.end_at)


def _own_export(member, match, row, visibility):
    """Compare with the entry this file was exported from, or None if it is not ours."""
    try:
        original = Event.objects.filter(pk=UUID(match[1]), owner=member).first()
    except ValueError:
        return CONFLICT
    if original is None:
        return None
    # Exports name single events by id alone and series occurrences by original date.
    if original.removed or row.frequency != "none" or (match[2] is None) != (original.frequency == "none"):
        return CONFLICT
    occurrence = find_occurrence(original, match[2]) if match[2] else next(expand(original), None)
    if (occurrence is None or (occurrence.title, occurrence.visibility) != (row.title, visibility)
            or _span(occurrence) != _span(row)):
        return CONFLICT
    return KNOWN


def _titles(event):
    """Every title this entry shows, including renamed occurrences."""
    return {_normal(event.title), *(_normal(changed["title"]) for changed in event.occurrence_overrides.values()
                                    if changed.get("title"))}


def _index(calendar, event):
    for title in _titles(event):
        calendar.setdefault(title, []).append(event)


def _moment(occurrence):
    """((title, beginning), end): only equal titles make two occurrences the same."""
    begin, end = _span(occurrence)
    return (_normal(occurrence.title), begin), end


def _moments(event):
    """All occurrences as moments, or None for a series without end."""
    if event.repeat_count is None:
        return None
    if not hasattr(event, "import_moments"):
        # Compared with every other entry of this title, so expand it only once.
        try:
            event.import_moments = dict(_moment(o) for o in expand(event))
        except (ValueError, OverflowError):
            event.import_moments = {}
    return event.import_moments


def _moment_on(series, day):
    if day.isoformat() in series.cancelled_dates or not series_contains(series, [day.isoformat()]):
        return None
    return _moment(occurrence_value(series, day.isoformat()))


def _moved(series):
    """The changed occurrences of a series without end as moments."""
    if not hasattr(series, "import_moved"):
        series.import_moved = dict(_moment(occurrence_value(series, day)) for day in series.occurrence_overrides
                                   if day not in series.cancelled_dates)
    return series.import_moved


def _in_series(series, moments):
    """Pairs of ends for moments that also occur in a series without end."""
    moved = _moved(series)
    for key, end in moments.items():
        begin = key[1]
        if (series.start_at is None) == isinstance(begin, datetime):
            continue
        if key in moved:
            return moved[key], end
        day = begin.astimezone(event_zone(series.zone)).date() if isinstance(begin, datetime) else begin
        found = _moment_on(series, day)
        if found is not None and found[0] == key:
            return found[1], end
    return None


def _in_both(a, b):
    """The same for two series without end."""
    if (a.start_at is None) != (b.start_at is None):
        return None
    changed = _in_series(b, _moved(a)) or _in_series(a, _moved(b))
    if changed or (a.frequency == b.frequency == "weekly" and a.zone == b.zone and a.start.weekday() != b.start.weekday()):
        return changed
    # The rarer rule decides, its next 100 days cover every pattern of the other.
    if DENSITY.index(a.frequency) < DENSITY.index(b.frequency):
        a, b = b, a
    days = islice(series_days(a.start, a.frequency, max(a.start, b.start), SERIES_HORIZON), MAX_COUNT)
    return _in_series(b, dict(found for found in (_moment_on(a, day) for day in days) if found))


def _common(row, other):
    """Ends of the first shared beginning, or None."""
    mine, theirs = _moments(row), _moments(other)
    if mine is None and theirs is None:
        return _in_both(row, other)
    if mine is None:
        return _in_series(row, theirs)
    if theirs is None:
        return _in_series(other, mine)
    key = next(iter(mine.keys() & theirs.keys()), None)
    return None if key is None else (mine[key], theirs[key])


def _rule(event):
    return _normal(event.title), _span(event), event.frequency, event.repeat_count


def _exceptions(event):
    return sorted(event.cancelled_dates), event.occurrence_overrides


def _similar(row, others):
    """Compare with entries of the same title: (status, reason) or None."""
    if sum(other.frequency != "none" for other in others) > MAX_SIMILAR:
        # Every comparison expands both rules; keep the cost of one file bounded.
        raise ValueError(f"Schon mehr als {MAX_SIMILAR} Serien mit diesem Titel.")
    for other in others:
        if getattr(other, "source_uid", None) == row.source_uid:
            continue  # Another part of the same source series.
        if row.frequency != "none" and _rule(row) == _rule(other):
            if _exceptions(row) == _exceptions(other):
                return DUPLICATE, "Dieselbe Serie ist schon vorhanden."
            return CONFLICT, "Dieselbe Serie ist mit anderen Ausnahmen schon vorhanden."
        ends = _common(row, other)
        if ends is None:
            continue
        if row.frequency == "none":
            if ends[0] == ends[1]:
                return DUPLICATE, "Gleicher Titel und gleiche Zeit sind schon vorhanden."
            return CONFLICT, "Gleicher Titel und Beginn mit anderem Ende sind schon vorhanden."
        if other.frequency == "none":
            return CONFLICT, "Einzelne Termine dieser Serie stehen schon im Kalender."
        return CONFLICT, "Eine Serie mit gleichem Titel und gemeinsamen Terminen ist schon vorhanden."
    return None


# --- Limits ----------------------------------------------------------------

def _check_views(events):
    """No view may cover more definitions than one calendar query allows."""
    # The longest view spans 366 days, a query adds two days on either side.
    window = timedelta(days=370)
    changes = []
    for event in events:
        begin, last = event.calculate_series_bounds()
        changes.append((begin - window, 1))
        if last is not None:
            changes.append((last + timedelta(days=1), -1))
    active = 0
    for _, change in sorted(changes):
        active += change
        if active > MAX_CANDIDATES:
            raise ValueError(f"Mit diesem Import lägen mehr als {MAX_CANDIDATES} Einträge in einem Jahr, dann ließe "
                             "sich der Kalender nicht mehr öffnen. Bitte eine kleinere Datei wählen.")


def _check_subscriptions(events):
    """Calendar subscriptions fail as a whole beyond these limits."""
    today, projected = datetime.now(HOUSEHOLD_ZONE).date(), 0
    for event in events:
        try:
            projected += sum(1 for _ in expand(event, *projection_window(event, today)))
        except (ValueError, OverflowError):
            continue
        if projected > MAX_PROJECTED:
            break
    if len(events) > MAX_CANDIDATES or projected > MAX_PROJECTED:
        raise ValueError(f"Mit diesem Import hätte der gemeinsame Kalender mehr als {MAX_CANDIDATES} Einträge oder "
                         f"{MAX_PROJECTED} Termine. Kalender-Apps erhielten dann nichts mehr. "
                         "Bitte eine kleinere Datei wählen.")


def _check_limits(member, rows, visibility):
    new = [row.form.instance for row in rows if row.status == NEW]
    if not new:
        return
    _check_views([*visible(Event, member).filter(removed=False), *new])
    if visibility == "shared":
        _check_subscriptions([*visible(Event, member, shared_only=True).filter(removed=False), *new])


def plan_import(member, entries, visibility):
    """Classify every entry against receipts, the visible calendar and the file itself."""
    receipts = {r.operation_id: r for r in CreationReceipt.objects.filter(
        member=member, operation_id__in=[operation_id(e) for e in entries])}
    details = {info.event_id: info for info in EventInfo.objects.filter(
        event__in=[r.item_id for r in receipts.values() if r.kind == "event"])}
    calendar = {}
    for event in visible(Event, member).filter(removed=False):
        _index(calendar, event)
    rows = []
    for entry in entries:
        if entry["problem"]:
            rows.append(Row(entry, UNSUPPORTED, entry["problem"]))
            continue
        try:
            form = _form(member, entry, visibility)
            form.instance.source_uid = entry["uid"]
            row = Row(entry, *_classify(member, entry, form.instance, visibility, receipts, details, calendar), form)
        except (ValueError, OverflowError, ValidationError) as error:
            rows.append(Row(entry, UNSUPPORTED, _message(error) or "Termin nicht abbildbar."))
            continue
        if row.status == NEW:
            _index(calendar, form.instance)
        rows.append(row)
    _check_limits(member, rows, visibility)
    return rows


def _known(entry, row, receipt, details):
    if receipt.kind != "event" or receipt.payload_digest != creation_digest(row):
        return CONFLICT, "Schon früher mit anderen Angaben übernommen. Der vorhandene Termin bleibt unverändert."
    current = details.get(receipt.item_id)
    if any(getattr(current, name, "") != value for name, value in entry["info"].items()):
        return CONFLICT, ("Schon früher übernommen, aber Ort, Beschreibung, Organisation oder Teilnehmer weichen ab. "
                          "Der vorhandene Termin bleibt unverändert.")
    return KNOWN, ""


def _classify(member, entry, row, visibility, receipts, details, calendar):
    match = OWN_UID.fullmatch(entry["uid"])
    own = _own_export(member, match, row, visibility) if match else None
    if own is not None:
        return own, "" if own == KNOWN else "Der eigene Termin wurde seit dem Export geändert oder entfernt."
    receipt = receipts.get(operation_id(entry))
    if receipt is not None:
        return _known(entry, row, receipt, details)
    others = {other.pk: other for title in sorted(_titles(row)) for other in calendar.get(title, ())}
    return _similar(row, others.values()) or (NEW, "")


# --- Writing ---------------------------------------------------------------

@transaction.atomic
def _create(member, rows):
    try:
        # NO KEY UPDATE serializes imports for this member but permits
        # recipient FK key-share checks from another member's import.
        member = Membership.objects.select_for_update(no_key=True).get(pk=member.pk, active=True)
    except Membership.DoesNotExist:
        raise Http404 from None
    if not member.user.is_active:
        raise Http404
    for row in rows:
        event_id = create_entry(member, row.form)
        if row.entry["info"]:
            EventInfo.objects.get_or_create(event_id=event_id, defaults=row.entry["info"])


def import_events(member, entries, visibility, *, selected=None, seconds=None):
    """Create the new entries in batches; returns (created, remaining).

    Each batch is one transaction. After an interruption, the same call resumes:
    finished entries are recognised by their receipts. ``selected`` holds the
    positions confirmed in the preview; nothing beyond them is created.
    """
    pending = [row for n, row in enumerate(plan_import(member, entries, visibility))
               if row.status == NEW and (selected is None or n in selected)]
    deadline = None if seconds is None else monotonic() + seconds
    created = 0
    while created < len(pending) and (deadline is None or not created or monotonic() < deadline):
        batch = pending[created:created + BATCH]
        _create(member, batch)
        created += len(batch)
    return created, len(pending) - created

