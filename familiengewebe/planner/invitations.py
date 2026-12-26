"""One short-lived, single-use invitation per household; only its digest is stored."""
from base64 import b32encode
from datetime import timedelta
from hashlib import sha256
from secrets import token_bytes

from django.utils import timezone

from .models import Household

VALID_MINUTES = 30


def digest(code):
    normalized = code.replace("-", "").replace(" ", "").upper()
    return sha256(normalized.encode()).hexdigest()


def issue(household_id):
    """A new readable code replacing any pending one, or None for an unknown household."""
    code = b32encode(token_bytes(16)).decode().rstrip("=")
    until = timezone.now() + timedelta(minutes=VALID_MINUTES)
    if not Household.objects.filter(pk=household_id).update(join_digest=digest(code), join_until=until):
        return None
    return "-".join(code[i:i + 5] for i in range(0, len(code), 5))


def revoke(household_id):
    return bool(Household.objects.filter(pk=household_id).update(join_digest=None, join_until=None))
