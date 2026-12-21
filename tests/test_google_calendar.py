"""Synthetic contract tests: no Google requests and no real family data."""
import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from familiengewebe import google_calendar as g
from familiengewebe.planner.ical_export import serialize_calendar


CONNECTION = "a" * 32
LOGIN = "device-" + "b" * 32
CALENDAR = "synthetic@group.calendar.google.com"
DAY = date(2026, 12, 13)
UID = "12345678-1234-1234-1234-123456789abc"
CONFIG = {
    "mode": "plan", "connection": CONNECTION, "scope": g.SCOPE,
    "source_url": "https://family.example.invalid/dav/" + LOGIN + "/shared/",
    "source_login": LOGIN, "source_password": "x" * 43,
    "client_id": "test-client", "client_secret": "test-secret", "refresh_token": "test-token",
    "past_days": 0, "future_days": 365, "consent": "shared-calendar-to-google",
    "calendar_privacy_confirmed": False,
}


def config(**kwargs):
    return g.Config.load({**CONFIG, **kwargs})


def occurrence(identity=UID, title="Synthetischer Termin", visibility="shared",
               start=DAY, end=date(2026, 12, 14), start_at=None, end_at=None):
    return SimpleNamespace(id=identity, title=title, visibility=visibility, revision=3,
                           all_day=start_at is None, start=start, end=end,
                           start_at=start_at, end_at=end_at)


def snapshot(*events):
    root = ET.Element(g.DAV + "multistatus")
    for event in events:
        response = ET.SubElement(root, g.DAV + "response")
        ET.SubElement(response, g.DAV + "href").text = (
            "/dav/" + LOGIN + "/shared/" + g.sha(event.id) + ".ics")
        propstat = ET.SubElement(response, g.DAV + "propstat")
        prop = ET.SubElement(propstat, g.DAV + "prop")
        ET.SubElement(prop, g.DAV + "getetag").text = '"synthetic"'
        ET.SubElement(prop, g.CALDAV + "calendar-data").text = serialize_calendar([event]).decode()
        ET.SubElement(propstat, g.DAV + "status").text = "HTTP/1.1 200 OK"
    return ET.tostring(root, encoding="utf-8")


class FakeClient:
    def __init__(self, events=None):
        self.events = copy.deepcopy(events or {})
        self.calls = []
        self.reads = 0
        self.private_acl = True
        self.keep_tombstones = False

    def verify_calendar(self, identity, conf):
        if identity != CALENDAR or conf.connection != CONNECTION:
            raise g.Invalid("binding")

    def verify_private_acl(self, identity):
        if identity != CALENDAR or not self.private_acl:
            raise g.Invalid("calendar_acl_not_owner_only")

    def snapshot(self, identity):
        self.reads += 1
        return copy.deepcopy(self.events)

    def apply(self, calendar, action, identity, payload, etag):
        self.calls.append((action, identity, etag))
        if action == "insert":
            if identity in self.events:
                raise g.HttpFailure(409)
        else:
            if self.events[identity]["etag"] != etag:
                raise g.HttpFailure(412)
        if action == "delete":
            if self.keep_tombstones:
                self.events[identity] = {"id": identity, "status": "cancelled"}
            else:
                del self.events[identity]
            return None
        self.events[identity] = {**copy.deepcopy(payload), "id": identity,
                                 "status": "confirmed", "etag": '"v%d"' % len(self.calls)}
        return copy.deepcopy(self.events[identity])


