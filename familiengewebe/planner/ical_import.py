"""Bounded, intentionally loss-aware first iCalendar import."""
import re
from datetime import datetime, timedelta
from uuid import UUID, uuid5

from django.db import transaction
from django.http import Http404
from icalendar import Calendar

from .calendar_core import event_zone, local_instant, expand, find_occurrence
from .forms import EventForm
from .models import Event, Membership
from .services import create_entry, OperationConflict

MAX_FILE = 64 * 1024
MAX_EVENTS = 100
MAX_REQUEST = 256 * 1024
MAX_TOKEN = 180 * 1024
NAMESPACE = UUID("a4862921-ecf2-4c1a-9690-6a83c1eaa921")
CAL_FIELDS = {"VERSION", "PRODID", "CALSCALE", "METHOD", "X-WR-CALNAME", "X-WR-TIMEZONE"}
EVENT_FIELDS = {"UID", "SUMMARY", "DTSTART", "DTEND", "DTSTAMP", "SEQUENCE",
                "CLASS", "CREATED", "LAST-MODIFIED", "STATUS", "TRANSP",
                "LOCATION", "DESCRIPTION"}
OWN_UID = re.compile(r"([0-9a-f-]{36})(?::(\d{4}-\d{2}-\d{2}))?@familiengewebe\.invalid")


def _unfold(raw):
    """Bounded RFC 5545 line unfolding."""
    if not raw or len(raw) > MAX_FILE or b"\x00" in raw:
        raise ValueError("ICS-Datei fehlt oder überschreitet 64 KiB.")
    lines = []
    for line in raw.replace(b"\r\n", b"\n").split(b"\n"):
        if b"\r" in line or len(line) > 4096:
            raise ValueError("Ungültige oder zu lange ICS-Zeile.")
        if line.startswith((b" ", b"\t")):
            if not lines:
                raise ValueError("Ungültige Zeilenfaltung.")
            lines[-1] += line[1:]
        else:
            lines.append(line)
    if lines and lines[-1] == b"":
        lines.pop()
    if len(lines) > 2000:
        raise ValueError("Zu viele ICS-Eigenschaften.")
    return lines


def _property(line, state, target):
    key, sep, value = line.partition(":")
    bits = key.split(";")
    name = bits[0].upper()
    allowed = CAL_FIELDS if state == "calendar" else EVENT_FIELDS
    if not sep or name not in allowed or name in target:
        raise ValueError("Nicht unterstützte oder mehrfache ICS-Eigenschaft/Komponente.")
    params = {}
    for bit in bits[1:]:
        param, eq, val = bit.partition("=")
        param = param.upper()
        if (not eq or name not in ("DTSTART", "DTEND")
                or param not in ("VALUE", "TZID") or param in params
                or not re.fullmatch(r"[A-Za-z0-9_+./-]{1,80}", val)):
            raise ValueError("Nicht unterstützter ICS-Parameter.")
        params[param] = val
    target[name] = (params, value)


# (current state, upper-cased line) -> next state for component boundaries.
TRANSITIONS = {
    ("start", "BEGIN:VCALENDAR"): "calendar",
    ("calendar", "BEGIN:VEVENT"): "event",
    ("event", "END:VEVENT"): "calendar",
    ("calendar", "END:VCALENDAR"): "end",
}


def _check_supported(cal, events):
    if cal.get("VERSION") != ({}, "2.0") or not events:
        raise ValueError("Erwartet wird ein ICS-2.0-Kalender mit Terminen.")
    if cal.get("CALSCALE", ({}, "GREGORIAN"))[1].upper() != "GREGORIAN":
        raise ValueError("Nur gregorianischer Kalender unterstützt.")
    # These explicit defaults carry no information beyond the current model.
    # Calendar-name/timezone hints are not event timezone authority; floating
    # times still fail in _time. Never import scheduling instructions.
    if cal.get("METHOD", ({}, "PUBLISH"))[1].upper() != "PUBLISH":
        raise ValueError("Keine Kalender-Einladungen oder Stornierungen importieren.")
    for spec in events:
        if (spec.get("STATUS", ({}, "CONFIRMED"))[1].upper() != "CONFIRMED"
                or spec.get("TRANSP", ({}, "OPAQUE"))[1].upper() != "OPAQUE"
                or spec.get("LOCATION", ({}, ""))[1] != ""
                or spec.get("DESCRIPTION", ({}, ""))[1] != ""):
            raise ValueError("Termin enthält nicht abbildbare Status-, Orts- oder Textangaben.")


def _structure(raw):
    """Bound and reject unsupported structures before calling external parser."""
    state = "start"
    cal = {}
    events = []
    for raw_line in _unfold(raw):
        if len(raw_line) > 4096:
            raise ValueError("Zu lange ICS-Eigenschaft.")
        line = raw_line.decode("utf-8")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in line):
            raise ValueError("Ungültiges Steuerzeichen.")
        following = TRANSITIONS.get((state, line.upper()))
        if following == "event":
            events.append({})
            if len(events) > MAX_EVENTS:
                raise ValueError("Maximal 100 Termine pro Import.")
        if following:
            state = following
        elif state in ("calendar", "event"):
            _property(line, state, cal if state == "calendar" else events[-1])
        else:
            raise ValueError("Ungültige ICS-Komponentenfolge.")
    if state != "end":
        raise ValueError("Erwartet wird ein ICS-2.0-Kalender mit Terminen.")
    _check_supported(cal, events)
    return events


