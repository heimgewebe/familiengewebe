"""Exercise the actual compose release, without production data or ingress.

Run on a disposable Docker-capable runner (or isolated operator scope).
The randomly named project and its volumes are always removed.
"""
from base64 import b64encode
from html import unescape
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import os
import json
import re
from pathlib import Path
import secrets
import socket
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlencode
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
HOST = "familiengewebe-probe.invalid"
PASSWORD = "Synthetic-" + secrets.token_urlsafe(24)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def restrictive_build_context(directory):
    """Reproduce a root-owned checkout created with umask 077.

    Copy only tracked build inputs, not local configuration or test data.
    Docker COPY preserves input modes, so a normal CI checkout misses this
    production failure unless the build itself uses restrictive modes.
    """
    context = directory / "context"
    context.mkdir(mode=0o700)
    inputs = subprocess.check_output([
        "git", "ls-files", "-z", "--", "compose.yaml", "Dockerfile",
        ".dockerignore", "requirements-production.lock",
        "manage.py", "familiengewebe", "deploy/gunicorn.conf.py", "deploy/Caddyfile",
    ], cwd=ROOT).split(b"\0")
    for raw_path in filter(None, inputs):
        relative = Path(os.fsdecode(raw_path))
        source = ROOT / relative
        assert source.is_file() and not source.is_symlink(), relative
        destination = context / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        destination.chmod(0o700 if source.stat().st_mode & 0o111 else 0o600)
    for directory_path, _, _ in os.walk(context):
        Path(directory_path).chmod(0o700)
    assert (context / "manage.py").stat().st_mode & 0o077 == 0
    assert (context / "familiengewebe").stat().st_mode & 0o777 == 0o700
    return context


