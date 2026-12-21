"""Read-only Gmail source for the personal Familienweber on the owner's own PC.

The refresh token stays in a private local file (0600) next to the MCP
configuration; it never reaches the Familiengewebe server, the language
model, Git or logs. Only two Gmail calls exist: a bounded search returning
subject, sender and date, and the retrieval of one exact message in raw
RFC 5322 form. No sending, labels, drafts or deletion.

One-time setup (on the PC, in a browser signed in to the mailbox owner):
    family-mcp gmail-setup ~/Downloads/client_secret_....json
"""
from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener
import webbrowser

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
MAX_MESSAGE = 10 * 1024 * 1024
MAX_JSON = 1024 * 1024
MAX_RESULTS = 5
MESSAGE_ID = re.compile(r"[0-9a-f]{8,32}", re.ASCII)
KEYS = {"client_id", "client_secret", "refresh_token", "scope"}


class GmailError(RuntimeError):
    """Safe, bounded message for a tool caller."""


def default_path():
    return Path(os.environ.get("FAMILIENGEWEBE_GMAIL_CONFIG")
                or Path.home() / ".config/familiengewebe/gmail.json")


def load_config(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise GmailError("Gmail-Zugang: private Datei erforderlich (0600).")
        data = stream.read(8193)
    config = json.loads(data) if len(data) <= 8192 else None
    if (not isinstance(config, dict) or set(config) != KEYS or config["scope"] != SCOPE
            or not all(isinstance(config[k], str) and config[k] for k in KEYS)):
        raise GmailError("Gmail-Zugang: ungültige Konfiguration.")
    return config


def _json(opener, request, timeout=20):
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                raise ValueError
            raw = response.read(MAX_JSON + 1)
    except HTTPError as exc:
        with exc:
            status = exc.code
        if status in (400, 401) and request.full_url == TOKEN:
            raise GmailError("Google lehnt die Token-Erneuerung ab. Ablauf, Widerruf, Testmodus und Client prüfen.") from None
        if status == 400:
            raise GmailError("Gmail-Anfrage ungültig. Suchsyntax prüfen.") from None
        if status in (401, 403):
            raise GmailError("Gmail-Zugriff abgelehnt. Berechtigung und API-Status prüfen.") from None
        if status == 404:
            raise GmailError("Mail nicht gefunden.") from None
        raise GmailError("Gmail nicht erreichbar.") from None
    except (URLError, OSError, ValueError):
        raise GmailError("Gmail nicht erreichbar.") from None
    if len(raw) > MAX_JSON:
        raise GmailError("Gmail-Antwort zu groß.")
    try:
        value = json.loads(raw)
    except ValueError:
        raise GmailError("Gmail-Antwort ungültig.") from None
    if not isinstance(value, dict):
        raise GmailError("Gmail-Antwort ungültig.")
    return value


def _checked_scope(value):
    # A wider or missing effective scope is never silently accepted.
    if value.get("scope") != SCOPE or str(value.get("token_type", "")).lower() != "bearer":
        raise GmailError("Gmail-Zugang hat nicht genau den Lesescope.")
    return value


class GmailSource:
    def __init__(self, config, *, opener=None):
        self.config = config
        self.opener = opener or build_opener()
        self._token = None
        self._expires = 0.0

    def _access(self):
        # Refresh a minute before Google's stated expiry; a long-running
        # adapter must never keep using a dead access token.
        if self._token is None or time.monotonic() >= self._expires:
            body = urlencode({"client_id": self.config["client_id"], "client_secret": self.config["client_secret"],
                              "refresh_token": self.config["refresh_token"],
                              "grant_type": "refresh_token"}).encode()
            value = _checked_scope(_json(self.opener, Request(TOKEN, data=body)))
            token = value.get("access_token")
            if not isinstance(token, str) or not token or len(token) > 8192:
                raise GmailError("Gmail-Zugang ungültig.")
            lifetime = value.get("expires_in")
            lifetime = lifetime if isinstance(lifetime, int) and lifetime > 0 else 300
            self._token, self._expires = token, time.monotonic() + max(lifetime - 60, 0)
        return self._token

    def _get(self, url):
        return _json(self.opener, Request(url, headers={"Authorization": "Bearer " + self._access(),
                                                        "Accept": "application/json"}))

    def search(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise GmailError("Suchbegriff fehlt oder ist zu lang.")
        listing = self._get(API + "?" + urlencode({"q": query, "maxResults": MAX_RESULTS}))
        results = []
        for item in (listing.get("messages") or [])[:MAX_RESULTS]:
            identity = item.get("id") if isinstance(item, dict) else None
            if not isinstance(identity, str) or not MESSAGE_ID.fullmatch(identity):
                continue
            meta = self._get(f"{API}/{identity}?" + urlencode(
                [("format", "metadata"), ("metadataHeaders", "Subject"),
                 ("metadataHeaders", "From"), ("metadataHeaders", "Date")]))
            headers = {h.get("name", "").lower(): str(h.get("value", ""))[:200]
                       for h in (meta.get("payload") or {}).get("headers") or [] if isinstance(h, dict)}
            results.append({"gmail_id": identity, "subject": headers.get("subject", ""),
                            "from": headers.get("from", ""), "date": headers.get("date", ""),
                            "size": meta.get("sizeEstimate")})
        return results

    def raw(self, identity):
        if not isinstance(identity, str) or not MESSAGE_ID.fullmatch(identity):
            raise GmailError("Ungültige Gmail-ID.")
        meta = self._get(f"{API}/{identity}?format=minimal")
        if not isinstance(meta.get("sizeEstimate"), int) or meta["sizeEstimate"] > MAX_MESSAGE:
            raise GmailError("Mail größer als 10 MB.")
        value = _json_large(self.opener, Request(f"{API}/{identity}?format=raw", headers={
            "Authorization": "Bearer " + self._access(), "Accept": "application/json"}))
        encoded = value.get("raw")
        if not isinstance(encoded, str):
            raise GmailError("Gmail-Antwort ungültig.")
        data = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        if len(data) > MAX_MESSAGE:
            raise GmailError("Mail größer als 10 MB.")
        return data


def _json_large(opener, request):
    """Raw messages are base64url: allow up to the message limit plus encoding overhead."""
    try:
        with opener.open(request, timeout=60) as response:
            if response.status != 200:
                raise ValueError
            limit = MAX_MESSAGE * 4 // 3 + 4096
            raw = response.read(limit + 1)
    except HTTPError as exc:
        with exc:
            pass
        raise GmailError("Mail konnte nicht abgerufen werden.") from None
    except (URLError, OSError, ValueError):
        raise GmailError("Gmail nicht erreichbar.") from None
    if len(raw) > limit:
        raise GmailError("Mail größer als 10 MB.")
    try:
        value = json.loads(raw)
    except ValueError:
        raise GmailError("Gmail-Antwort ungültig.") from None
    if not isinstance(value, dict):
        raise GmailError("Gmail-Antwort ungültig.")
    return value


def _client(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    client = value.get("installed") if isinstance(value, dict) else None
    if not isinstance(client, dict) or not all(isinstance(client.get(k), str) for k in ("client_id", "client_secret")):
        raise GmailError("Client-Datei muss ein Google-OAuth-Client vom Typ Desktop-App sein.")
    return client["client_id"], client["client_secret"]


def setup(client_file, *, target=None, opener=None, open_browser=webbrowser.open):
    """Loopback OAuth with PKCE on 127.0.0.1; stores only the refresh token privately."""
    client_id, client_secret = _client(client_file)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server API)
            query = parse_qs(urlsplit(self.path).query)
            if query.get("state", [""])[0] == state and "code" in query:
                received["code"] = query["code"][0]
                text = "Familiengewebe: Gmail-Lesezugang erteilt. Dieses Fenster kann geschlossen werden."
            else:
                text = "Familiengewebe: Anmeldung nicht abgeschlossen."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}/"
    url = AUTH + "?" + urlencode({"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                                  "scope": SCOPE, "access_type": "offline", "prompt": "consent",
                                  "state": state, "code_challenge": challenge,
                                  "code_challenge_method": "S256"})
    server.timeout = 300
    try:
        # Never log OAuth URLs or silently fall back to another browser profile.
        if not open_browser(url):
            raise GmailError("Anmeldefenster konnte nicht geöffnet werden.")
        # A few stray requests (e.g. favicon) are tolerated; the wait is bounded.
        for _ in range(10):
            server.handle_request()
            if "code" in received:
                break
    finally:
        server.server_close()
    if "code" not in received:
        raise GmailError("Keine Zustimmung erhalten.")
    body = urlencode({"client_id": client_id, "client_secret": client_secret, "code": received["code"],
                      "code_verifier": verifier, "redirect_uri": redirect,
                      "grant_type": "authorization_code"}).encode()
    value = _checked_scope(_json(opener or build_opener(), Request(TOKEN, data=body)))
    if not isinstance(value.get("refresh_token"), str):
        raise GmailError("Google hat kein dauerhaftes Token geliefert; Einrichtung wiederholen.")
    target = Path(target or default_path())
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    import tempfile
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False, encoding="utf-8") as stream:
        temporary = Path(stream.name)
        try:
            json.dump({"client_id": client_id, "client_secret": client_secret,
                       "refresh_token": value["refresh_token"], "scope": SCOPE}, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return target


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "setup":
        raise SystemExit("Aufruf: python -m familiengewebe.gmail_source setup <client_secret.json>")
    try:
        personal = Path.home() / ".local/share/grabowski/personal-chrome"
        profile = os.environ.get("FAMILIENGEWEBE_GMAIL_BROWSER_PROFILE") or (str(personal) if personal.is_dir() else None)
        if profile:
            import shutil
            import subprocess
            if not Path(profile).is_absolute() or not (Path(profile) / "Local State").is_file():
                raise GmailError("Vorhandenes persönliches Chrome-Profil prüfen.")

            def launch(url):
                executable = shutil.which("google-chrome-stable") or str(
                    Path("/etc/profiles/per-user") / Path.home().name / "bin/google-chrome-stable")
                browser = subprocess.Popen([executable, "--user-data-dir=" + profile, url],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    return browser.wait(timeout=1) == 0
                except subprocess.TimeoutExpired:
                    from threading import Thread
                    Thread(target=browser.wait, daemon=True).start()
                    return True
            target = setup(argv[1], open_browser=launch)
        else:
            target = setup(argv[1])
    except (OSError, ValueError, GmailError) as exc:
        raise SystemExit(f"Einrichtung fehlgeschlagen: {exc}") from None
    print(f"Gmail-Lesezugang gespeichert: {target}")


if __name__ == "__main__":
    main()
