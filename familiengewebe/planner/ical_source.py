"""Bounded reading of foreign iCalendar files (RFC 5545) into plain entries.

No database access and no remote requests. Times are decoded here instead of in
a library, so unknown zones or ambiguous wall times never change silently.
Whatever cannot be represented is named in ``notes`` or ``problem``.
"""
import re
from datetime import datetime, time, timedelta
from itertools import islice
from types import SimpleNamespace

from dateutil.rrule import rrule, DAILY, MONTHLY, WEEKLY, YEARLY, weekday
from icalendar.timezone.windows_to_olson import WINDOWS_TO_OLSON

from .calendar_core import (HOUSEHOLD_ZONE, MAX_CANCELLED, MAX_COUNT, MAX_OVERRIDES, event_zone,
                            occurrence_days, series_contains, series_instant)

MAX_FILE = 2 * 1024 * 1024
MAX_LINES = 60000
MAX_LINE = 64 * 1024
MAX_EVENTS = 1000
MAX_DEPTH = 4
MAX_SINGLES = 100
MAX_DAYS = 1000
MAX_EXDATES = 5000
# Work allowed per file for rules the planner has no frequency for. Filters
# may search centuries for the next match, rules without any match even more.
MAX_WORK = 1000
FILTER_WORK = 10
EMPTY_WORK = 200
# Rules without any match are searched to the year 9999. The calendar repeats
# every 400 years, so evaluating them this much later shortens that search.
RULE_SHIFT = 7600
LIMITS = {"location": 300, "description": 5000, "organizer": 200, "participants": 500}
LINE = re.compile(r'([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^",;:]*)(?:,(?:"[^"]*"|[^",;:]*))*)*):(.*)', re.DOTALL)
PARAM = re.compile(r';([A-Za-z0-9-]+)=((?:"[^"]*"|[^";:])*)')
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
# Understood or without meaning for a one-time copy. Everything else is reported.
SILENT = {"UID", "SUMMARY", "DTSTART", "DTEND", "DURATION", "DTSTAMP", "CREATED", "LAST-MODIFIED", "SEQUENCE",
          "CLASS", "STATUS", "TRANSP", "LOCATION", "DESCRIPTION", "ORGANIZER", "ATTENDEE", "COLOR", "URL",
          "RRULE", "EXDATE", "RECURRENCE-ID"}


# Without these an entry would change its meaning.
ESSENTIAL = {"UID", "SUMMARY", "DTSTART", "DTEND", "DURATION", "RRULE", "EXDATE", "RECURRENCE-ID", "CLASS", "STATUS"}


class Unsupported(ValueError):
    """One source entry cannot be represented; the message is safe to display."""


# --- Lines and components --------------------------------------------------

def _unfold(raw):
    """Unfold bytes first: a fold may split a multi-byte character."""
    if not raw or len(raw) > MAX_FILE or b"\x00" in raw:
        raise ValueError("Die Datei ist leer, ungültig oder größer als 2 MB.")
    lines = []
    for line in raw.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").split(b"\n"):
        if line.startswith((b" ", b"\t")) and lines:
            lines[-1].append(line[1:])
        elif line:
            lines.append([line])
        if len(lines) > MAX_LINES:
            raise ValueError("Die Datei hat zu viele Zeilen.")
    result = []
    for parts in lines:
        line = b"".join(parts)
        if len(line) > MAX_LINE:
            raise ValueError("Die Datei enthält eine zu lange Zeile.")
        text = line.decode("utf-8")
        if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127 for ch in text):
            raise ValueError("Die Datei enthält ungültige Steuerzeichen.")
        result.append(text)
    return result


def _property(line):
    match = LINE.fullmatch(line)
    if match is None:
        return None
    params = {name.upper(): value for name, value in PARAM.findall(match[2])}
    return match[1].upper(), params, match[3]


def _unreadable(line, current, stack):
    """Remember a malformed line; only structure and essential fields matter."""
    name = re.match(r"[\w-]*", line)[0].upper()
    if not stack or name in ("BEGIN", "END"):
        raise ValueError("Die Datei enthält eine ungültige Zeile.")
    if len(stack) == 2:
        current["unreadable"].add(name[:40] or "ohne Namen")


