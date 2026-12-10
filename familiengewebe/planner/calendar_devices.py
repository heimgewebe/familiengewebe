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


def active_device(login, *, scope=CalendarDevice.Scope.CALDAV, lock=False):
    pk = _id(login)
    if pk is None or scope not in CalendarDevice.Scope.values:
        return None
    rows = CalendarDevice.objects.select_related("member")
    if lock:
        # Keep revocation, member deactivation and concurrent writers serialized,
        # but allow FK key-share checks when another member creates a successor.
        rows = rows.select_for_update(no_key=True)
    return rows.filter(
        pk=pk, scope=scope, revoked_at__isnull=True, member__active=True, member__user__is_active=True
    ).first()


def authenticate_device(login, secret, *, scope=CalendarDevice.Scope.CALDAV, lock=False):
    if scope not in CalendarDevice.Scope.values or not isinstance(secret, str) or not SECRET.fullmatch(secret):
        return None
    # Invalid credentials must never acquire row locks. A valid writer
    # rechecks the credential and active membership under the transaction's
    # lock, so revocation/deactivation cannot race the committed mutation.
    digest = _digest(secret, scope)
    row = active_device(login, scope=scope)
    expected = row.secret_digest if row is not None else "0" * 64
    if not hmac.compare_digest(expected, digest) or row is None:
        return None
    if lock:
        row = active_device(login, scope=scope, lock=True)
        if row is None or not hmac.compare_digest(row.secret_digest, digest):
            return None
    return row.member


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
