"""Portable, bounded iCalendar snapshot (RFC 5545). No remote requests."""
from datetime import datetime, timezone
from icalendar import Calendar, Event

MAX_EXPORT_EVENTS = 5000


def serialize_calendar(occurrences, *, stamp=None):
    if len(occurrences) > MAX_EXPORT_EVENTS:
        raise ValueError("Zu viele Termine; bitte kleineren Zeitraum wählen.")
    calendar = Calendar()
    calendar.add("prodid", "-//Heimgewebe//Familiengewebe//DE")
    calendar.add("version", "2.0")
    calendar.add("calscale", "GREGORIAN")
    stamp = stamp if stamp is not None else datetime.now(timezone.utc)
    for occurrence in occurrences:
        event = Event()
        # Stable across repeated exports. Recurrences are materialized as
        # individual events, deliberately not a lossless series backup.
        event.add("uid", occurrence.id + "@familiengewebe.invalid")
        event.add("dtstamp", stamp)
        event.add("sequence", occurrence.revision)
        event.add("summary", occurrence.title)
        event.add("class", "PRIVATE" if occurrence.visibility == "private" else "CONFIDENTIAL")
        if occurrence.all_day:
            event.add("dtstart", occurrence.start)
            event.add("dtend", occurrence.end)
        else:
            event.add("dtstart", occurrence.start_at.astimezone(timezone.utc))
            if not getattr(occurrence, "open_end", False):
                event.add("dtend", occurrence.end_at.astimezone(timezone.utc))
        calendar.add_component(event)
    return calendar.to_ical()
