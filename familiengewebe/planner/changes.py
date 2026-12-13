"""One transactional, coalesced marker per recipient/category; no network here."""
import uuid
from .models import ChangeNotice, Membership, Event, Task, ShoppingItem

CATEGORIES = {Event: "events", Task: "tasks", ShoppingItem: "shopping"}


def enqueue_change(actor, model, *, was_shared=False, is_shared=False):
    # Private-only writes have no other authorized recipients. A withdrawal
    # notifies previous shared readers without revealing the new private data.
    if not (was_shared or is_shared):
        return
    category = CATEGORIES[model]
    recipients = Membership.objects.filter(
        household_id=actor.household_id, active=True, user__is_active=True,
        **{"notify_" + category: True}).exclude(pk=actor.pk).order_by("pk")
    for member_id in recipients.values_list("pk", flat=True):
        ChangeNotice.objects.update_or_create(member_id=member_id, category=category,
                                             defaults={"generation": uuid.uuid4()})
