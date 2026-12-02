"""Family-owned domain, with explicit membership and visibility."""
import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q, F


class Household(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)


class Membership(models.Model):
    household = models.ForeignKey(Household, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "user"], name="one_membership")]


class Owned(models.Model):
    class Visibility(models.TextChoices):
        SHARED = "shared", "Gemeinsam"
        PRIVATE = "private", "Privat"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(Membership, on_delete=models.PROTECT)
    title = models.CharField(max_length=200)
    visibility = models.CharField(max_length=7, choices=Visibility.choices, default=Visibility.SHARED)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True
        constraints = [models.CheckConstraint(condition=Q(visibility__in=["shared", "private"]),
                                              name="%(app_label)s_%(class)s_visibility")]


class Event(Owned):
    """First calendar slice: inclusive start and exclusive end for all-day dates."""
    start = models.DateField()
    end = models.DateField()

    class Meta(Owned.Meta):
        constraints = Owned.Meta.constraints + [
            models.CheckConstraint(condition=Q(end__gt=F("start")), name="event_nonempty_range"),
        ]
        ordering = ["start", "end", "id"]


class Task(Owned):
    due = models.DateField(null=True, blank=True)
    done = models.BooleanField(default=False)

    class Meta(Owned.Meta):
        ordering = ["done", "due", "created_at", "id"]


class ShoppingItem(Owned):
    quantity = models.CharField(max_length=100, blank=True)
    done = models.BooleanField(default=False)

    class Meta(Owned.Meta):
        ordering = ["done", "created_at", "id"]
