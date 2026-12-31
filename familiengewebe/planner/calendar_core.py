"""Bounded calendar expansion; dates and instants have distinct semantics."""
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from itertools import chain
from types import SimpleNamespace
from .appearance import presentation, resolved_color
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dateutil.rrule import rrule, DAILY, WEEKLY, MONTHLY, YEARLY, SU

UTC = timezone.utc
HOUSEHOLD_ZONE = ZoneInfo("Europe/Berlin")
FREQUENCIES = {"daily": DAILY, "weekly": WEEKLY, "monthly": MONTHLY, "yearly": YEARLY}
MAX_COUNT = 100
MAX_CANDIDATES = 1000
# A calendar subscription holds at most this many appointments, or none at all.
MAX_PROJECTED = 5000
# Exceptions of an endless series accumulate over years, so they need own bounds.
MAX_OVERRIDES = 366
MAX_CANCELLED = 1000
# Endless means "no end chosen". Projections stop at the supported calendar range.
SERIES_HORIZON = date(2100, 12, 31)
EARLIEST = date(1900, 1, 1)
# CalDAV and Google mirror at least one year back and one year ahead.
PROJECTION_PAST = timedelta(days=366)
PROJECTION_FUTURE = timedelta(days=397)


class SeriesLimit(ValueError):
    """A bound the user can act on; the message is safe to display."""


def local_instant(day, clock, zone):
    naive = datetime.combine(day, clock)
    candidates = set()
    for fold in (0, 1):
        instant = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == naive:
            candidates.add(instant)
    if len(candidates) != 1:
        raise ValueError("Uhrzeit ist wegen der Zeitumstellung nicht eindeutig oder existiert nicht.")
    return candidates.pop()


def series_instant(day, clock, zone):
    """Local time of an endless series, defined on every day (RFC 5545, 3.3.5).

    A time skipped in spring uses the offset before the change (02:30 becomes
    03:30). A time that occurs twice in autumn means the first one.
    """
    return datetime.combine(day, clock).replace(tzinfo=zone, fold=0).astimezone(UTC)


def event_zone(name):
    try:
        if not isinstance(name, str) or not name or len(name) > 80:
            raise ValueError
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Ungültige IANA-Zeitzone.") from None


def occurrence_days(start, frequency, count):
    if type(count) is not int or not 1 <= count <= MAX_COUNT:
        raise ValueError("Eine Serie umfasst 1 bis 100 Termine.")
    if frequency == "none":
        if count != 1:
            raise ValueError("Ohne Wiederholung genau ein Termin.")
        return [start]
    if frequency not in FREQUENCIES or count < 2:
        raise ValueError("Wiederholung benötigt mindestens zwei Termine.")
    if not 1900 <= start.year <= 2100:
        raise ValueError("Serienbeginn außerhalb des unterstützten Zeitraums.")
    return [d.date() for d in rrule(FREQUENCIES[frequency], dtstart=datetime.combine(start, time()), count=count)]