def _components(raw):
    """Return calendar properties, zone aliases and events; other components are only counted."""
    calendar, zones, events, ignored = {}, {}, [], set()
    stack, current, finished = [], None, False
    for line in _unfold(raw):
        parsed = _property(line)
        if parsed is None:
            _unreadable(line, current, stack)
            continue
        name, params, value = parsed
        if name == "BEGIN":
            kind = value.strip().upper()
            if finished or len(stack) >= MAX_DEPTH or (kind == "VCALENDAR") != (not stack):
                raise ValueError("Erwartet wird genau ein Kalender.")
            stack.append(kind)
            if len(stack) == 2:
                current = {"properties": [], "alarm": False, "unreadable": set()}
                if kind == "VEVENT":
                    events.append(current)
                elif kind != "VTIMEZONE":
                    ignored.add(kind)
            elif kind == "VALARM":
                current["alarm"] = True
        elif name == "END":
            if not stack or stack.pop() != value.strip().upper():
                raise ValueError("Die Kalenderdatei ist unvollständig oder falsch verschachtelt.")
            if len(stack) == 1 and value.strip().upper() == "VTIMEZONE":
                spec = {key: text for key, _, text in current["properties"]}
                zones[spec.get("TZID", "")] = spec.get("X-LIC-LOCATION", "")
            finished = not stack
        elif len(stack) == 1:
            calendar[name] = value
        elif len(stack) == 2:
            current["properties"].append((name, params, value))
        elif not stack:
            raise ValueError("Erwartet wird eine Kalenderdatei (ICS).")
    if not finished:
        raise ValueError("Erwartet wird eine vollständige Kalenderdatei (ICS).")
    return calendar, zones, events, ignored


# --- Values ----------------------------------------------------------------

