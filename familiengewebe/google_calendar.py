"""Opt-in, outbound-only Google Calendar projection of the existing shared DAV calendar.

No Django/database access, private scope, model calls, inbound writes or public feed.
The remote marker binds the logical occurrence; a private metadata journal
records only withdrawal generations and an outstanding delete intent, never titles.
"""
import argparse
import base64
import getpass
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from icalendar import Calendar

WRITE_SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
ACL_SCOPE = "https://www.googleapis.com/auth/calendar.acls.readonly"
SCOPES = (WRITE_SCOPE, ACL_SCOPE)
SCOPE = " ".join(SCOPES)
MAX_RETIREMENTS = 20000
MAX_REMOTE_EVENTS = 10000
MAX_STATE = 2 * 1024 * 1024
GOOGLE = "https://www.googleapis.com/calendar/v3"
TOKEN = "https://oauth2.googleapis.com/token"
ZONE = ZoneInfo("Europe/Berlin")
MAX_BODY = 24 * 1024 * 1024
MAX_EVENTS = 5000
HEX = re.compile(r"[0-9a-f]{64}")
CONNECTION = re.compile(r"[0-9a-f]{32}")
LOGIN = re.compile(r"device-[0-9a-f]{32}")
SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
EVENT_ID = re.compile(r"fg[0-9a-f]{64}")
UID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?::[0-9]{4}-[0-9]{2}-[0-9]{2})?)@familiengewebe\.invalid")
DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"
QUERY = b'<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter></C:filter></C:calendar-query>'
FIELDS = {"UID", "DTSTAMP", "SEQUENCE", "SUMMARY", "CLASS", "DTSTART", "DTEND"}


class Invalid(Exception):
    """Fixed, non-personal reason codes only."""


class HttpFailure(Invalid):
    def __init__(self, status):
        super().__init__("http_failure")
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def transport(method, url, *, headers=None, body=None, expected=(200,), opener=None):
    """No redirects, proxy environment, body logging, retries or credential forwarding."""
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(Request(url, data=body, headers=headers or {}, method=method),
                         timeout=30) as response:
            if response.status not in expected:
                raise HttpFailure(response.status)
            raw = response.read(MAX_BODY + 1)
    except HTTPError as exc:
        raise HttpFailure(exc.code) from None
    except (URLError, TimeoutError, OSError):
        raise Invalid("transport_unknown") from None
    if len(raw) > MAX_BODY:
        raise Invalid("response_limit")
    return raw


def json_object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Invalid("invalid_json") from None
    if not isinstance(value, dict):
        raise Invalid("invalid_json")
    return value


