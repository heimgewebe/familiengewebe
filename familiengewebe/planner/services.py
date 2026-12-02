"""Deterministic access and write rules; independent of UI and model providers."""
from django.db.models import Q, F
from django.core.exceptions import PermissionDenied
from django.http import Http404
from .models import Membership, Event, Task, ShoppingItem, Owned


def membership(user, household_id):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    try:
        return Membership.objects.select_related("household").get(
            user=user, household_id=household_id, active=True)
    except Membership.DoesNotExist:
        raise Http404 from None


def visible(model, member, *, shared_only=False):
    rows = model.objects.filter(owner__household=member.household)
    allowed = Q(visibility=Owned.Visibility.SHARED)
    if not shared_only:
        allowed |= Q(owner=member, visibility=Owned.Visibility.PRIVATE)
    return rows.filter(allowed)


def calendar(member, start, end, *, shared_only=False):
    return visible(Event, member, shared_only=shared_only).filter(start__lt=end, end__gt=start)


def create_entry(member, form):
    row = form.save(commit=False)
    row.owner = member
    row.full_clean()
    row.save()
    return row


def completion(member, model, item_id, revision, done):
    if model not in (Task, ShoppingItem) or type(done) is not bool or revision < 1:
        raise ValueError("Invalid completion")
    rows = visible(model, member).filter(id=item_id)
    # Keep revision on the outer UPDATE target. A joined Django update can
    # place it inside a snapshot-based PK subquery; PostgreSQL may then
    # update a row after a concurrent commit without rechecking the version.
    target = model.objects.filter(pk=item_id, revision=revision, pk__in=rows.values("pk"))
    if target.update(done=done, revision=F("revision") + 1):
        return True
    if not rows.exists():
        raise Http404
    return False