def main():
    port = free_port()
    project = "familyprobe" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="family-compose-") as directory:
        root = Path(directory)
        context = restrictive_build_context(root)
        envfile = root / "probe.env"
        envfile.write_text(
            f"FAMILIENGEWEBE_HOST={HOST}\nFAMILIENGEWEBE_PORT={port}\n"
            f"FAMILIENGEWEBE_SECRET_KEY={secrets.token_urlsafe(64)}\n"
            f"FAMILIENGEWEBE_RUNTIME_PASSWORD={secrets.token_urlsafe(32)}\n"
            f"FAMILIENGEWEBE_DB_PASSWORD={secrets.token_urlsafe(32)}\n"
        )
        envfile.chmod(0o600)
        # Exclude inherited production overrides, including Compose variables.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COMPOSE_", "FAMILIENGEWEBE_", "PG"))}
        prefix = ["docker", "compose", "--project-name", project,
                  "--env-file", str(envfile), "-f", str(context / "compose.yaml")]

        def compose(*args, **kwargs):
            return subprocess.run(prefix + list(args), cwd=context, env=env,
                                  check=True, timeout=600, **kwargs)

        def request(path, cookies=None, data=None, extra=None, host=HOST, *, method=None, raw=None):
            headers = {"Host": host, **(extra or {})}
            if cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            if data is not None:
                headers.setdefault("Origin", "https://" + HOST)
                headers.setdefault("Referer", "https://" + HOST + path)
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                data = urlencode(data).encode()
            conn = HTTPConnection("127.0.0.1", port, timeout=8)
            try:
                conn.request(method or ("POST" if data is not None else "GET"),
                             path, body=raw if raw is not None else data, headers=headers)
                response = conn.getresponse()
                body = response.read(1024 * 1024)
                return response.status, response.getheaders(), body
            finally:
                conn.close()

        def wait_ready():
            for _ in range(90):
                try:
                    if request("/login/")[0] == 200:
                        return
                except OSError:
                    pass
                time.sleep(1)
            raise RuntimeError("compose HTTP backend did not become ready")

        def cookie_values(headers, name):
            parsed = SimpleCookie()
            for key, value in headers:
                if key.lower() == "set-cookie":
                    parsed.load(value)
            assert name in parsed and parsed[name]["secure"], name
            assert not parsed[name]["domain"], name
            if name == "sessionid":
                assert parsed[name]["httponly"]
            return {key: item.value for key, item in parsed.items()}

        def login(username):
            status, headers, _ = request("/login/")
            assert status == 200
            assert ("strict-transport-security", "max-age=31536000") in [
                (k.lower(), v) for k, v in headers]
            cookies = cookie_values(headers, "csrftoken")
            form = {"username": username, "password": PASSWORD,
                    "csrfmiddlewaretoken": cookies["csrftoken"]}
            status, _, _ = request("/login/", cookies, form,
                                   {"Origin": "https://foreign.invalid"})
            assert status == 403
            status, headers, _ = request("/login/", cookies, form)
            assert status == 302, status
            cookies.update(cookie_values(headers, "sessionid"))
            return cookies

        try:
            compose("up", "--build", "-d")
            compose("exec", "-T", "app", "python", "-c",
                    "import psycopg,os; db=psycopg.connect();"
                    "assert 'FAMILIENGEWEBE_RUNTIME_PASSWORD' not in os.environ;"
                    "assert db.execute(\"SELECT current_user,rolsuper,rolcreatedb,rolcreaterole,"
                    "has_schema_privilege('public','CREATE'),"
                    "has_table_privilege('django_migrations','INSERT') "
                    "FROM pg_roles WHERE rolname=current_user\").fetchone()=="
                    "('familiengewebe_runtime',False,False,False,False,False)")
            wait_ready()
            assert request("/login/", host="other.invalid")[0] == 421
            assert request("/static/planner/planner.css")[0] == 200
            status, headers, body = request("/service-worker.js")
            assert status == 200 and b"__PWA_ASSET_VERSION__" not in body
            assert ("service-worker-allowed", "/") in [(k.lower(), v) for k,v in headers]
            assert request("/offline/")[0] == 200
            assert request("/static/planner/offline.js")[0] == 200
            manifest_status, _, manifest = request("/static/planner/manifest.webmanifest")
            assert manifest_status == 200 and json.loads(manifest)["display"] == "standalone"
            for size in (192, 512):
                icon_status, _, icon = request(f"/static/planner/icon-{size}.png")
                assert icon_status == 200 and icon.startswith(b"\x89PNG\r\n\x1a\n")
            assert request("/login/", extra={"X-Forwarded-Proto": "http",
                    "X-Forwarded-SSL": "off", "X-Forwarded-Protocol": "http"})[0] == 200
            seed = (
                "from django.contrib.auth import get_user_model;"
                "from familiengewebe.planner.models import Household,Membership,Event,Task,ShoppingItem;"
                "h=Household.objects.create(name='Synthetic compose household');"
                f"a=get_user_model().objects.create_user(username='probe-a',password={PASSWORD!r});"
                f"b=get_user_model().objects.create_user(username='probe-b',password={PASSWORD!r});"
                "ma=Membership.objects.create(user=a,household=h);"
                "Membership.objects.create(user=b,household=h);"
                "other=Household.objects.create(name='Other synthetic household');"
                "mo=Membership.objects.create(user=b,household=other);"
                "Event.objects.create(owner=ma,title='Shared synthetic DAV event',start='2027-01-02',end='2027-01-03');"
                "Event.objects.create(owner=ma,title='Private synthetic DAV event',visibility='private',start='2027-01-02',end='2027-01-03');"
                "Event.objects.create(owner=mo,title='Other household DAV event',start='2027-01-02',end='2027-01-03');"
                "Task.objects.create(owner=ma,title='Shared synthetic task');"
                "Task.objects.create(owner=ma,title='Private synthetic task',visibility='private');"
                "ShoppingItem.objects.create(owner=ma,title='Shared synthetic purchase');"
                "ShoppingItem.objects.create(owner=mo,title='Foreign synthetic purchase');print(h.pk)"
            )
            out = compose("exec", "-T", "app", "python", "manage.py", "shell",
                          "-c", seed, capture_output=True, text=True)
            household = out.stdout.strip().splitlines()[-1]
            path = f"/h/{household}/"
            a = login("probe-a")
            assert request(path, a)[0] == 200
            assert b"Synthetic compose household" in request(path, a)[2]
            assert request(path)[0] == 302
            snapshot_path = f"/api/v1/h/{household}/snapshot/?from=2027-01-02&days=7"
            status, headers, body = request(snapshot_path, cookies=a)
            assert status == 200
            binding = next(v for k,v in headers if k.lower() == "x-familiengewebe-offline-binding")
            assert re.fullmatch(r"[0-9a-f]{64}", binding)
            assert binding.encode() in request(path, a)[2]
            assert b"Private synthetic DAV event" not in body
            assert request(snapshot_path)[0] == 302
            device_path = path + "calendar/devices/"
            status, headers, body = request(device_path, a, {
                "action": "issue", "label": "Synthetic tablet",
                "csrfmiddlewaretoken": a["csrftoken"]})
            assert status == 200 and ("cache-control", "no-store") in [(k.lower(), v) for k,v in headers]
            dav_url, device_login, device_secret = [unescape(value) for value in re.findall(
                r"<code>([^<]+)</code>", body.decode("utf-8"))]
            dav_path = "/dav/" + device_login + "/shared/"
            assert dav_url == "https://" + HOST + dav_path
            assert device_secret.encode() not in request(device_path, a)[2]
            dav_auth = {"Authorization": "Basic " + b64encode(
                (device_login + ":" + device_secret).encode()).decode()}
            assert request("/.well-known/caldav")[0] == 301
            propfind = b'<D:propfind xmlns:D="DAV:"><D:prop><D:current-user-principal/></D:prop></D:propfind>'
            status, _, body = request("/dav/", extra={**dav_auth, "Depth": "0",
                "Content-Type": "application/xml"}, method="PROPFIND", raw=propfind)
            assert status == 207 and ("/dav/" + device_login + "/").encode() in body
            query = b'<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter></C:filter></C:calendar-query>'
            status, _, body = request(dav_path, extra={**dav_auth, "Depth": "1",
                "Content-Type": "application/xml"}, method="REPORT", raw=query)
            assert status == 207 and b"Shared synthetic DAV event" in body
            assert b"Private synthetic DAV event" not in body and b"Other household DAV event" not in body
            href = next(node.text for node in ElementTree.fromstring(body).iter("{DAV:}href")
                        if node.text and node.text.endswith(".ics"))
            assert href.startswith(dav_path)
            assert request(href, cookies=a)[0] in (401, 403, 404)
            status, headers, body = request(href, extra={**dav_auth, "X-Script-Name": "/wrong",
                                                        "X-Remote-User": "other"})
            assert status == 200 and b"Shared synthetic DAV event" in body
            etag = next(value for key,value in headers if key.lower() == "etag")
            assert request(href, extra={**dav_auth, "If-None-Match": etag})[0] == 304
            assert request(href, extra=dav_auth, method="DELETE")[0] == 405
            print("PASS mounted DAV discovery, read-only shared scope, no session fallback, conditional GET", flush=True)
            widget_path = "/api/v1/widget/snapshot/?from=2027-01-02&days=7"
            status, _, body = request(device_path, a, {
                "action": "issue", "scope": "widget", "label": "Synthetic phone",
                "csrfmiddlewaretoken": a["csrftoken"]})
            assert status == 200
            widget_url, widget_login, widget_secret = [unescape(value) for value in re.findall(
                r"<code>([^<]+)</code>", body.decode("utf-8"))]
            assert widget_url == "https://" + HOST + "/api/v1/widget/snapshot/"
            widget_auth = {"Authorization": "Basic " + b64encode(
                (widget_login + ":" + widget_secret).encode()).decode()}
            status, headers, body = request(widget_path, extra=widget_auth)
            assert status == 200 and ("cache-control", "no-store") in [(k.lower(), v) for k,v in headers]
            widget = json.loads(body)
            assert widget["schema_version"] == 1
            assert [row["title"] for row in widget["events"]["items"]] == ["Shared synthetic DAV event"]
            assert [row["title"] for row in widget["tasks"]["items"]] == ["Shared synthetic task"]
            assert [row["title"] for row in widget["shopping"]["items"]] == ["Shared synthetic purchase"]
            assert request(widget_path, cookies=a)[0] == 401
            assert request(widget_path, extra=dav_auth)[0] == 401
            assert request(href, extra=widget_auth)[0] in (401, 403, 404)
            print("PASS widget enrollment, shared snapshot, no cookie or DAV-scope fallback", flush=True)
            compose("restart", "app", "proxy")
            wait_ready()
            assert b"Synthetic compose household" in request(path, login("probe-b"))[2]
            assert request(href, extra=dav_auth)[0] == 200
            assert request(widget_path, extra=widget_auth)[0] == 200
            # Dump/restore in a separate database of this synthetic cluster.
            # Off-host recovery remains a separate production prerequisite.
            archive = root / "probe.dump"
            with archive.open("wb") as stream:
                compose("exec", "-T", "db", "pg_dump", "-U", "familiengewebe",
                        "-Fc", "familiengewebe", stdout=stream)
            assert archive.stat().st_size > 0
            # The older dump contains a valid credential which is revoked now.
            assert request(device_path, a, {"action": "revoke", "confirm": "yes", "device_id": device_login[7:],
                    "csrfmiddlewaretoken": a["csrftoken"]})[0] == 302
            assert request(href, extra=dav_auth)[0] in (401, 403, 404)
            assert request(device_path, a, {"action": "revoke", "confirm": "yes", "device_id": widget_login[7:],
                    "csrfmiddlewaretoken": a["csrftoken"]})[0] == 302
            assert request(widget_path, extra=widget_auth)[0] == 401
            compose("exec", "-T", "db", "createdb", "-U", "familiengewebe", "recovery_probe")
            with archive.open("rb") as stream:
                compose("exec", "-T", "db", "pg_restore", "-U", "familiengewebe",
                        "--exit-on-error", "--no-owner", "--no-acl",
                        "-d", "recovery_probe", stdin=stream)
            # --no-acl restores need the same data grants as a fresh deployment.
            compose("run", "--rm", "--no-deps", "-e", "PGDATABASE=recovery_probe", "release")
            # Verify the older snapshot really contains the formerly valid device.
            compose("exec", "-T", "-e", "PGDATABASE=recovery_probe", "app",
                    "python", "manage.py", "shell", "-c",
                    "from familiengewebe.planner.models import CalendarDevice;"
                    "assert CalendarDevice.objects.filter(revoked_at__isnull=True).count()==2",
                    capture_output=True, text=True)
            compose("exec", "-T", "-e", "PGDATABASE=recovery_probe", "app",
                    "python", "manage.py", "invalidate_restored_access", "--confirm-restored-database")
            # Verify restored data via Django in a fresh process. No real data.
            out = compose("exec", "-T", "-e", "PGDATABASE=recovery_probe", "app",
                          "python", "manage.py", "shell", "-c",
                          "from familiengewebe.planner.models import Household,CalendarDevice;"
                          "assert Household.objects.filter(name='Synthetic compose household').count()==1;"
                          "from django.contrib.auth import get_user_model;"
                          "assert get_user_model().objects.filter(username__in=['probe-a','probe-b']).count()==2;"
                          "from django.contrib.sessions.models import Session;"
                          "assert not Session.objects.exists();"
                          "assert not CalendarDevice.objects.filter(revoked_at__isnull=True).exists()",
                          capture_output=True, text=True)
            assert out.returncode == 0
            print("PASS compose boot, exact host, static, scheme normalization, "
                  "secure cookies, CSRF, login, persistence, DAV, widget access, logical restore and restored-access invalidation")
        finally:
            compose("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
