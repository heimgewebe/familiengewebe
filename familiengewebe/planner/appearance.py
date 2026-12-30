"""One presentation contract; no scheduling, permissions or copied domain state."""
import re
from datetime import time, timedelta, timezone
from django.core.exceptions import ValidationError

HEX = re.compile(r"#[0-9a-fA-F]{6}\Z", re.ASCII)
MAX_THEMES = 16
MAX_WARNING_MINUTES = 10080


def valid_color(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def normalize_color(value):
    if value == "":
        return ""
    if not valid_color(value):
        raise ValidationError("Farbe bitte als #RRGGBB wählen.")
    return value.upper()


def validate_color(value):
    normalize_color(value)


def validate_themes(value):
    if not isinstance(value, dict) or len(value) > MAX_THEMES:
        raise ValidationError("Höchstens 16 Themenfarben.")
    for name, color in value.items():
        if (not isinstance(name, str) or not name.strip() or name != name.strip()
                or len(name) > 40 or any(ord(c) < 32 or ord(c) == 127 for c in name)
                or not valid_color(color)):
            raise ValidationError("Ungültige Themenfarbe.")


def resolved_color(entry):
    # Invalid legacy or out-of-band values never reach CSS. Inheritance is
    # dynamic; an explicit entry color is independent of later palette edits.
    color = getattr(entry, "color", "")
    if valid_color(color):
        return color.upper()
    owner = getattr(entry, "owner", None)
    color = getattr(owner, "display_color", "")
    return color.upper() if valid_color(color) else ""


def _instant(day):
    from .calendar_core import HOUSEHOLD_ZONE, local_instant
    return local_instant(day, time.min, HOUSEHOLD_ZONE)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat() if value is not None else ""


def presentation(entry):
    """Metadata for already-authorized rows/occurrences only.

    Timed appointments warn before their beginning; all-day entries before
    their exclusive end. Date-only tasks expire at the end of the Berlin
    day. Undated tasks and shopping may be important, not time-critical.
    A completed task retains its stored style but never warns.
    """
    important = bool(getattr(entry, "important", False))
    minutes = getattr(entry, "warning_minutes", None)
    is_event = hasattr(entry, "start") and hasattr(entry, "end")
    target = None
    try:
        if is_event:
            target = getattr(entry, "start_at", None) or _instant(entry.end)
        elif getattr(entry, "due", None) is not None:
            if getattr(entry, "due_time", None) is not None:
                from .calendar_core import HOUSEHOLD_ZONE, local_instant
                target = local_instant(entry.due, entry.due_time, HOUSEHOLD_ZONE)
            else:
                target = _instant(entry.due + timedelta(days=1))
    except (ValueError, OverflowError, TypeError):
        # A malformed date cannot fabricate an urgent moment.
        target = None
    if type(minutes) is not int or not 1 <= minutes <= MAX_WARNING_MINUTES:
        minutes = 60 if is_event and getattr(entry, "start_at", None) is not None else 1440
    return {"color": resolved_color(entry), "important": important,
            "warning_minutes": minutes, "attention_at": _iso(target),
            "expires": is_event, "done": bool(getattr(entry, "done", False))}


def appearance_requested(request):
    return (request.GET.get("appearance") == "1"
            or request.headers.get("X-Familiengewebe-Appearance") == "1")


def definition_appearance(row, member):
    value = presentation(row)
    if row.owner_id == member.pk:
        value["configured_color"] = row.color
        value["configured_warning_minutes"] = row.warning_minutes
    return value


def attach_plan_list_appearance(result, member, *, shared_only):
    """Add optional metadata to the already bounded day-plan lists.

    Match only the same authorized identities and observed revisions. If a
    concurrent edit removed access or changed the row, omit its optional
    appearance rather than attach unrelated or newer presentation state.
    No extra query for a projection without day-plan groups.
    """
    from .models import Task, ShoppingItem
    from .services import visible
    for key, model in (("tasks", Task), ("shopping", ShoppingItem)):
        group = result.get(key)
        if not group or not group["items"]:
            continue
        items = group["items"]
        rows = visible(model, member, shared_only=shared_only).filter(
            pk__in=[item["id"] for item in items], done=False).select_related("owner")
        by_identity = {(str(row.pk), row.revision): row for row in rows}
        for item in items:
            row = by_identity.get((item["id"], item["revision"]))
            if row is not None:
                item["appearance"] = presentation(row)

def assignment_presentation(entry):
    """Responsibility for an already-authorized list entry; no member IDs."""
    if entry.visibility != "shared":
        return {"state": "private", "label": "", "color": ""}
    if not entry.assignee_id:
        return {"state": "unassigned", "label": "Unbesetzt", "color": ""}
    assignee = entry.assignee
    if (not assignee.active or not assignee.user.is_active
            or assignee.household_id != entry.owner.household_id):
        return {"state": "unavailable", "label": "Zuständigkeit prüfen", "color": ""}
    color = assignee.display_color
    return {"state": "assigned", "label": assignee.user.first_name.strip() or "Familienmitglied",
            "color": color.upper() if valid_color(color) else ""}
