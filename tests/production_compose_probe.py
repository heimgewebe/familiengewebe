"""Exercise the actual compose release, without production data or ingress.

Run on a disposable Docker-capable runner (or isolated operator scope).
The randomly named project and its volumes are always removed.
"""
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
HOST = "familiengewebe-probe.invalid"
PASSWORD = "Synthetic-" + secrets.token_urlsafe(24)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main():
    port = free_port()
    project = "familyprobe" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="family-compose-") as directory:
        root = Path(directory)
        envfile = root / "probe.env"
        envfile.write_text(
            f"FAMILIENGEWEBE_HOST={HOST}\nFAMILIENGEWEBE_PORT={port}\n"
            f"FAMILIENGEWEBE_SECRET_KEY={secrets.token_urlsafe(64)}\n"
            f"FAMILIENGEWEBE_DB_PASSWORD={secrets.token_urlsafe(32)}\n"
        )
        envfile.chmod(0o600)
        # Exclude inherited production overrides, including Compose variables.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("COMPOSE_", "FAMILIENGEWEBE_", "PG"))}
        prefix = ["docker", "compose", "--project-name", project,
                  "--env-file", str(envfile), "-f", str(ROOT / "compose.yaml")]

        def compose(*args, **kwargs):
            return subprocess.run(prefix + list(args), cwd=ROOT, env=env,
                                  check=True, timeout=600, **kwargs)

        def request(path, cookies=None, data=None, extra=None, host=HOST):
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
                conn.request("POST" if data is not None else "GET",
                             path, body=data, headers=headers)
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
            wait_ready()
            assert request("/login/", host="other.invalid")[0] == 421
            assert request("/static/planner/planner.css")[0] == 200
            assert request("/login/", extra={"X-Forwarded-Proto": "http",
                    "X-Forwarded-SSL": "off", "X-Forwarded-Protocol": "http"})[0] == 200
            seed = (
                "from django.contrib.auth import get_user_model;"
                "from familiengewebe.planner.models import Household,Membership;"
                "h=Household.objects.create(name='Synthetic compose household');"
                f"a=get_user_model().objects.create_user(username='probe-a',password={PASSWORD!r});"
                f"b=get_user_model().objects.create_user(username='probe-b',password={PASSWORD!r});"
                "Membership.objects.create(user=a,household=h);"
                "Membership.objects.create(user=b,household=h);print(h.pk)"
            )
            out = compose("exec", "-T", "app", "python", "manage.py", "shell",
                          "-c", seed, capture_output=True, text=True)
            household = out.stdout.strip().splitlines()[-1]
            path = f"/h/{household}/"
            a = login("probe-a")
            assert request(path, a)[0] == 200
            assert b"Synthetic compose household" in request(path, a)[2]
            assert request(path)[0] == 302
            compose("restart", "app", "proxy")
            wait_ready()
            assert b"Synthetic compose household" in request(path, login("probe-b"))[2]
            # Dump/restore in a separate database of this synthetic cluster.
            # Off-host recovery remains a separate production prerequisite.
            archive = root / "probe.dump"
            with archive.open("wb") as stream:
                compose("exec", "-T", "db", "pg_dump", "-U", "familiengewebe",
                        "-Fc", "familiengewebe", stdout=stream)
            assert archive.stat().st_size > 0
            compose("exec", "-T", "db", "createdb", "-U", "familiengewebe", "recovery_probe")
            with archive.open("rb") as stream:
                compose("exec", "-T", "db", "pg_restore", "-U", "familiengewebe",
                        "--exit-on-error", "--no-owner", "--no-acl",
                        "-d", "recovery_probe", stdin=stream)
            # Verify restored data via Django in a fresh process. No real data.
            out = compose("exec", "-T", "-e", "PGDATABASE=recovery_probe", "app",
                          "python", "manage.py", "shell", "-c",
                          "from familiengewebe.planner.models import Household;"
                          "assert Household.objects.filter(name='Synthetic compose household').count()==1;"
                          "from django.contrib.auth import get_user_model;"
                          "assert get_user_model().objects.filter(username__in=['probe-a','probe-b']).count()==2",
                          capture_output=True, text=True)
            assert out.returncode == 0
            print("PASS compose boot, exact host, static, scheme normalization, "
                  "secure cookies, CSRF, login, persistence, logical restore")
        finally:
            compose("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    main()
