"""Familienweber invitation intake: Gmail source and adapter, synthetic data only."""
import base64
from email.message import EmailMessage
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from familiengewebe import gmail_source as g
from familiengewebe.family_mcp import FamilyClient, FamilyError, UncertainWrite, card_ocr, invitation_action
from tests.test_family_mcp import CONFIG, Response

GMAIL = {"client_id": "id", "client_secret": "secret", "refresh_token": "refresh", "scope": g.SCOPE}
TOKEN = {"access_token": "tok", "token_type": "Bearer", "scope": g.SCOPE, "expires_in": 3599}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def mail():
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "a@example.invalid", "b@example.invalid", "Einladung"
    message["Message-ID"] = "<x@example.invalid>"
    message.set_content("Feier am 12. Juni 2027")
    message.add_attachment(PNG, maintype="image", subtype="png", filename="karte.png")
    return message.as_bytes()


MAIL = mail()


def raw_response(data):
    return Response({"id": "18c0ffee00", "raw": base64.urlsafe_b64encode(data).decode().rstrip("=")})


class GmailSourceTests(unittest.TestCase):
    def test_private_config_and_exact_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gmail.json"
            self.assertIsNone(g.load_config(path))
            path.write_text(json.dumps(GMAIL))
            path.chmod(0o600)
            self.assertEqual(g.load_config(path), GMAIL)
            path.chmod(0o644)
            with self.assertRaises(g.GmailError):
                g.load_config(path)
            path.chmod(0o600)
            path.write_text(json.dumps(dict(GMAIL, scope="https://mail.google.com/")))
            with self.assertRaises(g.GmailError):
                g.load_config(path)
        opener = Mock()
        opener.open.return_value = Response(dict(TOKEN, scope=g.SCOPE + " https://www.googleapis.com/auth/gmail.send"))
        with self.assertRaisesRegex(g.GmailError, "Lesescope"):
            g.GmailSource(GMAIL, opener=opener).search("Hochzeit")

    def test_named_profile_never_falls_back_to_default_browser(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(g.os.environ, {"FAMILIENGEWEBE_GMAIL_BROWSER_PROFILE": folder}):
            with patch.object(g, "setup") as setup:
                with self.assertRaises(SystemExit):
                    g.main(["setup", "unused"])
                setup.assert_not_called()
                (Path(folder) / "Local State").write_text("{}")
                setup.return_value = "test"
                with patch("builtins.print"):
                    g.main(["setup", "unused"])
                with patch("subprocess.Popen") as chrome:
                    chrome.return_value.wait.return_value = 0
                    self.assertTrue(setup.call_args.kwargs["open_browser"]("https://example.invalid"))
                    self.assertIn("--user-data-dir=" + folder, chrome.call_args.args[0])

    def test_refresh_failure_is_distinct_from_invalid_search(self):
        opener = Mock()
        def bad_request():
            return HTTPError("x", 400, "bad", {}, io.BytesIO(b"private"))
        opener.open.side_effect = [bad_request(), Response(TOKEN), bad_request()]
        source = g.GmailSource(GMAIL, opener=opener)
        with self.assertRaisesRegex(g.GmailError, "Token-Erneuerung"):
            source.search("x")
        with self.assertRaisesRegex(g.GmailError, "Suchsyntax"):
            source.search("x")

    def test_search_returns_headers_only(self):
        opener = Mock()
        opener.open.side_effect = [Response(TOKEN), Response({"messages": [{"id": "18c0ffee00"}, {"id": "../x"}]}),
                                   Response({"sizeEstimate": 900, "snippet": "secret body", "payload": {"headers": [
                                       {"name": "Subject", "value": "Goldene Hochzeit"},
                                       {"name": "From", "value": "Tante <t@example.invalid>"},
                                       {"name": "Date", "value": "Mon, 1 Mar 2027 10:00:00 +0100"}]}})]
        result = g.GmailSource(GMAIL, opener=opener).search("goldene Hochzeit")
        self.assertEqual(result, [{"gmail_id": "18c0ffee00", "subject": "Goldene Hochzeit",
                                   "from": "Tante <t@example.invalid>", "date": "Mon, 1 Mar 2027 10:00:00 +0100",
                                   "size": 900}])
        urls = [c.args[0].full_url for c in opener.open.call_args_list]
        self.assertTrue(urls[1].startswith(g.API + "?q=goldene+Hochzeit&maxResults=5"))
        self.assertIn("format=metadata", urls[2])
        self.assertEqual(len(urls), 3)

    def test_raw_message_and_limits(self):
        opener = Mock()
        opener.open.side_effect = [Response(TOKEN), Response({"sizeEstimate": 1000}), raw_response(MAIL)]
        self.assertEqual(g.GmailSource(GMAIL, opener=opener).raw("18c0ffee00"), MAIL)
        opener.open.side_effect = [Response(TOKEN), Response({"sizeEstimate": g.MAX_MESSAGE + 1})]
        with self.assertRaisesRegex(g.GmailError, "10 MB"):
            g.GmailSource(GMAIL, opener=opener).raw("18c0ffee00")
        with self.assertRaises(g.GmailError):
            g.GmailSource(GMAIL, opener=Mock()).raw("../../drafts")

    def test_access_token_is_refreshed_after_expiry(self):
        opener = Mock()
        opener.open.side_effect = [Response(dict(TOKEN, access_token="one", expires_in=120)),
                                   Response({"messages": []}),
                                   Response(dict(TOKEN, access_token="two")),
                                   Response({"messages": []})]
        source = g.GmailSource(GMAIL, opener=opener)
        with patch("familiengewebe.gmail_source.time.monotonic", side_effect=[0.0, 61.0, 61.0]):
            source.search("a")
            source.search("b")
        auth = [c.args[0].get_header("Authorization") for c in opener.open.call_args_list
                if c.args[0].full_url.startswith(g.API)]
        self.assertEqual(auth, ["Bearer one", "Bearer two"])

    def test_setup_stores_only_private_refresh_token(self):
        with tempfile.TemporaryDirectory() as folder:
            client = Path(folder) / "client.json"
            client.write_text(json.dumps({"installed": {"client_id": "id", "client_secret": "secret"}}))
            target = Path(folder) / "cfg" / "gmail.json"
            opener = Mock()
            opener.open.return_value = Response(dict(TOKEN, refresh_token="refresh"))

            def consent(url):
                from threading import Thread
                from urllib.parse import parse_qs, urlsplit
                from urllib.request import urlopen
                query = parse_qs(urlsplit(url).query)
                self.assertEqual(query["scope"], [g.SCOPE])
                self.assertEqual(query["code_challenge_method"], ["S256"])
                redirect = query["redirect_uri"][0] + "?code=c&state=" + query["state"][0]
                Thread(target=lambda: urlopen(redirect, timeout=5).read()).start()
                return True

            g.setup(client, target=target, opener=opener, open_browser=consent)
            self.assertEqual(json.loads(target.read_text()), GMAIL)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            body = opener.open.call_args.args[0].data.decode()
            self.assertIn("code_verifier=", body)


class AdapterInvitationTests(unittest.TestCase):
    def setUp(self):
        self.opener = Mock()
        self.client = FamilyClient(dict(CONFIG, scope="personal_full"), opener=self.opener)
        self.gmail = Mock()
        self.gmail.raw.return_value = MAIL

    def test_preview_sends_original_as_multipart_and_adds_card_text(self):
        self.opener.open.return_value = Response({"schema_version": 1, "status": "new"})
        ocr = Mock(return_value=[{"filename": "karte.png", "text": "Goldene Hochzeit"}])
        result = invitation_action(self.client, self.gmail, "preview", "18c0ffee00", ocr=ocr)
        self.assertEqual(result["card_text"][0]["text"], "Goldene Hochzeit")
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, CONFIG["origin"] + "/api/v1/invitation-assistant/")
        self.assertTrue(request.headers["Content-type"].startswith("multipart/form-data; boundary="))
        self.assertIn(MAIL, request.data)
        self.assertIn(b'{"action": "preview"}', request.data)

    def test_selection_and_default_privacy(self):
        for ids in (None, ["12345678-1234-1234-1234-123456789abc"]):
            self.opener.open.return_value = Response({"schema_version": 1, "status": "created"})
            invitation_action(self.client, self.gmail, "create", "18c0ffee00", share_ids=ids)
            body = self.opener.open.call_args.args[0].data.replace(b" ", b"")
            self.assertIn(b'"share":"none"', body)
            self.assertEqual(b'"share_ids"' in body, bool(ids))

    def test_create_binds_operation_and_reports_field_errors(self):
        detail = json.dumps({"error": "invalid_fields", "fields": {"title": ["Pflichtfeld"]}}).encode()
        self.opener.open.side_effect = HTTPError("x", 400, "bad", {}, io.BytesIO(detail))
        result = invitation_action(self.client, self.gmail, "create", "18c0ffee00", fields={"start": "2027-06-12"})
        self.assertEqual(result, {"schema_version": 1, "status": "invalid_fields", "fields": {"title": ["Pflichtfeld"]}})
        self.opener.open.side_effect = OSError("reset")
        with self.assertRaises(UncertainWrite) as caught:
            invitation_action(self.client, self.gmail, "create", "18c0ffee00",
                              operation_id="12345678-1234-1234-1234-123456789abc")
        self.assertEqual(caught.exception.result["operation_id"], "12345678-1234-1234-1234-123456789abc")

    def test_without_gmail_or_full_scope(self):
        with self.assertRaisesRegex(FamilyError, "nicht eingerichtet"):
            invitation_action(self.client, None, "preview", "18c0ffee00")
        calendar = FamilyClient(dict(CONFIG, scope="calendar_assist"), opener=self.opener)
        with self.assertRaisesRegex(FamilyError, "Vollassistenz"):
            invitation_action(calendar, self.gmail, "preview", "18c0ffee00")

    def test_card_ocr_runs_engine_on_images_only_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as folder:
            seen = []

            def fake_run(argv, **kwargs):
                seen.append((argv, Path(argv[-3]).read_bytes()))
                return Mock(returncode=0, stdout=json.dumps({"text": "Goldene Hochzeit\n"}).encode())

            with patch("subprocess.run", fake_run):
                result = card_ocr(["engine", "extract"], Path(folder))(mail())
            self.assertEqual(result, [{"filename": "karte.png", "text": "Goldene Hochzeit"}])
            self.assertEqual(seen[0][0][:2], ["engine", "extract"])
            self.assertEqual(seen[0][0][-2:], ["--language", "deu"])
            self.assertEqual(seen[0][1], PNG)
            self.assertEqual(list(Path(folder).iterdir()), [])


    def test_card_ocr_stops_after_three_attempts_even_without_text(self):
        message = EmailMessage()
        message["Subject"] = "Bilder"
        message.set_content("x")
        for index in range(6):
            message.add_attachment(PNG, maintype="image", subtype="png", filename=f"b{index}.png")
        with tempfile.TemporaryDirectory() as folder:
            run = Mock(return_value=Mock(returncode=0, stdout=b'{"text": ""}'))
            with patch("subprocess.run", run):
                self.assertEqual(card_ocr(["engine"], Path(folder))(message.as_bytes()), [])
            self.assertEqual(run.call_count, 3)

if __name__ == "__main__":
    unittest.main()