def _time(spec):
    params, value = spec
    kind = params.get("VALUE", "DATE-TIME").upper()
    zone = params.get("TZID")
    if kind == "DATE" and not zone and re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date(), "", None
    if kind != "DATE-TIME":
        raise ValueError("Nicht unterstützter Zeittyp.")
    if not zone and re.fullmatch(r"\d{8}T\d{6}Z", value):
        zone = "UTC"
        naive = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
    elif zone and re.fullmatch(r"\d{8}T\d{6}", value):
        naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    else:
        raise ValueError("Uhrzeittermine benötigen UTC oder eine IANA-Zeitzone.")
    if naive.second:
        raise ValueError("Nur minutengenaue Uhrzeittermine unterstützt.")
    instant = local_instant(naive.date(), naive.time(), event_zone(zone))
    return naive.date(), zone, instant


def _form(item, visibility):
    data = {"title": item["title"], "visibility": visibility,
            "start": item["start"], "end": item["end"], "zone": item["zone"],
            "start_time": item["start_time"], "end_time": item["end_time"],
            "frequency": "none", "repeat_count": 1,
            "operation_id": str(uuid5(NAMESPACE, item["uid"]))}
    if item.get("open_end"):
        data["open_end"] = "on"
    form = EventForm(data)
    if not form.is_valid():
        raise ValueError("Termin kann nicht verlustfrei übernommen werden.")
    return form


def parse_calendar(raw, visibility):
    if visibility not in ("private", "shared"):
        raise ValueError("Ungültige Sichtbarkeit.")
    # Decode time lexemes ourselves, so floating times, custom zones and
    # ambiguous wall times cannot silently be normalized by the parser.
    specs = _structure(raw)
    validated_times = []
    for spec in specs:
        if not {"UID", "SUMMARY", "DTSTART"} <= spec.keys():
            raise ValueError("UID, Titel und Beginn sind erforderlich.")
        classification = spec.get("CLASS", ({}, "PUBLIC"))[1].upper()
        if classification not in ("PUBLIC", "PRIVATE", "CONFIDENTIAL"):
            raise ValueError("Nicht unterstützte Termin-Klassifizierung.")
        if classification == "PRIVATE" and visibility != "private":
            raise ValueError("Als privat gekennzeichnete Termine nur privat importieren.")
        start, zone, first = _time(spec["DTSTART"])
        if "DTEND" in spec:
            end, end_zone, last = _time(spec["DTEND"])
        elif zone:
            # RFC 5545: a timed event without DTEND has no known end ("Ende offen").
            end, end_zone, last = start, zone, None
        else:
            end, end_zone, last = start + timedelta(days=1), zone, None
        if zone != end_zone:
            raise ValueError("Beginn und Ende benötigen dieselbe Zeitsemantik.")
        if not 1900 <= start.year <= 2100 or not 1900 <= end.year <= 2100:
            raise ValueError("Termin außerhalb des unterstützten Zeitraums.")
        validated_times.append((start, end, zone, first, last))
    # Do not let the external parser resolve unknown or invalid time lexemes.
    calendar = Calendar.from_ical(raw)
    components = calendar.subcomponents
    if len(components) != len(specs) or calendar.errors:
        raise ValueError("Ungültiger Kalender.")
    result = []
    seen = set()
    for times, event in zip(validated_times, components, strict=True):
        if event.name != "VEVENT" or event.errors or event.subcomponents:
            raise ValueError("Ungültiger Termin.")
        uid, title = str(event["UID"]), str(event["SUMMARY"])
        if (not uid or len(uid) > 512 or uid != uid.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in uid)
                or uid in seen):
            raise ValueError("Ungültige oder mehrfache Termin-UID.")
        seen.add(uid)
        if not title or len(title) > 200 or title != title.strip() or any(
                ord(c) < 32 or ord(c) == 127 for c in title):
            raise ValueError("Ungültiger oder nicht verlustfrei abbildbarer Titel.")
        start, end, zone, first, last = times
        item = {"uid": uid, "title": title, "start": start.isoformat(),
                "end": end.isoformat(), "zone": zone,
                "start_time": first.astimezone(event_zone(zone)).strftime("%H:%M") if first else "",
                "end_time": last.astimezone(event_zone(zone)).strftime("%H:%M") if last else ""}
        if first and last is None:
            item["open_end"] = True
        _form(item, visibility)
        result.append(item)
    return result


def _exported_occurrence(event, day):
    """Exports name single events by id alone and series occurrences by original date."""
    if event.removed or (day is None) != (event.frequency == "none"):
        return None
    return next(expand(event), None) if day is None else find_occurrence(event, day)


@transaction.atomic
def import_events(member, items, visibility):
    # Serialize import batches for this member and recheck active membership.
    try:
        # NO KEY UPDATE serializes imports for this member but permits
        # recipient FK key-share checks from another member's import.
        member = Membership.objects.select_for_update(no_key=True).get(pk=member.pk, active=True)
    except Membership.DoesNotExist:
        raise Http404 from None
    if not member.user.is_active:
        raise Http404
    for item in items:
        form = _form(item, visibility)
        match = OWN_UID.fullmatch(item["uid"])
        if match:
            try:
                own_id = UUID(match[1])
            except ValueError:
                raise OperationConflict from None
            original = Event.objects.select_for_update().filter(pk=own_id, owner=member).first()
            if original is not None:
                # A roundtrip into the same owner's calendar must not clone
                # an existing occurrence or resurrect a removed/cancelled one.
                candidate = form.instance
                occurrence = _exported_occurrence(original, match[2])
                if occurrence is None:
                    raise OperationConflict
                if (occurrence.title, occurrence.visibility, occurrence.start_at,
                        occurrence.end_at) != (candidate.title, visibility,
                                              candidate.start_at, candidate.end_at):
                    raise OperationConflict
                if occurrence.all_day and (occurrence.start, occurrence.end) != (
                        candidate.start, candidate.end):
                    raise OperationConflict
                continue
        create_entry(member, form)
