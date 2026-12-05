"""Synthetic development-only real HTTP and independent-process recovery probe."""
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import select
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from uuid import uuid4
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request


def serve(port=0):
    import django
    from django.core.wsgi import get_wsgi_application
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from wsgiref.simple_server import make_server, WSGIRequestHandler

    class Quiet(WSGIRequestHandler):
        def log_message(self, *_):
            pass

    django.setup()
    with make_server("127.0.0.1", port, StaticFilesHandler(get_wsgi_application()),
                     handler_class=Quiet) as server:
        print(server.server_port, flush=True)
        server.serve_forever()


class BrowserSession:
    def __init__(self, base):
        self.base = base
        self.cookies = http.cookiejar.CookieJar()
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(self.cookies))

    def get(self, path):
        with self.opener.open(self.base + path, timeout=10) as response:
            if path == "/login/":
                assert response.headers["Referrer-Policy"] == "same-origin", "Browser CSRF requires same-origin Referrer-Policy"
            return response.read().decode()

    def post(self, path, fields):
        csrf = next(cookie.value for cookie in self.cookies if cookie.name == "csrftoken")
        fields = dict(fields)
        if "/add/" in path:
            fields.setdefault("operation_id", str(uuid4()))
        body = urlencode(dict(fields, csrfmiddlewaretoken=csrf)).encode()
        request = Request(self.base + path, data=body, headers={"Origin": self.base, "Referer": self.base + "/"})
        with self.opener.open(request, timeout=10) as response:
            return response.read().decode()

    def login(self, username, phrase, household_path):
        self.get("/login/")
        page = self.post("/login/", {"username": username, "password": phrase})
        assert any(cookie.name == "sessionid" for cookie in self.cookies)
        assert f'href="{household_path}?section=today" aria-current="page"' in page


def main():
    from contextlib import contextmanager
    with tempfile.TemporaryDirectory(prefix="familiengewebe-own-") as directory:
        root = Path(directory)
        db = root / "source.sqlite3"
        restored = root / "restored.sqlite3"
        os.environ.update(DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings",
                          FAMILIENGEWEBE_LOCAL_DEMO="1",
                          FAMILIENGEWEBE_PLANNER_DB=str(db),
                          FAMILIENGEWEBE_SECRET_KEY=secrets.token_urlsafe(64))
        import django
        django.setup()
        from django.core.management import call_command
        from django.contrib.auth import get_user_model
        from django.db import connections
        from familiengewebe.planner.models import Household, Membership
        call_command("migrate", verbosity=0)
        User = get_user_model()
        a_phrase, b_phrase = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        a = User.objects.create_user(username="probe-a", password=a_phrase)
        b = User.objects.create_user(username="probe-b", password=b_phrase)
        home = Household.objects.create(name="Probe household")
        Membership.objects.create(user=a, household=home)
        Membership.objects.create(user=b, household=home)
        path = f"/h/{home.pk}/"
        snapshot = f"/api/v1/h/{home.pk}/snapshot/?from=2027-01-01"
        connections.close_all()
        repeated_task = {"title":"Shared task","visibility":"shared","operation_id":str(uuid4())}

        @contextmanager
        def server(database):
            env = dict(os.environ, FAMILIENGEWEBE_PLANNER_DB=str(database))
            process = subprocess.Popen([sys.executable, "-m", "tests.planner_http_probe", "--serve"],
                                       env=env, stdout=subprocess.PIPE, text=True)
            try:
                if not select.select([process.stdout], [], [], 20)[0]:
                    raise RuntimeError("Probe HTTP startup timed out")
                port = int(process.stdout.readline().strip())
                yield f"http://127.0.0.1:{port}"
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                process.stdout.close()

        def verify(base):
            second = BrowserSession(base)
            second.login("probe-b", b_phrase, path)
            page = second.get(path + "?from=2027-01-01")
            assert "Shared event" in page and "Private event" not in page
            result = json.loads(second.get(snapshot))
            assert [r["title"] for r in result["events"]["items"]] == ["Shared event"]
            assert [r["title"] for r in result["tasks"]["items"]] == ["Shared task"]
            assert [r["title"] for r in result["shopping"]["items"]] == ["Shared milk"]

        with server(db) as base:
            first = BrowserSession(base)
            first.login("probe-a", a_phrase, path)
            assert ".week" in first.get("/static/planner/planner.css")
            first.get(path)
            for label, visibility in (("Shared", "shared"), ("Private", "private")):
                first.post(path + "add/event/", {"title": label + " event",
                           "visibility": visibility, "start": "2027-01-02", "end": "2027-01-03"})
                first.post(path + "add/task/", repeated_task if visibility == "shared" else
                           {"title": label + " task", "visibility": visibility})
                first.post(path + "add/shopping/", {"title": label + " milk", "visibility": visibility})
            assert "Private event" in first.get(path + "?from=2027-01-01")
            verify(base)
            print("PASS real HTTP login, CSS, forms, two users and shared widget projection", flush=True)

        def retry(base):
            first = BrowserSession(base)
            first.login("probe-a", a_phrase, path)
            first.get(path)
            first.post(path + "add/task/", repeated_task)
            verify(base)

        with server(db) as base:
            retry(base)
            print("PASS new independent server process preserves members, data and create identity", flush=True)

        restored.touch(mode=0o600, exist_ok=False)
        source = sqlite3.connect(db)
        target = sqlite3.connect(restored)
        try:
            source.backup(target)
            assert target.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            target.close()
            source.close()
        with server(restored) as base:
            retry(base)
            print("PASS restored independent SQLite file, fresh login and duplicate suppression", flush=True)
        assert not db.stat().st_mode & 0o077
        assert not restored.stat().st_mode & 0o077
    print("PASS synthetic files removed", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        serve(int(sys.argv[2]) if len(sys.argv) == 3 else 0)
    else:
        main()
