"""Two-member verification for Familienchat, standalone chat widget, and Butler privacy."""
import base64
from io import StringIO
import json
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from .calendar_devices import issue_device, revoke_device
from .changes import render_changes
from .models import (
    ButlerTurn, CalendarDevice, ChangeNotice, ChatMessage, Document,
    Household, Membership, WidgetChatSettings,
)

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _basic(login, secret):
    return "Basic " + base64.b64encode(f"{login}:{secret}".encode()).decode()


class _HttpsClient(Client):
    def get(self, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().post(*args, **kwargs)


def _https_client():
    return _HttpsClient()


class FamilyChatAndButlerTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.h1 = Household.objects.create(name="Haushalt Eins")
        self.h2 = Household.objects.create(name="Fremder Haushalt")
        self.alex_u = User.objects.create_user(username="alex_syn", password="Password123!", first_name="Alex")
        self.nicole_u = User.objects.create_user(username="nicole_syn", password="Password123!", first_name="Nicole")
        self.other_u = User.objects.create_user(username="fremd_syn", password="Password123!", first_name="Fremd")
        self.alex = Membership.objects.create(household=self.h1, user=self.alex_u)
        self.nicole = Membership.objects.create(household=self.h1, user=self.nicole_u)
        self.other = Membership.objects.create(household=self.h2, user=self.other_u)
        self.c_alex = _https_client()
        self.c_nicole = _https_client()
        self.c_other = _https_client()
        assert self.c_alex.login(username="alex_syn", password="Password123!")
        assert self.c_nicole.login(username="nicole_syn", password="Password123!")
        assert self.c_other.login(username="fremd_syn", password="Password123!")

    def test_human_chat_without_ai_photos_unread_and_isolation(self):
        # Alex sends a human message + photo without any Butler/AI involvement.
        photo = SimpleUploadedFile("bild.png", PNG_1X1, content_type="image/png")
        resp = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {"body": "Hallo zusammen!", "photo": photo})
        self.assertEqual(resp.status_code, 302)
        msg = ChatMessage.objects.get()
        self.assertEqual(msg.body, "Hallo zusammen!")
        self.assertEqual(msg.sender_kind, ChatMessage.SenderKind.MEMBER)
        self.assertIsNotNone(msg.photo)
        self.assertEqual(msg.photo.visibility, Document.Visibility.SHARED)

        # Non-image uploads are rejected cleanly.
        bad = SimpleUploadedFile("note.txt", b"plain text", content_type="text/plain")
        resp = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {"photo": bad})
        self.assertEqual(resp.status_code, 400)

        # Nicole sees unread count on Today, then 0 after opening chat, and can view the shared photo.
        today = self.c_nicole.get(reverse("dashboard", args=[self.h1.id]) + "?section=today")
        self.assertEqual(today.status_code, 200)
        self.assertEqual(today.context["chat_unread"], 1)
        chat_page = self.c_nicole.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat")
        self.assertEqual(chat_page.status_code, 200)
        self.assertContains(chat_page, "Hallo zusammen!")
        self.assertEqual(chat_page.context["chat_unread"], 0)
        photo_resp = self.c_nicole.get(reverse("document_file", args=[self.h1.id, msg.photo_id]))
        self.assertEqual(photo_resp.status_code, 200)

        # Discreet coalesced change notice created for Nicole without leaking message body.
        notices = list(ChangeNotice.objects.filter(member=self.nicole, category="chat"))
        self.assertEqual(len(notices), 1)
        rendered = render_changes(self.nicole, notices)
        self.assertIn("Familiengespräch", rendered)
        self.assertNotIn("Hallo zusammen!", rendered)

        # Second household cannot read chat or photo.
        self.assertEqual(self.c_other.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat").status_code, 404)
        self.assertEqual(self.c_other.get(reverse("document_file", args=[self.h1.id, msg.photo_id])).status_code, 404)

    def test_standalone_chat_widget_api_privacy_and_revocation(self):
        ChatMessage.objects.create(household=self.h1, author=self.alex, body="Bin um 18 Uhr da")
        # Create a private Butler turn for Alex; must NEVER appear in any widget snapshot.
        ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.COMPLETED,
            input_text="Private Frage", reply_text="Vertrauliche Butler-Antwort",
        )
        w_login, w_secret = issue_device(self.nicole_u, self.nicole.pk, "Nicoles Widget",
                                         scope=CalendarDevice.Scope.WIDGET)
        cal_login, cal_secret = issue_device(self.nicole_u, self.nicole.pk, "CalDAV",
                                             scope=CalendarDevice.Scope.CALDAV)
        url = reverse("widget_chat")

        # CalDAV cannot read chat widget.
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(cal_login, cal_secret)).status_code, 401)

        # Default preview_mode is count_only: unread count and sender visible, body hidden!
        resp = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["preview_mode"], "count_only")
        self.assertEqual(data["unread_count"], 1)
        self.assertEqual(data["latest_sender"], "Alex")
        self.assertEqual(data["messages"], [])
        self.assertNotIn("Vertrauliche Butler-Antwort", json.dumps(data))

        # Nicole explicitly enables preview mode for her existing widget device (no re-enrollment!).
        device_id = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.WIDGET).pk
        toggle = self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.PREVIEW,
        })
        self.assertEqual(toggle.status_code, 302)
        resp = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        data = resp.json()
        self.assertEqual(data["preview_mode"], "preview")
        self.assertEqual(len(data["messages"]), 1)
        self.assertEqual(data["messages"][0]["body"], "Bin um 18 Uhr da")
        self.assertNotIn("Vertrauliche Butler-Antwort", json.dumps(data))

        # Calendar widget snapshot stays completely intact.
        snap = self.c_nicole.get(reverse("widget_snapshot"), HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(snap.status_code, 200)
        self.assertEqual(snap.json()["schema_version"], 1)

        # Switching to "off" hides even unread count.
        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.OFF,
        })
        off_data = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(off_data["preview_mode"], "off")
        self.assertEqual(off_data["unread_count"], 0)
        self.assertEqual(off_data["messages"], [])

        # Revoking the credential immediately blocks both widgets.
        revoke_device(self.nicole_u, w_login)
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)
        self.assertEqual(self.c_nicole.get(reverse("widget_snapshot"),
                                           HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)

    def test_deep_links_for_chat_and_butler(self):
        r1 = self.c_alex.get(reverse("home") + "?section=chat")
        self.assertEqual(r1.status_code, 302)
        self.assertEqual(r1["Location"], f"/h/{self.h1.id}/?section=chat")
        r2 = self.c_alex.get(reverse("home") + "?section=chat&butler=1")
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(r2["Location"], f"/h/{self.h1.id}/?section=chat&butler=1")
        page = self.c_alex.get(r2["Location"])
        self.assertEqual(page.status_code, 200)
        self.assertTrue(page.context["butler_open"])

    def test_private_butler_lifecycle_isolation_confirm_and_idempotent_share(self):
        m_shared = ChatMessage.objects.create(household=self.h1, author=self.nicole, body="Bitte Fahrradlicht prüfen")
        m_foreign = ChatMessage.objects.create(household=self.h2, author=self.other, body="Fremde Nachricht")

        # Foreign context message is rejected.
        bad = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_foreign.id),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(bad.status_code, 400)

        # Alex asks Butler with explicit single-message context and voice clip.
        audio = SimpleUploadedFile("clip.webm", b"OggS-fake-audio", content_type="audio/webm")
        ask = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe",
            "context_message_id": str(m_shared.id),
            "audio": audio,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask.status_code, 201)
        turn_id = ask.json()["turn"]["id"]

        # Nicole cannot see, poll, confirm, or share Alex's private Butler turn.
        self.assertEqual(self.c_nicole.get(reverse("butler_turn_status", args=[self.h1.id, turn_id])).status_code, 404)
        self.assertEqual(self.c_nicole.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                            {"action": "share"}).status_code, 404)

        # Device API: personal_full for Nicole sees 0 turns; personal_full for Alex sees ONLY Alex's turn + 1 context msg.
        alex_login, alex_secret = issue_device(self.alex_u, self.alex.pk, "Alex Butler",
                                               scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_login, nic_secret = issue_device(self.nicole_u, self.nicole.pk, "Nicole Butler",
                                             scope=CalendarDevice.Scope.FULL_ASSISTANT)
        api_client = _https_client()
        self.assertEqual(api_client.get(reverse("butler_pending"),
                                        HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).json()["turns"], [])
        pending = api_client.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["turns"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], turn_id)
        self.assertEqual(pending[0]["context_message"]["id"], str(m_shared.id))
        self.assertTrue(pending[0]["has_audio"])

        # Nicole's device cannot fetch Alex's audio.
        self.assertEqual(api_client.get(reverse("butler_turn_audio", args=[turn_id]),
                                        HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).status_code, 404)
        self.assertEqual(api_client.get(reverse("butler_turn_audio", args=[turn_id]),
                                        HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).content, b"OggS-fake-audio")

        # Butler returns needs_confirmation -> audio bytes wiped -> Alex confirms -> Butler completes.
        op_id = str(uuid4())
        res1 = api_client.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "needs_confirmation",
                "transcript": "Mach daraus eine Aufgabe",
                "reply_text": "Bitte bestätigen: Aufgabe anlegen?",
                "route_kind": "local_intent",
                "pending_action": {"summary": "Aufgabe anlegen", "payload": {"operation_id": op_id}},
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        )
        self.assertEqual(res1.status_code, 200)
        self.assertIsNone(ButlerTurn.objects.get(pk=turn_id).audio_data)

        conf = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(conf.status_code, 200)
        self.assertEqual(conf.json()["turn"]["status"], "confirmed")

        res2 = api_client.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "completed",
                "reply_text": "Erledigt: Aufgabe „Fahrradlicht prüfen“ angelegt.",
                "route_kind": "local_intent",
                "executed_operation_id": op_id,
                "executed_summary": "Aufgabe angelegt",
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        )
        self.assertEqual(res2.status_code, 200)

        # Alex explicitly shares Butler reply into household chat; clicking share twice is idempotent.
        s1 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        s2 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        self.assertEqual(s1.status_code, 200)
        self.assertEqual(s2.status_code, 200)
        self.assertEqual(s1.json()["message"]["id"], s2.json()["message"]["id"])
        self.assertEqual(ChatMessage.objects.filter(household=self.h1, sender_kind="butler").count(), 1)

    def test_restore_invalidation_cancels_pending_butler_turns(self):
        turn = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Pending before backup", audio_data=b"bytes",
        )
        call_command("invalidate_restored_access", "--confirm-restored-database", stdout=StringIO())
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.CANCELLED)
        self.assertIsNone(turn.audio_data)
