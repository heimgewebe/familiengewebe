"""Version-bound Yuvomi client for a future authenticated NABU integration.

Only server-side callers may construct this client. No tool-supplied identity,
URL, credentials or shopping list identifier is accepted. Shared data only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from http.client import HTTPException
import ipaddress
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import (
    HTTPRedirectHandler, ProxyHandler, Request, build_opener,
)

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 50


class FamilyUnavailable(RuntimeError):
    """Fixed diagnostic only; never forwards upstream bodies or credentials."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class MemberAccess:
    credential: str = field(repr=False)
    shopping_list_id: int = 0


def _positive_id(value):
    if type(value) is not int or value < 1:
        raise ValueError("Invalid resource identifier")
    return value


def _text(value, maximum=200):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError("Invalid text")
    if any(ord(c) < 32 for c in value):
        raise ValueError("Invalid control character")
    return value.strip()


def _day(value):
    if not isinstance(value, str):
        raise ValueError("Expected YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return parsed


def _origin(value, local_test):
    parsed = urlsplit(value)
    if (parsed.scheme not in ("https", "http") or not parsed.hostname
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        raise ValueError("Configure one HTTPS origin")
    if parsed.scheme != "https":
        try:
            loopback = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = False
        if not (local_test and loopback):
            raise ValueError("HTTPS required")
    # Validate malformed ports before use.
    _ = parsed.port
    return parsed.scheme + "://" + parsed.netloc


class FamilyPlanner:
    def __init__(self, origin, member_lookup, *, local_test=False):
        self._origin = _origin(origin, local_test)
        self._member_lookup = member_lookup
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _member(self, authenticated_user_id):
        # The integration must derive this value from verified HA context.
        # An absent identity never falls back to another member or administrator.
        if not isinstance(authenticated_user_id, str) or not authenticated_user_id:
            raise FamilyUnavailable("Authenticated member required")
        access = self._member_lookup(authenticated_user_id)
        if not isinstance(access, MemberAccess):
            raise FamilyUnavailable("Family access not configured")
        if (not isinstance(access.credential, str) or not access.credential
                or len(access.credential) > 1024
                or any(ord(c) < 33 or ord(c) > 126 for c in access.credential)):
            raise FamilyUnavailable("Invalid family access configuration")
        return access

    def _request(self, access, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = Request(self._origin + "/api/v1" + path, data=data, method=method,
                          headers={"Authorization": "Bearer " + access.credential,
                                   "Accept": "application/json",
                                   "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=8) as response:
                raw = response.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise FamilyUnavailable("Family response too large")
                if response.headers.get_content_type() != "application/json":
                    raise FamilyUnavailable("Invalid family response")
                payload = json.loads(raw)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status in (401, 403, 404):
                raise FamilyUnavailable("Family access denied") from None
            if method != "GET":
                raise FamilyUnavailable("Write outcome unconfirmed; check before retry") from None
            raise FamilyUnavailable("Family service unavailable") from None
        except (URLError, OSError, ValueError, UnicodeError, HTTPException):
            if method != "GET":
                raise FamilyUnavailable("Write outcome unconfirmed; check before retry") from None
            raise FamilyUnavailable("Family service unavailable") from None
        if not isinstance(payload, dict) or "data" not in payload:
            raise FamilyUnavailable("Invalid family response")
        return payload["data"]

    @staticmethod
    def _rows(data, project):
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise FamilyUnavailable("Invalid family response")
        rows = [result for row in data if (result := project(row)) is not None]
        return {"items": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS}

    @staticmethod
    def _project(row, required, optional=()):
        if not isinstance(row, dict):
            raise FamilyUnavailable("Invalid family response")
        try:
            result = {"id": _positive_id(row.get("id"))}
            for key in required:
                result[key] = _text(row.get(key))
            for key in optional:
                value = row.get(key)
                if value is not None:
                    result[key] = _text(value)
            return result
        except ValueError:
            raise FamilyUnavailable("Invalid family response") from None

    def calendar(self, authenticated_user_id, first_day, last_day):
        access = self._member(authenticated_user_id)
        first, last = _day(first_day), _day(last_day)
        if not 0 <= (last - first).days <= 30:
            raise ValueError("Calendar range must be 1–31 days")
        path = "/calendar?" + urlencode({"from": first.isoformat(), "to": last.isoformat()})
        def project(row):
            if row.get("visibility") != "all":
                return None
            return self._project(row, ("title", "start_datetime"), ("end_datetime", "tzid"))
        return self._rows(self._request(access, "GET", path), project)

    def tasks(self, authenticated_user_id):
        access = self._member(authenticated_user_id)
        def project(row):
            if row.get("visibility") != "all" or row.get("archived_at") is not None:
                return None
            return self._project(row, ("title", "status"), ("due_date",))
        return self._rows(self._request(access, "GET", "/tasks"), project)

    def shopping(self, authenticated_user_id):
        access = self._member(authenticated_user_id)
        list_id = _positive_id(access.shopping_list_id)
        def project(row):
            if row.get("list_id") != list_id or type(row.get("list_id")) is not int:
                raise FamilyUnavailable("Unexpected shopping list")
            if type(row.get("is_checked")) is not int or row["is_checked"] not in (0, 1):
                raise FamilyUnavailable("Invalid family response")
            result = self._project(row, ("name",), ("quantity",))
            result["checked"] = bool(row["is_checked"])
            return result
        return self._rows(self._request(access, "GET", f"/shopping/{list_id}/items"), project)

    def add_task(self, authenticated_user_id, title, due_date=None):
        access = self._member(authenticated_user_id)
        body = {"title": _text(title), "visibility": "all", "points": 0}
        if due_date is not None:
            body["due_date"] = _day(due_date).isoformat()
        row = self._request(access, "POST", "/tasks", body)
        if not isinstance(row, dict) or row.get("visibility") != "all":
            raise FamilyUnavailable("Write outcome unconfirmed; check before retry")
        return self._project(row, ("title", "status"), ("due_date",))

    def add_shopping(self, authenticated_user_id, name, quantity=None):
        access = self._member(authenticated_user_id)
        list_id = _positive_id(access.shopping_list_id)
        body = {"name": _text(name)}
        if quantity is not None:
            body["quantity"] = _text(quantity, 100)
        row = self._request(access, "POST", f"/shopping/{list_id}/items", body)
        if not isinstance(row, dict) or row.get("list_id") != list_id:
            raise FamilyUnavailable("Write outcome unconfirmed; check before retry")
        return self._project(row, ("name",), ("quantity",))
