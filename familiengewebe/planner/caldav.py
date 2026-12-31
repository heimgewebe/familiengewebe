"""Radicale adapter over the single authoritative Django calendar.

No DAV-side persistence, writable collections, cached authentication, or
session-cookie authentication. Each request is scoped to one device.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import format_datetime
from hashlib import sha256

from django.db import connection, transaction
from radicale import auth, config, item, rights, storage
from radicale.app import Application

from .calendar_core import HOUSEHOLD_ZONE, MAX_PROJECTED, expand, projection_window
from .calendar_devices import authenticate_device, device_membership
from .ical_export import serialize_calendar
from .models import Event

principal = ContextVar("calendar_device_principal", default=None)
MAX_SERIES = 1000
MAX_OCCURRENCES = MAX_PROJECTED
MAX_REQUEST_BYTES = 262144


def member(login):
    if not login or principal.get() != login:
        return None
    return device_membership(login)


class Auth(auth.BaseAuth):
    def _login(self, login, password):
        principal.set(None)
        if authenticate_device(login, password) is None:
            return ""
        principal.set(login)
        return login


class Rights(rights.BaseRights):
    def authorization(self, user, user_groups, path):
        if not member(user):
            return ""
        p = path.strip("/")
        if p in ("", user):
            return "R"
        if p == user + "/shared":
            return "r"
        return ""


def stable_items(collection):
    login = collection.path.split("/")[0]
    m = member(login)
    if m is None:
        # Never turn revocation into a successful empty calendar.
        raise PermissionError("device unavailable")
    rows = list(Event.objects.filter(owner__household=m.household,
                                     visibility="shared", removed=False)
                .order_by("pk")[:MAX_SERIES + 1])
    if len(rows) > MAX_SERIES:
        raise ValueError("calendar projection limit")
    result = []
    today = datetime.now(HOUSEHOLD_ZONE).date()
    for row in rows:
        # A corrupt or oversized projection must fail in its entirety, not
        # report a partial collection that would delete cached client events.
        occurrences = list(expand(row, *projection_window(row, today)))
        for occurrence in occurrences:
            if len(result) >= MAX_OCCURRENCES:
                raise ValueError("calendar projection limit")
            stamp = row.updated_at.astimezone(timezone.utc)
            text = serialize_calendar([occurrence], stamp=stamp).decode("utf-8")
            href = sha256(occurrence.id.encode()).hexdigest() + ".ics"
            result.append(item.Item(collection=collection, href=href, text=text,
                                    last_modified=format_datetime(stamp, usegmt=True)))
    return sorted(result, key=lambda value: value.href)


class Collection(storage.BaseCollection):
    def __init__(self, path):
        self._path = path
        self._items = None

    @property
    def path(self):
        return self._path

    def get_meta(self, key=None):
        metadata = {"tag": "VCALENDAR", "D:displayname": "Familienkalender",
                    "C:supported-calendar-component-set": "VEVENT"} if self.path.endswith("/shared") else {}
        return metadata if key is None else metadata.get(key)

    @property
    def last_modified(self):
        # Resource timestamps are real persisted modification times. Use a
        # content-derived collection ETag, not timestamps, for sync identity.
        from email.utils import parsedate_to_datetime
        times = [parsedate_to_datetime(value.last_modified) for value in self.get_all()]
        if not times:
            return "Thu, 01 Jan 1970 00:00:00 GMT"
        return format_datetime(max(times), usegmt=True)

    def get_all(self):
        if not self.tag:
            return iter(())
        if self._items is None:
            self._items = stable_items(self)
        return iter(self._items)

    def get_multi(self, hrefs):
        values = {value.href: value for value in self.get_all()}
        return ((href, values.get(href)) for href in dict.fromkeys(hrefs))

    def sync(self, old_token=""):
        # Scoped stateless token. A changed snapshot requires the RFC 6578
        # invalid-token/full-resync fallback; there is no stale delta mirror.
        digest = sha256((self.path + "\0" + self.etag).encode()).hexdigest()
        current = "http://radicale.org/ns/sync/" + digest
        if old_token:
            if old_token != current:
                raise ValueError("Invalid or expired sync token")
            return current, iter(())
        return current, (value.href for value in self.get_all())

    def upload(self, *args, **kwargs):
        raise PermissionError("read only")

    def delete(self, *args, **kwargs):
        raise PermissionError("read only")

    def set_meta(self, *args, **kwargs):
        raise PermissionError("read only")


class Storage(storage.BaseStorage):
    @contextmanager
    def acquire_lock(self, mode, user="", *args, **kwargs):
        outer = not connection.in_atomic_block
        with transaction.atomic():
            if outer and connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield

    def discover(self, path, depth="0", child_context_manager=None, user_groups=None):
        login = principal.get()
        if member(login) is None:
            return
        p = path.strip("/")
        parts = p.split("/") if p else []
        if not parts:
            yield Collection("")
            return
        if parts[0] != login:
            return
        if len(parts) == 1:
            yield Collection(p)
            if depth != "0":
                yield Collection(p + "/shared")
        elif len(parts) == 2 and parts[1] == "shared":
            col = Collection(p)
            yield col
            if depth != "0":
                yield from col.get_all()
        elif len(parts) == 3 and parts[1] == "shared":
            col = Collection("/".join(parts[:2]))
            for _, value in col.get_multi([parts[2]]):
                if value is not None:
                    yield value

    def create_collection(self, href, items=None, props=None):
        # Radicale's virtual principal discovery may call this hook. Never
        # mutate the database or create a new calendar.
        p = href.strip("/")
        if member(p) and items is None and not props:
            return Collection(p), {}, []
        raise PermissionError("read only")

    def move(self, *args, **kwargs):
        raise PermissionError("read only")

    def verify(self):
        return True


def build_application():
    cfg = config.load()
    cfg.update({"auth": {"type": __name__, "cache_logins": False, "delay": 0.1},
                "rights": {"type": __name__}, "storage": {"type": __name__},
                "web": {"type": "none"},
                "server": {"max_content_length": MAX_REQUEST_BYTES},
                "sharing": {"permit_create_token": False, "permit_create_map": "false"},
                "logging": {"mask_passwords": True}}, "private family DAV")
    return Application(cfg)