def series_days(start, frequency, first, last):
    """Lazily yield the days of an endless rule within [first, last].

    Cost depends on the window, never on the distance to the series start.
    Months or years without the start day are skipped, exactly like rrule.
    """
    if frequency not in FREQUENCIES:
        raise ValueError("Eine Serie ohne Ende braucht eine Wiederholung.")
    if not EARLIEST <= start <= SERIES_HORIZON:
        raise ValueError("Serienbeginn außerhalb des unterstützten Zeitraums.")
    first, last = max(first, start), min(last, SERIES_HORIZON)
    if frequency in ("daily", "weekly"):
        step = 1 if frequency == "daily" else 7
        day = first + timedelta(days=-(first - start).days % step)
        while day <= last:
            yield day
            day += timedelta(days=step)
        return
    month = first.year * 12 + first.month - 1
    step = 1
    if frequency == "yearly":
        month, step = first.year * 12 + start.month - 1, 12
    while month <= last.year * 12 + last.month - 1:
        try:
            day = date(month // 12, month % 12 + 1, start.day)
        except ValueError:
            day = None
        if day is not None and first <= day <= last:
            yield day
        month += step


def series_contains(event, days):
    """Whether every ISO day is an original occurrence day of this event's rule."""
    if not days:
        return True
    if event.repeat_count is not None:
        return set(days) <= {d.isoformat() for d in occurrence_days(
            event.start, event.frequency, event.repeat_count)}
    for value in days:
        try:
            day = date.fromisoformat(value)
        except (ValueError, TypeError):
            return False
        if day.isoformat() != value or next(series_days(event.start, event.frequency, day, day), None) is None:
            return False
    return True


def count_until(start, frequency, until):
    """Occurrences from start up to and including until, within MAX_COUNT."""
    if frequency not in FREQUENCIES:
        raise ValueError("Ein Serienende braucht eine Wiederholung.")
    if until <= start:
        raise ValueError("Das Serienende muss nach dem Beginn liegen.")
    if not 1900 <= start.year <= 2100 or not 1900 <= until.year <= 2100:
        raise ValueError("Serie außerhalb des unterstützten Zeitraums.")
    days = rrule(FREQUENCIES[frequency], dtstart=datetime.combine(start, time()),
                 until=datetime.combine(until, time()), count=MAX_COUNT + 1)
    count = days.count()
    if count > MAX_COUNT:
        raise ValueError(f"Bis zu diesem Datum wären es mehr als {MAX_COUNT} Termine.")
    if count < 2:
        raise ValueError("Bis zu diesem Datum entsteht keine Wiederholung.")
    return count


def next_task_due(due, frequency, today):
    """Calendar rules skip missed dates. after7 is relative to actual completion.

    Late completions skip missed dates, never claim they were completed.
    RFC recurrence semantics match the calendar (e.g. month ends can skip).
    Changing the open task's due date explicitly resets the anchor.
    """
    if not 1900 <= due.year <= 2100:
        raise ValueError("Ungültige Wiederholungsfrist.")
    if frequency == "after7":
        if not 1900 <= today.year <= 2100 or today > date(2100, 12, 24):
            raise ValueError("Keine weitere Frist im unterstützten Zeitraum.")
        return today + timedelta(days=7)
    special = {"fort14": (WEEKLY, {"interval": 2}),
               "weekday": (DAILY, {"byweekday": (0, 1, 2, 3, 4)}),
               "firstsu": (MONTHLY, {"byweekday": SU(1)})}
    rule, options = special.get(frequency, (FREQUENCIES.get(frequency), {}))
    if rule is None:
        raise ValueError("Ungültige Wiederholungsfrist.")
    limit = max(due, today)
    if limit.year > 2100:
        raise ValueError("Wiederholungsfrist außerhalb des unterstützten Zeitraums.")
    value = rrule(rule, **options, dtstart=datetime.combine(due, time()),
                  until=datetime(2100, 12, 31)).after(datetime.combine(limit, time()))
    if value is None:
        raise ValueError("Keine weitere Frist im unterstützten Zeitraum.")
    return value.date()


def series_end_date(start, end, frequency, count):
    """Last local end date, irrespective of cancellations (safe query bound)."""
    if count is None:
        # Validates rule and start; an endless series has no last day.
        next(series_days(start, frequency, start, start))
        return None
    return occurrence_days(start, frequency, count)[-1] + (end - start)


def series_bounds(start, end, frequency, count, overrides):
    """Conservative local-date bounds including moved occurrences."""
    first, last = start, series_end_date(start, end, frequency, count)
    if not isinstance(overrides, dict) or len(overrides) > MAX_OVERRIDES:
        raise ValueError("Ungültige Serienausnahmen.")
    try:
        for value in overrides.values():
            first = min(first, date.fromisoformat(value["start"]))
            if last is not None:
                last = max(last, date.fromisoformat(value["end"]))
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ValueError("Ungültige Serienausnahmen.") from None
    return first, last


def override_event(event, value):
    """A concrete occurrence; identity, ownership and visibility are inherited."""
    try:
        keys = {"title", "start", "end", "start_at", "end_at", "zone"}
        # "open_end" is optional so overrides stored before schema 0019 stay valid.
        if not isinstance(value, dict) or set(value) not in (keys, keys | {"open_end"}):
            raise ValueError
        open_end = value.get("open_end", False)
        if not isinstance(open_end, bool) or (open_end and value["start_at"] is None):
            raise ValueError
        if not isinstance(value["title"], str) or not value["title"].strip() or len(value["title"]) > 200 or any(ord(c) < 32 for c in value["title"]):
            raise ValueError
        start, end = (date.fromisoformat(value[k]) for k in ("start", "end"))
        if any(value[k] != d.isoformat() for k, d in (("start", start), ("end", end))):
            raise ValueError
        begin, finish = (datetime.fromisoformat(value[k]) if value[k] is not None else None
                         for k in ("start_at", "end_at"))
        if any(x is not None and x.utcoffset() is None for x in (begin, finish)):
            raise ValueError
        if not isinstance(value["zone"], str) or (begin is None and value["zone"]):
            raise ValueError
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ValueError("Ungültige Serienausnahme.") from None
    return SimpleNamespace(pk=event.pk, owner_id=event.owner_id, revision=event.revision,
        visibility=event.visibility, title=value["title"], start=start, end=end,
        start_at=begin, end_at=finish, zone=value["zone"], frequency="none",
        repeat_count=1, cancelled_dates=[], occurrence_overrides={},
        color=resolved_color(event), important=getattr(event, "important", False),
        warning_minutes=getattr(event, "warning_minutes", None), open_end=open_end)


def occurrence_value(event, day):
    """Return one occurrence's concrete definition in its own local timezone."""
    if event.frequency == "none" or not series_contains(event, [day]):
        raise ValueError("Ungültiges Serienvorkommen.")
    if day in event.cancelled_dates:
        raise ValueError("Ausgelassenes Vorkommen zuerst wiederherstellen.")
    if day in event.occurrence_overrides:
        return override_event(event, event.occurrence_overrides[day])
    start = date.fromisoformat(day)
    end = start + (event.end-event.start)
    begin = finish = None
    if event.start_at is not None:
        begin, finish = _instants(event, start, event_zone(event.zone))
        if event.repeat_count is None:
            # A time moved by the clock change may cross midnight.
            zone = event_zone(event.zone)
            start, end = begin.astimezone(zone).date(), finish.astimezone(zone).date()
    return SimpleNamespace(pk=event.pk, owner_id=event.owner_id, revision=event.revision,
        visibility=event.visibility, title=event.title, start=start, end=end,
        start_at=begin, end_at=finish, zone=event.zone, frequency="none",
        repeat_count=1, cancelled_dates=[], occurrence_overrides={},
        color=resolved_color(event), important=getattr(event, "important", False),
        warning_minutes=getattr(event, "warning_minutes", None),
        open_end=bool(getattr(event, "open_end", False)))


@dataclass(frozen=True)
class Occurrence:
    id: str
    event_id: str
    title: str
    visibility: str
    owner_id: int
    revision: int
    occurrence_date: str
    start: object
    end: object
    start_at: object
    end_at: object
    zone: str
    all_day: bool
    frequency: str
    color: str = ""
    important: bool = False
    warning_minutes: int | None = None
    open_end: bool = False

    @property
    def appearance(self):
        return presentation(self)


def _instants(event, day, zone):
    """Begin and end of one occurrence.

    Series with a fixed number of dates were validated as a whole and stay
    strict. An endless series must survive every future clock change. A single
    event or edited occurrence already stores definite instants.
    """
    if event.frequency == "none":
        return event.start_at.astimezone(UTC), event.end_at.astimezone(UTC)
    first, last = event.start_at.astimezone(zone), event.end_at.astimezone(zone)
    end_day = day + (event.end - event.start)
    if event.repeat_count is not None:
        return local_instant(day, first.time(), zone), local_instant(end_day, last.time(), zone)
    begin, finish = series_instant(day, first.time(), zone), series_instant(end_day, last.time(), zone)
    if finish <= begin or getattr(event, "open_end", False):
        finish = begin + (last.replace(tzinfo=None) - first.replace(tzinfo=None))
    return begin, finish


def _check_definition(event):
    delta = event.end - event.start
    if not timedelta(0) <= delta <= timedelta(days=31):
        raise ValueError("Termindauer außerhalb des unterstützten Bereichs.")
    timed = event.start_at is not None
    if timed != (event.end_at is not None):
        raise ValueError("Unvollständiger Uhrzeittermin.")
    if not timed and delta <= timedelta(0):
        raise ValueError("Ganztagstermin benötigt ein exklusives Enddatum.")
    if timed:
        zone = event_zone(event.zone)
        if (event.start_at.astimezone(zone).date() != event.start
                or event.end_at.astimezone(zone).date() != event.end):
            raise ValueError("Datum und Uhrzeit widersprechen sich.")
    cancelled, overrides = event.cancelled_dates, event.occurrence_overrides
    if len(cancelled) > MAX_CANCELLED or not series_contains(event, cancelled):
        raise ValueError("Ungültige Serienausnahme.")
    if (not isinstance(overrides, dict) or len(overrides) > MAX_OVERRIDES
            or not series_contains(event, overrides)
            or (event.frequency == "none" and overrides)):
        raise ValueError("Ungültige Serienausnahmen.")


def _endless_days(event, first, last):
    """Edited occurrences always count: they may have moved into the window."""
    overrides = event.occurrence_overrides
    # Longest duration plus two days for differing local dates in foreign zones.
    first = max(first, EARLIEST) - (event.end - event.start) - timedelta(days=2)
    last = min(last, SERIES_HORIZON) + timedelta(days=2)
    return chain((date.fromisoformat(key) for key in sorted(overrides)),
                 (day for day in series_days(event.start, event.frequency, first, last)
                  if day.isoformat() not in overrides))


def expand(event, window_start=None, window_end=None):
    """Expand a finite series completely, an endless one only within a window."""
    if event.repeat_count is not None:
        return _occurrences(event, None, window_start, window_end)
    if window_start is None or window_end is None:
        raise ValueError("Eine Serie ohne Ende braucht ein Zeitfenster.")
    return iter(sorted(_occurrences(event, (window_start, window_end), window_start, window_end),
                       key=lambda occurrence: occurrence.occurrence_date))


def next_occurrence(event, window_start):
    """Any occurrence still ending after window_start, or None. Never lists a series."""
    span = None if event.repeat_count is not None else (window_start, SERIES_HORIZON)
    return next(_occurrences(event, span, window_start, None), None)


def find_occurrence(event, day):
    """The occurrence with this original date, or None if cancelled or foreign to the series."""
    if not series_contains(event, [day]):
        return None
    if event.repeat_count is not None:
        # The complete list, so that a definition with any invalid date is refused.
        return next((o for o in list(expand(event)) if o.occurrence_date == day), None)
    return next(_occurrences(event, [date.fromisoformat(day)], None, None), None)


def projection_window(event, today):
    """expand() arguments for calendar clients that mirror whole series.

    Finite series are projected completely, endless ones around the current
    month. The window moves monthly, so clients seldom need a full resync.
    """
    if event.repeat_count is not None:
        return ()
    month = today.replace(day=1)
    return month - PROJECTION_PAST, month + PROJECTION_FUTURE


def _occurrences(event, days, window_start, window_end):
    """Validate the definition, then yield concrete occurrences.

    days is None for the complete finite series, a (first, last) window for an
    endless one, or an explicit list. Finite series validate every local time.
    """
    _check_definition(event)
    if days is None:
        days = occurrence_days(event.start, event.frequency, event.repeat_count)
    elif isinstance(days, tuple):
        days = _endless_days(event, *days)
    delta = event.end - event.start
    timed = event.start_at is not None
    zone = event_zone(event.zone) if timed else None
    cancelled, overrides = set(event.cancelled_dates), event.occurrence_overrides
    color = resolved_color(event)
    for day in days:
        if timed:
            begin, finish = _instants(event, day, zone)
            if finish <= begin:
                raise ValueError("Terminende muss nach Beginn liegen.")
            display_start = begin.astimezone(HOUSEHOLD_ZONE).date()
            display_finish = finish.astimezone(HOUSEHOLD_ZONE)
            display_end = display_finish.date() + (timedelta(days=1) if display_finish.time() != time() else timedelta())
        else:
            begin = finish = None
            display_start, display_end = day, day + delta
        key = day.isoformat()
        if key in overrides:
            concrete = next(expand(override_event(event, overrides[key])))
            if key not in cancelled and (window_start is None or concrete.end > window_start) and (
                    window_end is None or concrete.start < window_end):
                yield replace(concrete, id=f"{event.pk}:{key}", occurrence_date=key,
                              frequency=event.frequency)
            continue
        if key in cancelled:
            continue
        if window_start is not None and display_end <= window_start:
            continue
        if window_end is not None and display_start >= window_end:
            continue
        yield Occurrence(str(event.pk) if event.frequency == "none" else f"{event.pk}:{day.isoformat()}",
                         str(event.pk), event.title, event.visibility, event.owner_id, event.revision,
                         day.isoformat(), display_start, display_end, begin, finish,
                         event.zone if timed else "", not timed, event.frequency,
                         color, getattr(event, "important", False),
                         getattr(event, "warning_minutes", None), bool(getattr(event, "open_end", False)))
