"""Deterministic German intent parser and clarification rules for the Butler.

Handles unambiguous everyday calendar, task, and shopping requests locally
without calling an LLM. Missing required parameters trigger targeted
clarification questions instead of escalating to a larger model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")

WEEKDAYS = {
    "montag": 0, "dienstag": 1, "mittwoch": 2, "donnerstag": 3,
    "freitag": 4, "samstag": 5, "sonnabend": 5, "sonntag": 6,
}
MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8, "september": 9,
    "oktober": 10, "november": 11, "dezember": 12,
}

ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DE_DATE_RE = re.compile(
    r"\b(\d{1,2})\.\s*(?:(\d{1,2})\.|(" + "|".join(MONTHS) + r"))\s*(\d{4})?\b",
    re.IGNORECASE,
)
TIME_RANGE_RE = re.compile(
    r"\b(?:von\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr\s*)?(?:bis|-)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\b",
    re.IGNORECASE,
)
TIME_SINGLE_RE = re.compile(r"\b(?:um|ab)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\b", re.IGNORECASE)
CLOCK_RE = re.compile(r"\b(\d{1,2})[:](\d{2})\s*(?:uhr)?\b", re.IGNORECASE)

PRIVATE_HINTS = re.compile(
    r"\b(privat(?:e|en|er|es)?|nur\s+für\s+mich|persönlich(?:e|en)?)\b", re.IGNORECASE
)
SHARED_HINTS = re.compile(
    r"\b(gemeinsam(?:e|en|er|es)?|unsere(?:r|n)?|familie(?:n)?)\b", re.IGNORECASE
)
ALL_DAY_HINTS = re.compile(r"\b(ganztägig|ganztags|den\s+ganzen\s+tag)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedIntent:
    """Result of local intent recognition.

    mode:
      - "action": unambiguous structured Familienweber operation
      - "clarify": recognized everyday request missing required parameter(s)
      - "none": not a deterministic everyday command (route to model)
    """
    mode: str
    kind: str = ""
    action: str = ""
    visibility: str = "shared"
    fields: dict = field(default_factory=dict)
    query: str = ""
    day: str = ""
    days: int = 7
    needs_confirmation: bool = False
    clarification: str = ""
    summary: str = ""


def _clean(text: str) -> str:
    return " ".join((text or "").split()).strip()


def _visibility(text: str) -> str:
    if PRIVATE_HINTS.search(text):
        return "private"
    return "shared"


def _next_weekday(today: date, weekday: int, *, force_next_week: bool = False) -> date:
    delta = (weekday - today.weekday()) % 7
    if delta == 0 and force_next_week:
        delta = 7
    elif delta == 0:
        delta = 0
    return today + timedelta(days=delta)


def resolve_date(text: str, today: date) -> tuple[date | None, tuple[int, int] | None]:
    """Extract one explicit German date or relative day from text."""
    lower = text.casefold()
    m = ISO_DATE_RE.search(text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), m.span()
        except ValueError:
            return None, None
    m = DE_DATE_RE.search(text)
    if m:
        day_num = int(m[1])
        month_num = int(m[2]) if m[2] else MONTHS[m[3].casefold()]
        year_num = int(m[4]) if m[4] else today.year
        try:
            candidate = date(year_num, month_num, day_num)
            if not m[4] and candidate < today:
                candidate = date(year_num + 1, month_num, day_num)
            return candidate, m.span()
        except ValueError:
            return None, None
    for word, offset in (("übermorgen", 2), ("morgen", 1), ("heute", 0)):
        hit = re.search(rf"\b{word}\b", lower)
        if hit:
            return today + timedelta(days=offset), hit.span()
    wd_re = re.compile(r"\b(nächsten?\s+|kommenden?\s+)?(" + "|".join(WEEKDAYS) + r")\b", re.IGNORECASE)
    hit = wd_re.search(text)
    if hit:
        target = _next_weekday(today, WEEKDAYS[hit[2].casefold()], force_next_week=bool(hit[1]))
        return target, hit.span()
    return None, None


def _fmt_time(hour: int, minute: int) -> str | None:
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour, minute).strftime("%H:%M")
    return None


def resolve_times(text: str) -> tuple[str | None, str | None, bool, tuple[int, int] | None]:
    """Return (start_time, end_time, open_end, span)."""
    m = TIME_RANGE_RE.search(text)
    if m:
        start = _fmt_time(int(m[1]), int(m[2] or 0))
        end = _fmt_time(int(m[3]), int(m[4] or 0))
        if start and end and start < end:
            return start, end, False, m.span()
    m = TIME_SINGLE_RE.search(text) or CLOCK_RE.search(text)
    if m:
        start = _fmt_time(int(m[1]), int(m[2] or 0))
        if start:
            return start, None, True, m.span()
    return None, None, False, None


def _strip_spans(text: str, spans: list[tuple[int, int] | None]) -> str:
    kept = [sp for sp in spans if sp is not None]
    if not kept:
        return text
    out = text
    for start, end in sorted(kept, reverse=True):
        out = out[:start] + " " + out[end:]
    return " ".join(out.split())


def _clean_title(raw: str) -> str:
    text = raw.strip(" \t\n\"'„“:,-.?!")
    text = re.sub(r"^(?:den|die|das|ein|eine|einen|einem|einer)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:bitte|mal|kurz|noch|am|an|für|auf|in|zu|zum|zur)\s*$", "", text, flags=re.IGNORECASE)
    return " ".join(text.split()).strip(" \t\"'„“:,-.?!")[:200]


def _parse_context_action(phrase: str, context_message: dict | None, today: date) -> ParsedIntent | None:
    lower = phrase.casefold()
    task_hit = re.search(r"\bmach\s+daraus\s+eine\s+(private\s+)?aufgabe\b|\bals\s+(private\s+)?aufgabe\s+anlegen\b", lower)
    shop_hit = re.search(r"\b(?:setz|pack)\s+das\s+auf\s+(?:die|unsere)\s+einkaufsliste\b|\bmach\s+daraus\s+einen\s+einkauf\b", lower)
    event_hit = re.search(r"\bmach\s+daraus\s+einen\s+(privaten\s+)?termin\b", lower)
    if not (task_hit or shop_hit or event_hit):
        return None
    if not context_message or not (context_message.get("body") or "").strip():
        return ParsedIntent(
            mode="clarify",
            clarification="Welche Nachricht meinst du? Tippe im Familiengespräch bei einer Nachricht auf „Als Kontext“ oder nenne den Inhalt direkt.",
        )
    ctx_body = _clean(context_message["body"])
    vis = _visibility(phrase)
    if shop_hit:
        title = _clean_title(ctx_body[:120])
        return ParsedIntent(
            mode="action", kind="shopping", action="create", visibility=vis,
            fields={"title": title},
            summary=f"Einkauf „{title}“ auf die Liste setzen",
        )
    if task_hit:
        due, due_span = resolve_date(phrase + " " + ctx_body, today)
        title = _clean_title(ctx_body[:160])
        fields = {"title": title}
        if due is not None:
            fields["due"] = due.isoformat()
        return ParsedIntent(
            mode="action", kind="task", action="create", visibility=vis,
            fields=fields,
            summary=f"Aufgabe „{title}“ anlegen" + (f" (fällig {due.strftime('%d.%m.%Y')})" if due else ""),
        )
    day_val, day_span = resolve_date(phrase + " " + ctx_body, today)
    start_t, end_t, open_end, _ = resolve_times(_strip_spans(phrase + " " + ctx_body, [day_span]))
    if day_val is None:
        return ParsedIntent(
            mode="clarify",
            clarification="Für welches Datum soll ich den Termin aus der Nachricht anlegen?",
        )
    title = _clean_title(ctx_body[:160])
    fields = {"title": title, "start": day_val.isoformat()}
    if start_t:
        fields["start_time"] = start_t
        fields["zone"] = "Europe/Berlin"
        if end_t:
            fields["end_time"] = end_t
        elif open_end:
            fields["open_end"] = True
    return ParsedIntent(
        mode="action", kind="event", action="create", visibility=vis,
        fields=fields,
        summary=f"Termin „{title}“ am {day_val.strftime('%d.%m.%Y')} anlegen",
    )


def _parse_reads(phrase: str, today: date) -> ParsedIntent | None:
    lower = phrase.casefold().rstrip("?!.")
    if re.search(r"\b(was\s+steht|was\s+haben\s+wir|was\s+habe\s+ich|tagesplan|familienübersicht)\b", lower):
        if "einkauf" in lower:
            return ParsedIntent(mode="action", kind="shopping", action="search")
        if "aufgabe" in lower:
            return ParsedIntent(mode="action", kind="task", action="search")
        day_val, _ = resolve_date(lower, today)
        if "woche" in lower or "7 tage" in lower or "sieben tage" in lower:
            return ParsedIntent(mode="action", kind="event", action="search", day=today.isoformat(), days=7)
        target_day = (day_val or today).isoformat()
        if "kalender" in lower or "termin" in lower:
            return ParsedIntent(mode="action", kind="event", action="search", day=target_day, days=1)
        return ParsedIntent(mode="action", kind="event", action="day_plan", day=target_day, days=1)
    if re.fullmatch(r"(?:was\s+steht\s+auf\s+(?:der|unserer|meiner)\s+)?(?:familien)?einkaufsliste", lower):
        return ParsedIntent(mode="action", kind="shopping", action="search")
    if re.search(r"\b(?:welche\s+(?:familien)?aufgaben|offene\s+aufgaben)\b", lower):
        return ParsedIntent(mode="action", kind="task", action="search")
    return None


def _parse_shopping_create(phrase: str) -> ParsedIntent | None:
    patterns = (
        r"^(?:bitte\s+)?(?:setz(?:e)?|pack(?:e)?|schreib(?:e)?|tu(?:e)?)\s+(.+?)\s+auf\s+(?:die|unsere|meine)\s+(?:familien)?einkaufsliste$",
        r"^(?:bitte\s+)?(?:einkaufsliste|einkauf)\s*:\s*(.+)$",
        r"^(?:bitte\s+)?(?:wir\s+brauchen|noch\s+einkaufen)\s*[: ]+(.+)$",
    )
    for pat in patterns:
        m = re.fullmatch(pat, phrase, re.IGNORECASE)
        if not m:
            continue
        raw = m[1].strip()
        vis = _visibility(phrase)
        qty_match = re.match(r"^(\d+(?:[.,]\d+)?\s*(?:x|l|liter|kg|g|packung(?:en)?|flaschen?|stück|stk)?)\s+(.+)$", raw, re.IGNORECASE)
        fields = {}
        if qty_match and len(qty_match[2].strip()) >= 2:
            fields["quantity"] = qty_match[1].strip()[:100]
            fields["title"] = _clean_title(qty_match[2])
        else:
            fields["title"] = _clean_title(raw)
        if not fields["title"]:
            return ParsedIntent(mode="clarify", clarification="Was genau soll auf die Einkaufsliste?")
        return ParsedIntent(
            mode="action", kind="shopping", action="create", visibility=vis,
            fields=fields, summary=f"„{fields['title']}“ auf die Einkaufsliste setzen",
        )
    return None


def _parse_task_create(phrase: str, today: date) -> ParsedIntent | None:
    patterns = (
        r"^(?:bitte\s+)?(?:leg(?:e)?|erstell(?:e)?|mach(?:e)?)\s+(?:eine\s+)?(?:(private|gemeinsame)\s+)?aufgabe(?:\s+an)?\s*[: ]*(.*)$",
        r"^(?:bitte\s+)?(?:neue\s+)?(?:(private|gemeinsame)\s+)?aufgabe\s*:\s*(.+)$",
    )
    for pat in patterns:
        m = re.fullmatch(pat, phrase, re.IGNORECASE)
        if not m:
            continue
        vis = "private" if (m[1] or "").casefold() == "private" else _visibility(phrase)
        rest = (m[2] or "").strip()
        due, due_span = resolve_date(rest, today)
        title = _clean_title(re.sub(r"\b(?:bis|am|für)\s*$", "", _strip_spans(rest, [due_span]), flags=re.IGNORECASE))
        title = re.sub(r"\s+an$", "", title, flags=re.IGNORECASE).strip()
        if not title:
            return ParsedIntent(mode="clarify", clarification="Wie soll die neue Aufgabe heißen?")
        fields = {"title": title}
        if due is not None:
            fields["due"] = due.isoformat()
        return ParsedIntent(
            mode="action", kind="task", action="create", visibility=vis,
            fields=fields,
            summary=f"Aufgabe „{title}“ anlegen" + (f" (fällig {due.strftime('%d.%m.%Y')})" if due else ""),
        )
    return None


def _parse_event_create(phrase: str, today: date) -> ParsedIntent | None:
    if not re.search(r"\btermin\b", phrase, re.IGNORECASE):
        return None
    if not re.search(r"\b(leg(?:e)?|trag(?:e)?|erstell(?:e)?|mach(?:e)?|neu(?:er|en)?|anlegen|eintragen)\b", phrase, re.IGNORECASE):
        return None
    if re.search(r"\b(lösch|entfern|absag|änder|verschieb)\w*\b", phrase, re.IGNORECASE):
        return None
    vis = _visibility(phrase)
    day_val, day_span = resolve_date(phrase, today)
    without_day = _strip_spans(phrase, [day_span])
    start_t, end_t, open_end, time_span = resolve_times(without_day)
    all_day = bool(ALL_DAY_HINTS.search(phrase))
    remainder = _strip_spans(without_day, [time_span])
    remainder = re.sub(
        r"\b(bitte|leg(?:e)?|trag(?:e)?|erstell(?:e)?|mach(?:e)?|ein(?:en)?|neu(?:er|en)?|"
        r"privat(?:en|er|e)?|gemeinsam(?:en|er|e)?|termin|anlegen|eintragen|ein|an|am|für|"
        r"ganztägig|ganztags|den\s+ganzen\s+tag|im\s+kalender|in\s+den\s+kalender)\b",
        " ", remainder, flags=re.IGNORECASE,
    )
    title = _clean_title(remainder)
    if day_val is None:
        return ParsedIntent(
            mode="clarify",
            clarification="Für welches Datum soll ich den Termin anlegen?",
        )
    if not title:
        when = day_val.strftime("%d.%m.%Y") + (f" um {start_t} Uhr" if start_t else "")
        return ParsedIntent(
            mode="clarify",
            clarification=f"Wie soll der Termin am {when} heißen?",
        )
    if start_t is None and not all_day:
        return ParsedIntent(
            mode="clarify",
            clarification=f"Um welche Uhrzeit beginnt „{title}“ am {day_val.strftime('%d.%m.%Y')} (oder ganztägig)?",
        )
    fields = {"title": title, "start": day_val.isoformat()}
    if start_t is not None:
        fields["start_time"] = start_t
        fields["zone"] = "Europe/Berlin"
        if end_t is not None:
            fields["end_time"] = end_t
        elif open_end:
            fields["open_end"] = True
    return ParsedIntent(
        mode="action", kind="event", action="create", visibility=vis,
        fields=fields,
        summary=f"Termin „{title}“ am {day_val.strftime('%d.%m.%Y')}"
        + (f" ab {start_t} Uhr" if start_t and open_end else f" {start_t}–{end_t}" if start_t else " (ganztägig)")
        + " anlegen",
    )


def _parse_destructive_or_completion(phrase: str, today: date) -> ParsedIntent | None:
    done = re.fullmatch(
        r"^(?:bitte\s+)?(?:hake|hak|markier(?:e)?|erledig(?:e)?)\s+(.+?)(?:\s+auf\s+der\s+einkaufsliste)?\s*(?:ab|als\s+erledigt)?$",
        phrase, re.IGNORECASE,
    )
    if done and re.search(r"\b(hake|hak|erledig|ab)\b", phrase, re.IGNORECASE):
        raw = done[1]
        kind = "shopping" if "einkauf" in phrase.casefold() else "task"
        title = _clean_title(re.sub(r"\b(aufgabe|einkauf|artikel)\b", "", raw, flags=re.IGNORECASE))
        if not title:
            return ParsedIntent(mode="clarify", clarification="Welchen Eintrag soll ich als erledigt markieren?")
        return ParsedIntent(
            mode="action", kind=kind, action="completion", query=title,
            fields={"done": True}, summary=f"„{title}“ als erledigt markieren",
        )
    rem = re.fullmatch(
        r"^(?:bitte\s+)?(?:lösch(?:e)?|entfern(?:e)?)\s+(?:den\s+|die\s+)?(termin|aufgabe|einkauf|artikel)\s+(.+)$",
        phrase, re.IGNORECASE,
    )
    if rem:
        kind_word = rem[1].casefold()
        kind = "event" if kind_word == "termin" else "task" if kind_word == "aufgabe" else "shopping"
        day_val, day_span = resolve_date(rem[2], today)
        title = _clean_title(_strip_spans(rem[2], [day_span]))
        if not title:
            return ParsedIntent(mode="clarify", clarification="Welchen Eintrag genau soll ich löschen?")
        return ParsedIntent(
            mode="action", kind=kind, action="remove", query=title,
            day=(day_val or today).isoformat(), days=31,
            needs_confirmation=True,
            summary=f"{rem[1].capitalize()} „{title}“ endgültig löschen",
        )
    return None


def parse_everyday_intent(text: str, *, context_message: dict | None = None, today: date | None = None) -> ParsedIntent:
    """Parse clear everyday Familienweber requests deterministically."""
    phrase = _clean(text)
    if not phrase or len(phrase) > 500:
        return ParsedIntent(mode="none")
    ref_day = today or datetime.now(ZONE).date()
    for parser in (
        lambda: _parse_context_action(phrase, context_message, ref_day),
        lambda: _parse_reads(phrase, ref_day),
        lambda: _parse_shopping_create(phrase),
        lambda: _parse_task_create(phrase, ref_day),
        lambda: _parse_event_create(phrase, ref_day),
        lambda: _parse_destructive_or_completion(phrase, ref_day),
    ):
        result = parser()
        if result is not None:
            return result
    return ParsedIntent(mode="none")
