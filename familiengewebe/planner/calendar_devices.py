"""Revocable device access; distinct, immutable access scopes."""
import hashlib
import hmac
import re
import secrets
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from .models import CalendarDevice, Membership

LOGIN = re.compile(r"device-([0-9a-f]{32})", re.ASCII)
SECRET = re.compile(r"[A-Za-z0-9_-]{43}", re.ASCII)


def _digest(secret, scope):
    return hashlib.sha256(("familiengewebe:" + scope + ":shared-read:v1\0").encode("ascii") + secret.encode("ascii")).hexdigest()


def _id(login):
    match = LOGIN.fullmatch(login) if isinstance(login, str) else None
    return UUID(hex=match[1]) if match else None


@transaction.atomic
def issue_device(actor, membership_id, label, *, scope=CalendarDevice.Scope.CALDAV):
    """Issue only for the authenticated actor's active membership; return secret once."""
    if not actor.is_authenticated or not actor.is_active:
        raise PermissionError("active membership required")
    if not isinstance(label, str) or not label.strip() or len(label) > 100:
        raise ValueError("invalid device label")
    if scope not in CalendarDevice.Scope.values:
        raise ValueError("invalid device scope")
    member = Membership.objects.select_for_update().filter(
        pk=membership_id, user_id=actor.pk, active=True, user__is_active=True
    ).first()
    if member is None:
        raise PermissionError("active membership required")
    secret = secrets.token_urlsafe(32)
    row = CalendarDevice.objects.create(member=member, label=label.strip(),
                                        scope=scope, secret_digest=_digest(secret, scope))
    return "device-" + row.pk.hex, secret


Scope = CalendarDevice.Scope

# What each immutable enrollment scope may do. Endpoints check capabilities,
# never chains of scope names; a new scope only needs a row here.
CAPABILITIES = {
    Scope.CALDAV: frozenset({"caldav"}),
    Scope.WIDGET: frozenset({"snapshot"}),
    Scope.PERSONAL_WIDGET: frozenset({"snapshot", "own_private_tasks", "private_events_opt_in"}),
    Scope.ASSISTANT: frozenset({"assistant"}),
    Scope.PERSONAL_ASSISTANT: frozenset({"assistant", "own_private_events"}),
    Scope.CALENDAR_ASSISTANT: frozenset({"calendar"}),
    Scope.FULL_ASSISTANT: frozenset({"calendar", "lists", "day_plan", "task_deadlines",
                                     "appearance_write", "list_operations", "invitations", "event_details"}),
}
assert set(CAPABILITIES) == set(Scope.values)


def _scopes(scope):
    scopes = (scope,) if isinstance(scope, str) else tuple(scope)
    return scopes if scopes and all(s in Scope.values for s in scopes) else None


def active_device(login, *, scope=Scope.CALDAV, lock=False):
    """The active device row for one scope or any of a tuple of scopes."""
    pk, scopes = _id(login), _scopes(scope)
    if pk is None or scopes is None:
        return None
    rows = CalendarDevice.objects.select_related("member")
    if lock:
        # Keep revocation, member deactivation and concurrent writers serialized,
        # but allow FK key-share checks when another member creates a successor.
        rows = rows.select_for_update(no_key=True)
    return rows.filter(
        pk=pk, scope__in=scopes, revoked_at__isnull=True, member__active=True, member__user__is_active=True
    ).first()


def authenticate_device(login, secret, *, scope=Scope.CALDAV, lock=False):
    """Return the membership of a valid device credential, or None.

    ``scope`` is one scope or a tuple of accepted scopes; the device is looked
    up once. The returned membership carries ``device_scope`` and
    ``capabilities`` of the matched credential.
    """
    if _scopes(scope) is None or not isinstance(secret, str) or not SECRET.fullmatch(secret):
        return None
    # Invalid credentials must never acquire row locks. A valid writer
    # rechecks the credential and active membership under the transaction's
    # lock, so revocation/deactivation cannot race the committed mutation.
    row = active_device(login, scope=scope)
    expected = row.secret_digest if row is not None else "0" * 64
    digest = _digest(secret, row.scope if row is not None else Scope.CALDAV)
    if not hmac.compare_digest(expected, digest) or row is None:
        return None
    if lock:
        row = active_device(login, scope=row.scope, lock=True)
        if row is None or not hmac.compare_digest(row.secret_digest, digest):
            return None
    member = row.member
    member.device_scope = row.scope
    member.capabilities = CAPABILITIES[row.scope]
    return member


def device_membership(login):
    row = active_device(login)
    return row.member if row is not None else None


@transaction.atomic
def revoke_device(actor, login):
    """The owner can revoke even after membership deactivation. No re-enable operation."""
    if not actor.is_authenticated or not actor.is_active or _id(login) is None:
        raise PermissionError("device owner required")
    row = CalendarDevice.objects.select_for_update().filter(
        pk=_id(login), member__user_id=actor.pk
    ).first()
    if row is None:
        raise PermissionError("device owner required")
    if row.revoked_at is None:
        row.revoked_at = timezone.now()
        row.save(update_fields=["revoked_at"])
    return row.revoked_at
