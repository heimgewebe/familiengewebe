import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from familiengewebe.server import create_server, validate_tokens
from familiengewebe.nabu_client import FamilyClient

TOKENS = {"demo-a": "A" * 40, "demo-b": "B" * 40}

class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "family.sqlite3"
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.server = create_server(self.path, TOKENS, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.client = FamilyClient(TOKENS["demo-a"], self.port)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self, path, data=None, token=TOKENS["demo-a"], headers=None):
        h = {"Content-Type": "application/json"}
        if token is not None:
            h["Authorization"] = "Bearer " + token
        h.update(headers or {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}" + path,
            data=None if data is None else json.dumps(data).encode(), headers=h)
        try:
            with urllib.request.urlopen(req, timeout=3) as res:
                return res.status, json.load(res)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_shared_contract_and_restart(self):
        item = self.client.add_item("shopping", "Milch")
        self.assertEqual(item["created_by"], "demo-a")
        other = FamilyClient(TOKENS["demo-b"], self.port)
        self.assertEqual(other.list_items(), [item])
        self.assertTrue(other.complete_item(item["id"])["done"])
        self.stop()
        self.start()
        self.assertTrue(self.client.list_items()[0]["done"])
        self.assertEqual(self.request(f"/api/items/{item['id']}/completion", {"done": False})[0], 200)
        self.assertFalse(self.client.list_items()[0]["done"])

    def test_unauthenticated_and_wrong_origin(self):
        self.assertEqual(self.request("/api/items", token=None)[0], 401)
        self.assertEqual(self.request("/api/items", token="Z"*40)[0], 401)
        self.assertEqual(self.request("/api/items", {"kind":"task","title":"no"}, token=None)[0], 401)
        self.assertEqual(self.request("/api/items", headers={"Origin":"http://evil.invalid"})[0], 403)
        self.assertEqual(self.request("/api/items", headers={"Host":"evil.invalid"})[0], 403)
        self.assertEqual(self.client.list_items(), [])

    def test_validation_and_calendar(self):
        for data in [{"kind":"event","title":"Termin"}, {"kind":"task","title":" "},
                     {"kind":"event","title":"Termin","date":"2026-02-30"},
                     {"kind":"task","title":"x","created_by":"demo-b"},
                     {"kind":"task","title":"x","done":True}, []]:
            self.assertEqual(self.request("/api/items", data)[0], 400)
        event = self.client.add_item("event", "Ausflug", "2026-12-05")
        self.assertEqual(self.request(f"/api/items/{event['id']}/completion", {"done":True})[0], 409)
        self.assertEqual(self.request("/api/items/00000000-0000-0000-0000-000000000000/completion", {"done":True})[0], 404)
        self.assertEqual(len(self.client.list_items()), 1)

    def test_assets_and_private_database(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=3) as response:
            self.assertIn(b"Familiengewebe", response.read())
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_bad_configuration(self):
        for tokens in ({}, {"a":"short"}, {"a":"A"*40,"b":"A"*40}):
            with self.assertRaises(ValueError):
                validate_tokens(tokens)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            create_server(self.path, TOKENS, port=0)
        self.path.chmod(0o600)
        self.path.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            create_server(self.path, TOKENS, port=0)
        self.path.parent.chmod(0o700)

    def test_invalid_completion_and_client(self):
        item = self.client.add_item("task", "Probe")
        for value in (1, "true", None):
            self.assertEqual(self.request(f"/api/items/{item['id']}/completion", {"done": value})[0], 400)
        with self.assertRaises(ValueError):
            self.client.complete_item("../../api/items")
        self.assertFalse(self.client.list_items()[0]["done"])
