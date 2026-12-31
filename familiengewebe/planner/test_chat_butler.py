"""Two-member verification for Familienchat, opt-in chat widget, and Butler grants."""
import base64
from io import StringIO
import json
from threading import Barrier, Thread
from unittest import skipUnless
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from .calendar_devices import issue_device, revoke_device
from .changes import render_changes
from .chat import OperationConflict, create_butler_turn, post_message
from .models import (
    ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChangeNotice, ChatMessage,
    ChatReadState, Document, Household, Membership, WidgetChatSettings,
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

    def test_human_chat_notifications_off_by_default_request_id_and_monotonic_read(self):
        # Chat notifications default to OFF.
        self.assertFalse(self.nicole.notify_chat)

        req_id = str(uuid4())
        photo = SimpleUploadedFile("bild.png", PNG_1X1, content_type="image/png")
        r1 = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Hallo zusammen!", "photo": photo, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1.status_code, 201)
        msg1_id = r1.json()["message"]["id"]

        # Exact retry with the same request_id is idempotent (no duplicate message).
        photo_retry = SimpleUploadedFile("bild.png", PNG_1X1, content_type="image/png")
        r1_dup = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Hallo zusammen!", "photo": photo_retry, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1_dup.status_code, 200)
        self.assertEqual(r1_dup.json()["message"]["id"], msg1_id)
        self.assertTrue(r1_dup.json()["replayed"])
        self.assertEqual(ChatMessage.objects.count(), 1)

        # Conflicting payload under the same request_id is rejected with 409.
        r1_conflict = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Anderer Text", "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1_conflict.status_code, 409)

        # Because Nicole's notify_chat defaults to False, no chat ChangeNotice was queued yet.
        self.assertEqual(ChangeNotice.objects.filter(member=self.nicole, category="chat").count(), 0)

        # Nicole enables chat notifications -> second message queues a discreet coalesced notice without text.
        self.nicole.notify_chat = True
        self.nicole.save(update_fields=["notify_chat"])
        r2 = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Zweite Nachricht", "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r2.status_code, 201)
        msg2_id = r2.json()["message"]["id"]
        notices = list(ChangeNotice.objects.filter(member=self.nicole, category="chat"))
        self.assertEqual(len(notices), 1)
        rendered = render_changes(self.nicole, notices)
        self.assertIn("Familiengespräch", rendered)
        self.assertNotIn("Zweite Nachricht", rendered)

        # GET never mutates read state!
        chat_page = self.c_nicole.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat")
        self.assertEqual(chat_page.status_code, 200)
        self.assertEqual(chat_page.context["chat_unread"], 2)
        self.assertFalse(ChatReadState.objects.filter(member=self.nicole).exists())
        msgs_json = self.c_nicole.get(reverse("chat_messages_json", args=[self.h1.id]))
        self.assertEqual(msgs_json.json()["unread_count"], 2)
        self.assertFalse(ChatReadState.objects.filter(member=self.nicole).exists())

        # Explicit POST advances read state monotonically up to msg1, then msg2.
        ack1 = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                  {"last_message_id": msg1_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack1.status_code, 200)
        self.assertEqual(ack1.json()["unread_count"], 1)
        ack2 = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                  {"last_message_id": msg2_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack2.status_code, 200)
        self.assertEqual(ack2.json()["unread_count"], 0)
        # Re-posting an older message ID never moves read state backwards.
        ack_old = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                     {"last_message_id": msg1_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack_old.status_code, 200)
        self.assertEqual(ack_old.json()["unread_count"], 0)

        # Shared photo visible to Nicole, denied to second household; non-images rejected.
        msg1 = ChatMessage.objects.get(pk=msg1_id)
        self.assertEqual(msg1.photo.visibility, Document.Visibility.SHARED)
        self.assertEqual(self.c_nicole.get(reverse("document_file", args=[self.h1.id, msg1.photo_id])).status_code, 200)
        self.assertEqual(self.c_other.get(reverse("document_file", args=[self.h1.id, msg1.photo_id])).status_code, 404)
        self.assertEqual(self.c_other.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat").status_code, 404)
        bad = SimpleUploadedFile("note.txt", b"plain text", content_type="text/plain")
        self.assertEqual(self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {"photo": bad}).status_code, 400)

    def test_existing_widget_credential_requires_explicit_chat_opt_in_and_levels(self):
        ChatMessage.objects.create(household=self.h1, author=self.alex, body="Bin um 18 Uhr da")
        ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.COMPLETED,
            input_text="Private Frage", reply_text="Vertrauliche Butler-Antwort",
        )
        w_login, w_secret = issue_device(self.nicole_u, self.nicole.pk, "Altes Widget",
                                         scope=CalendarDevice.Scope.WIDGET)
        cal_login, cal_secret = issue_device(self.nicole_u, self.nicole.pk, "CalDAV",
                                             scope=CalendarDevice.Scope.CALDAV)
        url = reverse("widget_chat")

        # CalDAV cannot access chat widget (401).
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(cal_login, cal_secret)).status_code, 401)

        # Existing widget credential WITHOUT explicit opt-in gets 403 and NO chat payload!
        ungranted = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(ungranted.status_code, 403)
        self.assertEqual(ungranted.json(), {"error": "chat_not_enabled"})
        # Meanwhile the existing calendar widget snapshot still works unchanged!
        snap = self.c_nicole.get(reverse("widget_snapshot"), HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(snap.status_code, 200)

        device_id = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.WIDGET).pk

        # Mode 1: count_only -> ONLY unread_count and latest_at; NO sender, NO text!
        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.COUNT_ONLY,
        })
        d1 = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(d1["preview_mode"], "count_only")
        self.assertEqual(d1["unread_count"], 1)
        self.assertIsNotNone(d1["latest_at"])
        self.assertEqual(d1["latest_sender"], "")
        self.assertEqual(d1["messages"], [])

        # Mode 2: sender -> unread_count + latest_at + latest_sender; NO message text!
        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.SENDER,
        })
        d2 = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(d2["preview_mode"], "sender")
        self.assertEqual(d2["latest_sender"], "Alex")
        self.assertEqual(d2["messages"], [])

        # Mode 3: preview -> shared messages only; private Butler turns NEVER appear.
        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.PREVIEW,
        })
        d3 = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(len(d3["messages"]), 1)
        self.assertEqual(d3["messages"][0]["body"], "Bin um 18 Uhr da")
        self.assertNotIn("Vertrauliche Butler-Antwort", json.dumps(d3))

        # Turning back to off returns 403 without payload again.
        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.OFF,
        })
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 403)

        # Revoking the credential immediately returns 401 on both endpoints.
        revoke_device(self.nicole_u, w_login)
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)
        self.assertEqual(self.c_nicole.get(reverse("widget_snapshot"),
                                           HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)

    def test_butler_requires_explicit_device_grant_old_personal_full_denied(self):
        m_shared = ChatMessage.objects.create(household=self.h1, author=self.nicole, body="Bitte Fahrradlicht prüfen")
        m_foreign = ChatMessage.objects.create(household=self.h2, author=self.other, body="Fremde Nachricht")

        # Foreign context message and external_public+context are rejected.
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_foreign.id),
        }, HTTP_ACCEPT="application/json").status_code, 400)
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Frage", "context_message_id": str(m_shared.id), "allow_external_public": "yes",
        }, HTTP_ACCEPT="application/json").status_code, 400)

        # Stable request_id deduplicates retries and rejects conflicting payloads.
        req_id = str(uuid4())
        audio = SimpleUploadedFile("clip.webm", b"OggS-fake-audio", content_type="audio/webm")
        ask = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": audio, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask.status_code, 201)
        turn_id = ask.json()["turn"]["id"]

        ask_dup = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_dup.status_code, 200)
        self.assertEqual(ask_dup.json()["turn"]["id"], turn_id)
        self.assertTrue(ask_dup.json()["replayed"])
        self.assertEqual(ButlerTurn.objects.count(), 1)

        ask_conflict = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Ganz andere Anfrage", "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_conflict.status_code, 409)

        # Nicole cannot view, confirm, cancel or share Alex's turn.
        self.assertEqual(self.c_nicole.get(reverse("butler_turn_status", args=[self.h1.id, turn_id])).status_code, 404)
        self.assertEqual(self.c_nicole.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                            {"action": "share"}).status_code, 404)

        # Old personal_full credentials WITHOUT explicit ButlerDeviceGrant are DENIED (403)!
        alex_login, alex_secret = issue_device(self.alex_u, self.alex.pk, "Alter Familienweber",
                                               scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_login, nic_secret = issue_device(self.nicole_u, self.nicole.pk, "Nicoles Butler",
                                             scope=CalendarDevice.Scope.FULL_ASSISTANT)
        api = _https_client()
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 403)
        self.assertEqual(api.get(reverse("butler_turn_detail", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 403)
        self.assertEqual(api.get(reverse("butler_turn_audio", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 403)
        # Meanwhile that same old personal_full credential STILL works on /api/v1/calendar-assistant/!
        self.assertEqual(api.get(reverse("calendar_assistant"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 200)

        # Explicitly grant Butler access to Alex's and Nicole's devices via Gerätezugänge UI.
        alex_dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_dev = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        self.assertEqual(self.c_alex.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "butler_grant", "device_id": str(alex_dev.pk), "enabled": "1",
        }).status_code, 302)
        ButlerDeviceGrant.objects.create(device=nic_dev)

        # Nicole's Butler-granted device sees 0 turns and 404 on Alex's turn/audio.
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).json()["turns"], [])
        self.assertEqual(api.get(reverse("butler_turn_detail", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).status_code, 404)
        self.assertEqual(api.get(reverse("butler_turn_audio", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).status_code, 404)

        # Alex's Butler-granted device sees ONLY Alex's turn, audio, and live detail.
        pending = api.get(reverse("butler_pending"),
                          HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["turns"]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["id"], turn_id)
        self.assertFalse(pending[0]["allow_external_public"])
        self.assertEqual(api.get(reverse("butler_turn_detail", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["status"], "pending")
        self.assertEqual(api.get(reverse("butler_turn_audio", args=[turn_id]),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).content, b"OggS-fake-audio")

        # Confirmation + result + idempotent sharing + independent grant withdrawal.
        op_id = str(uuid4())
        self.assertEqual(api.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "needs_confirmation", "transcript": "Mach daraus eine Aufgabe",
                "reply_text": "Bitte bestätigen?", "route_kind": "local_intent",
                "pending_action": {"summary": "Aufgabe anlegen", "payload": {"operation_id": op_id}},
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        ).status_code, 200)
        self.assertIsNone(ButlerTurn.objects.get(pk=turn_id).audio_data)

        conf = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(conf.json()["turn"]["status"], "confirmed")

        self.assertEqual(api.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "completed", "reply_text": "Erledigt.",
                "route_kind": "local_intent", "executed_operation_id": op_id, "executed_summary": "Aufgabe angelegt",
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        ).status_code, 200)

        s1 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        s2 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        self.assertEqual(s1.json()["message"]["id"], s2.json()["message"]["id"])

        # Withdrawing ButlerDeviceGrant blocks /api/v1/butler/* again while keeping calendar-assistant alive.
        self.c_alex.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "butler_grant", "device_id": str(alex_dev.pk), "enabled": "0",
        })
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 403)
        self.assertEqual(api.get(reverse("calendar_assistant"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 200)

    def test_deep_links_and_restore_invalidation(self):
        r1 = self.c_alex.get(reverse("home") + "?section=chat")
        self.assertEqual(r1.status_code, 302)
        self.assertEqual(r1["Location"], f"/h/{self.h1.id}/?section=chat")
        r2 = self.c_alex.get(reverse("home") + "?section=chat&butler=1")
        self.assertEqual(r2.status_code, 302)
        self.assertEqual(r2["Location"], f"/h/{self.h1.id}/?section=chat&butler=1")
        issue_device(self.alex_u, self.alex.pk, "Butler Grant vor Restore",
                     scope=CalendarDevice.Scope.FULL_ASSISTANT)
        dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(device=dev)
        turn = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Pending before backup", audio_data=b"bytes",
        )
        call_command("invalidate_restored_access", "--confirm-restored-database", stdout=StringIO())
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.CANCELLED)
        self.assertIsNone(turn.audio_data)
        self.assertFalse(ButlerDeviceGrant.objects.exists())


@skipUnless(connection.vendor == "postgresql", "real concurrent PostgreSQL transaction test")
class ConcurrentChatAndButlerTests(TransactionTestCase):
    def test_concurrent_same_request_id_creates_exactly_one_message_and_one_turn(self):
        User = get_user_model()
        h = Household.objects.create(name="Concurrent Haushalt")
        u = User.objects.create_user(username="conc_alex", password="Password123!", first_name="Alex")
        member = Membership.objects.create(household=h, user=u)

        msg_req = uuid4()
        barrier1 = Barrier(2)
        msg_ids = []
        msg_errors = []

        def send_worker():
            try:
                m = Membership.objects.get(pk=member.pk)
                barrier1.wait(timeout=5)
                msg, _replayed = post_message(m, "Gleichzeitige Nachricht", request_id=msg_req)
                msg_ids.append(msg.id)
            except Exception as err:
                msg_errors.append(err)
            finally:
                connections.close_all()

        t1, t2 = Thread(target=send_worker, daemon=True), Thread(target=send_worker, daemon=True)
        t1.start()
        t2.start()
        t1.join(10)
        t2.join(10)
        self.assertEqual(msg_errors, [])
        self.assertEqual(len(msg_ids), 2)
        self.assertEqual(msg_ids[0], msg_ids[1])
        self.assertEqual(ChatMessage.objects.filter(household=h).count(), 1)
        with self.assertRaises(OperationConflict):
            post_message(member, "Konflikttext", request_id=msg_req)

        turn_req = uuid4()
        barrier2 = Barrier(2)
        turn_ids = []
        turn_errors = []

        def butler_worker():
            try:
                m = Membership.objects.get(pk=member.pk)
                barrier2.wait(timeout=5)
                turn, _replayed = create_butler_turn(m, input_text="Setz Milch auf die Einkaufsliste",
                                                     request_id=turn_req)
                turn_ids.append(turn.id)
            except Exception as err:
                turn_errors.append(err)
            finally:
                connections.close_all()

        b1, b2 = Thread(target=butler_worker, daemon=True), Thread(target=butler_worker, daemon=True)
        b1.start()
        b2.start()
        b1.join(10)
        b2.join(10)
        self.assertEqual(turn_errors, [])
        self.assertEqual(len(turn_ids), 2)
        self.assertEqual(turn_ids[0], turn_ids[1])
        self.assertEqual(ButlerTurn.objects.filter(household=h).count(), 1)
        with self.assertRaises(OperationConflict):
            create_butler_turn(member, input_text="Andere Anfrage", request_id=turn_req)
