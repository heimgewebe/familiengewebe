import json
import secrets
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from familiengewebe.yuvomi_client import FamilyPlanner, FamilyUnavailable, MemberAccess


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.truncate = False
        self.reply = (200, {"data": []})
        self.access = {"ha-a": MemberAccess(secrets.token_urlsafe(32), 7),
                       "ha-b": MemberAccess(secrets.token_urlsafe(32), 9)}
        test = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def handle_request(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                test.requests.append((self.command, self.path,
                    self.headers.get("Authorization"), json.loads(raw) if raw else None))
                status, payload = test.reply
                if test.truncate:
                    self.send_response(201 if self.command == "POST" else 200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    self.wfile.write(b'20\r\n{"data":')
                    self.close_connection = True
                    return
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/other")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())
            do_GET = do_POST = handle_request
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = FamilyPlanner(f"http://127.0.0.1:{self.server.server_port}",
                                    self.access.get, local_test=True)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def test_calendar_range_and_shared_projection(self):
        self.reply = 200, {"data": [
            {"id": 1, "title": "Shared", "start_datetime": "2026-12-05", "visibility": "all",
             "description": "Not sent to language model", "attachment_data": "omitted"},
            {"id": 2, "title": "Private", "start_datetime": "2026-12-05", "visibility": "private"},
            {"id": 3, "title": "Unknown visibility", "start_datetime": "2026-12-05"},
        ]}
        result = self.client.calendar("ha-a", "2026-12-01", "2026-12-07")
        self.assertEqual(result, {"items": [{"id": 1, "title": "Shared",
            "start_datetime": "2026-12-05"}], "truncated": False})
        path = urlsplit(self.requests[0][1])
        self.assertEqual(path.path, "/api/v1/calendar")
        self.assertEqual(parse_qs(path.query), {"from": ["2026-12-01"], "to": ["2026-12-07"]})

    def test_identity_no_fallback_and_distinct_members(self):
        for who in (None, "", "unknown"):
            with self.assertRaises(FamilyUnavailable):
                self.client.tasks(who)
        self.assertEqual(self.requests, [])
        self.client.shopping("ha-a")
        self.client.shopping("ha-b")
        self.assertEqual([x[1] for x in self.requests],
                         ["/api/v1/shopping/7/items", "/api/v1/shopping/9/items"])
        self.assertNotEqual(self.requests[0][2], self.requests[1][2])
        self.assertNotIn(self.access["ha-a"].credential, repr(self.access["ha-a"]))

    def test_shared_task_create(self):
        self.reply = 201, {"data": {"id": 1, "title": "Buy milk", "status": "open", "visibility": "all"}}
        self.assertEqual(self.client.add_task("ha-a", "Buy milk")["id"], 1)
        self.assertEqual(self.requests[0][3], {"title": "Buy milk", "visibility": "all", "points": 0})

    def test_shopping_uses_configured_list(self):
        self.reply = 201, {"data": {"id": 1, "name": "Milk", "list_id": 7, "quantity": "2"}}
        self.assertEqual(self.client.add_shopping("ha-a", "Milk", "2")["quantity"], "2")
        self.assertEqual(self.requests[0][1], "/api/v1/shopping/7/items")
        self.assertEqual(self.requests[0][3], {"name": "Milk", "quantity": "2"})
        self.reply = 200, {"data": [{"id": 1, "name": "Wrong list", "list_id": 9, "is_checked": 0}]}
        with self.assertRaises(FamilyUnavailable):
            self.client.shopping("ha-a")

    def test_redirect_denial_and_no_automatic_write_retry(self):
        for status in (302, 401, 403, 500):
            self.reply = status, {"error": "Internal diagnostic"}
            before = len(self.requests)
            with self.assertRaises(FamilyUnavailable) as ctx:
                self.client.add_task("ha-a", "Shared")
            self.assertNotIn("Internal diagnostic", str(ctx.exception))
            self.assertEqual(len(self.requests), before + 1)

    def test_limits_and_input_validation(self):
        for origin in ("http://example.org", "https://example.org/path", "https://example.org?q=x"):
            with self.assertRaises(ValueError):
                FamilyPlanner(origin, self.access.get)
        for start,end in (("2026-12-02","2026-12-01"),("2026-12-01","2027-01-02"),("2026-02-30","2026-03-01")):
            with self.assertRaises(ValueError):
                self.client.calendar("ha-a", start, end)
        with self.assertRaises(ValueError):
            self.client.add_task("ha-a", " ")
        self.assertFalse(self.requests)
        self.reply = 200, {"data": [{"id": i+1, "title": "Shared", "status": "open",
                                    "visibility": "all"} for i in range(60)]}
        result = self.client.tasks("ha-a")
        self.assertEqual(len(result["items"]), 50)
        self.assertTrue(result["truncated"])

    def test_archived_and_private_tasks_not_projected(self):
        self.reply = 200, {"data": [
            {"id": 1, "title": "Shared", "status": "open", "visibility": "all"},
            {"id": 2, "title": "Private", "status": "open", "visibility": "private"},
            {"id": 3, "title": "Archived", "status": "done", "visibility": "all",
             "archived_at": "2026-12-01T10:00:00Z"}]}
        self.assertEqual([r["id"] for r in self.client.tasks("ha-a")["items"]], [1])

    def test_truncated_protocol_response_preserves_write_uncertainty(self):
        self.truncate = True
        with self.assertRaisesRegex(FamilyUnavailable, "Write outcome unconfirmed"):
            self.client.add_task("ha-a", "Shared")
        self.assertEqual(len(self.requests), 1)
        with self.assertRaisesRegex(FamilyUnavailable, "Family service unavailable"):
            self.client.tasks("ha-a")
        self.assertEqual(len(self.requests), 2)
