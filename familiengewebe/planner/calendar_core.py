"""Bounded calendar expansion; dates and instants have distinct semantics."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dateutil.rrule import rrule, DAILY, WEEKLY, MONTHLY, YEARLY

UTC = timezone.utc
HOUSEHOLD_ZONE = ZoneInfo("Europe/Berlin")
FREQUENCIES = {"daily": DAILY, "weekly": WEEKLY, "monthly": MONTHLY, "yearly": YEARLY}
MAX_COUNT = 100
MAX_CANDIDATES = 1000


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


def series_end_date(start, end, frequency, count):
    """Last local end date, irrespective of cancellations (safe query bound)."""
    return occurrence_days(start, frequency, count)[-1] + (end - start)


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


def expand(event, window_start=None, window_end=None):
    """Expand only a finite series; validate all local times including future DST."""
    days = occurrence_days(event.start, event.frequency, event.repeat_count)
    delta = event.end - event.start
    if not timedelta(0) <= delta <= timedelta(days=31):
        raise ValueError("Termindauer außerhalb des unterstützten Bereichs.")
    timed = event.start_at is not None
    if timed != (event.end_at is not None):
        raise ValueError("Unvollständiger Uhrzeittermin.")
    zone = event_zone(event.zone) if timed else None
    if not timed and delta <= timedelta(0):
        raise ValueError("Ganztagstermin benötigt ein exklusives Enddatum.")
    if timed:
        first = event.start_at.astimezone(zone)
        last = event.end_at.astimezone(zone)
        if first.date() != event.start or last.date() != event.end:
            raise ValueError("Datum und Uhrzeit widersprechen sich.")
    cancelled = set(event.cancelled_dates)
    if not cancelled.issubset({d.isoformat() for d in days}):
        raise ValueError("Ungültige Serienausnahme.")
    for day in days:
        end_day = day + delta
        if timed:
            begin = local_instant(day, first.time(), zone)
            finish = local_instant(end_day, last.time(), zone)
            if finish <= begin:
                raise ValueError("Terminende muss nach Beginn liegen.")
            display_start = begin.astimezone(HOUSEHOLD_ZONE).date()
            display_finish = finish.astimezone(HOUSEHOLD_ZONE)
            display_end = display_finish.date() + (timedelta(days=1) if display_finish.time() != time() else timedelta())
        else:
            begin = finish = None
            display_start, display_end = day, end_day
        if day.isoformat() in cancelled:
            continue
        if window_start is not None and display_end <= window_start:
            continue
        if window_end is not None and display_start >= window_end:
            continue
        yield Occurrence(str(event.pk) if event.frequency == "none" else f"{event.pk}:{day.isoformat()}",
                         str(event.pk), event.title, event.visibility, event.owner_id, event.revision,
                         day.isoformat(), display_start, display_end, begin, finish,
                         event.zone if timed else "", not timed, event.frequency)
