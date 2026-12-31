import base64
from email.message import Message
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from uuid import UUID, uuid4

from familiengewebe.family_mcp import FamilyClient, FamilyError, MAX_RESPONSE, load_config

CONFIG = {"origin": "https://family.example.invalid", "login": "device-" + "a"*32,
          "password": "b"*43}


class Response(io.BytesIO):
    def __init__(self, value, *, status=200, mime="application/json", raw=False):
        super().__init__(value if raw else json.dumps(value).encode())
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = mime


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.opener = Mock()
        self.client = FamilyClient(CONFIG, opener=self.opener)

    def test_config_uses_exact_issued_credential_and_private_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"config"
            p.write_text(json.dumps(CONFIG))
            p.chmod(0o600)
            self.assertEqual(load_config(p), CONFIG)
            p.chmod(0o644)
            with self.assertRaises(FamilyError):
                load_config(p)
            p.chmod(0o600)
            link = Path(d)/"link"
            link.symlink_to(p)
            with self.assertRaises(OSError):
                load_config(link)
        for origin in ("http://family.example.invalid", "https://u@family.example.invalid",
                       "https://family.example.invalid/api", "https://family.example.invalid?x=1",
                       "https://family.example.invalid#x", "https://family.example.invalid:99999"):
            with self.assertRaises(FamilyError):
                FamilyClient(dict(CONFIG, origin=origin))
        for login in ("device-"+str(uuid4()), "other", "device-"+"A"*32):
            with self.assertRaises(FamilyError):
                FamilyClient(dict(CONFIG, login=login))
        self.assertEqual(self.client.auth, "Basic "+base64.b64encode(
            (CONFIG["login"]+":"+CONFIG["password"]).encode()).decode())

    def test_day_plan_one_read_and_scope_boundary(self):
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        row = {"id":str(uuid4()), "title":"Synthetic", "due":"2027-01-02",
               "visibility":"private", "owned":True, "revision":1, "done":False,
               "frequency":"none", "due_state":"on_day"}
        plan = {"schema_version":1, "from":"2027-01-02", "to_exclusive":"2027-01-03",
                "display_zone":"Europe/Berlin",
                "events":{"items":[], "truncated":False},
                "tasks":{"items":[row], "truncated":False},
                "shopping":{"items":[], "truncated":False},
                "unoccupied_timed_intervals":[]}
        self.opener.open.return_value = Response(plan)
        self.assertEqual(client.calendar_action("day_plan", from_date="2027-01-02"), plan)
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, CONFIG["origin"]+
                         "/api/v1/calendar-assistant/?days=1&scope=visible&plan=day&from=2027-01-02")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(self.opener.open.call_count, 1)
        with self.assertRaises(FamilyError):
            client.calendar_action("day_plan", q="not a plan")
        with self.assertRaises(FamilyError):
            FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener).calendar_action("day_plan")
        self.opener.open.return_value = Response(plan)
        with self.assertRaises(FamilyError):
            client.calendar_action("day_plan", scope="shared")
        self.opener.open.return_value = Response({**plan, "events":{"items":[], "truncated":True}})
        with self.assertRaises(FamilyError):
            client.calendar_action("day_plan")

    def test_snapshot_fixed_origin_no_model_credentials(self):
        payload = {"schema_version": 1, **{k: {"items": [], "truncated": False}
                    for k in ("events", "tasks", "shopping")}}
        self.opener.open.return_value = Response(payload)
        self.assertEqual(self.client.snapshot(7, "2026-12-05"), payload)
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, CONFIG["origin"]+"/api/v1/assistant/?days=7&from=2026-12-05")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), self.client.auth)
        self.assertEqual(self.opener.open.call_args.kwargs["timeout"], 10)
        for days in (0, 366, True, "7"):
            with self.assertRaises(FamilyError):
                self.client.snapshot(days)
        self.assertEqual(self.opener.open.call_count, 1)

    def test_all_write_tools_and_receipts(self):
        item = str(uuid4())
        payloads = []
        def respond(request, **kw):
            self.assertEqual(request.full_url, CONFIG["origin"]+"/api/v1/assistant/")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertEqual(request.get_header("Authorization"), self.client.auth)
            payload = json.loads(request.data)
            UUID(payload["operation_id"])
            payloads.append(payload)
            receipt = {"schema_version": 1, "operation_id": payload["operation_id"], "item_id": item}
            if payload["action"] == "completion":
                receipt.update(revision=payload["revision"]+1, done=payload["done"])
            return Response(receipt)
        self.opener.open.side_effect = respond
        self.assertEqual(self.client.create_task("Test", "2026-12-06")["item_id"], item)
        self.client.create_shopping("Milch", "2 l")
        self.client.create_event("Termin", "2026-12-06", "2026-12-07")
        self.client.create_event("Besuch", "2026-12-06", "2026-12-06", "14:00", "15:00")
        result = self.client.set_completion("task", item, 1)
        self.assertEqual((result["revision"], result["done"]), (2, True))
        self.client.set_completion("task", item, result["revision"], False)
        self.assertEqual([x["kind"] for x in payloads], ["task","shopping","event","event","task","task"])
        self.assertEqual(payloads[3]["fields"]["zone"], "Europe/Berlin")
        self.assertEqual(len({x["operation_id"] for x in payloads}), 6)
        for rev in (True, "1", 1.0, 0, 2147483647):
            with self.assertRaises(FamilyError):
                self.client.set_completion("task", item, rev)
        with self.assertRaises(FamilyError):
            self.client.set_completion("event", item, 1)
        self.assertEqual(len(payloads), 6)

    def test_uncertain_results_are_not_retried_and_do_not_leak_secrets(self):
        for error in (URLError("credential="+CONFIG["password"]), TimeoutError(),
                      HTTPError(self.client.url, 500, "error", {}, io.BytesIO()),
                      HTTPError(self.client.url, 302, "redirect", {}, io.BytesIO())):
            self.opener.open.side_effect = error
            self.opener.open.reset_mock()
            with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar") as caught:
                self.client.create_task("Test")
            self.assertNotIn(CONFIG["password"], str(caught.exception))
            self.opener.open.assert_called_once()
        self.opener.open.side_effect = None
        for response in (Response({"schema_version": 1, "operation_id": "wrong"}),
                         Response(b"x"*(MAX_RESPONSE+1), raw=True),
                         Response({"schema_version": True}),
                         Response(b"not json", raw=True),
                         Response({}, mime="text/html")):
            self.opener.open.return_value = response
            with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar"):
                self.client.create_task("Test")

    def test_explicit_personal_scope_and_receipt(self):
        with self.assertRaises(FamilyError):
            self.client.snapshot(include_private_events=True)
        with self.assertRaises(FamilyError):
            self.client.create_event("Test", "2027-01-01", "2027-01-02", visibility="private")
        self.opener.open.assert_not_called()
        personal = FamilyClient(dict(CONFIG, scope="personal_assist"), opener=self.opener)
        self.opener.open.return_value = Response({"schema_version": 1, **{
            k: {"items": [], "truncated": False} for k in ("events", "tasks", "shopping")}})
        personal.snapshot(7, "2027-01-01", include_private_events=True)
        self.assertIn("/api/v1/personal-assistant/", self.opener.open.call_args.args[0].full_url)
        self.assertIn("scope=visible", self.opener.open.call_args.args[0].full_url)
        def respond(request, **kw):
            body = json.loads(request.data)
            self.assertEqual(body["action"], "create_private_event")
            return Response({"schema_version": 1, "operation_id": body["operation_id"],
                             "item_id": str(uuid4()), "visibility": "private"})
        self.opener.open.side_effect = respond
        self.assertEqual(personal.create_event("Test", "2027-01-01", "2027-01-02",
                                               visibility="private")["visibility"], "private")

    def test_calendar_scope_and_search_resolution(self):
        calendar = FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener)
        self.assertTrue(calendar.calendar_access)
        self.assertEqual(calendar.url, CONFIG["origin"]+"/api/v1/calendar-assistant/")
        for call in (lambda: calendar.snapshot(), lambda: calendar.create_task("Synthetic"),
                     lambda: self.client.calendar_search(),
                     lambda: self.client.calendar_mutate("remove", item_id=str(uuid4()))):
            with self.assertRaises(FamilyError):
                call()
        self.opener.open.assert_not_called()
        key, other = str(uuid4()), str(uuid4())
        def occurrence(identity, day="2027-01-02"):
            return {"event_id": identity, "title": "Synthetic", "start": day, "revision": 3}
        calls = []
        def respond(request, **kw):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"schema_version": 1, "events": {
                    "items": [occurrence(key), occurrence(key, "2027-01-03")],
                    "truncated": False}})
            body = json.loads(request.data)
            self.assertEqual(body["item_id"], key)
            self.assertEqual(body["revision"], 3)
            self.assertEqual(body["fields"], {"title": "Renamed"})
            return Response({"schema_version": 1, "operation_id": body["operation_id"],
                             "event": {"id": key, "revision": 4, "owned": True,
                                       "removed": False, "all_day": True,
                                       "title": "Renamed", "visibility": "private"}})
        self.opener.open.side_effect = respond
        self.assertEqual(calendar.calendar_action("update", q="Synthetic",
                         from_date="2027-01-02", fields={"title": "Renamed"})["event"]["revision"], 4)
        self.assertEqual([r.get_method() for r in calls], ["GET", "POST"])
        self.assertIn("q=Synthetic", calls[0].full_url)
        self.opener.open.side_effect = None
        for items, truncated in (([occurrence(key), occurrence(other)], False),
                                 ([occurrence(key)], True), ([], False)):
            self.opener.open.reset_mock()
            self.opener.open.return_value = Response({"schema_version": 1, "events": {
                "items": items, "truncated": truncated}})
            result = calendar.calendar_action("remove", q="Synthetic")
            self.assertEqual(result["status"], "selection_required")
            self.assertEqual(result["truncated"], truncated)
            self.opener.open.assert_called_once()
            self.assertEqual(self.opener.open.call_args.args[0].get_method(), "GET")

    def test_calendar_mutation_uncertainty(self):
        calendar = FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener)
        for failure in (URLError("synthetic transport"), TimeoutError()):
            self.opener.open.reset_mock()
            self.opener.open.side_effect = failure
            with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar"):
                calendar.calendar_action("create", fields={"title": "Synthetic", "start": "2027-01-02"},
                                         visibility="private")
            self.opener.open.assert_called_once()
        self.opener.open.side_effect = None
        def wrong_visibility(request, **kw):
            body = json.loads(request.data)
            return Response({"schema_version": 1, "operation_id": body["operation_id"],
                             "event": {"id": str(uuid4()), "revision": 1, "owned": True,
                                       "removed": False, "all_day": True,
                                       "title": "Synthetic", "visibility": "shared"}})
        self.opener.open.side_effect = wrong_visibility
        with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar"):
            calendar.calendar_action("create", fields={"title": "Synthetic", "start": "2027-01-02"},
                                     visibility="private")

    def test_definite_rejections(self):
        for code, msg in ((400,"Ungültige"),(401,"widerrufen"),(404,"nicht verfügbar"),(409,"Konflikt")):
            self.opener.open.side_effect = HTTPError(self.client.url, code, "ignored", {}, io.BytesIO())
            with self.assertRaisesRegex(FamilyError, msg):
                self.client.create_shopping("Test")


    def test_registered_tools_forward_event_binding_and_role(self):
        from unittest.mock import patch
        from familiengewebe.family_mcp import make_server
        tools = {}
        registry = Mock()
        registry.tool.side_effect = lambda **meta: lambda fn: tools.setdefault(fn.__name__, fn)
        client = Mock(calendar_access=True, full_access=True)
        with patch.dict("sys.modules", {"mcp.server.fastmcp": Mock(FastMCP=Mock(return_value=registry)),
                                        "mcp.types": Mock()}):
            make_server(client)
        event = str(uuid4())
        tools["liste_bearbeiten"](kind="task", action="prepare", event_id=event, lead_days=0,
                                  title="Bring", visibility="private", revision=3)
        args = client.list_action.call_args.kwargs
        self.assertEqual((args["event_id"], args["lead_days"], args["fields"], args["revision"]),
                         (event, 0, {"title":"Bring"}, 3))
        tools["liste_lesen"](kind="task", responsibility="mine")
        self.assertEqual(client.list_action.call_args.kwargs["responsibility"], "mine")
        tools["kalender_bearbeiten"](action="create", title="Piano", start="2027-01-04", frequency="weekly",
                                     series_ends="until", repeat_until="2027-02-01", visibility="private")
        self.assertEqual(client.calendar_action.call_args.kwargs["fields"],
                         {"title": "Piano", "start": "2027-01-04", "frequency": "weekly",
                          "series_ends": "until", "repeat_until": "2027-02-01"})

        tools["kalender_bearbeiten"](action="update", item_id=event, location="Musterweg 1", participants="")
        self.assertEqual(client.calendar_action.call_args.kwargs["fields"], {"info": {"location": "Musterweg 1", "participants": ""}})

    def test_event_details_are_verified_by_readback(self):
        from familiengewebe.family_mcp import UncertainWrite
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        key, server = str(uuid4()), {"info": {"location": "Musterweg 1"}}
        def respond(request, **kw):
            body = json.loads(request.data)
            return Response({"schema_version": 1, "operation_id": body["operation_id"],
                             "event": {"id": key, "revision": 2, "owned": True, "removed": False, "all_day": True,
                                       "title": "Synthetic", "visibility": "shared", **server}})
        self.opener.open.side_effect = respond
        fields = {"info": {"location": " Musterweg 1"}}
        self.assertEqual(client.calendar_mutate("update", item_id=key, fields=fields)["event"]["info"], server["info"])
        # An older server that ignores the notes must not look like a success.
        for answer in ({}, {"info": {"location": ""}}):
            server = answer
            with self.assertRaises(UncertainWrite):
                client.calendar_mutate("update", item_id=key, fields=fields)
        self.opener.open.reset_mock()
        for scope, action, info in (("calendar_assist", "update", {"location": "x"}), ("personal_full", "cancel", {"location": "x"}),
                                    ("personal_full", "update", {"reply": "yes"}), ("personal_full", "update", {})):
            with self.assertRaises(FamilyError):
                FamilyClient(dict(CONFIG, scope=scope), opener=self.opener).calendar_mutate(action, item_id=key, fields={"info": info})
        self.opener.open.assert_not_called()

    def test_household_actions_require_current_target_and_verify_result(self):
        from familiengewebe.family_mcp import UncertainWrite
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        key, event = str(uuid4()), str(uuid4())
        row = dict(id=key, title="Test", revision=3, owned=False, visibility="shared",
                   done=False, responsibility="unassigned")
        for kind, action, params in [
                ("task", "claim", {"item_id":key}),
                ("shopping", "claim", {"item_id":key}),
                ("task", "release", {"item_id":key, "revision":1, "event_id":event}),
                ("task", "prepare", {"event_id":event, "revision":1, "lead_days":True,
                                    "visibility":"private", "fields":{"title":"Bad"}}),
                ("task", "get", {"item_id":key, "responsibility":"mine"})]:
            with self.assertRaises(FamilyError):
                client.list_action(kind, action, **params)
        self.opener.open.assert_not_called()
        def respond(request, **kw):
            if request.get_method() == "GET":
                self.assertIn("scope=shared", request.full_url)
                self.assertIn("status=open", request.full_url)
                return Response(dict(schema_version=1, kind="task", items=[row], truncated=False))
            body = json.loads(request.data)
            if body["action"] == "prepare":
                self.assertEqual(body["event_id"], event)
                self.assertEqual(body["fields"], {"lead_days":0, "title":"Test"})
                item = dict(row, owned=True, preparation=True, revision=1)
            else:
                self.assertEqual(body["revision"], 3)
                item = dict(row, revision=4, responsibility="mine")
            return Response(dict(schema_version=1, kind="task", operation_id=body["operation_id"], item=item))
        self.opener.open.side_effect = respond
        self.assertEqual(client.list_action("task", "claim", q="Test")["item"]["responsibility"], "mine")
        with self.assertRaises(UncertainWrite):
            client.list_action("task", "release", item_id=key, revision=3)
        result = client.list_action("task", "prepare", event_id=event, revision=6,
                                    lead_days=0, visibility="shared", fields={"title":"Test"})
        self.assertTrue(result["item"]["preparation"])

    def test_full_scope_list_selection_and_readback(self):
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        calendar = FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener)
        with self.assertRaises(FamilyError):
            calendar.list_search("task")
        self.opener.open.assert_not_called()
        key = str(uuid4())
        row = {"id": key, "title": "Synthetic", "due": None, "revision": 3,
               "owned": True, "done": False, "visibility": "private"}
        calls = []
        def respond(request, **kw):
            calls.append(request)
            if request.get_method() == "GET":
                return Response({"schema_version": 1, "kind": "task", "items": [row], "truncated": False})
            body = json.loads(request.data)
            self.assertEqual(body["item_id"], key)
            self.assertEqual(body["revision"], 3)
            return Response({"schema_version": 1, "kind": "task", "operation_id": body["operation_id"],
                             "item": {**row, "revision": 4, "done": True}})
        self.opener.open.side_effect = respond
        self.assertTrue(client.list_action("task", "completion", q="Synthetic", done=True)["item"]["done"])
        self.assertEqual([r.get_method() for r in calls], ["GET", "POST"])
        self.opener.open.side_effect = None
        for items, truncated in (([row, {**row, "id": str(uuid4())}], False), ([row], True), ([], False)):
            self.opener.open.reset_mock()
            self.opener.open.return_value = Response({"schema_version": 1, "kind": "task",
                                                     "items": items, "truncated": truncated})
            result = client.list_action("task", "remove", q="Synthetic")
            self.assertEqual(result["status"], "selection_required")
            self.opener.open.assert_called_once()
            self.assertEqual(self.opener.open.call_args.args[0].get_method(), "GET")

    def test_full_scope_uncertain_delete_does_not_retry(self):
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        key = str(uuid4())
        self.opener.open.side_effect = TimeoutError()
        with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar"):
            client.list_action("shopping", "remove", item_id=key)
        self.opener.open.assert_called_once()
        self.opener.open.side_effect = None
        self.opener.open.reset_mock()
        self.opener.open.return_value = Response({"schema_version": 1, "kind": "shopping",
                                                  "operation_id": "wrong", "item_id": key, "removed": True})
        with self.assertRaisesRegex(FamilyError, "Schreibergebnis unklar"):
            client.list_action("shopping", "remove", item_id=key)
        self.opener.open.assert_called_once()


    def test_personal_operation_identity_transport_and_receipt_status(self):
        from http.client import IncompleteRead
        from familiengewebe.family_mcp import UncertainWrite
        client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        operation = str(uuid4())
        item = str(uuid4())
        self.opener.open.side_effect = IncompleteRead(b"synthetic partial body")
        with self.assertRaises(UncertainWrite) as caught:
            client.list_action("task", "remove", item_id=item, revision=3, operation_id=operation)
        self.assertEqual(caught.exception.result, {
            "schema_version": 1, "status": "outcome_unknown", "message": str(caught.exception),
            "kind": "task", "action": "remove", "operation_id": operation, "item_id": item, "revision": 3})
        self.assertEqual(json.loads(self.opener.open.call_args.args[0].data)["operation_id"], operation)
        self.opener.open.assert_called_once()
        self.opener.open.side_effect = None
        self.opener.open.reset_mock()
        self.opener.open.return_value = Response({"schema_version": 1, "kind": "task",
                                                 "operation_id": operation, "status": "committed", "item_id": item})
        result = client.list_action("task", "operation", operation_id=operation)
        self.assertEqual(result["status"], "committed")
        self.assertEqual(self.opener.open.call_args.args[0].get_method(), "GET")
        for action in (lambda: client.list_action("task", "operation", operation_id="bad"),
                       lambda: client.list_action("task", "remove", q="Test", operation_id=operation),
                       lambda: client.calendar_action("search", operation_id=operation),
                       lambda: client.calendar_action("operation", q="Test", operation_id=operation)):
            with self.assertRaises(FamilyError):
                action()
        self.opener.open.assert_called_once()
        self.opener.open.return_value = Response({"schema_version": 1, "kind": "task",
                                                 "operation_id": str(uuid4()), "status": "not_observed"})
        with self.assertRaisesRegex(FamilyError, "Inkompatibler Operationsstatus"):
            client.operation_status("task", operation)


    def test_occurrence_edit_and_reset_bind_original_anchor(self):
        from familiengewebe.family_mcp import UncertainWrite
        client = FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener)
        key, operation = str(uuid4()), str(uuid4())
        anchor = "2027-01-03"
        self.opener.open.side_effect = TimeoutError()
        with self.assertRaises(UncertainWrite) as caught:
            client.calendar_action("edit_occurrence", item_id=key, revision=3,
                                   occurrence_date=anchor, fields={"start": "2027-02-01"},
                                   operation_id=operation)
        payload = json.loads(self.opener.open.call_args.args[0].data)
        self.assertEqual(payload, {"kind": "event", "action": "edit_occurrence",
                                   "operation_id": operation, "item_id": key, "revision": 3,
                                   "occurrence_date": anchor, "fields": {"start": "2027-02-01"}})
        self.assertEqual(caught.exception.result["occurrence_date"], anchor)
        self.opener.open.assert_called_once()
        for fields in ({"visibility": "shared"}, {"frequency": "weekly"}, {"series_ends": "never"},
                       {"repeat_until": "2027-03-01"}, {}):
            with self.assertRaises(FamilyError):
                client.calendar_action("edit_occurrence", item_id=key,
                                       occurrence_date=anchor, fields=fields)
        self.opener.open.assert_called_once()
        self.opener.open.side_effect = None
        self.opener.open.reset_mock()
        def reset(request, **kw):
            body = json.loads(request.data)
            self.assertEqual((body["action"], body["occurrence_date"]), ("reset_occurrence", anchor))
            return Response({"schema_version": 1, "operation_id": body["operation_id"],
                             "event": {"id": key, "revision": 5, "owned": True, "removed": False,
                                       "all_day": True, "title": "Synthetic", "visibility": "private",
                                       "occurrence_overrides": {}}})
        self.opener.open.side_effect = reset
        self.assertEqual(client.calendar_action("reset_occurrence", item_id=key,
                                                occurrence_date=anchor)["event"]["occurrence_overrides"], {})
        self.opener.open.assert_called_once()


    def test_v9_full_style_write_verifies_exact_fields_and_never_blindly_retries(self):
        from familiengewebe.family_mcp import UncertainWrite
        client=FamilyClient(dict(CONFIG,scope="personal_full"),opener=self.opener)
        key=str(uuid4())
        def response(request,**kw):
            body=json.loads(request.data)
            self.assertEqual(request.get_header("X-familiengewebe-appearance"),"1")
            self.assertEqual(body["fields"],{"color":"#aabbcc","important":True,"warning_minutes":90})
            return Response({"schema_version":1,"kind":"task","operation_id":body["operation_id"],
                "item":{"id":key,"title":"Synthetic","visibility":"private","revision":2,"owned":True,
                        "done":False,"appearance":{"configured_color":"#AABBCC","important":True,
                        "configured_warning_minutes":90}}})
        self.opener.open.side_effect=response
        fields={"color":"#aabbcc","important":True,"warning_minutes":90}
        result=client.list_action("task","update",item_id=key,revision=1,fields=fields)
        self.assertEqual(result["item"]["appearance"]["configured_color"],"#AABBCC")
        for bad in ({"important":1},{"color":"url(x)"},{"warning_minutes":True}):
            with self.assertRaises(FamilyError):
                client.list_action("task","update",item_id=key,revision=1,fields=bad)
        self.opener.open.assert_called_once()
        def missing(request,**kw):
            body=json.loads(request.data)
            return Response({"schema_version":1,"kind":"task","operation_id":body["operation_id"],
                "item":{"id":key,"title":"Synthetic","visibility":"private","revision":2,"owned":True,"done":False}})
        self.opener.open.reset_mock();self.opener.open.side_effect=missing
        with self.assertRaises(UncertainWrite) as caught:
            client.list_action("task","update",item_id=key,revision=1,fields=fields)
        self.assertEqual(caught.exception.result["status"],"outcome_unknown")
        self.opener.open.assert_called_once()

    def test_v9_narrow_calendar_cannot_write_appearance(self):
        client=FamilyClient(dict(CONFIG,scope="calendar_assist"),opener=self.opener)
        with self.assertRaises(FamilyError):
            client.calendar_action("create",visibility="private",
                fields={"title":"Synthetic","start":"2027-01-02","important":True})
        self.opener.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