@dataclass(frozen=True)
class Config:
    mode: str
    connection: str
    source_url: str
    source_login: str
    source_password: str = field(repr=False)
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    past_days: int
    future_days: int
    calendar_privacy_confirmed: bool
    recover_calendar_id: str = ""

    @classmethod
    def load(cls, raw):
        required = {"mode", "connection", "scope", "source_url", "source_login",
                    "source_password", "client_id", "client_secret", "refresh_token",
                    "past_days", "future_days", "consent", "calendar_privacy_confirmed"}
        if not required <= raw.keys() or raw.keys() - required - {"recover_calendar_id"}:
            raise Invalid("configuration_fields")
        if not isinstance(raw["scope"], str) or set(raw["scope"].split()) != set(SCOPES) or raw["consent"] != "shared-calendar-to-google":
            raise Invalid("explicit_shared_consent_required")
        values = {k: raw[k] for k in required - {"scope", "consent"}}
        values["recover_calendar_id"] = raw.get("recover_calendar_id", "")
        for key in values.keys() - {"past_days", "future_days", "calendar_privacy_confirmed"}:
            if not isinstance(values[key], str) or any(ord(c) < 32 or ord(c) == 127 for c in values[key]):
                raise Invalid("configuration_type")
        if (values["mode"] not in {"provision", "recover_provision", "plan", "sync"}
                or not CONNECTION.fullmatch(values["connection"])
                or not LOGIN.fullmatch(values["source_login"])
                or not SECRET.fullmatch(values["source_password"])
                or not all(0 < len(values[k]) <= 4096 for k in
                           ("client_id", "client_secret", "refresh_token"))):
            raise Invalid("configuration_value")
        for key, lower, upper in (("past_days", 0, 366), ("future_days", 1, 3660)):
            if type(values[key]) is not int or not lower <= values[key] <= upper:
                raise Invalid("projection_window")
        try:
            url = urlsplit(values["source_url"])
            port = url.port
        except ValueError:
            raise Invalid("source_url") from None
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment
                or port not in (None, 443)
                or url.path != "/dav/" + values["source_login"] + "/shared/"
                or not re.fullmatch(r"[A-Za-z0-9.-]+", url.hostname)):
            raise Invalid("shared_dav_https_required")
        if type(values["calendar_privacy_confirmed"]) is not bool or (
                values["mode"] == "sync" and not values["calendar_privacy_confirmed"]):
            raise Invalid("private_google_calendar_confirmation_required")
        if values["mode"] == "recover_provision":
            if not calendar_id_valid(values["recover_calendar_id"]):
                raise Invalid("recovery_calendar_id")
        elif values["recover_calendar_id"]:
            raise Invalid("unexpected_recovery_id")
        return cls(**values)

    @property
    def binding(self):
        # A change of source identity or OAuth application requires explicit
        # reprovisioning/recovery, not an accidental switch to another household.
        return digest([self.connection, self.source_url, self.source_login, self.client_id])

    @property
    def marker(self):
        return "Familiengewebe shared projection v1: " + self.connection


def calendar_id_valid(value):
    return (isinstance(value, str) and 1 <= len(value) <= 512
            and value != "primary" and re.fullmatch(r"[A-Za-z0-9._@+-]+", value) is not None
            and value.endswith("@group.calendar.google.com"))