def _text(value):
    return re.sub(r"\\([\\;,nN])", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


def _zone_name(tzid, zones):
    tzid = tzid.strip('"')
    # Some programs prefix IANA names, e.g. /freeassociation.sourceforge.net/Europe/Berlin.
    for name in (tzid, zones.get(tzid), WINDOWS_TO_OLSON.get(tzid), "/".join(tzid.split("/")[-2:])):
        try:
            event_zone(name)
            return name
        except (ValueError, OSError):
            continue
    raise Unsupported("Unbekannte Zeitzone in der Quelle.")


def _when(params, value, zones, notes):
    """(day, None, "") for a date, else (day, clock, zone) in the source's own zone."""
    value = value.strip()
    try:
        if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
            return datetime.strptime(value, "%Y%m%d").date(), None, ""
        naive = datetime.strptime(value.removesuffix("Z"), "%Y%m%dT%H%M%S")
    except ValueError:
        raise Unsupported("Datum oder Uhrzeit nicht lesbar.") from None
    if value.endswith("Z"):
        zone = "UTC"
    elif "TZID" in params:
        zone = _zone_name(params["TZID"], zones)
    else:
        zone = HOUSEHOLD_ZONE.key
        notes.add(f"Uhrzeit ohne Zeitzone, als {zone} übernommen")
    if naive.second:
        notes.add("Sekunden abgerundet")
    return naive.date(), naive.time().replace(second=0), zone


def _in_zone(when, zone):
    """The same moment in another zone ("" for an all-day series); plain dates stay dates."""
    day, clock, own = when
    if not zone and own == "UTC":
        # Some programs write limits of all-day series as the UTC time of a local midnight.
        zone = HOUSEHOLD_ZONE.key
    if clock is None or own == zone or not zone:
        return when
    local = series_instant(day, clock, event_zone(own)).astimezone(event_zone(zone))
    return local.date(), local.time(), zone


def _duration(value):
    match = re.fullmatch(r"\+?P(?:(\d{1,4})W)?(?:(\d{1,5})D)?(?:T(?:(\d{1,5})H)?(?:(\d{1,6})M)?(?:(\d{1,7})S)?)?", value.strip())
    if match is None or not any(match.groups()):
        raise Unsupported("Dauer nicht lesbar.")
    weeks, days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return timedelta(weeks=weeks, days=days), timedelta(hours=hours, minutes=minutes, seconds=seconds)


def _person(params, value):
    name = _text(params.get("CN", "").strip('"'))
    return " ".join((name or re.sub(r"(?i)^mailto:", "", value.strip())).split())


def _bounded(values, notes):
    result = {}
    for key, value in values.items():
        if len(value) > LIMITS[key]:
            value = value[:LIMITS[key] - 1].rstrip() + "…"
            notes.add("Langer Text gekürzt")
        if value:
            result[key] = value
    return result


# --- One event -------------------------------------------------------------

class _Source:
    """Convenient access to one VEVENT."""

    def __init__(self, component, zones, work):
        self.zones, self.notes, self.work = zones, set(), work
        self.properties = component["properties"]
        self.single = {}
        for name, params, value in self.properties:
            self.single.setdefault(name, (params, value))
        if component["alarm"]:
            self.notes.add("Alarm nicht übernommen, es gelten deine Erinnerungen")
        if component["unreadable"]:
            self.notes.add("Unlesbare Zeilen ausgelassen: " + ", ".join(sorted(component["unreadable"]))[:200])
        self.damaged = bool(component["unreadable"] & ESSENTIAL)
        lost = sorted({n for n, _, _ in self.properties if n not in SILENT and not n.startswith("X-")})
        if lost:
            self.notes.add("Nicht übernommen: " + ", ".join(lost)[:200])

    def value(self, name, default=""):
        return self.single.get(name, ({}, default))[1].strip()

    def spend(self, amount):
        if sum(self.work) >= MAX_WORK:
            raise Unsupported("Die Datei hat zu viele besondere Wiederholungsregeln. Bitte die Datei aufteilen.")
        self.work.append(amount)

    def all(self, name):
        return [(params, value) for key, params, value in self.properties if key == name]

    def when(self, name):
        return _when(*self.single[name], self.zones, self.notes)

    def days(self, name, zone):
        """Local days of a date list such as EXDATE."""
        items = [(params, item) for params, value in self.all(name) for item in value.split(",") if item.strip()]
        if len(items) > MAX_EXDATES:
            raise Unsupported("Zu viele Ausnahmen in einer Serie.")
        return {_in_zone(_when(params, item, self.zones, self.notes), zone)[0] for params, item in items}

    def info(self):
        description = _text(self.value("DESCRIPTION"))
        url = _text(self.value("URL"))
        if url and url not in description:
            description = (description + "\n\n" + url).strip()
        people = [_person(params, value) for params, value in self.all("ATTENDEE")]
        organizer = _person(*self.single["ORGANIZER"]) if "ORGANIZER" in self.single else ""
        return _bounded({"location": " ".join(_text(self.value("LOCATION")).split()), "description": description,
                         "organizer": organizer, "participants": ", ".join(dict.fromkeys(filter(None, people)))}, self.notes)


def _title(source):
    title = " ".join(_text(source.value("SUMMARY")).split())
    if not title:
        source.notes.add("Titel fehlt in der Quelle")
        return "Ohne Titel"
    if len(title) > 200:
        source.notes.add("Langer Text gekürzt")
        title = title[:199].rstrip() + "…"
    return title


def _end(source, start):
    """End in the zone of the start, or None for an unknown end."""
    day, clock, zone = start
    if "DTEND" in source.single:
        end = source.when("DTEND")
        if (end[1] is None) != (clock is None):
            raise Unsupported("Beginn und Ende passen nicht zusammen.")
        end = _in_zone(end, zone)
    elif "DURATION" in source.single:
        # Days keep the wall time across a clock change, hours are exact.
        days, hours = _duration(source.value("DURATION"))
        if clock is None:
            end = (day + days + hours, None, "")
        else:
            local = (series_instant(day + days, clock, event_zone(zone)) + hours).astimezone(event_zone(zone))
            if "RRULE" in source.single:
                # A series has one end in wall time; the clock change of its first day must not shift all others.
                nominal = datetime.combine(day, clock) + days + hours
                if nominal != local.replace(tzinfo=None):
                    source.notes.add("Dauer in Ortszeit übernommen, bei Zeitumstellung kann das Ende abweichen")
                local = nominal
            end = (local.date(), local.time().replace(second=0), zone)
    elif clock is None:
        end = (day + timedelta(days=1), None, "")
    else:
        return None
    if end[:2] == (day, clock):
        # A zero-length entry marks a moment; an all-day one means that day.
        return None if clock is not None else (day + timedelta(days=1), None, "")
    if (end[0], end[1] or time()) < (day, clock or time()):
        raise Unsupported("Das Ende liegt vor dem Beginn.")
    return end


def _timing(source):
    start = source.when("DTSTART")
    end = _end(source, start)
    if not all(1900 <= when[0].year <= 2100 for when in (start, end) if when):
        raise Unsupported("Termin außerhalb von 1900 bis 2100.")
    return start, end


def _fields(title, start, end, day=None):
    """Form values of one concrete entry, optionally moved to another day of its series."""
    first, clock, zone = start
    shift = (day or first) - first
    fields = {"title": title, "start": (first + shift).isoformat(),
              "end": ((end or start)[0] + shift).isoformat(), "zone": zone,
              "start_time": clock.strftime("%H:%M") if clock else "",
              "end_time": end[1].strftime("%H:%M") if end and end[1] else ""}
    if clock and end is None:
        fields["open_end"] = True
    return fields


# --- Recurrence ------------------------------------------------------------

def _rule(value):
    rule = {}
    for part in value.upper().split(";"):
        key, _, text = part.partition("=")
        if not text or key in rule:
            raise Unsupported("Wiederholungsregel nicht lesbar.")
        rule[key] = text
    known = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "WKST", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS"}
    if set(rule) - known or (rule.get("FREQ") == "DAILY" and "BYSETPOS" in rule) or rule.get("FREQ") not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        raise Unsupported("Diese Wiederholungsregel wird nicht unterstützt.")
    return rule


def _numbers(rule, key, low, high):
    values = [int(v) for v in rule.get(key, "").split(",") if re.fullmatch(r"[+-]?\d{1,4}", v)]
    if key in rule and (len(values) != rule[key].count(",") + 1 or not all(low <= v <= high and v for v in values)):
        raise Unsupported("Wiederholungsregel nicht lesbar.")
    return values


def _by_day(rule):
    result = []
    for item in filter(None, rule.get("BYDAY", "").split(",")):
        match = re.fullmatch(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)", item)
        if match is None or match[1] in ("0", "+0", "-0", "00"):
            raise Unsupported("Wiederholungsregel nicht lesbar.")
        result.append(weekday(WEEKDAYS.index(match[2]), int(match[1]) if match[1] else None))
    return result


def _native(rule, start, by_day):
    """The planner's own frequency for this rule and its weekdays, or None."""
    if _numbers(rule, "INTERVAL", 1, 9999) not in ([], [1]) or "BYSETPOS" in rule or any(d.n for d in by_day):
        return None, ()
    freq, months, days = rule["FREQ"], _numbers(rule, "BYMONTH", 1, 12), _numbers(rule, "BYMONTHDAY", -31, 31)
    if freq in ("DAILY", "WEEKLY"):
        if months or days:
            return None, ()
        if freq == "DAILY" and not by_day:
            return "daily", ()
        return "weekly", sorted({d.weekday for d in by_day} or {start.weekday()})
    if by_day or days not in ([], [start.day]):
        return None, ()
    if freq == "MONTHLY" or (days and not months):
        # A yearly rule with only a day of the month applies to every month.
        return (None if months else "monthly"), ()
    return ("yearly" if months in ([], [start.month]) else None), ()


def _shifted(day, years):
    return day.replace(year=day.year + years)


def _until(rule, start, zones):
    """Last local day and time of the rule, or None. Without own zone it is local time of the series."""
    if "UNTIL" not in rule:
        return None
    until = _when({}, rule["UNTIL"], zones, set())
    if rule["UNTIL"].strip().endswith("Z"):
        until = _in_zone(until, start[2])
    return until[0], until[1] if until[1] and start[1] else time(23, 59)


def _rule_days(rule, by_day, start, until):
    """All days of a finite rule, evaluated in the local time of the series."""
    day, clock, _ = start
    options = {"until": datetime(2100 + RULE_SHIFT, 12, 31, 23, 59)}
    if until:
        last = min(until[0], datetime(2100, 12, 31).date())
        options["until"] = datetime.combine(_shifted(last, RULE_SHIFT), until[1])
    if "COUNT" in rule:
        options["count"] = _numbers(rule, "COUNT", 1, 9999)[0]
    rows = rrule({"DAILY": DAILY, "WEEKLY": WEEKLY, "MONTHLY": MONTHLY, "YEARLY": YEARLY}[rule["FREQ"]],
                 dtstart=datetime.combine(_shifted(day, RULE_SHIFT), clock or time()), interval=(_numbers(rule, "INTERVAL", 1, 9999) or [1])[0],
                 wkst=WEEKDAYS.index(rule["WKST"]) if rule.get("WKST") in WEEKDAYS else 0,
                 byweekday=by_day or None, bymonthday=_numbers(rule, "BYMONTHDAY", -31, 31) or None,
                 bymonth=_numbers(rule, "BYMONTH", 1, 12) or None,
                 bysetpos=_numbers(rule, "BYSETPOS", -366, 366) or None, **options)
    days = [_shifted(at.date(), -RULE_SHIFT) for at in islice(rows, MAX_DAYS + 1)]
    if len(days) > MAX_DAYS:
        raise Unsupported(f"Die Serie hat mehr als {MAX_DAYS} Termine.")
    return days


def _finite_days(source, rule, by_day, start, frequency):
    until = _until(rule, start, source.zones)
    if until and until < (start[0], start[1] or time()):
        raise Unsupported("Die Serie endet in der Quelle vor ihrem ersten Termin.")
    if frequency is None:
        source.spend(FILTER_WORK if {"BYMONTH", "BYMONTHDAY", "BYSETPOS"} & set(rule) else 1)
    days = _rule_days(rule, by_day, start, until)
    if not days:
        if frequency is None:
            source.spend(EMPTY_WORK)
        raise Unsupported("Die Wiederholungsregel ergibt keinen Termin.")
    return days


def _unmatched_start(source, first, matches):
    """The first appointment always counts, even when its own rule skips it."""
    if matches:
        return []
    source.notes.add("Der erste Termin passt nicht zur Wiederholungsregel und steht einzeln")
    return [(first, "none", 1)]


def _pieces(source, start):
    """Split a rule into planner series: (first day, frequency, count or None for no end)."""
    rule, first = _rule(source.value("RRULE")), start[0]
    by_day = _by_day(rule)
    frequency, weekdays = _native(rule, first, by_day)
    if "COUNT" not in rule and "UNTIL" not in rule:
        if frequency is None:
            raise Unsupported("Eine Serie ohne Ende mit dieser Wiederholungsregel ist nicht abbildbar.")
        if frequency != "weekly":
            return [(first, frequency, None)]
        pieces = [(first + timedelta(days=(w - first.weekday()) % 7), frequency, None) for w in weekdays]
        return sorted(pieces + _unmatched_start(source, first, first.weekday() in weekdays))
    days = _finite_days(source, rule, by_day, start, frequency)
    extra = _unmatched_start(source, first, first in days)
    if extra and "COUNT" in rule:
        days = days[:-1]
    if frequency == "weekly":
        groups = [[d for d in days if d.weekday() == w] for w in weekdays]
    else:
        groups = [days]
    result = []
    for group in groups if frequency else ():
        for n in range(0, len(group), MAX_COUNT):
            chunk = group[n:n + MAX_COUNT]
            result.append((chunk[0], frequency, len(chunk)) if len(chunk) > 1 else (chunk[0], "none", 1))
            if len(chunk) > 1 and occurrence_days(chunk[0], frequency, len(chunk)) != chunk:
                raise Unsupported("Diese Wiederholungsregel wird nicht unterstützt.")
    if frequency is None:
        if len(days) > MAX_SINGLES:
            raise Unsupported(f"Mit dieser Wiederholungsregel sind höchstens {MAX_SINGLES} Termine möglich.")
        source.notes.add("Besondere Wiederholung, als Einzeltermine übernommen")
        result = [(d, "none", 1) for d in days]
    return sorted(result + extra)


def _covered(piece, days):
    """Those of the given days on which this piece takes place, in order."""
    first, frequency, count = piece
    if count is not None:
        return sorted(set(occurrence_days(first, frequency, count)) & set(days))
    series = SimpleNamespace(start=first, frequency=frequency, repeat_count=None)
    return sorted(day for day in days if series_contains(series, [day.isoformat()]))


# --- Entries ---------------------------------------------------------------

def _entry(source, fields, part=""):
    color = source.value("COLOR")
    if color and not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
        source.notes.add("Farbe nicht übernommen")
        color = ""
    return {"uid": source.value("UID"), "part": part, "fields": {**fields, **({"color": color.upper()} if color else {})},
            "frequency": "none", "repeat_count": 1, "cancelled": [], "overrides": {}, "info": source.info()}


def _changed(source, master_zone, series_info):
    """(original day, None when cancelled, else form values) of one RECURRENCE-ID component."""
    if "RANGE" in source.single["RECURRENCE-ID"][0]:
        raise Unsupported("Eine Änderung für alle folgenden Serientermine ist nicht abbildbar.")
    day = _in_zone(source.when("RECURRENCE-ID"), master_zone)[0]
    if source.value("STATUS").upper() == "CANCELLED":
        return day, None
    if series_info is not None and source.info() != series_info:
        source.notes.add("Eigene Orts- oder Textangaben einzelner Serientermine nicht übernommen")
    return day, _fields(_title(source), *_timing(source))


def _series(source, changes):
    """All planner entries of one UID: its rule, exclusions and changed occurrences."""
    title, (start, end) = _title(source), _timing(source)
    pieces = _pieces(source, start) if "RRULE" in source.single else [(start[0], "none", 1)]
    excluded, info, moved = source.days("EXDATE", start[2]), source.info(), {}
    for change in changes:
        day, fields = _changed(change, start[2], info)
        source.notes |= change.notes
        if fields is None:
            excluded.add(day)
        else:
            moved[day] = (fields, change)
    excluded -= set(moved)
    entries = []
    for piece in pieces:
        first, frequency, count = piece
        own = {day: moved.pop(day) for day in _covered(piece, moved)}
        skipped = [day.isoformat() for day in _covered(piece, excluded)]
        if len(own) > MAX_OVERRIDES or len(skipped) > MAX_CANCELLED:
            raise Unsupported("Zu viele Ausnahmen in einer Serie.")
        if frequency == "none" and skipped:
            continue
        # The first piece keeps the plain UID, so its identity never depends on the split.
        entry = _entry(source, _fields(title, start, end, first), first.isoformat() if entries or piece != pieces[0] else "")
        if frequency == "none":
            for fields, _ in own.values():
                entry["fields"].update({"open_end": False, **fields})
        else:
            entry.update(frequency=frequency, repeat_count=count, cancelled=skipped,
                         overrides={day.isoformat(): fields for day, (fields, _) in own.items()})
        entries.append(entry)
    # A changed occurrence outside the rule still is a real appointment.
    entries += [_entry(change, fields, day.isoformat()) for day, (fields, change) in moved.items()]
    if not entries:
        raise Unsupported("Alle Termine sind in der Quelle ausgenommen.")
    return entries


def _group(sources, visibility):
    """Entries of all components sharing one UID."""
    masters = [s for s in sources if "RECURRENCE-ID" not in s.single]
    changes = [s for s in sources if "RECURRENCE-ID" in s.single]
    if any(s.damaged for s in sources):
        raise Unsupported("Eine wichtige Angabe ist in der Quelle nicht lesbar.")
    if any("DTSTART" not in s.single for s in sources):
        raise Unsupported("Der Beginn fehlt in der Quelle.")
    if len(masters) > 1:
        raise Unsupported("Dieselbe UID steht mehrfach in der Datei.")
    if visibility == "shared" and any(s.value("CLASS").upper() == "PRIVATE" for s in sources):
        raise Unsupported("In der Quelle als privat gekennzeichnet. Bitte privat importieren.")
    if masters and masters[0].value("STATUS").upper() == "CANCELLED":
        raise Unsupported("In der Quelle abgesagt.")
    if any(s.value("STATUS").upper() == "TENTATIVE" for s in sources):
        sources[0].notes.add("In der Quelle vorläufig")
    if masters:
        return _series(masters[0], changes)
    entries = []
    for source in changes:
        day, fields = _changed(source, source.when("DTSTART")[2], None)
        if fields is not None:
            entries.append(_entry(source, fields, day.isoformat()))
    if not entries:
        raise Unsupported("In der Quelle abgesagt.")
    return entries


def _hint(source):
    """Title and raw start for an entry that cannot be imported."""
    value = source.value("DTSTART")[:8]
    try:
        value = datetime.strptime(value, "%Y%m%d").date().isoformat()
    except ValueError:
        value = ""
    return {"title": _title(source), "start": value, "end": value, "zone": "", "start_time": "", "end_time": ""}


def parse_calendar(raw, visibility):
    """All entries of the file in stable order; entries with ``problem`` cannot be imported."""
    if visibility not in ("private", "shared"):
        raise ValueError("Ungültige Sichtbarkeit.")
    calendar, zones, components, ignored = _components(raw)
    if calendar.get("VERSION", "").strip() != "2.0" or not components:
        raise ValueError("Erwartet wird ein ICS-2.0-Kalender mit Terminen.")
    if calendar.get("CALSCALE", "GREGORIAN").strip().upper() != "GREGORIAN":
        raise ValueError("Nur der gregorianische Kalender wird unterstützt.")
    # Never act on scheduling messages; invitations have their own import.
    if calendar.get("METHOD", "PUBLISH").strip().upper() != "PUBLISH":
        raise ValueError("Einladungen und Absagen bitte über „+ Einladung“ übernehmen.")
    if len(components) > MAX_EVENTS:
        raise ValueError(f"Höchstens {MAX_EVENTS} Termine je Datei. Bitte die Datei aufteilen.")
    groups, work = {}, []
    for n, component in enumerate(components):
        source = _Source(component, zones, work)
        uid = source.value("UID")
        valid = uid and len(uid) <= 512
        groups.setdefault(uid if valid else n, []).append(source)
    result = []
    for key, sources in groups.items():
        problem = ""
        try:
            if isinstance(key, int):
                raise Unsupported("Die Kennung (UID) fehlt oder ist ungültig.")
            entries = _group(sources, visibility)
        except (Unsupported, OverflowError) as error:
            problem = str(error) if isinstance(error, Unsupported) else "Termin außerhalb des unterstützten Zeitraums."
            entries = [{"uid": str(key), "part": "", "fields": _hint(sources[0]), "frequency": "none", "repeat_count": 1,
                        "cancelled": [], "overrides": {}, "info": {}}]
        notes = sorted(set().union(*(s.notes for s in sources)))
        result += [{**entry, "notes": notes, "problem": problem} for entry in entries]
    if len(result) > MAX_EVENTS:
        raise ValueError(f"Die Serien ergeben mehr als {MAX_EVENTS} Einträge. Bitte die Datei aufteilen.")
    if ignored:
        result[0]["notes"].append("Andere Inhalte der Datei nicht übernommen: " + ", ".join(sorted(ignored))[:100])
    return result
