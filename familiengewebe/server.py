"""Local-only HTTP prototype, deliberately not a production server."""
from contextlib import contextmanager
import datetime
import hmac
import json
import re
import sqlite3
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_ITEMS = 1000
MAX_BODY = 4096
STATIC = Path(__file__).with_name("static")

class Invalid(ValueError):
    pass

def validate_tokens(tokens):
    if not isinstance(tokens, dict) or not tokens:
        raise ValueError("Configure at least one demo identity")
    seen = set()
    for actor, token in tokens.items():
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 80:
            raise ValueError("Invalid identity")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token) or token in seen:
            raise ValueError("Tokens must be distinct, random URL-safe strings of at least 32 characters")
        seen.add(token)
    return dict(tokens)

def validate_item(data):
    if not isinstance(data, dict) or not {"kind", "title"} <= data.keys() or data.keys() - {"kind", "title", "date"}:
        raise Invalid("Expected kind, title and optional date")
    kind, title, date = data["kind"], data["title"], data.get("date")
    if kind not in ("event", "task", "shopping"):
        raise Invalid("Unknown kind")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200 or any(ord(c) < 32 for c in title):
        raise Invalid("Invalid title")
    if date is not None:
        if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
            raise Invalid("Expected date YYYY-MM-DD")
        try:
            datetime.date.fromisoformat(date)
        except ValueError as exc:
            raise Invalid("Invalid calendar date") from exc
    if kind == "event" and date is None:
        raise Invalid("Event requires a date")
    return kind, title.strip(), date

@contextmanager
def connect(path):
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def create_server(db_path, tokens, port=8765):
    tokens = validate_tokens(tokens)
    db_path = Path(db_path)
    if not db_path.is_absolute() or not db_path.parent.is_dir() or db_path.parent.stat().st_mode & 0o077:
        raise ValueError("Existing private database directory required")
    if db_path.is_symlink():
        raise ValueError("Database may not be a symlink")
    if db_path.exists() and (not db_path.is_file() or db_path.stat().st_mode & 0o077):
        raise ValueError("Database permissions must be private")
    if not db_path.exists():
        db_path.touch(mode=0o600, exist_ok=False)
    with connect(db_path) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS items(
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
            date TEXT, created_by TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0
        )""")
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()
        def log_message(self, *_):
            pass
        def _send(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)
        def _json(self, status, data):
            self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")
        def _error(self, status, message):
            self._json(status, {"error": message})
        def _local(self):
            allowed = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != allowed or self.headers.get("Origin") not in (None, "http://" + allowed):
                self._error(403, "Local origin required")
                return False
            return True
        def _actor(self):
            header = self.headers.get("Authorization", "")
            candidate = header.removeprefix("Bearer ")
            if not header.startswith("Bearer ") or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", candidate):
                self._error(401, "Authentication required")
                return None
            for actor, token in tokens.items():
                if hmac.compare_digest(token, candidate):
                    return actor
            self._error(401, "Authentication required")
            return None
        def _body(self):
            if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
                raise Invalid("JSON body required")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= MAX_BODY:
                    raise Invalid("Invalid body length")
                return json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError) as exc:
                raise Invalid("Invalid JSON body") from exc
        def do_GET(self):
            if not self._local():
                return
            assets = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
            if self.path in assets:
                name, mime = assets[self.path]
                self._send(200, (STATIC / name).read_bytes(), mime)
                return
            if self.path != "/api/items":
                self._error(404, "Not found")
                return
            if self._actor() is None:
                return
            with connect(db_path) as db:
                rows = db.execute("SELECT * FROM items ORDER BY date IS NULL, date, rowid").fetchall()
            self._json(200, {"items": [dict(row, done=bool(row["done"])) for row in rows]})
        def do_POST(self):
            if not self._local():
                return
            actor = self._actor()
            if actor is None:
                return
            try:
                data = self._body()
                if self.path == "/api/items":
                    kind, title, date = validate_item(data)
                    item = {"id": str(uuid.uuid4()), "kind": kind, "title": title, "date": date, "created_by": actor, "done": False}
                    with connect(db_path) as db:
                        db.execute("BEGIN IMMEDIATE")
                        if db.execute("SELECT COUNT(*) FROM items").fetchone()[0] >= MAX_ITEMS:
                            self._error(409, "Prototype capacity reached")
                            return
                        db.execute("INSERT INTO items VALUES (:id,:kind,:title,:date,:created_by,:done)", item)
                    self._json(201, item)
                    return
                match = re.fullmatch(r"/api/items/([0-9a-f-]{36})/completion", self.path)
                if not match:
                    self._error(404, "Not found")
                    return
                if not isinstance(data, dict) or set(data) != {"done"} or type(data["done"]) is not bool:
                    raise Invalid("Expected boolean done")
                with connect(db_path) as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = db.execute("SELECT * FROM items WHERE id=?", (match[1],)).fetchone()
                    if row is None:
                        self._error(404, "Not found")
                        return
                    if row["kind"] == "event":
                        self._error(409, "Event cannot be completed")
                        return
                    db.execute("UPDATE items SET done=? WHERE id=?", (data["done"], match[1]))
                self._json(200, dict(row, done=data["done"]))
            except Invalid as exc:
                self._error(400, str(exc))
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
