import base64
from email.message import Message
import io
import json
import os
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

    def test_definite_rejections(self):
        for code, msg in ((400,"Ungültige"),(401,"widerrufen"),(404,"nicht verfügbar"),(409,"Konflikt")):
            self.opener.open.side_effect = HTTPError(self.client.url, code, "ignored", {}, io.BytesIO())
            with self.assertRaisesRegex(FamilyError, msg):
                self.client.create_shopping("Test")


if __name__ == "__main__":
    unittest.main()
