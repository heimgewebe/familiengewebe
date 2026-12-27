"""Transactional, bounded change markers; resolve shared titles only at delivery."""
import unicodedata
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from .models import ChangeNotice, Membership, Event, Task, ShoppingItem

CATEGORIES = {Event: "events", Task: "tasks", ShoppingItem: "shopping"}
MODELS = {category: model for model, category in CATEGORIES.items()}
LABELS = {"events": "Termin", "tasks": "Aufgabe", "shopping": "Einkaufsartikel"}
ACTIONS = {
    "added": "hinzugefügt", "updated": "geändert", "done": "erledigt",
    "reopened": "wieder geöffnet", "claimed": "übernommen", "released": "freigegeben",
    "shared": "geteilt", "withdrawn": "nicht mehr geteilt", "removed": "gelöscht",
}
MAX_DETAILS = 5
MAX_OVERFLOW = 9999
MAX_TITLE_BYTES = 80
MAX_NOTICE_AGE = timedelta(hours=24)
CHANGE_PREFIX = "Änderungen:\n"
CHANGE_SUFFIX = "\nFamiliengewebe öffnen."


@transaction.atomic
def enqueue_change(actor, model, *, was_shared=False, is_shared=False,
                   action="updated", entry_id=None):
    # Private-only writes have no other authorized recipients. Withdrawals and
    # removals carry no item reference, let alone the original/new private title.
    if not (was_shared or is_shared):
        return
    if action not in ACTIONS:
        raise ValueError("Invalid change action")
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
            marker.details = [*marker.details, detail]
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


def render_changes(member, rows):
    """Render bounded changes for this active recipient; no private item titles."""
    lines = []
    for row in rows:
        label = LABELS[row.category]
        if not row.details:
            lines.append(label + " geändert")
        for detail in row.details[:MAX_DETAILS]:
            action = detail.get("action")
            if action not in ACTIONS:
                lines.append(label + " geändert")
                continue
            line = f"{label} {ACTIONS[action]}"
            if (member.notify_entry_titles and action not in ("withdrawn", "removed")
                    and detail.get("entry")):
                # A queued ID alone grants no read access. Re-check the current
                # shared visibility, household and active author at delivery.
                model = MODELS[row.category]
                try:
                    entry = uuid.UUID(detail["entry"])
                except (TypeError, ValueError, AttributeError):
                    entry = None
                if entry is not None:
                    current = model.objects.filter(pk=entry, visibility="shared",
                        owner__household_id=member.household_id,
                        owner__active=True, owner__user__is_active=True)
                    if model is Event:
                        current = current.filter(removed=False)
                    title = current.values_list("title", flat=True).first()
                    if title:
                        title = clean_title(title)
                        if title:
                            line += ": " + title
            lines.append(line)
        if row.overflow:
            lines.append(f"+ {row.overflow} weitere Änderungen ({label})")
    return CHANGE_PREFIX + "\n".join(lines) + CHANGE_SUFFIX