def point(value):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None or value.microsecond:
            raise Invalid("invalid_timed_event")
        return {"dateTime": value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
    if type(value) is date:
        return {"date": value.isoformat()}
    raise Invalid("invalid_event_time")


def remote_point(value):
    if not isinstance(value, dict):
        raise Invalid("invalid_remote_time")
    try:
        if set(value) == {"date"}:
            return point(date.fromisoformat(value["date"]))
        if "dateTime" in value and set(value) <= {"dateTime", "timeZone"}:
            return point(datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")))
    except (ValueError, TypeError, AttributeError):
        raise Invalid("invalid_remote_time") from None
    raise Invalid("invalid_remote_time")


def parse_event(raw, href, config, first, last):
    try:
        calendar = Calendar.from_ical(raw)
        if (calendar.name != "VCALENDAR" or calendar.errors or
                len(calendar.subcomponents) != 1):
            raise Invalid("invalid_source_calendar")
        event = calendar.subcomponents[0]
        if (event.name != "VEVENT" or event.errors or event.subcomponents
                or set(event.keys()) not in (FIELDS, FIELDS - {"DTEND"})
                or any(isinstance(event[key], list) for key in event.keys())
                or str(event["CLASS"]).upper() != "CONFIDENTIAL"):
            raise Invalid("not_canonical_shared_event")
        uid = str(event["UID"])
        match = UID.fullmatch(uid)
        if not match or href != urlsplit(config.source_url).path + sha(match[1]) + ".ics":
            raise Invalid("source_identity")
        title = str(event["SUMMARY"])
        if (not title or len(title) > 200 or
                any(ord(c) < 32 or ord(c) == 127 for c in title)):
            raise Invalid("source_title")
        start = event.decoded("DTSTART")
        # An open end (no DTEND) is projected as a point in time, never an invented end.
        end = event.decoded("DTEND") if "DTEND" in event else start
        if type(start) is not type(end) or end < start or (end == start and not isinstance(start, datetime)):
            raise Invalid("source_interval")
        start_point, end_point = point(start), point(end)
        if isinstance(start, datetime):
            local_start = start.astimezone(ZONE)
            local_end = end.astimezone(ZONE)
            in_window = local_start < datetime.combine(last, datetime.min.time(), ZONE) and local_end > datetime.combine(first, datetime.min.time(), ZONE)
        else:
            in_window = start < last and end > first
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise Invalid("invalid_source_event") from None
    identity = "fg" + sha(config.connection + "\0" + uid)
    if not in_window:
        return identity, None
    # Google does not document endTimeUnspecified as writable. Preserve the
    # zero-length compatibility projection and label the uncertainty visibly.
    if "DTEND" not in event:
        title += " (Ende offen)"
    payload = {"summary": title, "start": start_point, "end": end_point,
               "visibility": "private", "transparency": "opaque",
               "reminders": {"useDefault": False}}
    return identity, payload


def parse_snapshot(raw, config, today):
    # Fail the entire snapshot on any ambiguous or partial DAV result. No
    # deletion may be inferred from a failed credential or partial result.
    if len(raw) > MAX_BODY:
        raise Invalid("invalid_source_xml")
    try:
        xml = raw.decode("utf-8")
        if "\0" in xml or re.search(r"<!\s*(DOCTYPE|ENTITY)", xml, re.I):
            raise Invalid("invalid_source_xml")
        root = ET.fromstring(xml)
    except (ET.ParseError, UnicodeError):
        raise Invalid("invalid_source_xml") from None
    if root.tag != DAV + "multistatus":
        raise Invalid("invalid_source_multistatus")
    first = today - timedelta(days=config.past_days)
    last = today + timedelta(days=config.future_days + 1)
    desired, seen = {}, set()
    for response in root:
        if response.tag != DAV + "response" or len(seen) >= MAX_EVENTS:
            raise Invalid("source_projection_limit_or_shape")
        href = response.findtext(DAV + "href")
        stats = response.findall(DAV + "propstat")
        if (not href or len(response.findall(DAV + "href")) != 1 or len(stats) != 1
                or response.find(DAV + "status") is not None):
            raise Invalid("partial_source_snapshot")
        if not re.fullmatch(r"HTTP/1\.[01] 200(?: .*)?", stats[0].findtext(DAV + "status", "")):
            raise Invalid("partial_source_snapshot")
        prop = stats[0].find(DAV + "prop")
        if (prop is None or len(prop.findall(DAV + "getetag")) != 1
                or len(prop.findall(CALDAV + "calendar-data")) != 1
                or not prop.findtext(DAV + "getetag") or not prop.findtext(CALDAV + "calendar-data")):
            raise Invalid("partial_source_snapshot")
        identity, payload = parse_event(prop.findtext(CALDAV + "calendar-data"), href, config, first, last)
        if identity in seen:
            raise Invalid("duplicate_source_identity")
        seen.add(identity)
        if payload is not None:
            desired[identity] = payload
    return desired


def source_snapshot(config, *, send=transport, today=None):
    token = base64.b64encode((config.source_login + ":" + config.source_password).encode("ascii")).decode("ascii")
    raw = send("REPORT", config.source_url, headers={
        "Authorization": "Basic " + token, "Depth": "1",
        "Content-Type": "application/xml; charset=utf-8"}, body=QUERY, expected=(207,))
    return parse_snapshot(raw, config, today or datetime.now(ZONE).date())


def oauth_access(config, *, send=transport):
    raw = send("POST", TOKEN, headers={"Content-Type": "application/x-www-form-urlencoded"},
               body=urlencode({"client_id": config.client_id, "client_secret": config.client_secret,
                               "refresh_token": config.refresh_token, "grant_type": "refresh_token"}).encode("ascii"))
    value = json_object(raw)
    # A missing or wider effective scope is not silently accepted.
    if (not isinstance(value.get("scope"), str) or set(value["scope"].split()) != set(SCOPES)
            or str(value.get("token_type", "")).lower() != "bearer"
            or not isinstance(value.get("access_token"), str)
            or len(value["access_token"]) > 8192
            or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value["access_token"])):
        raise Invalid("oauth_scope_or_token")
    return value["access_token"]


class GoogleClient:
    def __init__(self, token, *, send=transport):
        self.token, self.send = token, send

    def request(self, method, path, *, payload=None, etag=None, expected=(200,)):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if etag is not None:
            headers["If-Match"] = etag
        raw = self.send(method, GOOGLE + path, headers=headers, body=body, expected=expected)
        return json_object(raw) if raw else None

    def provision(self, config):
        return self.request("POST", "/calendars", payload={
            "summary": "Familiengewebe", "description": config.marker,
            "timeZone": "Europe/Berlin"}, expected=(200, 201))

    def verify_calendar(self, identity, config):
        if not calendar_id_valid(identity):
            raise Invalid("calendar_identity")
        value = self.request("GET", "/calendars/" + quote(identity, safe=""))
        if value.get("id") != identity or value.get("description") != config.marker:
            raise Invalid("calendar_binding_mismatch")

    def verify_private_acl(self, identity):
        """Read only the bound calendar ACL; never mutate ACLs or inspect others."""
        if not calendar_id_valid(identity):
            raise Invalid("calendar_identity")
        path = "/calendars/" + quote(identity, safe="") + "/acl"
        seen, owner_count, page = set(), 0, None
        for _ in range(20):
            params = {"maxResults": 250, "showDeleted": "false"}
            if page:
                params["pageToken"] = page
            result = self.request("GET", path + "?" + urlencode(params))
            if result.get("kind") != "calendar#acl" or not isinstance(result.get("items"), list):
                raise Invalid("calendar_acl_incomplete")
            for rule in result["items"]:
                if not isinstance(rule, dict) or not isinstance(rule.get("scope"), dict):
                    raise Invalid("calendar_acl_incomplete")
                role, scope = rule.get("role"), rule["scope"]
                if role == "none":
                    continue
                if role != "owner" or scope.get("type") != "user" or not isinstance(scope.get("value"), str) or not scope["value"]:
                    raise Invalid("calendar_acl_not_owner_only")
                owner_count += 1
            page = result.get("nextPageToken")
            if page is None:
                if owner_count != 1:
                    raise Invalid("calendar_acl_not_owner_only")
                return
            if not isinstance(page, str) or not page or page in seen:
                raise Invalid("calendar_acl_incomplete")
            seen.add(page)
        raise Invalid("calendar_acl_incomplete")

    def snapshot(self, identity):
        path = "/calendars/" + quote(identity, safe="") + "/events"
        values, tokens = {}, set()
        page = None
        for _ in range(20):
            params = {"maxResults": 2500, "showDeleted": "true", "singleEvents": "false"}
            if page:
                params["pageToken"] = page
            result = self.request("GET", path + "?" + urlencode(params))
            if result.get("accessRole") != "owner" or not isinstance(result.get("items"), list):
                raise Invalid("remote_calendar_not_owned_or_partial")
            for item in result["items"]:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in values or len(values) >= MAX_REMOTE_EVENTS:
                    raise Invalid("remote_projection_limit_or_duplicate")
                values[item["id"]] = item
            page = result.get("nextPageToken")
            if not page:
                return values
            if not isinstance(page, str) or page in tokens:
                raise Invalid("remote_pagination")
            tokens.add(page)
        raise Invalid("remote_projection_limit")

    def apply(self, calendar, action, identity, payload, etag):
        path = "/calendars/" + quote(calendar, safe="") + "/events"
        if action == "insert":
            return self.request("POST", path + "?sendUpdates=none",
                                payload={"id": identity, **payload}, expected=(200, 201))
        path += "/" + quote(identity, safe="") + "?sendUpdates=none"
        if action == "patch":
            # Google merges nested objects. Explicitly remove the former
            # date/dateTime representation instead of creating an invalid
            # start/end with both values. Preserve unrelated remote fields.
            patch = dict(payload)
            for point in ("start", "end"):
                point_value = payload[point]
                opposite = "dateTime" if "date" in point_value else "date"
                patch[point] = {**point_value, opposite: None, "timeZone": None}
            return self.request("PATCH", path, payload=patch, etag=etag)
        if action == "delete":
            return self.request("DELETE", path, etag=etag, expected=(204,))
        raise Invalid("unknown_action")


def remote_identity(logical, generation):
    # The logical occurrence survives changes and repeated withdrawal. A
    # successfully retired Google ID is never reused, even if its tombstone
    # later disappears. A lost create response still has one exact identity.
    return logical if generation == 0 else "fg" + sha(logical + "\0" + str(generation))


def projection_payload(payload, connection, logical):
    return {**payload, "extendedProperties": {"private": {
        "fgConnection": connection, "fgLogical": logical, "fgDigest": digest(payload)}}}


def owned_payload(item, identity, connection):
    """Recognize only unmodified, managed, single-event projections."""
    if (not EVENT_ID.fullmatch(identity) or item.get("id") != identity
            or item.get("status", "confirmed") != "confirmed"
            or not isinstance(item.get("etag"), str)
            or not re.fullmatch(r'"[^"\x00-\x1f\x7f]{1,1024}"', item["etag"])):
        raise Invalid("remote_event_identity")
    ext = item.get("extendedProperties")
    if not isinstance(ext, dict) or set(ext) != {"private"}:
        raise Invalid("remote_event_marker")
    marker = ext["private"]
    if (not isinstance(marker, dict) or set(marker) != {"fgConnection", "fgLogical", "fgDigest"}
            or marker["fgConnection"] != connection
            or not isinstance(marker["fgLogical"], str) or not EVENT_ID.fullmatch(marker["fgLogical"])
            or not isinstance(marker["fgDigest"], str)
            or not HEX.fullmatch(marker["fgDigest"])):
        raise Invalid("remote_event_marker")
    # Do not silently overwrite/delete events enhanced in Google by hand.
    for name in ("description", "location", "attendees", "attachments", "conferenceData",
                  "recurrence", "recurringEventId", "originalStartTime", "colorId",
                  "workingLocationProperties", "outOfOfficeProperties", "focusTimeProperties",
                  "source"):
        if item.get(name):
            raise Invalid("remote_event_edited")
    if item.get("eventType", "default") != "default":
        raise Invalid("remote_event_edited")
    reminders = item.get("reminders")
    if (not isinstance(reminders, dict) or reminders.get("useDefault") is not False
            or reminders.get("overrides") or set(reminders) - {"useDefault", "overrides"}):
        raise Invalid("remote_event_edited")
    payload = {"summary": item.get("summary"), "start": remote_point(item.get("start")),
               "end": remote_point(item.get("end")), "visibility": item.get("visibility", "default"),
               "transparency": item.get("transparency", "opaque"),
               "reminders": {"useDefault": False}}
    if digest(payload) != marker["fgDigest"]:
        raise Invalid("remote_event_edited")
    return payload


def managed(item, connection):
    ext = item.get("extendedProperties")
    private = ext.get("private") if isinstance(ext, dict) else None
    return isinstance(private, dict) and private.get("fgConnection") == connection


def compute_plan(desired, remote, connection, epochs):
    expected = {remote_identity(logical, epochs.get(logical, 0)): (logical, target)
                for logical, target in desired.items()}
    if len(expected) != len(desired):
        raise Invalid("projection_identity_collision")
    operations, conflicts = [], []
    conflicted_logicals = set()
    ambiguous = False
    for identity in sorted(set(expected) | {k for k, v in remote.items()
                                           if managed(v, connection) or EVENT_ID.fullmatch(k)}):
        item = remote.get(identity)
        logical, target = expected.get(identity, (None, None))
        if item is None:
            if target is not None:
                operations.append(("insert", identity, projection_payload(target, connection, logical), None))
            continue
        if item.get("status") == "cancelled" and target is None:
            continue
        try:
            old = owned_payload(item, identity, connection)
            actual_logical = item["extendedProperties"]["private"]["fgLogical"]
            if (remote_identity(actual_logical, epochs.get(actual_logical, 0)) != identity
                    or logical is not None and logical != actual_logical):
                conflicted_logicals.add(actual_logical)
                raise Invalid("remote_generation_mismatch")
        except Invalid:
            conflicts.append(identity)
            if logical is not None:
                conflicted_logicals.add(logical)
            if managed(item, connection):
                claimed = item["extendedProperties"]["private"].get("fgLogical")
                if isinstance(claimed, str) and EVENT_ID.fullmatch(claimed):
                    conflicted_logicals.add(claimed)
                else:
                    ambiguous = True
            elif logical is None:
                ambiguous = True
            continue
        if target is None:
            operations.append(("delete", identity, None, item["etag"]))
        elif digest(old) != digest(target):
            operations.append(("patch", identity, projection_payload(target, connection, logical), item["etag"]))
    # Do not insert another copy if the corresponding logical occurrence has
    # an unexpected active remote generation (e.g. after a stale restore).
    operations = [op for op in operations if op[0] == "delete"
                  or op[2]["extendedProperties"]["private"]["fgLogical"] not in conflicted_logicals]
    # A missing marker on an unknown live reserved ID cannot be assigned
    # safely to an occurrence. Preserve withdrawals, but do not add copies
    # while that identity ambiguity remains.
    if ambiguous:
        operations = [op for op in operations if op[0] != "insert"]
    order = {"delete": 0, "patch": 1, "insert": 2}
    operations.sort(key=lambda op: (order[op[0]], op[1]))
    return operations, conflicts


def counts(operations, conflicts):
    return {**{action: sum(op[0] == action for op in operations)
               for action in ("insert", "patch", "delete")}, "conflicts": len(conflicts)}


def capacity_usage(state, remote):
    retired, items = len(state["epochs"]), len(remote)
    return {"withdrawals": retired, "withdrawal_limit": MAX_RETIREMENTS,
            "remote_items": items, "remote_limit": MAX_REMOTE_EVENTS,
            "near_limit": retired * 5 >= MAX_RETIREMENTS * 4 or items * 5 >= MAX_REMOTE_EVENTS * 4}


def finish_withdrawal(state, persist):
    pending = state["pending_delete"]
    logical = pending["logical"]
    if state["epochs"].get(logical, 0) != pending["generation"]:
        raise Invalid("withdrawal_generation_mismatch")
    state["epochs"][logical] = pending["generation"] + 1
    state["pending_delete"] = None
    persist(state)


def reconcile_withdrawal(state, remote, persist):
    pending = state["pending_delete"]
    if pending is None:
        return
    item = remote.get(pending["identity"])
    if item is None or item.get("status") == "cancelled":
        finish_withdrawal(state, persist)
    else:
        # The complete fresh observation still contains a live event. Do
        # not retire its ID; ordinary marker/digest/ETag rules decide what
        # remains authorized against the current source.
        state["pending_delete"] = None
        persist(state)


def synchronize(client, calendar, config, desired, *, state, persist, apply=False):
    client.verify_calendar(calendar, config)
    client.verify_private_acl(calendar)
    remote = client.snapshot(calendar)
    if state["pending_delete"] is not None:
        if not apply:
            raise Invalid("withdrawal_recovery_requires_sync")
        reconcile_withdrawal(state, remote, persist)
    operations, conflicts = compute_plan(desired, remote, config.connection, state["epochs"])
    initial = counts(operations, conflicts)
    if not apply:
        return {"mode": "plan", "planned": initial, "remaining": initial,
                "usage": capacity_usage(state, remote)}
    for action, identity, payload, etag in operations:
        if action == "delete":
            logical = remote[identity]["extendedProperties"]["private"]["fgLogical"]
            generation = state["epochs"].get(logical, 0)
            if generation >= 2**31 or (logical not in state["epochs"] and len(state["epochs"]) >= MAX_RETIREMENTS):
                raise Invalid("withdrawal_history_limit")
            state["pending_delete"] = {"logical": logical, "generation": generation,
                                       "identity": identity, "etag": etag}
            persist(state)
        # Recheck the real ACL immediately before each external mutation.
        # This cannot make provider-side ACL changes and event writes atomic.
        client.verify_private_acl(calendar)
        result = client.apply(calendar, action, identity, payload, etag)
        if action == "delete":
            finish_withdrawal(state, persist)
        else:
            actual = owned_payload(result or {}, identity, config.connection)
            if (digest(actual) != payload["extendedProperties"]["private"]["fgDigest"]
                    or result["extendedProperties"] != payload["extendedProperties"]):
                raise Invalid("mutation_readback_mismatch")
    # Read back privacy and the complete target. A surviving retired ID is
    # a visible conflict rather than another delete or a new duplicate.
    client.verify_private_acl(calendar)
    final_remote = client.snapshot(calendar)
    pending, conflicts = compute_plan(desired, final_remote,
                                      config.connection, state["epochs"])
    return {"mode": "sync", "planned": initial, "remaining": counts(pending, conflicts),
            "usage": capacity_usage(state, final_remote)}


def atomic_state(path, value):
    fd, name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_state(path, config):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        mode = os.fstat(handle.fileno()).st_mode
        if mode & 0o077 or not stat.S_ISREG(mode):
            raise Invalid("state_permissions")
        raw = handle.read(MAX_STATE + 1)
        if len(raw) > MAX_STATE:
            raise Invalid("state_limit")
        value = json_object(raw)
    if (set(value) != {"version", "binding", "phase", "calendar", "epochs", "pending_delete"}
            or value["version"] != 2 or value["binding"] != config.binding
            or value["phase"] not in ("provisioning", "ready")
            or (value["phase"] == "ready" and not calendar_id_valid(value["calendar"]))
            or (value["phase"] == "provisioning" and value["calendar"] is not None)):
        raise Invalid("state_binding")
    epochs, pending = value["epochs"], value["pending_delete"]
    if (not isinstance(epochs, dict) or len(epochs) > MAX_RETIREMENTS
            or any(not EVENT_ID.fullmatch(k) or type(v) is not int or not 1 <= v <= 2**31
                   for k, v in epochs.items())):
        raise Invalid("withdrawal_state_invalid")
    if pending is not None:
        if (not isinstance(pending, dict) or set(pending) != {"logical", "generation", "identity", "etag"}
                or not isinstance(pending["logical"], str) or not EVENT_ID.fullmatch(pending["logical"])
                or type(pending["generation"]) is not int
                or pending["generation"] != epochs.get(pending["logical"], 0)
                or pending["identity"] != remote_identity(pending["logical"], pending["generation"])
                or not isinstance(pending["etag"], str)
                or not re.fullmatch(r'"[^"\x00-\x1f\x7f]{1,1024}"', pending["etag"])):
            raise Invalid("withdrawal_state_invalid")
    if value["phase"] == "provisioning" and (epochs or pending is not None):
        raise Invalid("withdrawal_state_invalid")
    return value


def run(config, directory, *, send=transport):
    path = directory / "state.json"
    if not directory.is_dir() or directory.stat().st_mode & 0o077:
        raise Invalid("state_directory_permissions")
    fd = os.open(directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = read_state(path, config)
        if config.mode == "provision" and state is not None:
            raise Invalid("calendar_already_bound_or_provision_unknown")
        if config.mode == "recover_provision" and (state is None or state["phase"] != "provisioning"):
            raise Invalid("no_pending_provision")
        if config.mode in ("plan", "sync") and (state is None or state["phase"] != "ready"):
            raise Invalid("calendar_not_provisioned")
        # No Google call at all when the local source is unauthorized or incomplete.
        desired = source_snapshot(config, send=send)
        client = GoogleClient(oauth_access(config, send=send), send=send)
        if config.mode == "provision":
            # Google generates calendar IDs: never blindly retry an unknown
            # create, even on restart. A separate exact marker readback recovers it.
            state = {"version": 2, "binding": config.binding, "phase": "provisioning", "calendar": None,
                     "epochs": {}, "pending_delete": None}
            atomic_state(path, state)
            value = client.provision(config)
            identity = value.get("id") if isinstance(value, dict) else None
            client.verify_calendar(identity, config)
        elif config.mode == "recover_provision":
            identity = config.recover_calendar_id
            client.verify_calendar(identity, config)
        else:
            return synchronize(client, state["calendar"], config, desired, state=state,
                               persist=lambda value: atomic_state(path, value), apply=config.mode == "sync")
        client.verify_private_acl(identity)
        atomic_state(path, {"version": 2, "binding": config.binding, "phase": "ready", "calendar": identity,
                            "epochs": {}, "pending_delete": None})
        return {"mode": config.mode, "calendar_bound": True, "events_transferred": 0}
    finally:
        os.close(fd)


def enroll(argv):
    """Run only at the consenting owner's trusted desktop; no server callback."""
    parser = argparse.ArgumentParser(description="Local Google OAuth enrollment")
    parser.add_argument("--client-file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--past-days", type=int, default=0)
    parser.add_argument("--future-days", type=int, default=365)
    parser.add_argument("--consent-shared-calendar", action="store_true", required=True)
    args = parser.parse_args(argv)
    if (args.output.exists() or not args.output.is_absolute()
            or args.output.parent.stat().st_mode & 0o077
            or args.client_file.stat().st_mode & 0o077):
        raise Invalid("private_enrollment_paths_required")
    source_login = urlsplit(args.source_url).path.strip("/").split("/")[1]
    password = getpass.getpass("Separate CalDAV device password: ")
    # Reuse Google's supported desktop OAuth implementation (local enrollment
    # only); the unattended runtime does not need this additional dependency.
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(
        str(args.client_file), scopes=list(SCOPES), autogenerate_code_verifier=True)
    credentials = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True,
                                        timeout_seconds=300, access_type="offline",
                                        prompt="consent", include_granted_scopes="false")
    raw = {"mode": "provision", "connection": secrets.token_hex(16),
           "scope": SCOPE, "consent": "shared-calendar-to-google",
           "source_url": args.source_url, "source_login": source_login,
           "source_password": password, "client_id": credentials.client_id,
           "client_secret": credentials.client_secret, "refresh_token": credentials.refresh_token,
           "past_days": args.past_days, "future_days": args.future_days,
           "calendar_privacy_confirmed": False}
    config = Config.load(raw)
    # Check the granted scope through the actual refresh response before
    # persisting the credential. The output must never be shown in a chat.
    oauth_access(config)
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(raw, handle, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    print("Private enrollment file created; no calendar or event created.")
    return 0


def main():
    try:
        if len(sys.argv) > 1:
            if sys.argv[1] == "enroll":
                return enroll(sys.argv[2:])
            raise Invalid("unknown_command")
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "google-calendar.json"
        raw = credentials.read_bytes()
        if len(raw) > 32768:
            raise Invalid("configuration_limit")
        config = Config.load(json_object(raw))
        result = run(config, Path(os.environ["STATE_DIRECTORY"]))
        print(json.dumps(result, sort_keys=True))
        if result.get("usage", {}).get("near_limit"):
            print("Familiengewebe Google: projection capacity >= 80%; plan rotation before limit", file=sys.stderr)
        if result.get("mode") == "sync" and any(result["remaining"].values()):
            return 2
        return 0
    except HttpFailure as exc:
        print("Familiengewebe Google: HTTP " + str(exc.status) + "; no blind retry", file=sys.stderr)
    except Invalid as exc:
        print("Familiengewebe Google: " + str(exc), file=sys.stderr)
    except Exception:
        # Never expose credentials, URLs, response bodies, titles or raw errors.
        print("Familiengewebe Google: local configuration or execution failure", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
