"""Transactional, bounded change markers; resolve shared titles only at delivery."""
import unicodedata
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from .models import ChangeNotice, Membership, Event, Task, ShoppingItem, ChatMessage

CATEGORIES = {Event: "events", Task: "tasks", ShoppingItem: "shopping", ChatMessage: "chat"}
MODELS = {category: model for model, category in CATEGORIES.items()}
LABELS = {"events": "Termin", "tasks": "Aufgabe", "shopping": "Einkaufsartikel", "chat": "Gespräch"}
ACTIONS = {
    "added": "hinzugefügt", "updated": "geändert", "done": "erledigt",
    "reopened": "wieder geöffnet", "claimed": "übernommen", "released": "freigegeben",
    "shared": "geteilt", "withdrawn": "nicht mehr geteilt", "removed": "gelöscht",
    "assigned": "zugewiesen", "assigned_to_you": "dir zugewiesen",
    "message": "neue Nachricht",
}
MAX_DETAILS = 5
MAX_OVERFLOW = 9999
MAX_TITLE_BYTES = 80
MAX_NOTICE_AGE = timedelta(hours=24)
CHANGE_PREFIX = "Änderungen:\n"
CHANGE_SUFFIX = "\nFamiliengewebe öffnen."


@transaction.atomic
def enqueue_change(actor, model, *, was_shared=False, is_shared=False,
                   action="updated", entry_id=None, assignee_id=None):
    # Private-only writes have no other authorized recipients. Withdrawals and
    # removals carry no item reference, let alone the original/new private title.
    if not (was_shared or is_shared):
        return
    if action not in ACTIONS or action == "assigned_to_you":
        raise ValueError("Invalid change action")
    if action == "assigned" and (model not in (Task, ShoppingItem) or assignee_id is None or not is_shared):
        raise ValueError("Invalid assignment notice")
    if action == "updated" and was_shared != is_shared:
        action = "shared" if is_shared else "withdrawn"
    detail = {"action": action}
    if is_shared and action not in ("withdrawn", "removed") and entry_id is not None:
        detail["entry"] = str(uuid.UUID(str(entry_id)))
    category = CATEGORIES[model]
    recipients = Membership.objects.filter(
        household_id=actor.household_id, active=True, user__is_active=True,
        **{"notify_" + category: True}).exclude(pk=actor.pk).order_by("pk")
    cutoff = timezone.now() - MAX_NOTICE_AGE
    for member_id in recipients.values_list("pk", flat=True):
        # The unique key serializes concurrent writers; hold the row lock until
        # the source mutation commits so neither update nor exact ACK loses data.
        marker, created = ChangeNotice.objects.select_for_update().get_or_create(
            member_id=member_id, category=category)
        if created or marker.queued_at < cutoff:
            marker.details, marker.overflow = [], 0
        if len(marker.details) < MAX_DETAILS:
            recipient_detail = ({**detail, "action": "assigned_to_you"}
                                if action == "assigned" and member_id == assignee_id else detail)
            marker.details = [*marker.details, recipient_detail]
        else:
            marker.overflow = min(MAX_OVERFLOW, marker.overflow + 1)
        marker.generation = uuid.uuid4()
        marker.save(update_fields=["details", "overflow", "generation", "queued_at"])


def clean_title(title):
    # Body text only: no control/format characters, extra lines or unbounded
    # encoded payload. No original title is persisted in the change marker.
    title = "".join(" " if unicodedata.category(char).startswith("C") else char
                    for char in title)
    title = " ".join(title.split())
    encoded = title.encode("utf-8")
    if len(encoded) > MAX_TITLE_BYTES:
        title = encoded[:MAX_TITLE_BYTES - 3].decode("utf-8", "ignore").rstrip() + "…"
    return title


def _current_shared_entry(member, category, detail):
    # A queued ID alone grants no read access. Re-check the current
    # shared visibility, household and active author at delivery.
    try:
        entry_id = uuid.UUID(detail.get("entry"))
    except (TypeError, ValueError, AttributeError):
        return None
    model = MODELS[category]
    if model is ChatMessage:
        return None
    current = model.objects.filter(pk=entry_id, visibility="shared",
        owner__household_id=member.household_id,
        owner__active=True, owner__user__is_active=True)
    if model is Event:
        current = current.filter(removed=False)
    return current.first()


def render_changes(member, rows):
    """Render bounded changes for this active recipient; no private item titles."""
    lines = []
    for row in rows:
        label = LABELS[row.category]
        if row.category == "chat":
            count = len(row.details[:MAX_DETAILS]) + row.overflow
            lines.append("Neue Nachricht im Familiengespräch" if count <= 1 else
                         f"{count} neue Nachrichten im Familiengespräch")
            continue
        if not row.details:
            lines.append(label + " geändert")
        for detail in row.details[:MAX_DETAILS]:
            action = detail.get("action")
            if action not in ACTIONS:
                lines.append(label + " geändert")
                continue
            current = None
            if (action == "assigned_to_you" or (member.notify_entry_titles
                    and action not in ("withdrawn", "removed") and detail.get("entry"))):
                current = _current_shared_entry(member, row.category, detail)
            if action == "assigned_to_you" and (
                    current is None or getattr(current, "assignee_id", None) != member.pk
                    or current.done):
                # Assignment may have been withdrawn, finished or changed before delivery.
                action = "updated"
            line = f"{label} {ACTIONS[action]}"
            if current is not None and member.notify_entry_titles:
                title = clean_title(current.title)
                if title:
                    line += ": " + title
            lines.append(line)
        if row.overflow:
            lines.append(f"+ {row.overflow} weitere Änderungen ({label})")
    return CHANGE_PREFIX + "\n".join(lines) + CHANGE_SUFFIX
