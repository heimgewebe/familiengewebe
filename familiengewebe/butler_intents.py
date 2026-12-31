"""Deterministic German intent parser and bound clarification rules for the Butler.

Shares the strict imperative write guards with NABU family_read:
- Negations, questions/hypotheticals, ambiguous relative dates, and multi-action
  conjunctions never execute a write.
- Date/time spans are matched directly on the original string (never via
  casefold() index offsets, preserving characters like 'ß' in 'Straße').
- Titles preserve internal prepositions ('Geschenk für Oma').
- Summaries explicitly state visibility ('Gemeinsamer' vs 'Privater').
- Incomplete requests emit a structured draft bound to member, turn, and TTL.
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
WEEKDAY_LABELS = {
    0: "Montag", 1: "Dienstag", 2: "Mittwoch", 3: "Donnerstag",
    4: "Freitag", 5: "Samstag", 6: "Sonntag",
}
MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4,
    "mai": 5, "juni": 6, "juli": 7, "august": 8, "september": 9,
    "oktober": 10, "november": 11, "dezember": 12,
}

NEGATION_RE = re.compile(
    r"\b(?:nicht|nichts|nie|niemals|kein|keine|keinen|keinem|keiner|keines|ohne)\b",
    re.IGNORECASE,
)
MULTI_CMD_RE = re.compile(
    r"\b(?:und|oder|sowie|außerdem|danach|anschließend)\b|;",
    re.IGNORECASE,
)
QUESTION_START_RE = re.compile(
    r"^(?:wie|was|wann|wo|warum|wieso|weshalb|wer|welche[rsmn]?|"
    r"kann\s+ich|können\s+wir|könnte\s+ich|könnten\s+wir|würdest\s+du|"
    r"wenn\s+ich|angenommen)\b",
    re.IGNORECASE,
)
SOLL_ICH_RE = re.compile(r"^(?:soll\s+ich|sollen\s+wir|sollte\s+ich)\b", re.IGNORECASE)
WRITE_SIGNAL_RE = re.compile(
    r"\b(?:setz(?:e)?|pack(?:e)?|schreib(?:e)?|tu(?:e)?|leg(?:e)?|trag(?:e)?|"
    r"erstell(?:e)?|mach(?:e)?|hake|hak|markier(?:e)?|erledig(?:e)?|lösch(?:e)?|"
    r"entfern(?:e)?|einkaufsliste|termin|aufgabe)\b",
    re.IGNORECASE,
)

AMBIGUOUS_WEEKDAY_RE = re.compile(
    r"\b(?:am\s+|bis\s+|für\s+)?(nächste[nrsm]?|kommende[nrsm]?|diese[nrsm]?|übernächste[nrsm]?)\s+("
    + "|".join(WEEKDAYS) + r")\b",
    re.IGNORECASE,
)
VAGUE_TIME_RE = re.compile(
    r"\b(?:irgendwann|bald|demnächst|nächste\s+woche|gelegentlich)\b",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"\b(?:am\s+|bis\s+|für\s+)?(\d{4})-(\d{2})-(\d{2})\b", re.IGNORECASE)
DE_DATE_RE = re.compile(
    r"\b(?:am\s+|bis\s+|für\s+)?(\d{1,2})\.\s*(?:(\d{1,2})\.|(" + "|".join(MONTHS) + r"))\s*(\d{4})?(?!\d)",
    re.IGNORECASE,
)
REL_DAY_RE = re.compile(r"\b(übermorgen|morgen|heute)\b", re.IGNORECASE)
PLAIN_WEEKDAY_RE = re.compile(
    r"\b(?:am\s+|bis\s+|für\s+)?(" + "|".join(WEEKDAYS) + r")\b",
    re.IGNORECASE,
)

TIME_RANGE_RE = re.compile(
    r"\b(?:von\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr\s*)?(?:bis|-)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\b",
    re.IGNORECASE,
)
TIME_SINGLE_RE = re.compile(r"\b(?:um|ab)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr)?\b", re.IGNORECASE)
CLOCK_RE = re.compile(r"\b(\d{1,2})[:](\d{2})\s*(?:uhr)?\b", re.IGNORECASE)

PRIVATE_HINTS = re.compile(
    r"\b(?:privat(?:e|en|er|es)?|nur\s+für\s+mich|persönlich(?:e|en)?)\b",
    re.IGNORECASE,
)
SHARED_HINTS = re.compile(
    r"\b(?:gemeinsam(?:e|en|er|es)?|unsere(?:r|n|m)?|familie(?:n)?|für\s+(?:uns|alle|die\s+familie))\b",
    re.IGNORECASE,
)
ALL_DAY_HINTS = re.compile(r"\b(?:ganztägig|ganztags|den\s+ganzen\s+tag)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedIntent:
    """Result of deterministic local intent recognition."""
    mode: str  # "action" | "clarify" | "none"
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
    draft: dict = field(default_factory=dict)


def _clean(text: str) -> str:
    return " ".join((text or "").split()).strip()


def _visibility(text: str) -> str:
    if PRIVATE_HINTS.search(text):
        return "private"
    return "shared"


def _explicit_visibility(text: str) -> str | None:
    priv = bool(PRIVATE_HINTS.search(text))
    shared = bool(SHARED_HINTS.search(text))
    if priv and not shared:
        return "private"
    if shared and not priv:
        return "shared"
    return None


def _vis_adj(kind: str, visibility: str) -> str:
    private = visibility == "private"
    if kind == "task":
        return "Private Aufgabe" if private else "Gemeinsame Aufgabe"
    if kind == "shopping":
        return "Privater Einkauf" if private else "Gemeinsamer Einkauf"
    return "Privater Termin" if private else "Gemeinsamer Termin"


def resolve_date_with_ambiguity(text: str, today: date) -> tuple[date | None, tuple[int, int] | None, str]:
    """Extract one explicit German date or relative day from text without casefold slicing."""
    amb = AMBIGUOUS_WEEKDAY_RE.search(text)
    if amb:
        wd = WEEKDAYS[amb[2].casefold()]
        delta = (wd - today.weekday()) % 7
        d1 = today + timedelta(days=delta or 7)
        d2 = d1 + timedelta(days=7)
        label = WEEKDAY_LABELS[wd]
        return None, amb.span(), (
            f"Meinst du {label}, den {d1.strftime('%d.%m.%Y')}, oder {label}, den {d2.strftime('%d.%m.%Y')}?"
        )
    vague = VAGUE_TIME_RE.search(text)
    if vague:
        return None, vague.span(), "Für welches konkrete Datum soll ich den Eintrag anlegen?"
    m = ISO_DATE_RE.search(text)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), m.span(), ""
        except ValueError:
            return None, m.span(), "Das genannte Datum ist ungültig. Welches Datum meinst du?"
    m = DE_DATE_RE.search(text)
    if m:
        day_num = int(m[1])
        month_num = int(m[2]) if m[2] else MONTHS[m[3].casefold()]
        year_num = int(m[4]) if m[4] else today.year
        try:
            candidate = date(year_num, month_num, day_num)
            if not m[4] and candidate < today:
                candidate = date(year_num + 1, month_num, day_num)
            return candidate, m.span(), ""
        except ValueError:
            return None, m.span(), "Das genannte Datum ist ungültig. Welches Datum meinst du?"
    rel = REL_DAY_RE.search(text)
    if rel:
        offsets = {"heute": 0, "morgen": 1, "übermorgen": 2}
        return today + timedelta(days=offsets[rel[1].casefold()]), rel.span(), ""
    wd_m = PLAIN_WEEKDAY_RE.search(text)
    if wd_m:
        wd = WEEKDAYS[wd_m[1].casefold()]
        delta = (wd - today.weekday()) % 7
        if delta == 0:
            label = WEEKDAY_LABELS[wd]
            d_next = today + timedelta(days=7)
            return None, wd_m.span(), (
                f"Meinst du heute ({label}, {today.strftime('%d.%m.%Y')}) "
                f"oder nächsten {label} ({d_next.strftime('%d.%m.%Y')})?"
            )
        return today + timedelta(days=delta), wd_m.span(), ""
    return None, None, ""


def resolve_date(text: str, today: date) -> tuple[date | None, tuple[int, int] | None]:
    d_val, sp, _ = resolve_date_with_ambiguity(text, today)
    return d_val, sp


def _fmt_time(hour: int, minute: int) -> str | None:
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return time(hour, minute).strftime("%H:%M")
    return None


def resolve_times_strict(text: str) -> tuple[str | None, str | None, bool, tuple[int, int] | None, str]:
    """Return (start_time, end_time, open_end, span, error_clarification)."""
    m = TIME_RANGE_RE.search(text)
    if m:
        start = _fmt_time(int(m[1]), int(m[2] or 0))
        end = _fmt_time(int(m[3]), int(m[4] or 0))
        if not start or not end:
            return None, None, False, m.span(), "Diese Uhrzeit ist ungültig. Welche Uhrzeit soll ich eintragen?"
        if start >= end:
            return None, None, False, m.span(), (
                "Die Endzeit muss nach der Startzeit liegen. Welche Uhrzeit soll ich eintragen?"
            )
        return start, end, False, m.span(), ""
    m = TIME_SINGLE_RE.search(text) or CLOCK_RE.search(text)
    if m:
        start = _fmt_time(int(m[1]), int(m[2] or 0))
        if not start:
            return None, None, False, m.span(), "Diese Uhrzeit ist ungültig. Welche Uhrzeit soll ich eintragen?"
        return start, None, True, m.span(), ""
    return None, None, False, None, ""


def _strip_spans(text: str, spans: list[tuple[int, int] | None]) -> str:
    kept = [sp for sp in spans if sp is not None]
    if not kept:
        return text
    out = text
    for start, end in sorted(kept, reverse=True):
        out = out[:start] + " " + out[end:]
    return " ".join(out.split())


def _clean_title(raw: str) -> str:
    """Clean leading articles and outer punctuation while keeping internal prepositions ('für Oma')."""
    text = raw.strip(" \t\n\"'„“:,-.?!")
    text = re.sub(r"^(?:den|die|das|ein|eine|einen|einem|einer)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:bitte|anlegen|eintragen)$", "", text, flags=re.IGNORECASE)
    return " ".join(text.split()).strip(" \t\"'„“:,-.?!")[:200]


# A label colon ("Aufgabe: …") separates command and literal payload; a clock
# colon ("9:30") between two digits never does.
_LABEL_COLON_RE = re.compile(r"(?<!\d):|:(?!\d)")


def _split_label(raw: str) -> tuple[str, str, bool]:
    m = _LABEL_COLON_RE.search(raw)
    if not m:
        return raw, "", False
    return raw[:m.start()], raw[m.end():], True


def _check_write_guards(raw_phrase: str) -> ParsedIntent | None:
    """Block negations, questions/hypotheticals, and multi-command conjunctions before writes.

    Explicit payloads after a colon (e.g. 'Aufgabe: Nichtraucher-Ausweis') exempt
    negation words inside the literal title after ':', while still blocking
    negations/questions in the command prefix and multi-action conjunctions.
    """
    if QUESTION_START_RE.search(raw_phrase):
        return ParsedIntent(mode="none")
    if "?" in raw_phrase or SOLL_ICH_RE.search(raw_phrase):
        if WRITE_SIGNAL_RE.search(raw_phrase):
            return ParsedIntent(
                mode="clarify",
                clarification="Das klang nach einer Frage – ich habe nichts eingetragen. Sag bitte direkt Bescheid, wenn ich es ausführen soll.",
            )
        return ParsedIntent(mode="none")
    prefix, after, has_colon = _split_label(raw_phrase)
    if NEGATION_RE.search(prefix):
        if WRITE_SIGNAL_RE.search(raw_phrase):
            return ParsedIntent(
                mode="clarify",
                clarification="Ich habe eine Verneinung erkannt und sicherheitshalber nichts geändert.",
            )
        return None
    if MULTI_CMD_RE.search(prefix) or (has_colon and MULTI_CMD_RE.search(after) and WRITE_SIGNAL_RE.search(after)):
        if WRITE_SIGNAL_RE.search(raw_phrase):
            return ParsedIntent(
                mode="clarify",
                clarification="Bitte nenne nur eine einzelne Änderung pro Anfrage, damit nichts falsch zusammengefasst wird.",
            )
        return None
    return None


def _build_event_from_draft(draft: dict) -> ParsedIntent:
    title = draft.get("title") or ""
    day_iso = draft.get("day") or ""
    start_t = draft.get("start_time")
    end_t = draft.get("end_time")
    open_end = bool(draft.get("open_end"))
    all_day = bool(draft.get("all_day"))
    vis = draft.get("visibility") or "shared"
    day_q = draft.get("day_prompt") or ""
    time_err = draft.get("time_prompt") or ""

    if time_err:
        return ParsedIntent(mode="clarify", clarification=time_err, draft={**draft, "missing": "time"})
    if day_q:
        return ParsedIntent(mode="clarify", clarification=day_q, draft={**draft, "missing": "day"})
    if not day_iso:
        prompt = (f"Für welches Datum soll ich den Termin „{title}“ anlegen?"
                  if title else "Für welches Datum soll ich den Termin anlegen?")
        return ParsedIntent(mode="clarify", clarification=prompt, draft={**draft, "missing": "day"})
    day_val = date.fromisoformat(day_iso)
    if not title:
        when = day_val.strftime("%d.%m.%Y") + (f" um {start_t} Uhr" if start_t else "")
        return ParsedIntent(
            mode="clarify",
            clarification=f"Wie soll der Termin am {when} heißen?",
            draft={**draft, "missing": "title"},
        )
    if start_t is None and not all_day:
        return ParsedIntent(
            mode="clarify",
            clarification=f"Um welche Uhrzeit beginnt „{title}“ am {day_val.strftime('%d.%m.%Y')} (oder ganztägig)?",
            draft={**draft, "missing": "time"},
        )
    fields: dict = {"title": title, "start": day_iso}
    if start_t is not None:
        fields["start_time"] = start_t
        fields["zone"] = "Europe/Berlin"
        if end_t is not None:
            fields["end_time"] = end_t
        elif open_end:
            fields["open_end"] = True
    label = _vis_adj("event", vis)
    time_desc = (
        f" ab {start_t} Uhr" if start_t and open_end
        else f" {start_t}–{end_t}" if start_t
        else " (ganztägig)"
    )
    return ParsedIntent(
        mode="action", kind="event", action="create", visibility=vis,
        fields=fields,
        summary=f"{label} „{title}“ am {day_val.strftime('%d.%m.%Y')}{time_desc} anlegen",
    )


def resolve_clarification_followup(draft: dict, text: str, *, today: date | None = None) -> ParsedIntent | None:
    """Fill missing slot(s) of a member- and turn-bound clarification draft.

    Returns None when the utterance does not supply the expected slot so an
    unrelated utterance ('Milch' while waiting for an appointment date) never
    corrupts or triggers the pending draft.
    """
    if not isinstance(draft, dict) or draft.get("kind") not in ("event", "task", "shopping"):
        return None
    phrase = _clean(text)
    if not phrase or len(phrase) > 300:
        return None
    if "?" in phrase or QUESTION_START_RE.search(phrase):
        return None
    stripped = phrase.rstrip(".!")
    if stripped.casefold() in ("abbrechen", "stopp", "nein", "doch nicht", "nichts"):
        return ParsedIntent(mode="clarify", clarification="Alles klar, ich habe nichts eingetragen.")
    if NEGATION_RE.search(stripped) or MULTI_CMD_RE.search(stripped):
        return None
    ref_day = today or datetime.now(ZONE).date()
    missing = draft.get("missing") or ""
    updated = dict(draft)
    updated.pop("day_prompt", None)
    updated.pop("time_prompt", None)
    progressed = False

    if updated["kind"] == "event" and missing in ("day", "time"):
        day_val, day_span, day_q = resolve_date_with_ambiguity(stripped, ref_day)
        rest = _strip_spans(stripped, [day_span])
        start_t, end_t, open_end, _, time_err = resolve_times_strict(rest)
        all_day = bool(ALL_DAY_HINTS.search(stripped))
        vis = _explicit_visibility(stripped)
        if day_q or time_err:
            updated["day_prompt"] = day_q
            updated["time_prompt"] = time_err
            return _build_event_from_draft(updated)
        if day_val is not None and not updated.get("day"):
            updated["day"] = day_val.isoformat()
            progressed = True
        if (start_t is not None or all_day) and not updated.get("start_time") and not updated.get("all_day"):
            updated["start_time"] = start_t
            updated["end_time"] = end_t
            updated["open_end"] = open_end
            updated["all_day"] = all_day
            progressed = True
        if vis:
            updated["visibility"] = vis
        if not progressed:
            return None
        return _build_event_from_draft(updated)

    if missing == "title":
        if WRITE_SIGNAL_RE.search(stripped) and not stripped.startswith(":"):
            return None
        title = _clean_title(stripped)
        if not title:
            return None
        updated["title"] = title
        vis = _explicit_visibility(stripped)
        if vis:
            updated["visibility"] = vis
        if updated["kind"] == "event":
            return _build_event_from_draft(updated)
        label = _vis_adj(updated["kind"], updated.get("visibility") or "shared")
        fields = {"title": title}
        if updated.get("due"):
            fields["due"] = updated["due"]
        return ParsedIntent(
            mode="action", kind=updated["kind"], action="create",
            visibility=updated.get("visibility") or "shared",
            fields=fields,
            summary=f"{label} „{title}“ anlegen",
        )
    return None


def _parse_context_action(phrase: str, context_message: dict | None, today: date) -> ParsedIntent | None:
    lower = phrase.casefold()
    task_hit = re.search(r"\bmach\s+daraus\s+eine\s+(?:(private|gemeinsame)\s+)?aufgabe\b|\bals\s+(?:(private|gemeinsame)\s+)?aufgabe\s+anlegen\b", lower)
    shop_hit = re.search(r"\b(?:setz|pack)\s+das\s+auf\s+(?:die|unsere|meine)\s+einkaufsliste\b|\bmach\s+daraus\s+einen\s+einkauf\b", lower)
    event_hit = re.search(r"\bmach\s+daraus\s+einen\s+(?:(privaten|gemeinsamen)\s+)?termin\b", lower)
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
        label = _vis_adj("shopping", vis)
        return ParsedIntent(
            mode="action", kind="shopping", action="create", visibility=vis,
            fields={"title": title},
            summary=f"{label} „{title}“ auf die Liste setzen",
        )
    if task_hit:
        combined = phrase + " " + ctx_body
        due, _, _ = resolve_date_with_ambiguity(combined, today)
        title = _clean_title(ctx_body[:160])
        fields = {"title": title}
        if due is not None:
            fields["due"] = due.isoformat()
        label = _vis_adj("task", vis)
        return ParsedIntent(
            mode="action", kind="task", action="create", visibility=vis,
            fields=fields,
            summary=f"{label} „{title}“ anlegen" + (f" (fällig {due.strftime('%d.%m.%Y')})" if due else ""),
        )
    combined = phrase + " " + ctx_body
    day_val, day_span, day_q = resolve_date_with_ambiguity(combined, today)
    start_t, end_t, open_end, _, time_err = resolve_times_strict(_strip_spans(combined, [day_span]))
    all_day = bool(ALL_DAY_HINTS.search(combined))
    title = _clean_title(ctx_body[:160])
    return _build_event_from_draft({
        "kind": "event", "title": title, "visibility": vis,
        "day": day_val.isoformat() if day_val else "",
        "start_time": start_t, "end_time": end_t, "open_end": open_end,
        "all_day": all_day or (day_val is not None and start_t is None and not time_err),
        "day_prompt": day_q, "time_prompt": time_err,
    })


def _parse_reads(phrase: str, today: date) -> ParsedIntent | None:
    stripped = phrase.rstrip("?!.")
    lower = stripped.casefold()
    if re.search(r"\b(was\s+steht|was\s+haben\s+wir|was\s+habe\s+ich|tagesplan|familienübersicht)\b", lower):
        if "einkauf" in lower:
            return ParsedIntent(mode="action", kind="shopping", action="search")
        if "aufgabe" in lower:
            return ParsedIntent(mode="action", kind="task", action="search")
        day_val, _ = resolve_date(stripped, today)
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
    stripped = phrase.rstrip(".!")
    patterns = (
        r"^(?:bitte\s+)?(?:setz(?:e)?|pack(?:e)?|schreib(?:e)?|tu(?:e)?)\s+(.+?)\s+auf\s+(?:die|unsere|meine)\s+(?:(?:private|gemeinsame)\s+)?(?:familien)?einkaufsliste$",
        r"^(?:bitte\s+)?(?:(private|gemeinsame)\s+)?(?:einkaufsliste|einkauf)\s*:\s*(.+)$",
        r"^(?:bitte\s+)?(?:wir\s+brauchen|noch\s+einkaufen)\s*:\s*(.+)$",
    )
    for idx, pat in enumerate(patterns):
        m = re.fullmatch(pat, stripped, re.IGNORECASE)
        if not m:
            continue
        raw = (m[2] if idx == 1 else m[1]).strip()
        vis = "private" if (idx == 1 and (m[1] or "").casefold() == "private") else _visibility(stripped)
        qty_match = re.match(
            r"^(\d+(?:[.,]\d+)?\s*(?:x|l|liter|kg|g|packung(?:en)?|flaschen?|stück|stk)?)\s+(.+)$",
            raw, re.IGNORECASE,
        )
        fields = {}
        if qty_match and len(qty_match[2].strip()) >= 2:
            fields["quantity"] = qty_match[1].strip()[:100]
            fields["title"] = _clean_title(qty_match[2])
        else:
            fields["title"] = _clean_title(raw)
        if not fields["title"]:
            return ParsedIntent(
                mode="clarify",
                clarification="Was genau soll auf die Einkaufsliste?",
                draft={"kind": "shopping", "visibility": vis, "missing": "title"},
            )
        label = _vis_adj("shopping", vis)
        return ParsedIntent(
            mode="action", kind="shopping", action="create", visibility=vis,
            fields=fields, summary=f"{label} „{fields['title']}“ auf die Einkaufsliste setzen",
        )
    return None


def _parse_task_create(phrase: str, today: date) -> ParsedIntent | None:
    stripped = phrase.rstrip(".!")
    patterns = (
        r"^(?:bitte\s+)?(?:leg(?:e)?|erstell(?:e)?|mach(?:e)?)\s+(?:eine\s+)?(?:(private|gemeinsame)\s+)?aufgabe(?:\s+an)?(?:\s*:\s*(.*)|\s+(.*))?$",
        r"^(?:bitte\s+)?(?:neue\s+)?(?:(private|gemeinsame)\s+)?aufgabe\s*:\s*(.*)$",
    )
    for idx, pat in enumerate(patterns):
        m = re.fullmatch(pat, stripped, re.IGNORECASE)
        if not m:
            continue
        vis = "private" if (m[1] or "").casefold() == "private" else _visibility(_split_label(stripped)[0])
        rest = ((m[2] if m[2] is not None else (m[3] or "")) if idx == 0 else (m[2] or "")).strip()
        due, due_span, due_q = resolve_date_with_ambiguity(rest, today)
        if due_q:
            return ParsedIntent(mode="clarify", clarification=due_q)
        without_due = _strip_spans(rest, [due_span])
        without_due = re.sub(r"\s+an$", "", without_due, flags=re.IGNORECASE).strip()
        title = _clean_title(without_due)
        if not title:
            return ParsedIntent(
                mode="clarify",
                clarification="Wie soll die neue Aufgabe heißen?",
                draft={"kind": "task", "visibility": vis, "due": due.isoformat() if due else "", "missing": "title"},
            )
        fields = {"title": title}
        if due is not None:
            fields["due"] = due.isoformat()
        label = _vis_adj("task", vis)
        return ParsedIntent(
            mode="action", kind="task", action="create", visibility=vis,
            fields=fields,
            summary=f"{label} „{title}“ anlegen" + (f" (fällig {due.strftime('%d.%m.%Y')})" if due else ""),
        )
    return None


def _clean_event_title(remainder: str) -> str:
    text = re.sub(
        r"^(?:bitte\s+)?(?:leg(?:e)?|trag(?:e)?|erstell(?:e)?|mach(?:e)?)\s+",
        "", remainder.strip(), flags=re.IGNORECASE,
    )
    text = re.sub(r"\s+(?:anlegen|eintragen|an|ein)$", "", text.strip(), flags=re.IGNORECASE)
    text = re.sub(
        r"\b(?:ein(?:en)?\s+)?(?:neu(?:en|er|es)?\s+)?"
        r"(?:(?:privat(?:en|er|e|es)?|gemeinsam(?:en|er|e|es)?)\s+)?(?:familien)?termin\b",
        " ", text, flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:im\s+kalender|in\s+den\s+kalender|für\s+die\s+familie|für\s+uns|für\s+alle|nur\s+für\s+mich)\b",
        " ", text, flags=re.IGNORECASE,
    )
    text = re.sub(r"\s+(?:anlegen|eintragen|an|ein)$", "", " ".join(text.split()), flags=re.IGNORECASE)
    return _clean_title(text)


def _parse_event_create(phrase: str, today: date) -> ParsedIntent | None:
    stripped = phrase.rstrip(".!")
    if not re.search(r"\b(?:familien)?termin\b", stripped, re.IGNORECASE):
        return None
    if not re.search(r"\b(?:leg(?:e)?|trag(?:e)?|erstell(?:e)?|mach(?:e)?|neu(?:er|en)?|anlegen|eintragen)\b",
                     stripped, re.IGNORECASE):
        return None
    if re.search(r"\b(?:lösch|entfern|absag|änder|verschieb)\w*\b", stripped, re.IGNORECASE):
        return None
    vis = _visibility(_split_label(stripped)[0])
    day_val, day_span, day_q = resolve_date_with_ambiguity(stripped, today)
    without_day = _strip_spans(stripped, [day_span])
    all_day_m = ALL_DAY_HINTS.search(without_day)
    without_day_all = _strip_spans(without_day, [all_day_m.span() if all_day_m else None])
    start_t, end_t, open_end, time_span, time_err = resolve_times_strict(without_day_all)
    remainder = _strip_spans(without_day_all, [time_span])
    title = _clean_event_title(remainder)
    return _build_event_from_draft({
        "kind": "event",
        "title": title,
        "visibility": vis,
        "day": day_val.isoformat() if day_val else "",
        "start_time": start_t,
        "end_time": end_t,
        "open_end": open_end,
        "all_day": bool(all_day_m),
        "day_prompt": day_q,
        "time_prompt": time_err,
    })


def _parse_destructive_or_completion(phrase: str, today: date) -> ParsedIntent | None:
    stripped = phrase.rstrip(".!")
    done = re.fullmatch(
        r"^(?:bitte\s+)?(?:hake|hak|markier(?:e)?|erledig(?:e)?)\s+(.+?)(?:\s+auf\s+der\s+einkaufsliste)?\s*(?:ab|als\s+erledigt)?$",
        stripped, re.IGNORECASE,
    )
    if done and re.search(r"\b(?:hake|hak|erledig\w*|ab|als\s+erledigt)\b", stripped, re.IGNORECASE):
        raw = done[1]
        kind = "shopping" if "einkauf" in stripped.casefold() else "task"
        title = _clean_title(re.sub(r"^(?:die\s+|den\s+)?(?:aufgabe|einkauf|artikel)\s+", "", raw, flags=re.IGNORECASE))
        if not title:
            return ParsedIntent(mode="clarify", clarification="Welchen Eintrag soll ich als erledigt markieren?")
        return ParsedIntent(
            mode="action", kind=kind, action="completion", query=title,
            fields={"done": True}, summary=f"„{title}“ als erledigt markieren",
        )
    rem = re.fullmatch(
        r"^(?:bitte\s+)?(?:lösch(?:e)?|entfern(?:e)?)\s+(?:den\s+|die\s+)?(termin|aufgabe|einkauf|artikel)\s+(.+)$",
        stripped, re.IGNORECASE,
    )
    if rem:
        kind_word = rem[1].casefold()
        kind = "event" if kind_word == "termin" else "task" if kind_word == "aufgabe" else "shopping"
        day_val, day_span, day_q = resolve_date_with_ambiguity(rem[2], today)
        if day_q:
            return ParsedIntent(mode="clarify", clarification=day_q)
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
    read_intent = _parse_reads(phrase, ref_day)
    if read_intent is not None:
        return read_intent
    guard = _check_write_guards(phrase)
    if guard is not None:
        return guard
    for parser in (
        lambda: _parse_context_action(phrase, context_message, ref_day),
        lambda: _parse_shopping_create(phrase),
        lambda: _parse_task_create(phrase, ref_day),
        lambda: _parse_event_create(phrase, ref_day),
        lambda: _parse_destructive_or_completion(phrase, ref_day),
    ):
        result = parser()
        if result is not None:
            return result
    return ParsedIntent(mode="none")