class SourceTests(unittest.TestCase):
    def test_exact_existing_serializer_all_day_and_moved_series(self):
        moved = occurrence(UID + ":2026-12-10", title="Änderung, mit; Sonderzeichen \\",
                           start=DAY, end=DAY,
                           start_at=datetime(2026, 12, 13, 8, 15, tzinfo=timezone.utc),
                           end_at=datetime(2026, 12, 13, 9, 15, tzinfo=timezone.utc))
        desired = g.parse_snapshot(snapshot(occurrence(), moved), config(), DAY)
        self.assertEqual(len(desired), 2)
        timed = desired["fg" + g.sha(CONNECTION + "\0" + moved.id + "@familiengewebe.invalid")]
        self.assertEqual(timed["summary"], moved.title)
        self.assertEqual(timed["start"], {"dateTime": "2026-12-13T08:15:00Z"})
        all_day = next(v for v in desired.values() if "date" in v["start"])
        self.assertEqual(all_day["end"], {"date": "2026-12-14"})
        self.assertEqual(all_day["visibility"], "private")
        self.assertFalse(all_day["reminders"]["useDefault"])

    def test_open_end_without_dtend_is_a_point_in_time(self):
        start = datetime(2026, 12, 13, 13, 30, tzinfo=timezone.utc)
        open_end = occurrence(start=DAY, end=DAY, start_at=start, end_at=start)
        open_end.open_end = True
        raw = snapshot(open_end)
        self.assertNotIn(b"DTEND", raw)
        (value,) = g.parse_snapshot(raw, config(), DAY).values()
        self.assertEqual(value["start"], value["end"])
        self.assertTrue(value["summary"].endswith(" (Ende offen)"))

    def test_private_or_partial_source_aborts_entire_snapshot(self):
        for raw in (snapshot(occurrence(), occurrence(UID + ":2026-12-14", visibility="private")),
                    snapshot(occurrence()).replace(b"200 OK", b"404 Not Found"),
                    snapshot(occurrence()).replace(g.sha(UID).encode(), b"0" * 64),
                    snapshot(occurrence(), occurrence()),
                    b"<!DOCTYPE x [<!ENTITY z 'unsafe'>]><x/>",
                    "<!DOCTYPE x [<!ENTITY z 'unsafe'>]><x/>".encode("utf-16"),
                    b"<html>login</html>"):
            with self.subTest(raw_length=len(raw)), self.assertRaises(g.Invalid):
                g.parse_snapshot(raw, config(), DAY)

    def test_window_exclusive_end_and_empty(self):
        yesterday = occurrence(start=date(2026, 12, 12), end=DAY)
        self.assertEqual(g.parse_snapshot(snapshot(yesterday), config(), DAY), {})
        self.assertEqual(g.parse_snapshot(snapshot(), config(), DAY), {})
        ongoing = occurrence(start=date(2026, 12, 12), end=date(2026, 12, 14))
        self.assertEqual(len(g.parse_snapshot(snapshot(ongoing), config(), DAY)), 1)

    def test_config_strict_scopes_no_redirect_or_foreign_source(self):
        for delta in ({"scope": "https://www.googleapis.com/auth/calendar"},
                      {"consent": "automatic"},
                      {"source_url": CONFIG["source_url"].replace("https:", "http:")},
                      {"source_url": CONFIG["source_url"] + "?secret=1"},
                      {"source_url": CONFIG["source_url"].replace("/shared/", "/private/")},
                      {"source_url": CONFIG["source_url"].replace(LOGIN, "device-" + "c" * 32)},
                      {"past_days": True}, {"future_days": 100000}, {"mode": "sync"}):
            with self.subTest(delta=delta), self.assertRaises(g.Invalid):
                config(**delta)

    def test_explicit_private_calendar_confirmation(self):
        self.assertEqual(config(mode="sync", calendar_privacy_confirmed=True).mode, "sync")
        with self.assertRaises(g.Invalid):
            config(mode="sync", calendar_privacy_confirmed=False)
        self.assertNotIn(CONFIG["source_password"], repr(config()))

    def test_source_auth_failure_precedes_google(self):
        calls = []
        def send(method, url, **kwargs):
            calls.append((method, url))
            raise g.HttpFailure(401)
        with tempfile.TemporaryDirectory() as name:
            with self.assertRaises(g.HttpFailure):
                g.run(config(mode="provision"), Path(name), send=send)
        self.assertEqual(calls, [("REPORT", CONFIG["source_url"])])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.config = config()
        self.desired = g.parse_snapshot(snapshot(occurrence()), self.config, DAY)
        self.identity = next(iter(self.desired))
        self.client = FakeClient()
        self.state = {"epochs": {}, "pending_delete": None}
        self.saved = []

    def sync(self, desired=None, apply=True):
        return g.synchronize(self.client, CALENDAR, self.config,
                             self.desired if desired is None else desired, state=self.state,
                             persist=lambda value: self.saved.append(copy.deepcopy(value)), apply=apply)

    def test_plan_no_effect_idempotent_insert_patch_delete(self):
        preview = self.sync(apply=False)
        self.assertEqual(preview["planned"]["insert"], 1)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.sync()["remaining"], {"insert": 0, "patch": 0, "delete": 0, "conflicts": 0})
        self.assertEqual(self.client.reads, 3)
        self.sync()
        self.assertEqual(len(self.client.calls), 1)
        changed = copy.deepcopy(self.desired)
        changed[self.identity]["summary"] = "Verschoben"
        self.sync(changed)
        self.assertEqual(self.client.calls[-1], ("patch", self.identity, '"v1"'))
        self.sync({})
        self.assertEqual(self.client.calls[-1], ("delete", self.identity, '"v2"'))
        self.assertEqual(self.client.events, {})

    def test_own_withdrawal_then_reshare_with_only_google_id_tombstone(self):
        self.client.keep_tombstones = True
        self.sync()
        self.sync({})
        self.assertEqual(self.state["epochs"], {self.identity: 1})
        self.assertEqual(self.client.events[self.identity], {"id": self.identity, "status": "cancelled"})
        self.assertFalse(any(self.sync()["remaining"].values()))
        new_id = g.remote_identity(self.identity, 1)
        self.assertEqual(self.client.calls[-1][:2], ("insert", new_id))
        self.assertNotEqual(new_id, self.identity)
        self.assertEqual(self.client.events[new_id]["extendedProperties"]["private"]["fgLogical"], self.identity)
        self.sync()
        self.assertEqual(len(self.client.calls), 3)
        changed = copy.deepcopy(self.desired)
        changed[self.identity]["summary"] = "Updated after re-share"
        self.sync(changed)
        self.assertEqual(self.client.calls[-1][:2], ("patch", new_id))
        self.sync({})
        self.assertEqual(self.state["epochs"][self.identity], 2)
        self.sync()
        self.assertEqual(self.client.calls[-1][:2], ("insert", g.remote_identity(self.identity, 2)))

    def test_lost_delete_response_recovered_before_reshare(self):
        self.client.keep_tombstones = True
        self.sync()
        original = self.client.apply
        def uncertain(*args):
            original(*args)
            raise g.Invalid("transport_unknown")
        self.client.apply = uncertain
        with self.assertRaises(g.Invalid):
            self.sync({})
        self.assertEqual(self.state["pending_delete"]["identity"], self.identity)
        self.assertEqual(self.saved[-1]["pending_delete"]["identity"], self.identity)
        self.client.apply = original
        # A new source snapshot now contains the explicitly re-shared event.
        self.assertFalse(any(self.sync()["remaining"].values()))
        self.assertIsNone(self.state["pending_delete"])
        self.assertEqual(self.state["epochs"][self.identity], 1)
        self.assertEqual(len(self.client.calls), 3)

    def test_manual_cancellation_not_own_withdrawal(self):
        self.sync()
        self.client.events[self.identity] = {"id": self.identity, "status": "cancelled"}
        self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(self.state["epochs"], {})
        self.assertEqual(len(self.client.calls), 1)

    def test_stale_retirement_state_cannot_insert_duplicate(self):
        self.sync()
        self.sync({})
        self.sync()
        self.state["epochs"] = {}
        self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 3)

    def test_stale_retirement_with_edited_remote_cannot_insert_duplicate(self):
        self.sync()
        self.sync({})
        self.sync()
        new_id = g.remote_identity(self.identity, 1)
        self.client.events[new_id]["summary"] = "Google edit"
        self.state["epochs"] = {}
        self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 3)

    def test_acl_denial_prevents_any_mutation(self):
        self.client.private_acl = False
        with self.assertRaises(g.Invalid):
            self.sync()
        self.assertEqual(self.client.calls, [])

    def test_capacity_warning_before_hard_limit_without_event_data(self):
        self.sync()
        with patch.object(g, "MAX_RETIREMENTS", 5), patch.object(g, "MAX_REMOTE_EVENTS", 5):
            self.state["epochs"] = {("fg" + format(n, "064x")): 1 for n in range(4)}
            self.client.events.update({str(n): {"id": str(n)} for n in range(3)})
            usage = self.sync(apply=False)["usage"]
            self.assertEqual(usage, {"withdrawals": 4, "withdrawal_limit": 5,
                                    "remote_items": 4, "remote_limit": 5, "near_limit": True})
            self.assertNotIn(self.identity, json.dumps(usage))
        self.assertFalse(self.sync(apply=False)["usage"]["near_limit"])

    def test_manual_edit_or_foreign_collision_never_overwritten(self):
        self.sync()
        self.client.events[self.identity]["summary"] = "Extern geändert"
        self.client.events[self.identity]["etag"] = '"external"'
        self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(self.sync({})["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 1)
        self.client.events[self.identity] = {"id": self.identity, "etag": '"foreign"'}
        self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 1)

    def test_marker_removed_after_source_withdrawal_is_visible_conflict(self):
        self.sync()
        del self.client.events[self.identity]["extendedProperties"]
        self.assertEqual(self.sync({})["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 1)

    def test_unrelated_google_event_preserved(self):
        self.client.events["other"] = {"id": "other", "summary": "Nicht verwaltet"}
        self.sync()
        self.sync({})
        self.assertEqual(set(self.client.events), {"other"})

    def test_foreign_metadata_and_cancelled_tombstone_conflicts(self):
        self.sync()
        original = copy.deepcopy(self.client.events[self.identity])
        for extra in ({"location": "external"}, {"attendees": [{"email": "example.invalid"}]},
                      {"reminders": {"useDefault": True}}, {"visibility": "public"},
                      {"status": "cancelled"}, {"colorId": "1"}):
            self.client.events[self.identity] = {**original, **extra}
            self.assertEqual(self.sync()["remaining"]["conflicts"], 1)
        self.assertEqual(len(self.client.calls), 1)

    def test_concurrent_google_edit_blocks_cas_without_overwrite(self):
        self.sync()
        changed = copy.deepcopy(self.desired)
        changed[self.identity]["summary"] = "Eigene Änderung"
        original = self.client.apply
        def competing(*args):
            self.client.events[self.identity]["summary"] = "Externe Änderung"
            self.client.events[self.identity]["etag"] = '"competing"'
            return original(*args)
        self.client.apply = competing
        with self.assertRaises(g.HttpFailure) as error:
            self.sync(changed)
        self.assertEqual(error.exception.status, 412)
        self.assertEqual(self.client.events[self.identity]["summary"], "Externe Änderung")
        self.client.apply = original
        self.assertEqual(self.sync(changed)["remaining"]["conflicts"], 1)

    def test_lost_response_reconciled_without_second_insert(self):
        original = self.client.apply
        def uncertain(*args):
            original(*args)
            raise g.Invalid("transport_unknown")
        self.client.apply = uncertain
        with self.assertRaises(g.Invalid):
            self.sync()
        self.client.apply = original
        self.assertFalse(any(self.sync()["remaining"].values()))
        self.assertEqual(len(self.client.calls), 1)

    def test_offset_equivalent_remote_time(self):
        self.desired = g.parse_snapshot(snapshot(occurrence(start=DAY, end=DAY,
            start_at=datetime(2026, 12, 13, 8, tzinfo=timezone.utc),
            end_at=datetime(2026, 12, 13, 9, tzinfo=timezone.utc))), self.config, DAY)
        identity = next(iter(self.desired))
        self.sync()
        self.client.events[identity]["start"] = {"dateTime": "2026-12-13T09:00:00+01:00", "timeZone": "Europe/Berlin"}
        self.client.events[identity]["end"] = {"dateTime": "2026-12-13T10:00:00+01:00"}
        self.assertFalse(any(self.sync()["remaining"].values()))
        self.assertEqual(len(self.client.calls), 1)


class ProtocolTests(unittest.TestCase):
    def test_token_scope_is_actual_and_exact(self):
        for scope in ("", g.WRITE_SCOPE, g.SCOPE + " https://www.googleapis.com/auth/calendar", g.SCOPE, " ".join(reversed(g.SCOPES))):
            def send(*args, **kwargs):
                return json.dumps({"scope": scope, "token_type": "Bearer", "access_token": "token"}).encode()
            if set(scope.split()) == set(g.SCOPES):
                self.assertEqual(g.oauth_access(config(), send=send), "token")
            else:
                with self.assertRaises(g.Invalid):
                    g.oauth_access(config(), send=send)

    def test_bearer_token_rfc6750_syntax_and_header_safety(self):
        for token in ("example/abc+def==", "ya29.synthetic_token-._~",
                      "a=b", "\r\nInjected: value", "", "a" * 8193):
            def send(*args, **kwargs):
                return json.dumps({"scope": g.SCOPE, "token_type": "Bearer", "access_token": token}).encode()
            if token in ("example/abc+def==", "ya29.synthetic_token-._~"):
                self.assertEqual(g.oauth_access(config(), send=send), token)
            else:
                with self.assertRaises(g.Invalid):
                    g.oauth_access(config(), send=send)

    def test_acl_exact_owner_only_and_all_pages(self):
        owner = {"scope": {"type": "user", "value": "owner@example.invalid"}, "role": "owner"}
        for forbidden in (
                {"scope": {"type": "default"}, "role": "freeBusyReader"},
                {"scope": {"type": "domain", "value": "example.invalid"}, "role": "reader"},
                {"scope": {"type": "user", "value": "other@example.invalid"}, "role": "writer"},
                {"scope": {"type": "group", "value": "group@example.invalid"}, "role": "reader"},
                owner):
            calls = []
            def send(method, url, **kwargs):
                calls.append((method, url))
                body = {"kind": "calendar#acl", "items": [forbidden]} if "pageToken" in url else {
                    "kind": "calendar#acl", "items": [owner], "nextPageToken": "next"}
                return json.dumps(body).encode()
            with self.assertRaises(g.Invalid):
                g.GoogleClient("token", send=send).verify_private_acl(CALENDAR)
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(m == "GET" and "/acl?" in url for m, url in calls))
        def allowed(*args, **kwargs):
            return json.dumps({"kind": "calendar#acl", "items": [owner]}).encode()
        g.GoogleClient("token", send=allowed).verify_private_acl(CALENDAR)

    def test_google_if_match_no_invitation_and_pagination(self):
        calls = []
        def send(method, url, **kwargs):
            calls.append((method, url, kwargs))
            if method == "DELETE":
                return b""
            if "pageToken" in url:
                return b'{"accessRole":"owner","items":[{"id":"second"}]}'
            if method == "GET":
                return b'{"accessRole":"owner","items":[{"id":"first"}],"nextPageToken":"next"}'
            return b'{}'
        client = g.GoogleClient("token", send=send)
        self.assertEqual(set(client.snapshot(CALENDAR)), {"first", "second"})
        client.apply(CALENDAR, "patch", "first", {"summary": "synthetic",
            "start": {"date": "2026-12-13"}, "end": {"date": "2026-12-14"}}, '"old"')
        client.apply(CALENDAR, "delete", "first", None, '"new"')
        self.assertEqual(calls[-2][2]["headers"]["If-Match"], '"old"')
        self.assertEqual(calls[-1][2]["headers"]["If-Match"], '"new"')
        self.assertIn("sendUpdates=none", calls[-1][1])
        self.assertTrue(all(c[1].startswith(g.GOOGLE + "/") for c in calls))

    def test_patch_nested_merge_converts_both_time_representations(self):
        points = {"start": {"date": "2026-12-13"},
                  "end": {"date": "2026-12-14"}}
        calls = []
        def send(method, url, **kwargs):
            self.assertEqual(method, "PATCH")
            self.assertEqual(kwargs["headers"]["If-Match"], '"bound"')
            body = json.loads(kwargs["body"])
            calls.append(body)
            for field in ("start", "end"):
                # Model Google's documented nested merge/null removal.
                for key, value in body[field].items():
                    if value is None:
                        points[field].pop(key, None)
                    else:
                        points[field][key] = value
                self.assertEqual(len({"date", "dateTime"} & points[field].keys()), 1)
            return json.dumps(points).encode()
        client = g.GoogleClient("token", send=send)
        timed = {"start": {"dateTime": "2026-12-13T08:00:00Z"},
                 "end": {"dateTime": "2026-12-13T09:00:00Z"}}
        allday = {"start": {"date": "2026-12-13"}, "end": {"date": "2026-12-14"}}
        self.assertEqual(client.apply(CALENDAR, "patch", "first", timed, '"bound"'), timed)
        self.assertEqual(client.apply(CALENDAR, "patch", "first", allday, '"bound"'), allday)
        self.assertIsNone(calls[0]["start"]["date"])
        self.assertIsNone(calls[1]["end"]["dateTime"])
        self.assertIsNone(calls[1]["end"]["timeZone"])
        self.assertNotIn("date", timed["start"])
        self.assertNotIn("dateTime", allday["end"])

    def test_no_blind_calendar_provision_retry_and_exact_recovery(self):
        calls = []
        conf = config(mode="provision")
        def send(method, url, **kwargs):
            calls.append((method, url))
            if method == "REPORT":
                return snapshot()
            if url == g.TOKEN:
                return json.dumps({"scope": g.SCOPE, "token_type": "Bearer", "access_token": "token"}).encode()
            if method == "POST":
                raise g.Invalid("transport_unknown")
            if "/acl?" in url:
                return json.dumps({"kind": "calendar#acl", "items": [
                    {"scope": {"type": "user", "value": "owner@example.invalid"}, "role": "owner"}]}).encode()
            return json.dumps({"id": CALENDAR, "description": conf.marker}).encode()
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            with self.assertRaises(g.Invalid):
                g.run(conf, directory, send=send)
            self.assertEqual(g.read_state(directory / "state.json", conf)["phase"], "provisioning")
            previous = len(calls)
            with self.assertRaises(g.Invalid):
                g.run(conf, directory, send=send)
            self.assertEqual(len(calls), previous)
            result = g.run(config(mode="recover_provision", recover_calendar_id=CALENDAR), directory, send=send)
            self.assertEqual(result["events_transferred"], 0)
            self.assertEqual(g.read_state(directory / "state.json", conf)["calendar"], CALENDAR)
            self.assertEqual(sum(m == "POST" and url.startswith(g.GOOGLE) for m, url in calls), 1)

    def test_no_automatic_provision_and_binding_mismatch(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            def unexpected(*args, **kwargs):
                self.fail("unexpected network operation")
            with self.assertRaises(g.Invalid):
                g.run(config(), directory, send=unexpected)
            g.atomic_state(directory / "state.json", {"version": 2, "binding": "x", "phase": "ready", "calendar": CALENDAR, "epochs": {}, "pending_delete": None})
            with self.assertRaises(g.Invalid):
                g.run(config(), directory, send=unexpected)


def dav_probe():
    """Actual Django/Radicale WSGI REPORT, isolated DB, synthetic Google."""
    import io
    import os
    from wsgiref.util import setup_testing_defaults
    if os.environ.get("DJANGO_SETTINGS_MODULE"):
        raise RuntimeError("fresh isolated probe process required")
    with tempfile.TemporaryDirectory(prefix="family-google-dav-") as directory:
        os.environ.update(DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings",
                          FAMILIENGEWEBE_LOCAL_DEMO="1",
                          FAMILIENGEWEBE_PLANNER_DB=str(Path(directory) / "probe.sqlite3"))
        import django
        django.setup()
        from django.core.management import call_command
        from django.contrib.auth import get_user_model
        from django.db import connections
        from familiengewebe.planner.models import Household, Membership, Event
        from familiengewebe.planner.calendar_devices import issue_device, revoke_device
        from familiengewebe.planner.wsgi import application
        call_command("migrate", verbosity=0)
        U = get_user_model()
        a = U.objects.create_user(username="synthetic-google")
        b = U.objects.create_user(username="synthetic-foreign")
        member = Membership.objects.create(user=a, household=Household.objects.create(name="Synthetic A"))
        foreign = Membership.objects.create(user=b, household=Household.objects.create(name="Synthetic B"))
        shared = Event.objects.create(owner=member, title="Synthetic shared",
                                      visibility="shared", start=DAY, end=date(2026, 12, 14))
        Event.objects.create(owner=member, title="Synthetic private never export",
                             visibility="private", start=DAY, end=date(2026, 12, 14))
        Event.objects.create(owner=foreign, title="Synthetic foreign never export",
                             visibility="shared", start=DAY, end=date(2026, 12, 14))
        login, password = issue_device(a, member.pk, "Synthetic Google")
        conf = config(source_login=login, source_password=password,
                      source_url="https://family.example.invalid/dav/" + login + "/shared/")
        def wsgi_send(method, url, *, headers, body, expected):
            assert url == conf.source_url and method == "REPORT"
            environ = {}
            setup_testing_defaults(environ)
            environ.update(REQUEST_METHOD=method,
                           PATH_INFO="/dav/" + login + "/shared/",
                           SERVER_NAME="127.0.0.1", SERVER_PORT="443",
                           HTTP_HOST="127.0.0.1", HTTP_DEPTH=headers["Depth"],
                           HTTP_AUTHORIZATION=headers["Authorization"],
                           CONTENT_TYPE=headers["Content-Type"],
                           CONTENT_LENGTH=str(len(body)))
            environ["wsgi.url_scheme"] = "https"
            environ["wsgi.input"] = io.BytesIO(body)
            state = {}
            def start_response(status, headers, exc_info=None):
                state["status"] = int(status.split()[0])
            result = application(environ, start_response)
            try:
                raw = b"".join(result)
            finally:
                if hasattr(result, "close"):
                    result.close()
            if state["status"] not in expected:
                raise g.HttpFailure(state["status"])
            return raw
        try:
            desired = g.source_snapshot(conf, send=wsgi_send, today=DAY)
            assert len(desired) == 1
            assert next(iter(desired.values()))["summary"] == "Synthetic shared"
            client = FakeClient()
            state = {"epochs": {}, "pending_delete": None}
            result = g.synchronize(client, CALENDAR, conf, desired, state=state, persist=lambda value: None, apply=True)
            assert not any(result["remaining"].values()) and len(client.events) == 1
            shared.visibility = "private"
            shared.revision += 1
            shared.save(update_fields=["visibility", "revision"])
            desired = g.source_snapshot(conf, send=wsgi_send, today=DAY)
            assert not desired
            result = g.synchronize(client, CALENDAR, conf, desired, state=state, persist=lambda value: None, apply=True)
            assert not any(result["remaining"].values()) and not client.events
            revoke_device(a, login)
            try:
                g.source_snapshot(conf, send=wsgi_send, today=DAY)
            except g.HttpFailure as error:
                assert error.status in (401, 403, 404)
            else:
                raise AssertionError("revoked source accepted")
            print("PASS actual WSGI CalDAV REPORT: shared projection, private/foreign exclusion, withdrawal, revocation; synthetic Google only")
        finally:
            connections.close_all()


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--dav-probe"]:
        dav_probe()
    else:
        unittest.main()
