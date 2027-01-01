"""Typed local model proposals and pure domain-shape validation for the Butler.

Natural German is interpreted by the local model, never by a second
regular-expression grammar. The proposal cannot execute anything by itself.
Existing Familienweber authorization, confirmation and operation receipts
remain the only write-authority.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, time
import json
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")


@dataclass(frozen=True)
class ParsedIntent:
    """Validated, typed proposal; only confirmed writes can execute."""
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
    read_scope: str = "visible"
    reply: str = ""


def _vis_adj(kind: str, visibility: str) -> str:
    private = visibility == "private"
    if kind == "task":
        return "Private Aufgabe" if private else "Gemeinsame Aufgabe"
    if kind == "shopping":
        return "Privater Einkauf" if private else "Gemeinsamer Einkauf"
    return "Privater Termin" if private else "Gemeinsamer Termin"


def _build_event_from_draft(draft: dict) -> ParsedIntent:
    title = draft.get("title") or ""
    day_iso = draft.get("day") or ""
    start_t = draft.get("start_time")
    end_t = draft.get("end_time")
    open_end = bool(draft.get("open_end"))
    all_day = bool(draft.get("all_day"))
    vis = draft.get("visibility") or "shared"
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


# Typed model proposal, intentionally not a natural-language grammar. The
# existing Familienweber operations remain the only effect-producing surface.
MODEL_PROPOSAL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": ["none", "clarify", "search", "day_plan", "create", "completion", "remove"]},
        "kind": {"type": "string", "enum": ["none", "event", "task", "shopping"]},
        "title": {"type": "string", "maxLength": 200},
        "day": {"type": "string", "maxLength": 10},
        "start_time": {"type": "string", "maxLength": 5},
        "end_time": {"type": "string", "maxLength": 5},
        "all_day": {"type": "boolean"},
        "visibility": {"type": "string", "enum": ["unspecified", "shared", "private"]},
        "quantity": {"type": "string", "maxLength": 100},
        "days": {"type": "integer", "minimum": 1, "maximum": 31},
        "reply": {"type": "string", "maxLength": 1600},
    },
    "required": ["intent", "kind", "reply"],
}


def _proposal_text(value, maximum, *, multiline=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError("Ungültiges Vorschlagsfeld.")
    if not multiline and any(ord(c) < 32 for c in value):
        raise ValueError("Steuerzeichen im Vorschlag.")
    return value.strip()


def _proposal_day(value):
    if value and date.fromisoformat(value).isoformat() != value:
        raise ValueError("Datum nicht eindeutig.")
    return value


def _proposal_time(value):
    if value and (len(value) != 5 or time.fromisoformat(value).strftime("%H:%M") != value):
        raise ValueError("Uhrzeit nicht eindeutig.")
    return value


def _model_create(proposal):
    kind = proposal["kind"]
    title = proposal["title"]
    day = proposal["day"]
    vis = proposal["visibility"] if proposal["visibility"] != "unspecified" else "shared"
    if kind == "event":
        start = proposal["start_time"]
        end = proposal["end_time"]
        if (end and (not start or end <= start)) or (proposal["all_day"] and (start or end)):
            return ParsedIntent(mode="clarify", clarification="Die Uhrzeit ist nicht eindeutig. Wann beginnt und endet der Termin?")
        draft = {"kind": "event", "title": title, "day": day, "start_time": start or None,
                 "end_time": end or None, "all_day": proposal["all_day"], "open_end": bool(start and not end),
                 "visibility": vis}
        return replace(_build_event_from_draft(draft), needs_confirmation=True)
    if kind not in ("task", "shopping") or not title:
        return ParsedIntent(mode="clarify", clarification="Welchen Eintrag soll ich anlegen?")
    if proposal["start_time"] or proposal["end_time"] or proposal["all_day"]:
        return ParsedIntent(mode="clarify", clarification="Soll daraus ein Termin oder ein Listeneintrag werden?")
    if kind == "shopping" and day:
        return ParsedIntent(mode="clarify", clarification="Soll der Einkauf in die Liste oder als Aufgabe mit Datum?")
    fields = {"title": title}
    suffix = ""
    if kind == "task" and day:
        fields["due"] = day
        suffix = f" (fällig {date.fromisoformat(day).strftime('%d.%m.%Y')})"
    if kind == "shopping" and proposal["quantity"]:
        fields["quantity"] = proposal["quantity"]
        suffix = f" ({proposal['quantity']})"
    return ParsedIntent(mode="action", action="create", kind=kind, visibility=vis,
                        fields=fields, needs_confirmation=True,
                        summary=f"{_vis_adj(kind, vis)} „{title}“ anlegen{suffix}")


def model_proposal_to_intent(raw, *, today: date) -> ParsedIntent:
    """Validate an explicit structured model proposal, never execute a write.

    Every free-language write requires the existing user confirmation; model
    confidence and reply text cannot grant execution authority. No arbitrary
    IDs, revisions, field names or raw operation payloads are accepted here.
    """
    if (not isinstance(raw, dict) or not set(MODEL_PROPOSAL_SCHEMA["required"]) <= set(raw)
            or not set(raw) <= set(MODEL_PROPOSAL_SCHEMA["properties"])):
        raise ValueError("Vorschlagsstruktur ungültig.")
    proposal = {"title": "", "day": "", "start_time": "", "end_time": "", "quantity": "",
                "all_day": False, "visibility": "unspecified", "days": 7, **raw}
    for key, maximum in (("title", 200), ("day", 10), ("start_time", 5),
                         ("end_time", 5), ("quantity", 100), ("reply", 1600)):
        proposal[key] = _proposal_text(proposal[key], maximum, multiline=key == "reply")
    for key in ("intent", "kind", "visibility"):
        if proposal[key] not in MODEL_PROPOSAL_SCHEMA["properties"][key]["enum"]:
            raise ValueError("Unbekannte Vorschlagsaktion.")
    if (type(proposal["all_day"]) is not bool or type(proposal["days"]) is not int
            or not 1 <= proposal["days"] <= 31):
        raise ValueError("Ungültiger Zeitraum.")
    proposal["day"] = _proposal_day(proposal["day"])
    proposal["start_time"] = _proposal_time(proposal["start_time"])
    proposal["end_time"] = _proposal_time(proposal["end_time"])
    intent, kind = proposal["intent"], proposal["kind"]
    # Explicit dates without an explicit range denote a single day.
    # Undated list searches must remain unbounded; event searches default to today.
    if (kind in ("event", "task") and intent in ("search", "remove", "completion")
            and proposal["day"] and "days" not in raw):
        proposal["days"] = 1
    if intent == "none":
        return ParsedIntent(mode="none", reply=proposal["reply"])
    if intent == "clarify":
        return ParsedIntent(mode="clarify", clarification=proposal["reply"] or "Was genau meinst du?")
    if intent == "create":
        return _model_create(proposal)
    if kind not in ("event", "task", "shopping"):
        raise ValueError("Unbekannter Eintragstyp.")
    scope = proposal["visibility"] if proposal["visibility"] != "unspecified" else "visible"
    if intent == "day_plan":
        if kind != "event" or proposal["title"]:
            return ParsedIntent(mode="clarify", clarification="Meinst du die gesamte Tagesübersicht oder eine gezielte Suche?")
        return ParsedIntent(mode="action", kind="event", action="day_plan",
                            day=proposal["day"] or today.isoformat(), days=1, read_scope=scope)
    if kind == "event" and intent in ("search", "remove") and proposal["days"] not in (1, 7, 31):
        return ParsedIntent(mode="clarify", clarification="Für einen, sieben oder 31 Tage suchen?")
    if kind == "shopping" and proposal["day"]:
        return ParsedIntent(mode="clarify", clarification="Meinst du die Einkaufsliste oder eine datierte Aufgabe?")
    if kind == "task" and intent in ("remove", "completion") and proposal["day"] and proposal["days"] != 1:
        return ParsedIntent(mode="clarify", clarification="Welchen einzelnen Fälligkeitstag meinst du?")
    lookup_day = proposal["day"] or (today.isoformat() if kind == "event" else "")
    if intent == "search":
        return ParsedIntent(mode="action", kind=kind, action=intent, query=proposal["title"],
                            day=lookup_day, days=proposal["days"], read_scope=scope)
    if not proposal["title"] or (intent == "completion" and kind == "event"):
        return ParsedIntent(mode="clarify", clarification="Welchen Eintrag genau meinst du?")
    verb = "endgültig löschen" if intent == "remove" else "als erledigt markieren"
    return ParsedIntent(mode="action", kind=kind, action=intent, query=proposal["title"],
                        day=lookup_day, days=proposal["days"], read_scope=scope,
                        needs_confirmation=True, summary=f"„{proposal['title']}“ {verb}")

# The resident Qwen model follows purpose-specific tool schemas better than
# a generic free JSON object. These are proposal-only descriptions: the model
# has no API execution access and every write is separately confirmed.
_TOOL_TEXT = {"type": "string"}
_TOOL_VIS = {"type": "string", "enum": ["shared", "private", "unspecified"]}


def _proposal_tool(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False}}}


MODEL_TOOLS = [
    _proposal_tool("propose_event", "Einen ausdrücklich gewünschten Kalendereintrag vorschlagen, nie ausführen. Ende leer wenn nicht genannt.",
                   {"title": _TOOL_TEXT, "day": _TOOL_TEXT, "start_time": _TOOL_TEXT,
                    "end_time": _TOOL_TEXT, "all_day": {"type": "boolean"}, "visibility": _TOOL_VIS},
                   ["title", "day", "start_time", "end_time", "all_day", "visibility"]),
    _proposal_tool("propose_task", "Eine ausdrücklich gewünschte Aufgabe vorschlagen. day ist optionales Fälligkeitsdatum.",
                   {"title": _TOOL_TEXT, "day": _TOOL_TEXT, "visibility": _TOOL_VIS},
                   ["title", "visibility"]),
    _proposal_tool("propose_shopping", "Einen ausdrücklich gewünschten einzelnen Einkaufsartikel vorschlagen. Menge nur wenn ausdrücklich genannt.",
                   {"title": _TOOL_TEXT, "quantity": _TOOL_TEXT, "visibility": _TOOL_VIS},
                   ["title", "visibility"]),
    _proposal_tool("propose_search", "Gezielt Termine, Aufgaben oder Einkaufseinträge suchen. day bei undatierten Listenfragen leer lassen; bei genau einem Tag days=1, Zeiträume ausdrücklich angeben. Keine Schreibaktion.",
                   {"kind": {"type": "string", "enum": ["event", "task", "shopping"]},
                    "day": _TOOL_TEXT, "days": {"type": "integer"}, "visibility": _TOOL_VIS, "title": _TOOL_TEXT},
                   ["kind", "day", "days", "visibility", "title"]),
    _proposal_tool("propose_day_plan", "Tagesüberblick aus mehreren Bereichen (Termine und Aufgaben, gegebenenfalls Einkauf) nur bei ausdrücklichem Wunsch nach einer gesamten Tagesübersicht. Für eine einzelne Eintragsart die Suche verwenden.",
                   {"day": _TOOL_TEXT, "visibility": _TOOL_VIS}, ["day", "visibility"]),
    _proposal_tool("propose_change", "Eine ausdrücklich gewünschte einzelne Änderung zur Bestätigung vorschlagen.",
                   {"kind": {"type": "string", "enum": ["event", "task", "shopping"]},
                    "intent": {"type": "string", "enum": ["completion", "remove"]},
                    "title": _TOOL_TEXT, "day": _TOOL_TEXT, "visibility": _TOOL_VIS},
                   ["kind", "intent", "title", "day", "visibility"]),
    _proposal_tool("ask_clarification", "Bei einer unvollständigen oder widersprüchlichen Absicht genau eine Rückfrage, keine Mutation.",
                   {"reply": _TOOL_TEXT}, ["reply"]),
]

_TOOL_BY_NAME = {tool["function"]["name"]: tool["function"]["parameters"] for tool in MODEL_TOOLS}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Doppeltes Vorschlagsfeld.")
        result[key] = value
    return result


def model_tool_response_to_proposal(message):
    """Adapt one model tool call to the existing proposal contract, not execution."""
    if not isinstance(message, dict):
        raise ValueError("Ungültige Modellantwort.")
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list):
        raise ValueError("Ungültige Vorschlagsliste.")
    if not calls:
        answer = message.get("content") or ""
        if not isinstance(answer, str):
            raise ValueError("Ungültige Antwort.")
        return {"intent": "none", "kind": "none", "reply": answer[:1600]}
    if len(calls) != 1:
        return {"intent": "clarify", "kind": "none", "reply": "Bitte wähle genau einen Auftrag."}
    if not isinstance(calls[0], dict) or not isinstance(calls[0].get("function"), dict):
        raise ValueError("Ungültiger Modellvorschlag.")
    function = calls[0]["function"]
    name = function.get("name")
    if name not in _TOOL_BY_NAME:
        raise ValueError("Unbekanntes Vorschlagswerkzeug.")
    args = function.get("arguments", {})
    if isinstance(args, str):
        args = json.loads(args, object_pairs_hook=_unique_pairs)
    schema = _TOOL_BY_NAME[name]
    if (not isinstance(args, dict) or not set(schema["required"]) <= set(args)
            or not set(args) <= set(schema["properties"])):
        raise ValueError("Ungültige Vorschlagsfelder.")
    types = {"string": str, "integer": int, "boolean": bool}
    for key, value in args.items():
        field_schema = schema["properties"][key]
        if (type(value) is not types[field_schema["type"]]
                or ("enum" in field_schema and value not in field_schema["enum"])):
            raise ValueError("Ungültiger Vorschlagsfeldtyp.")
    proposal = {"reply": "", **args}
    if name in ("propose_event", "propose_task", "propose_shopping"):
        proposal.update(intent="create", kind=name.removeprefix("propose_"))
    elif name == "propose_search":
        proposal["intent"] = "search"
        # Typed zero means no range only for an undated shopping lookup.
        if proposal["kind"] == "shopping" and proposal["day"] == "" and proposal["days"] == 0:
            proposal.pop("days")
    elif name == "propose_day_plan":
        proposal.update(intent="day_plan", kind="event", days=1)
    elif name == "ask_clarification":
        proposal.update(intent="clarify", kind="none")
    # propose_change already carries the typed action and kind.
    return proposal
