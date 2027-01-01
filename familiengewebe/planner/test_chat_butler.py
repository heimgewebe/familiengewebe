"""Two-member, real-view, and PostgreSQL concurrency verification for Familienchat, widgets, and Butler."""
import base64
from datetime import timedelta
import importlib.util
import io
from io import StringIO
import json
from pathlib import Path
from threading import Barrier, Thread
from time import sleep
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4
import wave

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import Client, LiveServerTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ..butler import ButlerApiClient, ButlerEngine, ButlerTransportError
from . import documents as docs
from .calendar_devices import issue_device, revoke_device
from .changes import render_changes
from .chat import (
    BUTLER_HEARTBEAT_TTL, ButlerUnavailableError, OperationConflict, butler_availability,
    cancel_butler_turn, confirm_butler_turn, create_butler_turn, mark_read_through,
    post_message, unread_count,
)
from .models import (
    ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChangeNotice, ChatMessage,
    ChatReadState, Document, Event, Household, Membership, ShoppingItem, Task,
    WidgetChatSettings,
)

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _basic(login, secret):
    return "Basic " + base64.b64encode(f"{login}:{secret}".encode()).decode()


def _sample_wav(frames=220, rate=22050):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x01\x00" * frames)
    return buf.getvalue()


class _HttpsClient(Client):
    def get(self, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        kwargs.setdefault("secure", True)
        return super().post(*args, **kwargs)


def _https_client():
    return _HttpsClient()


class _StubLLM:
    def available_models(self):
        return ["nabu-qwen38-q3-text-renderer35:20261124"]

    def generate(self, prompt, *, system_prompt):
        return "Lokale Antwort", "nabu-qwen38-q3-text-renderer35:20261124"

    def propose(self, prompt, *, system_prompt):
        from tests.test_butler_engine import fixture_proposal
        return fixture_proposal(prompt, system_prompt=system_prompt)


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

    def test_0026_turn_insert_after_voice_migration(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        old = MigrationExecutor(connection).loader.project_state([("planner", "0026_family_chat_and_butler")])
        old_turn = old.apps.get_model("planner", "ButlerTurn")
        row = old_turn.objects.create(household_id=self.h1.pk, member_id=self.alex.pk, input_text="Hallo")
        current = ButlerTurn.objects.get(pk=row.pk)
        self.assertEqual(current.reply_audio_mime, "")
        self.assertFalse(current.want_voice_reply)

    def test_human_chat_notifications_off_by_default_request_id_and_monotonic_read(self):
        self.assertFalse(self.nicole.notify_chat)

        req_id = str(uuid4())
        photo = SimpleUploadedFile("bild.png", PNG_1X1, content_type="image/png")
        r1 = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Hallo zusammen!", "photo": photo, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1.status_code, 201)
        msg1_id = r1.json()["message"]["id"]

        photo_retry = SimpleUploadedFile("bild.png", PNG_1X1, content_type="image/png")
        r1_dup = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Hallo zusammen!", "photo": photo_retry, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1_dup.status_code, 200)
        self.assertEqual(r1_dup.json()["message"]["id"], msg1_id)
        self.assertTrue(r1_dup.json()["replayed"])
        self.assertEqual(ChatMessage.objects.count(), 1)

        r1_conflict = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Anderer Text", "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r1_conflict.status_code, 409)

        self.assertEqual(ChangeNotice.objects.filter(member=self.nicole, category="chat").count(), 0)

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

        # M2 / Dot #7: Nicole sending her own message MUST NOT mark Alex's 2 unseen messages as read!
        r_nic = self.c_nicole.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Eigene Antwort ohne Vorab-Refresh", "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r_nic.status_code, 201)
        self.assertEqual(unread_count(self.nicole), 2)
        self.assertEqual(unread_count(self.alex), 1)

        # Explicit POST advances read state monotonically up to msg1, then msg2.
        ack1 = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                  {"last_message_id": msg1_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack1.status_code, 200)
        self.assertEqual(ack1.json()["unread_count"], 1)
        ack2 = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                  {"last_message_id": msg2_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack2.status_code, 200)
        self.assertEqual(ack2.json()["unread_count"], 0)
        ack_old = self.c_nicole.post(reverse("chat_mark_read", args=[self.h1.id]),
                                     {"last_message_id": msg1_id}, HTTP_ACCEPT="application/json")
        self.assertEqual(ack_old.status_code, 200)
        self.assertEqual(ack_old.json()["unread_count"], 0)

        msg1 = ChatMessage.objects.get(pk=msg1_id)
        self.assertEqual(msg1.photo.visibility, Document.Visibility.SHARED)
        self.assertEqual(self.c_nicole.get(reverse("document_file", args=[self.h1.id, msg1.photo_id])).status_code, 200)
        self.assertEqual(self.c_other.get(reverse("document_file", args=[self.h1.id, msg1.photo_id])).status_code, 404)
        self.assertEqual(self.c_other.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat").status_code, 404)
        bad = SimpleUploadedFile("note.txt", b"plain text", content_type="text/plain")
        self.assertEqual(self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {"photo": bad}).status_code, 400)

    def test_chat_photo_list_defers_binary_without_breaking_metadata_or_download(self):
        from .chat import recent_messages, serialize_message
        self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Synthetisches Foto",
            "photo": SimpleUploadedFile("test.png", PNG_1X1, content_type="image/png"),
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        rows, _ = recent_messages(self.nicole)
        self.assertEqual(len(rows), 1)
        message = rows[0]
        self.assertIn("data", message.photo.get_deferred_fields())
        with self.assertNumQueries(0):
            metadata = serialize_message(message, self.h1.id, member=self.nicole)
        self.assertEqual(metadata["photo_id"], str(message.photo_id))
        self.assertEqual(metadata["photo_name"], "foto.png")
        result = self.c_nicole.get(reverse("chat_messages_json", args=[self.h1.id]))
        self.assertEqual(result.status_code, 200)
        # Loading the actual photo remains a separately authorized operation.
        self.assertEqual(self.c_nicole.get(
            reverse("document_file", args=[self.h1.id, message.photo_id])).status_code, 200)

    def test_b4_b9_private_document_isolation_and_photo_only_removal(self):
        # B4: Private document with identical bytes stays private and never leaks its private filename!
        priv_doc, created = docs.store(self.alex, PNG_1X1, "Befund-vertraulich.png")
        self.assertTrue(created)
        self.assertEqual(priv_doc.visibility, Document.Visibility.PRIVATE)
        self.assertFalse(priv_doc.chat_copy)

        r_chat = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "",
            "photo": SimpleUploadedFile("geheimer-name.png", PNG_1X1, content_type="image/png"),
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(r_chat.status_code, 201)
        msg_data = r_chat.json()["message"]
        msg_obj = ChatMessage.objects.get(pk=msg_data["id"])

        priv_doc.refresh_from_db()
        self.assertEqual(priv_doc.visibility, Document.Visibility.PRIVATE)
        self.assertEqual(priv_doc.filename, "Befund-vertraulich.png")
        self.assertNotEqual(msg_obj.photo_id, priv_doc.pk)
        self.assertEqual(msg_obj.photo.filename, "foto.png")
        self.assertTrue(msg_obj.photo.chat_copy)
        # Nicole cannot access Alex's private document, but CAN view the separate chat photo copy:
        self.assertEqual(self.c_nicole.get(reverse("document_file", args=[self.h1.id, priv_doc.pk])).status_code, 404)
        self.assertEqual(self.c_nicole.get(reverse("document_file", args=[self.h1.id, msg_obj.photo_id])).status_code, 200)

        # B9 path 1: Deleting photo-only chat message's document via Unterlagen UI succeeds (302, no 500)
        # and atomically replaces empty body with '[Foto entfernt]'.
        del_resp = self.c_alex.post(
            reverse("document_action", args=[self.h1.id, msg_obj.photo_id]),
            {"action": "delete", "confirm": "yes"},
        )
        self.assertEqual(del_resp.status_code, 302)
        msg_obj.refresh_from_db()
        self.assertIsNone(msg_obj.photo_id)
        self.assertEqual(msg_obj.body, "[Foto entfernt]")
        # Private document remains untouched!
        priv_doc.refresh_from_db()
        self.assertEqual(priv_doc.visibility, Document.Visibility.PRIVATE)

        # B9 path 2: Direct 'Foto entfernen' button in Chat UI works for photo-only message too
        # and rejects foreign member attempts (404).
        r_chat2 = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "",
            "photo": SimpleUploadedFile("zwei.png", PNG_1X1, content_type="image/png"),
        }, HTTP_ACCEPT="application/json")
        msg2_id = r_chat2.json()["message"]["id"]
        self.assertEqual(
            self.c_nicole.post(reverse("chat_remove_photo", args=[self.h1.id, msg2_id]),
                               HTTP_ACCEPT="application/json").status_code,
            404,
        )
        rm_ok = self.c_alex.post(reverse("chat_remove_photo", args=[self.h1.id, msg2_id]),
                                 HTTP_ACCEPT="application/json")
        self.assertEqual(rm_ok.status_code, 200)
        self.assertEqual(rm_ok.json()["message"]["body"], "[Foto entfernt]")
        self.assertIsNone(rm_ok.json()["message"]["photo_id"])

    @override_settings(ALLOWED_HOSTS=["familie.example.ts.net", "testserver"])
    def test_b8_four_change_categories_deliver_and_ack_end_to_end(self):
        self.nicole.notify_events = True
        self.nicole.notify_tasks = True
        self.nicole.notify_shopping = True
        self.nicole.notify_chat = True
        self.nicole.save()

        ev = Event.objects.create(owner=self.alex, title="Gemeinsamer Termin", visibility="shared",
                                  start="2027-01-10", end="2027-01-11")
        tk = Task.objects.create(owner=self.alex, title="Gemeinsame Aufgabe", visibility="shared")
        sh = ShoppingItem.objects.create(owner=self.alex, title="Milch", visibility="shared")
        post_message(self.alex, "Hallo Haushalt")
        from .changes import enqueue_change
        enqueue_change(self.alex, Event, is_shared=True, action="added", entry_id=ev.pk)
        enqueue_change(self.alex, Task, is_shared=True, action="added", entry_id=tk.pk)
        enqueue_change(self.alex, ShoppingItem, is_shared=True, action="added", entry_id=sh.pk)
        self.assertEqual(ChangeNotice.objects.filter(member=self.nicole).count(), 4)

        spec = importlib.util.spec_from_file_location(
            "family_briefing_delivery_e2e",
            Path(__file__).resolve().parents[2] / "deploy" / "family-briefing.py",
        )
        delivery = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(delivery)

        def fake_change_cmd(member_id, *args):
            out = StringIO()
            with override_settings(ALLOWED_HOSTS=["familie.example.ts.net"]):
                call_command("family_changes", "--member-id", str(member_id), *args, stdout=out)
            return json.loads(out.getvalue())

        dest = {"topic": "a" * 32, "username": f"family-send-{self.nicole.pk}", "token": "tk_" + "b" * 29}
        with patch.object(delivery, "require_sender_account", new=lambda *_: None), \
                patch.object(delivery, "change_command", side_effect=fake_change_cmd), \
                patch.object(delivery, "publish", return_value=200) as pub:
            self.assertEqual(delivery.deliver_changes({str(self.nicole.pk): dest}), (1, 0))
            self.assertEqual(len(pub.call_args.args[1]["generations"]), 4)
        self.assertEqual(ChangeNotice.objects.filter(member=self.nicole).count(), 0)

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

        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(cal_login, cal_secret)).status_code, 401)
        ungranted = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(ungranted.status_code, 403)
        self.assertEqual(ungranted.json(), {"error": "chat_not_enabled"})
        snap = self.c_nicole.get(reverse("widget_snapshot"), HTTP_AUTHORIZATION=_basic(w_login, w_secret))
        self.assertEqual(snap.status_code, 200)

        device_id = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.WIDGET).pk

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

        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.SENDER,
        })
        d2 = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(d2["preview_mode"], "sender")
        self.assertEqual(d2["latest_sender"], "Alex")
        self.assertEqual(d2["messages"], [])

        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.PREVIEW,
        })
        d3 = self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).json()
        self.assertEqual(len(d3["messages"]), 1)
        self.assertEqual(d3["messages"][0]["body"], "Bin um 18 Uhr da")
        self.assertNotIn("Vertrauliche Butler-Antwort", json.dumps(d3))

        self.c_nicole.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "widget_chat_preview", "device_id": str(device_id),
            "preview_mode": WidgetChatSettings.PreviewMode.OFF,
        })
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 403)

        revoke_device(self.nicole_u, w_login)
        self.assertEqual(self.c_nicole.get(url, HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)
        self.assertEqual(self.c_nicole.get(reverse("widget_snapshot"),
                                           HTTP_AUTHORIZATION=_basic(w_login, w_secret)).status_code, 401)

    def test_butler_grants_audio_digest_m4_m5_and_expiry_dot5(self):
        m_shared = ChatMessage.objects.create(household=self.h1, author=self.nicole, body="Bitte Fahrradlicht prüfen")
        m_foreign = ChatMessage.objects.create(household=self.h2, author=self.other, body="Fremde Nachricht")

        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_foreign.id),
        }, HTTP_ACCEPT="application/json").status_code, 400)
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Frage", "context_message_id": str(m_shared.id), "allow_external_public": "yes",
        }, HTTP_ACCEPT="application/json").status_code, 400)

        # M5: > 2 MiB audio rejected cleanly; 1.5 MiB audio accepted!
        too_big = SimpleUploadedFile("big.webm", b"O" * (2 * 1024 * 1024 + 10), content_type="audio/webm")
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "audio": too_big,
        }, HTTP_ACCEPT="application/json").status_code, 400)

        # Without an authorized, freshly polling Butler worker, no silent PENDING turn is created.
        req_id = str(uuid4())
        clip_bytes = b"OggS-1500kb-" + (b"a" * (1500 * 1024))
        offline_ask = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": SimpleUploadedFile("clip.webm", clip_bytes, content_type="audio/webm"),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(offline_ask.status_code, 503)
        self.assertFalse(offline_ask.json()["butler_availability"]["available"])
        self.assertEqual(ButlerTurn.objects.count(), 0)

        alex_login, alex_secret = issue_device(self.alex_u, self.alex.pk, "Alter Familienweber",
                                               scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_login, nic_secret = issue_device(self.nicole_u, self.nicole.pk, "Nicoles Butler",
                                             scope=CalendarDevice.Scope.FULL_ASSISTANT)
        api = _https_client()
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 403)
        self.assertEqual(api.get(reverse("calendar_assistant"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).status_code, 200)
        # Regular calendar_assistant access never counts as a Butler heartbeat.
        self.assertFalse(butler_availability(self.alex)["available"])

        alex_dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_dev = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        self.c_alex.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "butler_grant", "device_id": str(alex_dev.pk), "enabled": "1",
        })
        ButlerDeviceGrant.objects.create(device=nic_dev)
        # A newly granted device without a real worker poll is still not reachable.
        self.assertFalse(butler_availability(self.alex)["available"])
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Noch ohne Poll",
        }, HTTP_ACCEPT="application/json").status_code, 503)
        self.assertEqual(ButlerTurn.objects.count(), 0)

        # Nicole's worker poll only activates Nicole, never Alex.
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).json()["turns"], [])
        self.assertTrue(butler_availability(self.nicole)["available"])
        self.assertFalse(butler_availability(self.alex)["available"])

        # Alex's worker poll activates Alex's Butler grant.
        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["turns"], [])
        self.assertTrue(butler_availability(self.alex)["available"])

        # M4 / Dot #6: Audio SHA-256 is part of request_id identity (even after audio_data is scrubbed)!
        audio1 = SimpleUploadedFile("clip.webm", clip_bytes, content_type="audio/webm")
        ask = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": audio1, "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask.status_code, 201)
        turn_id = ask.json()["turn"]["id"]

        # Identical audio + text under same request_id -> 200 replay:
        ask_dup = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": SimpleUploadedFile("clip.webm", clip_bytes, content_type="audio/webm"),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_dup.status_code, 200)
        self.assertTrue(ask_dup.json()["replayed"])

        # Different audio bytes under same request_id -> 409 conflict!
        ask_diff_audio = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": SimpleUploadedFile("clip.webm", b"OggS-different-recording", content_type="audio/webm"),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_diff_audio.status_code, 409)

        # Missing audio on retry when original had audio -> 409 conflict!
        ask_no_audio = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_no_audio.status_code, 409)

        # Nicole cannot view, confirm, cancel or share Alex's turn.
        self.assertEqual(self.c_nicole.get(reverse("butler_turn_status", args=[self.h1.id, turn_id])).status_code, 404)
        self.assertEqual(self.c_nicole.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                            {"action": "share"}).status_code, 404)

        self.assertEqual(api.get(reverse("butler_pending"),
                                 HTTP_AUTHORIZATION=_basic(nic_login, nic_secret)).json()["turns"], [])
        self.assertEqual(len(api.get(reverse("butler_pending"),
                                     HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["turns"]), 1)
        self.assertEqual(len(api.get(reverse("butler_turn_audio", args=[turn_id]),
                                     HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).content), len(clip_bytes))

        # Dot #5 & H2: An old (>15 min) unexecuted PENDING turn expires automatically & scrubs audio_data!
        stale_turn = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Setz Milch auf die Einkaufsliste", audio_data=b"stale-voice",
        )
        ButlerTurn.objects.filter(pk=stale_turn.pk).update(created_at=timezone.now() - timedelta(minutes=20))
        pending_after = api.get(reverse("butler_pending"),
                                HTTP_AUTHORIZATION=_basic(alex_login, alex_secret)).json()["turns"]
        self.assertNotIn(str(stale_turn.pk), [p["id"] for p in pending_after])
        stale_turn.refresh_from_db()
        self.assertEqual(stale_turn.status, ButlerTurn.Status.FAILED)
        self.assertIsNone(stale_turn.audio_data)

        # Confirmation + result + route_label (M16) + idempotent sharing
        op_id = str(uuid4())
        self.assertEqual(api.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "needs_confirmation", "transcript": "Mach daraus eine Aufgabe",
                "reply_text": "Bitte bestätigen?", "route_kind": "local_intent",
                "pending_action": {"summary": "Gemeinsame Aufgabe anlegen", "payload": {"operation_id": op_id}},
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        ).status_code, 200)
        self.assertIsNone(ButlerTurn.objects.get(pk=turn_id).audio_data)
        # Even after audio_data is None, identical audio replay still matches payload_sha256 (200) & diff audio 409!
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Mach daraus eine Aufgabe", "context_message_id": str(m_shared.id),
            "audio": SimpleUploadedFile("clip.webm", clip_bytes, content_type="audio/webm"),
            "request_id": req_id,
        }, HTTP_ACCEPT="application/json").status_code, 200)

        conf = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                                {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(conf.json()["turn"]["status"], "confirmed")

        self.assertEqual(api.post(
            reverse("butler_turn_result", args=[turn_id]),
            data=json.dumps({
                "status": "completed", "reply_text": "Erledigt.",
                "route_kind": "local_intent", "executed_operation_id": op_id,
                "executed_summary": "Gemeinsame Aufgabe angelegt",
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION=_basic(alex_login, alex_secret),
        ).status_code, 200)
        st_json = self.c_alex.get(reverse("butler_turn_status", args=[self.h1.id, turn_id])).json()["turn"]
        self.assertEqual(st_json["route_label"], "Direktbefehl (lokal)")

        # Sharing into chat does NOT advance Alex's read cursor past unseen messages from Nicole (M2 / Dot #7):
        ChatMessage.objects.create(household=self.h1, author=self.nicole, body="Ungelesen von Nicole")
        self.assertEqual(unread_count(self.alex), 2)  # m_shared + Ungelesen von Nicole
        s1 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        s2 = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, turn_id]),
                              {"action": "share"}, HTTP_ACCEPT="application/json")
        self.assertEqual(s1.json()["message"]["id"], s2.json()["message"]["id"])
        self.assertEqual(unread_count(self.alex), 2)

    def test_m6_deep_links_and_restore_invalidates_confirmations_and_clarifications(self):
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

        t_pending = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Pending", audio_data=b"bytes",
        )
        t_confirm = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.NEEDS_CONFIRMATION,
            input_text="Lösche Aufgabe", reply_text="Bestätigen?",
            pending_action={"mode": "confirm", "summary": "Löschen", "payload": {"operation_id": str(uuid4())}},
        )
        t_clarify = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.NEEDS_CLARIFICATION,
            input_text="Leg Termin an", reply_text="Welches Datum?",
            pending_action={"mode": "clarify", "draft": {"kind": "event", "missing": "day"}},
        )
        call_command("invalidate_restored_access", "--confirm-restored-database", stdout=StringIO())
        for turn in (t_pending, t_confirm, t_clarify):
            turn.refresh_from_db()
            self.assertEqual(turn.status, ButlerTurn.Status.CANCELLED)
            self.assertIsNone(turn.audio_data)
            self.assertIsNone(turn.pending_action)
        self.assertFalse(ButlerDeviceGrant.objects.exists())
        self.assertFalse(butler_availability(self.alex)["available"])
        # Restore also ends existing browser sessions: the old session is sent to login.
        stale = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, t_confirm.id]),
                                 {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertNotEqual(stale.status_code, 200)
        # After a fresh login, confirming t_confirm still does nothing:
        self.c_alex.force_login(self.alex_u)
        after_conf = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, t_confirm.id]),
                                      {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(after_conf.json()["turn"]["status"], "cancelled")

    def test_butler_liveness_outage_revocation_offline_confirm_and_reconnect_discard(self):
        # Chat UI renders the unified mobile voice button, keeps personal Dot choice intact,
        # and uses plain German labels without a technical model litany.
        page = self.c_alex.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat")
        self.assertEqual(page.status_code, 200)
        html = page.content.decode("utf-8")
        self.assertIn("data-voice-toggle", html)
        self.assertIn("data-voice-stop", html)
        self.assertIn("data-butler-availability-badge", html)
        self.assertIn("data-assistant-choice", html)
        self.assertIn("data-assistant-link", html)
        for model_name in ("Parakeet", "Qwen", "Piper"):
            self.assertNotIn(model_name, html)

        # Human chat works completely even when Butler is not configured/offline.
        human_msg = self.c_alex.post(reverse("chat_send", args=[self.h1.id]), {
            "body": "Menschlicher Chat ohne Butler", "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(human_msg.status_code, 201)
        avail_resp = self.c_alex.get(reverse("butler_availability_status", args=[self.h1.id]))
        self.assertEqual(avail_resp.status_code, 200)
        self.assertFalse(avail_resp.json()["butler_availability"]["available"])
        self.assertEqual(avail_resp.json()["butler_availability"]["state"], "not_configured")

        login, secret = issue_device(self.alex_u, self.alex.pk, "Heim-PC Butler",
                                     scope=CalendarDevice.Scope.FULL_ASSISTANT)
        dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        grant = ButlerDeviceGrant.objects.create(device=dev)
        api = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(login, secret)}
        self.assertEqual(api.get(reverse("butler_pending"), **auth).status_code, 200)
        self.assertTrue(butler_availability(self.alex)["available"])

        # Active confirmation turn + queued pending/confirmed/executing turns before simulated outage.
        t_pending, _ = create_butler_turn(self.alex, input_text="Wartende Anfrage", request_id=uuid4())
        op_id = uuid4()
        t_confirm = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.NEEDS_CONFIRMATION,
            input_text="Milch", reply_text="Bestätigen?",
            pending_action={"mode": "confirm", "summary": "Milch", "payload": {"operation_id": str(op_id)}},
        )
        t_confirmed = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.CONFIRMED,
            input_text="Brot", reply_text="Bestätigt",
            pending_action={"mode": "confirm", "summary": "Brot", "payload": {"operation_id": str(uuid4())}},
        )
        exec_op = uuid4()
        t_executing = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.EXECUTING,
            input_text="Butter", executed_operation_id=exec_op,
            pending_action={"mode": "confirm", "summary": "Butter",
                            "payload": {"kind": "shopping", "action": "create", "operation_id": str(exec_op),
                                        "visibility": "shared", "fields": {"title": "Butter"}}},
        )

        # Simulate stale poll (worker down beyond heartbeat TTL).
        stale_ts = timezone.now() - BUTLER_HEARTBEAT_TTL - timedelta(seconds=5)
        ButlerDeviceGrant.objects.filter(pk=grant.pk).update(last_polled_at=stale_ts)
        self.assertFalse(butler_availability(self.alex)["available"])
        self.assertEqual(butler_availability(self.alex)["state"], "offline")

        # Non-poll Butler endpoints (detail, bind, audio, reply-audio, result) MUST NEVER
        # refresh last_polled_at or bypass the outage reconnect check!
        self.assertEqual(api.get(reverse("butler_turn_detail", args=[t_pending.pk]), **auth).status_code, 200)
        self.assertEqual(api.get(reverse("butler_turn_audio", args=[t_pending.pk]), **auth).status_code, 404)
        self.assertEqual(api.post(
            reverse("butler_turn_bind", args=[t_pending.pk]),
            data=json.dumps({"pending_action": {
                "mode": "execute", "summary": "Test", "payload": {"operation_id": str(uuid4())},
            }}),
            content_type="application/json", **auth,
        ).status_code, 200)
        self.assertEqual(api.post(
            reverse("butler_turn_reply_audio_upload", args=[t_pending.pk]),
            data=_sample_wav(), content_type="audio/wav", **auth,
        ).status_code, 409)
        t_nonpoll = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Nicht-Poll-Result-Test",
        )
        self.assertEqual(api.post(
            reverse("butler_turn_result", args=[t_nonpoll.pk]),
            data=json.dumps({"status": "completed", "reply_text": "Antwort ohne Poll"}),
            content_type="application/json", **auth,
        ).status_code, 200)
        grant.refresh_from_db()
        self.assertEqual(grant.last_polled_at, stale_ts)
        self.assertFalse(butler_availability(self.alex)["available"])

        # Invalid query parameters on /pending/ are rejected (400) without updating last_polled_at.
        self.assertEqual(api.get(reverse("butler_pending") + "?heartbeat=0", **auth).status_code, 400)
        self.assertEqual(api.get(reverse("butler_pending") + "?extra=1", **auth).status_code, 400)
        grant.refresh_from_db()
        self.assertEqual(grant.last_polled_at, stale_ts)

        def seed_expired_audio():
            old = timezone.now() - timedelta(days=1)
            ButlerTurn.objects.filter(pk=t_nonpoll.pk).update(
                created_at=old, updated_at=old, audio_data=b"expired",
                reply_audio_data=_sample_wav(), reply_audio_mime="audio/wav",
            )

        def check_expired_audio():
            t_nonpoll.refresh_from_db()
            self.assertIsNone(t_nonpoll.audio_data)
            self.assertIsNone(t_nonpoll.reply_audio_data)
            self.assertEqual(t_nonpoll.reply_audio_mime, "")

        seed_expired_audio()
        # New ask returns 503 immediately and creates zero new turns.
        before_count = ButlerTurn.objects.count()
        self.assertEqual(self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Darf nicht still warten",
        }, HTTP_ACCEPT="application/json").status_code, 503)
        self.assertEqual(ButlerTurn.objects.count(), before_count)

        check_expired_audio()
        # Read-only turn status reports outage quickly without mutating DB.
        st = self.c_alex.get(reverse("butler_turn_status", args=[self.h1.id, t_pending.pk])).json()
        self.assertFalse(st["butler_availability"]["available"])
        self.assertTrue(st["turn"]["status_note"])
        t_pending.refresh_from_db()
        self.assertEqual(t_pending.status, ButlerTurn.Status.PENDING)

        # Confirming while Butler is offline returns 503 and does NOT queue CONFIRMED; Cancel still works!
        seed_expired_audio()
        offline_confirm = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, t_confirm.pk]),
                                           {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(offline_confirm.status_code, 503)
        check_expired_audio()
        t_confirm.refresh_from_db()
        self.assertEqual(t_confirm.status, ButlerTurn.Status.NEEDS_CONFIRMATION)
        offline_cancel = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, t_confirm.pk]),
                                          {"action": "cancel"}, HTTP_ACCEPT="application/json")
        self.assertEqual(offline_cancel.status_code, 200)
        self.assertEqual(offline_cancel.json()["turn"]["status"], "cancelled")

        # When worker reconnects after outage, unexecuted PENDING & CONFIRMED are discarded,
        # never silently executed later; EXECUTING stays intact for receipt reconciliation!
        reconnect = api.get(reverse("butler_pending"), **auth)
        self.assertEqual(reconnect.status_code, 200)
        returned_ids = [row["id"] for row in reconnect.json()["turns"]]
        self.assertEqual(returned_ids, [str(t_executing.pk)])
        t_pending.refresh_from_db()
        t_confirmed.refresh_from_db()
        t_executing.refresh_from_db()
        self.assertEqual(t_pending.status, ButlerTurn.Status.FAILED)
        self.assertEqual(t_confirmed.status, ButlerTurn.Status.FAILED)
        self.assertEqual(t_executing.status, ButlerTurn.Status.EXECUTING)

        # Removing grant or revoking device immediately marks Butler unavailable even with fresh poll.
        self.assertTrue(butler_availability(self.alex)["available"])
        # Heartbeat-only poll keeps a second member online without fetching or discarding confirmed turns.
        nic_login, nic_secret = issue_device(self.nicole_u, self.nicole.pk, "Nicoles Butler",
                                             scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_dev = CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        nic_grant = ButlerDeviceGrant.objects.create(device=nic_dev, last_polled_at=timezone.now())
        nic_auth = {"HTTP_AUTHORIZATION": _basic(nic_login, nic_secret)}
        nic_confirmed = ButlerTurn.objects.create(
            household=self.h1, member=self.nicole, status=ButlerTurn.Status.CONFIRMED,
            input_text="Hafermilch", reply_text="Bestätigen?",
            pending_action={"mode": "confirm", "summary": "Hafermilch", "payload": {"operation_id": str(uuid4())}},
        )
        # Advance near TTL (45s ago) and send heartbeat-only poll while another member is busy.
        ButlerDeviceGrant.objects.filter(pk=nic_grant.pk).update(
            last_polled_at=timezone.now() - timedelta(seconds=45)
        )
        hb = api.get(reverse("butler_pending") + "?heartbeat=1", **nic_auth)
        self.assertEqual(hb.status_code, 200)
        self.assertEqual(hb.json(), {"schema_version": 1, "heartbeat": True})
        self.assertTrue(butler_availability(self.nicole)["available"])
        nic_confirmed.refresh_from_db()
        self.assertEqual(nic_confirmed.status, ButlerTurn.Status.CONFIRMED)
        # Next regular poll still picks up Nicole's confirmed turn intact!
        nic_poll = api.get(reverse("butler_pending"), **nic_auth)
        self.assertEqual([row["id"] for row in nic_poll.json()["turns"]], [str(nic_confirmed.pk)])

        self.c_alex.post(reverse("calendar_devices", args=[self.h1.id]), {
            "action": "butler_grant", "device_id": str(dev.pk), "enabled": "0",
        })
        self.assertFalse(butler_availability(self.alex)["available"])
        self.assertEqual(api.get(reverse("butler_pending") + "?heartbeat=1", **auth).status_code, 403)
        ButlerDeviceGrant.objects.create(device=dev, last_polled_at=timezone.now())
        self.assertTrue(butler_availability(self.alex)["available"])
        revoke_device(self.alex_u, login)
        self.assertFalse(butler_availability(self.alex)["available"])
        self.assertEqual(api.get(reverse("butler_pending") + "?heartbeat=1", **auth).status_code, 401)
        with self.assertRaises(ButlerUnavailableError):
            create_butler_turn(self.alex, input_text="Nach Widerruf")

    def test_clarification_cleanup_and_followup_never_renew_reply_audio(self):
        login, secret = issue_device(self.alex_u, self.alex.pk, "Butler Alex",
                                     scope=CalendarDevice.Scope.FULL_ASSISTANT)
        dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(device=dev, last_polled_at=timezone.now())
        for minutes in (17, 7, 2):
            with self.subTest(minutes=minutes):
                turn = ButlerTurn.objects.create(
                    household=self.h1, member=self.alex, status=ButlerTurn.Status.NEEDS_CLARIFICATION,
                    input_text="Termin", reply_text="Wann?", want_voice_reply=True,
                    pending_action={"mode": "clarify", "draft": {"kind": "event", "missing": "day"}},
                    reply_audio_data=_sample_wav(), reply_audio_mime="audio/wav",
                )
                published = timezone.now() - timedelta(minutes=minutes)
                ButlerTurn.objects.filter(pk=turn.pk).update(updated_at=published)
                url = reverse("butler_turn_reply_audio", args=[self.h1.pk, turn.pk])
                expected = 404 if minutes == 17 else 200
                self.assertEqual(self.c_alex.get(url).status_code, expected)
                if minutes == 2:
                    child, _ = create_butler_turn(self.alex, input_text="Morgen", reply_to_turn_id=str(turn.pk))
                    self.assertEqual(child.pending_action["parent_turn_id"], str(turn.pk))
                else:
                    response = _https_client().get(reverse("butler_pending"), HTTP_AUTHORIZATION=_basic(login, secret))
                    self.assertEqual(response.status_code, 200)
                turn.refresh_from_db()
                self.assertIsNone(turn.pending_action)
                self.assertEqual(self.c_alex.get(url).status_code, expected)
                self.assertEqual(turn.updated_at, published)
                if minutes == 17:
                    self.assertIsNone(turn.reply_audio_data)
                    self.assertEqual(turn.reply_audio_mime, "")

    def test_upgrade_digest_compat_reply_audio_ttl_without_poll_and_deferred_blobs(self):
        import hashlib
        from .chat import member_butler_turns

        login, secret = issue_device(self.alex_u, self.alex.pk, "Butler Alex",
                                     scope=CalendarDevice.Scope.FULL_ASSISTANT)
        dev = CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(device=dev, last_polled_at=timezone.now())

        # 1. Pre-upgrade digest (without voice_reply key) replays 200 for want_voice_reply=False,
        # and conflicts 409 when flipped to want_voice_reply=True.
        req_id = uuid4()
        legacy_canonical = json.dumps({
            "v": 1, "text": "Alte Anfrage", "context_id": "", "external": False,
            "audio_mime": "", "audio_sha256": "", "reply_to": "",
        }, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        legacy_digest = hashlib.sha256(legacy_canonical.encode("utf-8")).hexdigest()
        existing = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, request_id=req_id,
            payload_sha256=legacy_digest, status=ButlerTurn.Status.PENDING,
            input_text="Alte Anfrage", want_voice_reply=False,
        )
        replay = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Alte Anfrage", "request_id": str(req_id),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()["replayed"])
        self.assertEqual(replay.json()["turn"]["id"], str(existing.pk))
        flipped = self.c_alex.post(reverse("butler_ask", args=[self.h1.id]), {
            "input_text": "Alte Anfrage", "request_id": str(req_id), "want_voice_reply": "yes",
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(flipped.status_code, 409)

        # 2. Reply audio TTL strictly enforced on GET, status JSON, and HTML display after 17 min
        # WITHOUT any worker poll!
        wav = _sample_wav()
        done_turn = ButlerTurn.objects.create(
            household=self.h1, member=self.alex, status=ButlerTurn.Status.COMPLETED,
            input_text="Sprachfrage", reply_text="Sprachantwort", want_voice_reply=True,
            reply_audio_data=wav, reply_audio_mime="audio/wav",
        )
        audio_url = reverse("butler_turn_reply_audio", args=[self.h1.id, done_turn.pk])
        self.assertEqual(self.c_alex.get(audio_url).status_code, 200)

        ButlerTurn.objects.filter(pk=done_turn.pk).update(
            updated_at=timezone.now() - timedelta(minutes=17)
        )
        # No worker poll runs here!
        self.assertEqual(self.c_alex.get(audio_url).status_code, 404)
        st = self.c_alex.get(reverse("butler_turn_status", args=[self.h1.id, done_turn.pk])).json()["turn"]
        self.assertFalse(st["has_reply_audio"])
        self.assertEqual(st["reply_audio_url"], "")
        chat_html = self.c_alex.get(reverse("dashboard", args=[self.h1.id]) + "?section=chat").content.decode("utf-8")
        self.assertNotIn("data-play-reply-audio", chat_html)

        # Sharing text must not make expired audio playable again, even while the worker is down.
        done_turn.refresh_from_db()
        published_at = done_turn.updated_at
        shared = self.c_alex.post(reverse("butler_turn_action", args=[self.h1.id, done_turn.pk]),
                                  {"action": "share"}, HTTP_ACCEPT="application/json")
        self.assertEqual(shared.status_code, 200)
        self.assertEqual(self.c_alex.get(audio_url).status_code, 404)
        done_turn.refresh_from_db()
        self.assertIsNotNone(done_turn.shared_message_id)
        self.assertEqual(done_turn.updated_at, published_at)
        status = self.c_alex.get(reverse("butler_turn_status", args=[self.h1.id, done_turn.pk])).json()["turn"]
        self.assertFalse(status["has_reply_audio"])
        self.assertEqual(status["reply_audio_url"], "")

        # 3. Poll and list queries defer BLOB columns (audio_data & reply_audio_data).
        with_audio, _ = create_butler_turn(
            self.alex,
            audio_upload=SimpleUploadedFile("clip.webm", b"OggS-blob", content_type="audio/webm"),
            want_voice_reply=True,
        )
        listed = member_butler_turns(self.alex)
        for row in listed:
            self.assertIn("audio_data", row.get_deferred_fields())
            self.assertIn("reply_audio_data", row.get_deferred_fields())

        from . import butler_api as butler_api_mod
        seen_deferred = []
        orig_serialize = butler_api_mod._serialize_pending_turn

        def spy_serialize(row):
            seen_deferred.append(set(row.get_deferred_fields()))
            return orig_serialize(row)

        api = _https_client()
        with patch.object(butler_api_mod, "_serialize_pending_turn", side_effect=spy_serialize):
            resp = api.get(reverse("butler_pending"), HTTP_AUTHORIZATION=_basic(login, secret))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(seen_deferred)
        for deferred in seen_deferred:
            self.assertIn("audio_data", deferred)
            self.assertIn("reply_audio_data", deferred)
        by_id = {row["id"]: row for row in resp.json()["turns"]}
        self.assertTrue(by_id[str(with_audio.pk)]["has_audio"])
        self.assertFalse(by_id[str(existing.pk)]["has_audio"])


@override_settings(SECURE_SSL_REDIRECT=False)
class RealHttpButlerAtomicTests(LiveServerTestCase):
    """Real ButlerApiClient + ButlerEngine against real Django HTTP views (B2, Dot #3, M12)."""

    def setUp(self):
        User = get_user_model()
        self.h = Household.objects.create(name="Live Butler Haushalt")
        self.u_a = User.objects.create_user(username="live_alex", password="Password123!", first_name="Alex")
        self.u_n = User.objects.create_user(username="live_nicole", password="Password123!", first_name="Nicole")
        self.alex = Membership.objects.create(household=self.h, user=self.u_a)
        self.nicole = Membership.objects.create(household=self.h, user=self.u_n)
        self.login_a, self.secret_a = issue_device(
            self.u_a, self.alex.pk, "Butler Alex", scope=CalendarDevice.Scope.FULL_ASSISTANT
        )
        ButlerDeviceGrant.objects.create(
            device=CalendarDevice.objects.get(member=self.alex, scope=CalendarDevice.Scope.FULL_ASSISTANT),
            last_polled_at=timezone.now(),
        )

    def _confirm_proposal(self, engine, turn):
        self.assertEqual(engine.poll_once(), 1)
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.NEEDS_CONFIRMATION)
        confirm_butler_turn(self.alex, turn.pk)

    def test_read_only_status_does_not_invent_terminal_state_and_late_result_is_rejected(self):
        browser = _https_client()
        browser.force_login(self.u_a)
        worker = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        for status in (ButlerTurn.Status.PENDING, ButlerTurn.Status.CONFIRMED):
            with self.subTest(status=status):
                turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
                old = timezone.now() - timedelta(minutes=16)
                payload = {"kind": "shopping", "action": "create", "operation_id": str(uuid4()),
                           "visibility": "shared", "fields": {"title": "Milch"}}
                ButlerTurn.objects.filter(pk=turn.pk).update(
                    status=status, created_at=old, updated_at=old, audio_data=b"stale",
                    pending_action={"mode": "confirm", "summary": "Milch", "payload": payload},
                )
                opened = browser.get(reverse("butler_turn_status", args=[self.h.pk, turn.pk])).json()["turn"]
                turn.refresh_from_db()
                with self.subTest(stage="read-only committed status"):
                    self.assertEqual(opened["status"], turn.status)
                    self.assertEqual(turn.status, status)  # GET remains read-only.
                    self.assertTrue(opened["status_note"])
                if status == ButlerTurn.Status.PENDING:
                    result = {"status": "needs_confirmation", "reply_text": "Milch bestätigen",
                              "pending_action": {"summary": "Milch", "payload": payload}}
                else:
                    result = {"status": "completed", "reply_text": "Erledigt"}
                late = worker.post(reverse("butler_turn_result", args=[turn.pk]), data=json.dumps(result),
                                   content_type="application/json", **auth)
                self.assertEqual(late.status_code, 409)
                turn.refresh_from_db()
                self.assertEqual(turn.status, ButlerTurn.Status.FAILED)
                self.assertIsNone(turn.pending_action)
                self.assertIsNone(turn.audio_data)
                self.assertEqual(browser.get(reverse("butler_turn_status", args=[self.h.pk, turn.pk]))
                                 .json()["turn"]["status"], "failed")
                self.assertEqual(ShoppingItem.objects.count(), 0)

    def test_expired_confirmation_disarmed_before_any_write(self):
        browser = _https_client()
        browser.force_login(self.u_a)
        worker = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        for mechanism in ("confirm", "worker_poll"):
            with self.subTest(mechanism=mechanism):
                turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
                payload = {"kind": "shopping", "action": "create", "operation_id": str(uuid4()),
                           "visibility": "shared", "fields": {"title": "Milch"}}
                ButlerTurn.objects.filter(pk=turn.pk).update(
                    status=ButlerTurn.Status.NEEDS_CONFIRMATION,
                    updated_at=timezone.now() - timedelta(minutes=16),
                    pending_action={"mode": "confirm", "summary": "Milch", "payload": payload},
                    audio_data=b"stale",
                )
                opened = browser.get(reverse("butler_turn_status", args=[self.h.pk, turn.pk])).json()["turn"]
                with self.subTest(stage="read-only confirmation availability"):
                    self.assertFalse(opened["can_confirm"])
                    self.assertEqual(opened["status"], "needs_confirmation")
                if mechanism == "confirm":
                    denied = browser.post(reverse("butler_turn_action", args=[self.h.pk, turn.pk]),
                                          {"action": "confirm"}, HTTP_ACCEPT="application/json")
                    self.assertEqual(denied.json()["turn"]["status"], "failed")
                else:
                    worker.get(reverse("butler_pending"), **auth)
                turn.refresh_from_db()
                self.assertEqual(turn.status, ButlerTurn.Status.FAILED)
                self.assertIsNone(turn.pending_action)
                self.assertIsNone(turn.audio_data)
                denied_write = worker.post(reverse("calendar_assistant"), data=json.dumps(payload),
                                           content_type="application/json",
                                           HTTP_X_FAMILIENGEWEBE_BUTLER_TURN=str(turn.pk), **auth)
                self.assertEqual(denied_write.status_code, 409)
                self.assertEqual(ShoppingItem.objects.count(), 0)

    def test_executing_turn_is_not_expired_after_committed_effect(self):
        turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())
        self._confirm_proposal(engine, turn)
        original = api.submit_result
        def delayed_result(turn_id, result):
            ButlerTurn.objects.filter(pk=turn.pk).update(
                updated_at=timezone.now() - timedelta(minutes=20),
                created_at=timezone.now() - timedelta(minutes=25),
            )
            turn.refresh_from_db()
            self.assertEqual(turn.status, ButlerTurn.Status.EXECUTING)
            return original(turn_id, result)
        api.submit_result = delayed_result
        self.assertEqual(engine.poll_once(), 1)
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.COMPLETED)
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 1)

    def test_restored_executing_turn_reconciles_receipt_without_reposting(self):
        from .models import CreationReceipt
        turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())
        self._confirm_proposal(engine, turn)
        with patch.object(api, "submit_result", side_effect=ButlerTransportError("lost result")):
            with self.assertRaises(ButlerTransportError):
                engine.poll_once()
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.EXECUTING)
        original_op = turn.executed_operation_id
        original_payload = turn.pending_action
        self.assertIsNotNone(original_op)
        self.assertTrue(CreationReceipt.objects.filter(member=self.alex, operation_id=original_op).exists())
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 1)

        # The isolated restore invalidates all access, not committed effects.
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertFalse(ButlerDeviceGrant.objects.exists())
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.EXECUTING)
        self.assertEqual(turn.pending_action, original_payload)
        self.assertEqual(turn.executed_operation_id, original_op)
        self.assertIsNone(turn.audio_data)
        new_login, new_secret = issue_device(self.u_a, self.alex.pk, "Restored Butler",
                                             scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(device=CalendarDevice.objects.get(member=self.alex, revoked_at__isnull=True))
        restored = ButlerApiClient(self.live_server_url, new_login, new_secret, allow_loopback_http=True)
        with patch.object(restored, "calendar_write_safe", side_effect=AssertionError("executing turn must not POST")):
            self.assertEqual(ButlerEngine(restored, llm=_StubLLM()).poll_once(), 1)
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.COMPLETED)
        self.assertEqual(turn.executed_operation_id, original_op)
        self.assertIn("registriert", turn.reply_text)
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 1)

        # Even with an unexpectedly missing receipt, a historical EXECUTING
        # operation must report uncertainty, never reissue its write.
        absent_op = uuid4()
        orphan = ButlerTurn.objects.create(
            household=self.h, member=self.alex, status=ButlerTurn.Status.EXECUTING,
            input_text="Synthetic orphan", executed_operation_id=absent_op,
            pending_action={"mode": "confirm", "summary": "Hafermilch anlegen",
                            "payload": {"kind": "shopping", "action": "create", "operation_id": str(absent_op),
                                        "visibility": "shared", "fields": {"title": "Hafermilch"}}},
        )
        # A stale client may still attempt the old POST. The authority itself
        # must refuse it if the supposedly committed receipt is absent.
        direct = _https_client().post(
            reverse("calendar_assistant"), data=json.dumps(orphan.pending_action["payload"]),
            content_type="application/json", HTTP_AUTHORIZATION=_basic(new_login, new_secret),
            HTTP_X_FAMILIENGEWEBE_BUTLER_TURN=str(orphan.pk),
        )
        self.assertEqual(direct.status_code, 409)
        self.assertFalse(ShoppingItem.objects.filter(title="Hafermilch").exists())
        with patch.object(restored, "calendar_write_safe", side_effect=AssertionError("missing receipt must not POST")):
            self.assertEqual(ButlerEngine(restored, llm=_StubLLM()).poll_once(), 1)
        orphan.refresh_from_db()
        self.assertEqual(orphan.status, ButlerTurn.Status.COMPLETED)
        self.assertEqual(orphan.executed_operation_id, absent_op)
        self.assertIn("unklar", orphan.reply_text)
        self.assertFalse(ShoppingItem.objects.filter(title="Hafermilch").exists())

    def test_shared_typed_proposal_contract_never_creates_receipt_or_family_row(self):
        client = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        candidate = {"intent": "create", "kind": "shopping", "title": "Milch", "reply": ""}
        raw = {"action": "proposal", "schema_version": 1, "reference_day": "2027-01-01",
               "proposal": candidate}
        denied = client.post(reverse("calendar_assistant"), data=json.dumps(raw), content_type="application/json")
        self.assertEqual(denied.status_code, 401)
        reply = client.post(reverse("calendar_assistant"), data=json.dumps(raw),
                            content_type="application/json", **auth)
        self.assertEqual(reply.status_code, 200)
        result = reply.json()
        self.assertFalse(result["write_authorized"])
        self.assertTrue(result["proposal"]["needs_confirmation"])
        self.assertEqual(result["proposal"]["fields"], {"title": "Milch"})
        self.assertEqual(ShoppingItem.objects.count(), 0)
        invalid = client.post(reverse("calendar_assistant"),
                              data=json.dumps({**raw, "proposal": {**candidate, "operation_id": str(uuid4())}}),
                              content_type="application/json", **auth)
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(ShoppingItem.objects.count(), 0)

    def test_dated_task_list_filters_before_limit_and_preserves_visibility(self):
        from datetime import date
        day = date(2027, 1, 2)
        Task.objects.bulk_create([Task(owner=self.alex, title=f"Earlier {i}", due=day - timedelta(days=1))
                                  for i in range(55)])
        Task.objects.create(owner=self.alex, title="Own due", due=day, visibility="private")
        Task.objects.create(owner=self.nicole, title="Shared due", due=day)
        Task.objects.create(owner=self.nicole, title="Foreign private", due=day, visibility="private")
        Task.objects.create(owner=self.alex, title="Done", due=day, done=True)
        Task.objects.create(owner=self.alex, title="Later", due=day + timedelta(days=1))
        Task.objects.create(owner=self.alex, title="Undated")
        client = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        def read(**params):
            return client.get(reverse("calendar_assistant"), {"kind": "task", "status": "open", **params}, **auth)
        result = read(**{"from": day.isoformat(), "days": "1"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual({row["title"] for row in result.json()["items"]}, {"Own due", "Shared due"})
        self.assertFalse(result.json()["truncated"])
        result = read(**{"from": day.isoformat(), "days": "2", "scope": "shared"})
        self.assertEqual({row["title"] for row in result.json()["items"]}, {"Shared due", "Later"})
        self.assertTrue(read().json()["truncated"])
        for invalid in ({"from": "2027-02-31", "days": "1"}, {"days": "1"},
                        {"from": day.isoformat(), "days": "32"}, {"from": day.isoformat(), "days": "0"}):
            self.assertEqual(read(**invalid).status_code, 400)

    def test_dated_task_proposal_restricts_real_search_and_change(self):
        from datetime import date
        day = date(2027, 1, 2)
        correct = Task.objects.create(owner=self.alex, title="Ziel morgen", due=day)
        earlier = Task.objects.create(owner=self.alex, title="Heute", due=day - timedelta(days=1))
        Task.objects.create(owner=self.alex, title="Undatiert")
        Task.objects.create(owner=self.nicole, title="Fremdprivat", due=day, visibility="private")
        class DatedLLM(_StubLLM):
            proposal = {"intent": "search", "kind": "task", "day": day.isoformat(), "reply": ""}
            def propose(self, prompt, *, system_prompt):
                return self.proposal
        llm = DatedLLM()
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=llm)
        def run():
            return engine.handle_turn({"id": str(uuid4()), "status": "pending", "input_text": "Aufgaben"}, today=day)
        result = run()
        self.assertEqual(result["status"], "completed")
        self.assertIn(correct.title, result["reply_text"])
        for title in (earlier.title, "Undatiert", "Fremdprivat"):
            self.assertNotIn(title, result["reply_text"])
        llm.proposal = {"intent": "search", "kind": "task", "reply": ""}
        self.assertIn("Undatiert", run()["reply_text"])
        llm.proposal = {"intent": "completion", "kind": "task", "title": earlier.title,
                        "day": day.isoformat(), "reply": ""}
        result = run()
        self.assertEqual(result["status"], "needs_clarification")
        self.assertNotIn("payload", result.get("pending_action", {}))
        llm.proposal = {"intent": "completion", "kind": "task", "title": correct.title,
                        "day": day.isoformat(), "reply": ""}
        result = run()
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertEqual(result["pending_action"]["payload"]["item_id"], str(correct.pk))
        self.assertFalse(Task.objects.filter(done=True).exists())

    def test_shared_event_proposal_keeps_explicit_date_window(self):
        client = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        for action in ("search", "remove"):
            for extra, expected in (({}, 1), ({"days": 7}, 7), ({"days": 31}, 31)):
                candidate = {"intent": action, "kind": "event", "title": "Arzt",
                             "day": "2027-01-03", "reply": "", **extra}
                raw = {"action": "proposal", "schema_version": 1, "reference_day": "2027-01-01",
                       "proposal": candidate}
                response = client.post(reverse("calendar_assistant"), data=json.dumps(raw),
                                       content_type="application/json", **auth)
                self.assertEqual(response.status_code, 200)
                response = response.json()
                self.assertFalse(response["write_authorized"])
                self.assertEqual((response["proposal"]["day"], response["proposal"]["days"]),
                                 ("2027-01-03", expected))
                self.assertEqual(response["proposal"]["needs_confirmation"], action == "remove")
        self.assertEqual(Event.objects.count(), 0)

    def test_pending_context_excludes_foreign_old_and_public_turns(self):
        def completed(member, question, route="local", public=False):
            return ButlerTurn.objects.create(
                household=self.h, member=member, status=ButlerTurn.Status.COMPLETED,
                input_text=question, reply_text="Antwort: " + question,
                route_kind=route, allow_external_public=public,
            )

        old = completed(self.alex, "Veraltet")
        ButlerTurn.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(minutes=16))
        completed(self.nicole, "Fremder Verlauf")
        completed(self.alex, "Externer Verlauf", route="external_public")
        completed(self.alex, "Freigegebener Verlauf", public=True)
        for i in range(4):
            completed(self.alex, f"Eigener Verlauf {i}")
        local, _ = create_butler_turn(self.alex, input_text="Und was noch?")
        public = ButlerTurn.objects.create(
            household=self.h, member=self.alex, status=ButlerTurn.Status.PENDING,
            input_text="Öffentliche Frage", allow_external_public=True,
        )
        reply = _https_client().get(reverse("butler_pending"),
                                    HTTP_AUTHORIZATION=_basic(self.login_a, self.secret_a))
        self.assertEqual(reply.status_code, 200)
        turns = {row["id"]: row for row in reply.json()["turns"]}
        self.assertEqual(turns[str(local.pk)]["recent_private_turns"], [
            {"question": f"Eigener Verlauf {i}", "reply": f"Antwort: Eigener Verlauf {i}"}
            for i in range(1, 4)
        ])
        self.assertEqual(turns[str(public.pk)]["recent_private_turns"], [])
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(ShoppingItem.objects.count(), 0)

    def test_free_language_model_proposal_is_not_a_write_until_user_confirmation(self):
        turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())
        self.assertEqual(engine.poll_once(), 1)
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.NEEDS_CONFIRMATION)
        self.assertEqual(ShoppingItem.objects.count(), 0)
        client = _https_client()
        denied = client.post(reverse("calendar_assistant"), data=json.dumps(turn.pending_action["payload"]),
                             content_type="application/json",
                             HTTP_X_FAMILIENGEWEBE_BUTLER_TURN=str(turn.pk),
                             HTTP_AUTHORIZATION=_basic(self.login_a, self.secret_a))
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(ShoppingItem.objects.count(), 0)
        confirm_butler_turn(self.alex, turn.pk)
        self.assertEqual(engine.poll_once(), 1)
        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.COMPLETED)
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 1)

    def test_bound_payload_rejects_same_id_with_changed_fields_before_first_write(self):
        turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
        client = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        payload = {"kind": "shopping", "action": "create", "operation_id": str(uuid4()),
                   "visibility": "shared", "fields": {"title": "Milch"}}
        bound = client.post(reverse("butler_turn_bind", args=[turn.id]),
                            data=json.dumps({"pending_action": {
                                "mode": "execute", "summary": "Milch", "payload": payload}}),
                            content_type="application/json", **auth)
        self.assertEqual(bound.status_code, 200)
        for changed in (
            {**payload, "fields": {"title": "Brot"}},
            {**payload, "visibility": "private"},
        ):
            rejected = client.post(reverse("calendar_assistant"), data=json.dumps(changed),
                                   content_type="application/json",
                                   HTTP_X_FAMILIENGEWEBE_BUTLER_TURN=str(turn.id), **auth)
            self.assertEqual(rejected.status_code, 409)
            self.assertEqual(ShoppingItem.objects.count(), 0)
        exact = client.post(reverse("calendar_assistant"), data=json.dumps(payload),
                            content_type="application/json",
                            HTTP_X_FAMILIENGEWEBE_BUTLER_TURN=str(turn.id), **auth)
        self.assertIn(exact.status_code, (200, 201))
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 1)

    def test_audio_followup_can_claim_same_clarification_only_once(self):
        parent = ButlerTurn.objects.create(
            household=self.h, member=self.alex, status=ButlerTurn.Status.NEEDS_CLARIFICATION,
            input_text="Leg einen Termin an",
            pending_action={"mode": "clarify", "draft": {"kind": "event", "missing": "day"}},
        )
        def recording():
            return SimpleUploadedFile("clip.webm", b"OggS-example", content_type="audio/webm")

        first, _ = create_butler_turn(self.alex, audio_upload=recording(),
                                      reply_to_turn_id=str(parent.pk), request_id=uuid4())
        second, _ = create_butler_turn(self.alex, audio_upload=recording(),
                                       reply_to_turn_id=str(parent.pk), request_id=uuid4())
        self.assertEqual(first.pending_action["parent_turn_id"], str(parent.pk))
        self.assertIsNone(second.pending_action)

    def test_unrelated_audio_keeps_exclusive_draft_on_child_for_retry(self):
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM(), transcriber=lambda *args, **kwargs: "Milch")
        parent, _ = create_butler_turn(self.alex, input_text="Leg einen privaten Termin Zahnarzt irgendwann an")
        self.assertEqual(engine.poll_once(), 1)
        parent.refresh_from_db()
        original_draft = parent.pending_action["draft"]
        child, _ = create_butler_turn(
            self.alex, reply_to_turn_id=str(parent.pk),
            audio_upload=SimpleUploadedFile("clip.webm", b"OggS-example", content_type="audio/webm"),
        )
        self.assertEqual(engine.poll_once(), 1)
        child.refresh_from_db()
        parent.refresh_from_db()
        self.assertIsNone(parent.pending_action)
        self.assertEqual(child.status, ButlerTurn.Status.NEEDS_CLARIFICATION)
        self.assertEqual(child.pending_action["draft"], original_draft)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(ShoppingItem.objects.count(), 0)
        final, _ = create_butler_turn(self.alex, reply_to_turn_id=str(child.pk),
                                       input_text="am 2027-01-06 von 10:00 bis 11:00")
        self._confirm_proposal(engine, final)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(engine.poll_once(), 1)
        final.refresh_from_db()
        self.assertEqual(final.status, ButlerTurn.Status.COMPLETED)
        self.assertEqual(Event.objects.filter(owner=self.alex, title="Zahnarzt").count(), 1)

    def test_b2_cancel_right_after_precheck_and_before_write_executes_zero_writes(self):
        turn, _ = create_butler_turn(self.alex, input_text="Setz Milch auf die Einkaufsliste")
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())
        self._confirm_proposal(engine, turn)

        orig_verify = engine._verify_live_turn

        def verify_then_concurrent_cancel(*args, **kwargs):
            ok = orig_verify(*args, **kwargs)
            self.assertTrue(ok)
            # Cancel happens AFTER user confirmation and the live precheck, right before POST!
            cancel_butler_turn(self.alex, turn.id)
            return ok

        engine._verify_live_turn = verify_then_concurrent_cancel
        engine.poll_once()

        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.CANCELLED)
        # Authoritative _calendar_write locked ButlerTurn, saw CANCELLED, and rolled back: ZERO items written!
        self.assertEqual(ShoppingItem.objects.filter(title="Milch").count(), 0)

    def test_b2_cancel_after_atomic_executing_commit_cannot_falsely_mark_cancelled(self):
        turn, _ = create_butler_turn(self.alex, input_text="Setz Hafermilch auf die Einkaufsliste")
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())
        self._confirm_proposal(engine, turn)
        orig_submit = api.submit_result

        def cancel_before_result_post(turn_id, result):
            # Write has ALREADY committed atomically (turn is now EXECUTING); user clicks Cancel before /result/!
            cancelled = cancel_butler_turn(self.alex, turn.id)
            self.assertEqual(cancelled.status, ButlerTurn.Status.EXECUTING)
            return orig_submit(turn_id, result)

        api.submit_result = cancel_before_result_post
        self.assertEqual(engine.poll_once(), 1)

        turn.refresh_from_db()
        self.assertEqual(turn.status, ButlerTurn.Status.COMPLETED)
        self.assertIsNotNone(turn.executed_operation_id)
        self.assertEqual(ShoppingItem.objects.filter(title="Hafermilch").count(), 1)

    def test_dot3_real_http_lost_result_changed_targets_and_restart_mutates_only_first_target(self):
        t1 = Task.objects.create(owner=self.alex, title="Müll rausbringen", visibility="shared")
        turn, _ = create_butler_turn(self.alex, input_text="Hake Müll rausbringen ab")
        api1 = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine1 = ButlerEngine(api1, llm=_StubLLM())
        self._confirm_proposal(engine1, turn)
        orig_submit = api1.submit_result

        def drop_result_once(turn_id, result):
            raise ButlerTransportError("simulated result delivery loss")

        api1.submit_result = drop_result_once
        with self.assertRaises(ButlerTransportError):
            engine1.poll_once()

        t1.refresh_from_db()
        self.assertTrue(t1.done)
        # Meanwhile a second open task with the exact same title is added before worker restarts!
        t2 = Task.objects.create(owner=self.alex, title="Müll rausbringen", visibility="shared")

        api2 = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        api2.submit_result = orig_submit
        engine2 = ButlerEngine(api2, llm=_StubLLM())
        self.assertEqual(engine2.poll_once(), 1)

        t2.refresh_from_db()
        turn.refresh_from_db()
        self.assertFalse(t2.done, "Second homonymous task must NEVER be mutated on restart!")
        self.assertEqual(turn.status, ButlerTurn.Status.COMPLETED)
        self.assertIsNotNone(turn.executed_operation_id)

    def test_m12_real_http_bound_clarification_sequence_ignores_unrelated_and_foreign_member(self):
        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        engine = ButlerEngine(api, llm=_StubLLM())

        # 1. Incomplete appointment: asks for concrete date and stores bound draft on Alex's turn
        ask1, _ = create_butler_turn(self.alex, input_text="Leg einen privaten Termin Zahnarzt irgendwann an")
        self.assertEqual(engine.poll_once(), 1)
        ask1.refresh_from_db()
        self.assertEqual(ask1.status, ButlerTurn.Status.NEEDS_CLARIFICATION)
        self.assertEqual(Event.objects.count(), 0)

        # 2. Unrelated utterance 'Milch' in between creates NO event and NO shopping item, preserving draft!
        ask_mid, _ = create_butler_turn(self.alex, input_text="Milch")
        self.assertEqual(engine.poll_once(), 1)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(ShoppingItem.objects.count(), 0)

        # 3. Foreign member Nicole (even with her own separate Butler grant) cannot hijack Alex's draft!
        issue_device(self.u_n, self.nicole.pk, "Nicoles Butler", scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(
            device=CalendarDevice.objects.get(member=self.nicole, scope=CalendarDevice.Scope.FULL_ASSISTANT),
            last_polled_at=timezone.now(),
        )
        nic_turn, _ = create_butler_turn(self.nicole, input_text="am 2027-01-06 von 10:00 bis 11:00")
        self.assertIsNone(nic_turn.pending_action)

        # 4. Alex supplies date + time within 5 minutes -> creates EXACTLY ONE private Zahnarzt event!
        ask_slot, _ = create_butler_turn(self.alex, input_text="am 2027-01-06 von 10:00 bis 11:00")
        self._confirm_proposal(engine, ask_slot)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(engine.poll_once(), 1)
        ask_slot.refresh_from_db()
        self.assertEqual(ask_slot.status, ButlerTurn.Status.COMPLETED)
        events = list(Event.objects.filter(owner=self.alex, title="Zahnarzt"))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].visibility, "private")
        self.assertEqual(events[0].start.isoformat(), "2027-01-06")

    def test_bidirectional_voice_reply_audio_private_no_cache_no_share_and_text_fallback(self):
        c_alex = _https_client()
        c_nicole = _https_client()
        c_alex.force_login(self.u_a)
        c_nicole.force_login(self.u_n)
        wav_bytes = _sample_wav()

        class FakeTts:
            def __init__(self, *, fail=False):
                self.fail = fail
                self.calls = []

            def synthesize(self, text):
                self.calls.append(text)
                if self.fail:
                    raise ButlerTransportError("Piper offline")
                return wav_bytes

        # 1. Voice request over existing authorized HTTPS endpoint with want_voice_reply=yes.
        ask = c_alex.post(reverse("butler_ask", args=[self.h.pk]), {
            "audio": SimpleUploadedFile("voice.m4a", b"ftypM4A-sample", content_type="audio/mp4"),
            "want_voice_reply": "yes",
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask.status_code, 201)
        turn_id = ask.json()["turn"]["id"]
        self.assertTrue(ask.json()["turn"]["want_voice_reply"])

        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)
        tts = FakeTts()
        engine = ButlerEngine(
            api, llm=_StubLLM(), transcriber=lambda *args, **kwargs: "Hallo Butler", tts=tts
        )
        self.assertEqual(engine.poll_once(), 1)
        self.assertEqual(len(tts.calls), 1)

        st = c_alex.get(reverse("butler_turn_status", args=[self.h.pk, turn_id])).json()["turn"]
        self.assertEqual(st["status"], "completed")
        self.assertTrue(st["has_reply_audio"])
        audio_url = st["reply_audio_url"]
        self.assertTrue(audio_url)

        # Reply audio is strictly private to Alex, WAV, never cached, sandboxed CSP.
        audio_resp = c_alex.get(audio_url)
        self.assertEqual(audio_resp.status_code, 200)
        self.assertEqual(audio_resp["Content-Type"], "audio/wav")
        self.assertIn("no-store", audio_resp["Cache-Control"])
        self.assertEqual(audio_resp["X-Content-Type-Options"], "nosniff")
        self.assertEqual(audio_resp["Content-Security-Policy"], "sandbox; default-src 'none'")
        self.assertEqual(audio_resp.content, wav_bytes)
        self.assertEqual(c_nicole.get(audio_url).status_code, 404)

        # Sharing into household chat shares ONLY text, never reply audio.
        shared = c_alex.post(reverse("butler_turn_action", args=[self.h.pk, turn_id]),
                             {"action": "share"}, HTTP_ACCEPT="application/json")
        self.assertEqual(shared.status_code, 200)
        self.assertNotIn("reply_audio", json.dumps(shared.json()["message"]))

        # Upload validation: rejects bad content-type, invalid WAV, and non-voice turns.
        worker = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        text_turn, _ = create_butler_turn(self.alex, input_text="Nur Text", want_voice_reply=False)
        self.assertEqual(worker.post(
            reverse("butler_turn_reply_audio_upload", args=[text_turn.pk]),
            data=b"not-a-wav-file" * 10, content_type="audio/wav", **auth
        ).status_code, 400)
        self.assertEqual(worker.post(
            reverse("butler_turn_reply_audio_upload", args=[text_turn.pk]),
            data=wav_bytes, content_type="audio/mpeg", **auth
        ).status_code, 400)
        self.assertEqual(worker.post(
            reverse("butler_turn_reply_audio_upload", args=[text_turn.pk]),
            data=wav_bytes, content_type="audio/wav", **auth
        ).status_code, 409)
        cancel_butler_turn(self.alex, text_turn.pk)

        # 2. Text fallback when Wyoming-Piper fails: turn still completes cleanly without audio.
        ask_fb = c_alex.post(reverse("butler_ask", args=[self.h.pk]), {
            "audio": SimpleUploadedFile("voice2.webm", b"OggS-sample", content_type="audio/webm"),
            "want_voice_reply": "yes",
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask_fb.status_code, 201)
        fb_id = ask_fb.json()["turn"]["id"]
        engine_fb = ButlerEngine(
            api, llm=_StubLLM(), transcriber=lambda *args, **kwargs: "Noch eine Frage", tts=FakeTts(fail=True)
        )
        self.assertEqual(engine_fb.poll_once(), 1)
        fb_st = c_alex.get(reverse("butler_turn_status", args=[self.h.pk, fb_id])).json()["turn"]
        self.assertEqual(fb_st["status"], "completed")
        self.assertTrue(fb_st["reply_text"])
        self.assertFalse(fb_st["has_reply_audio"])
        self.assertEqual(c_alex.get(reverse("butler_turn_reply_audio", args=[self.h.pk, fb_id])).status_code, 404)

    def test_stale_confirmation_audio_cleared_on_confirm_and_atomic_final_audio_contract(self):
        c_alex = _https_client()
        c_alex.force_login(self.u_a)
        wav_confirm = _sample_wav(frames=180, rate=22050)
        wav_done = _sample_wav(frames=260, rate=22050)
        self.assertNotEqual(wav_confirm, wav_done)

        class SequencedTts:
            def __init__(self, responses):
                self.responses = list(responses)

            def synthesize(self, text):
                nxt = self.responses.pop(0)
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

        api = ButlerApiClient(self.live_server_url, self.login_a, self.secret_a, allow_loopback_http=True)

        # Case 1: Confirmation question has wav_confirm -> confirm clears it -> final TTS fails -> NO stale audio!
        ask1 = c_alex.post(reverse("butler_ask", args=[self.h.pk]), {
            "input_text": "Setz Milch auf die Einkaufsliste",
            "want_voice_reply": "yes",
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(ask1.status_code, 201)
        t1_id = ask1.json()["turn"]["id"]
        engine1 = ButlerEngine(
            api, llm=_StubLLM(), tts=SequencedTts([wav_confirm, ButlerTransportError("Piper down")]),
        )
        self.assertEqual(engine1.poll_once(), 1)
        t1_audio_url = reverse("butler_turn_reply_audio", args=[self.h.pk, t1_id])
        self.assertEqual(c_alex.get(t1_audio_url).content, wav_confirm)

        conf1 = c_alex.post(reverse("butler_turn_action", args=[self.h.pk, t1_id]),
                            {"action": "confirm"}, HTTP_ACCEPT="application/json")
        self.assertEqual(conf1.status_code, 200)
        self.assertFalse(conf1.json()["turn"]["has_reply_audio"])
        self.assertEqual(c_alex.get(t1_audio_url).status_code, 404)

        self.assertEqual(engine1.poll_once(), 1)
        st1 = c_alex.get(reverse("butler_turn_status", args=[self.h.pk, t1_id])).json()["turn"]
        self.assertEqual(st1["status"], "completed")
        self.assertFalse(st1["has_reply_audio"])
        self.assertEqual(c_alex.get(t1_audio_url).status_code, 404)

        # Case 2: Confirmation -> final TTS succeeds -> completed turn serves ONLY wav_done, never wav_confirm!
        ask2 = c_alex.post(reverse("butler_ask", args=[self.h.pk]), {
            "input_text": "Setz Hafermilch auf die Einkaufsliste",
            "want_voice_reply": "yes",
            "request_id": str(uuid4()),
        }, HTTP_ACCEPT="application/json")
        t2_id = ask2.json()["turn"]["id"]
        engine2 = ButlerEngine(api, llm=_StubLLM(), tts=SequencedTts([wav_confirm, wav_done]))
        self.assertEqual(engine2.poll_once(), 1)
        t2_audio_url = reverse("butler_turn_reply_audio", args=[self.h.pk, t2_id])
        self.assertEqual(c_alex.get(t2_audio_url).content, wav_confirm)
        confirm_butler_turn(self.alex, t2_id)
        self.assertEqual(c_alex.get(t2_audio_url).status_code, 404)
        self.assertEqual(engine2.poll_once(), 1)
        self.assertEqual(c_alex.get(t2_audio_url).content, wav_done)

        # Case 3: Staged /reply-audio/ is unpublished until /result/ binds exact sha256;
        # submitting /result/ without matching sha256 or as failed wipes staged audio.
        worker = _https_client()
        auth = {"HTTP_AUTHORIZATION": _basic(self.login_a, self.secret_a)}
        staged_turn, _ = create_butler_turn(self.alex, input_text="Staged", want_voice_reply=True)
        up = worker.post(reverse("butler_turn_reply_audio_upload", args=[staged_turn.pk]),
                         data=wav_confirm, content_type="audio/wav", **auth)
        self.assertEqual(up.status_code, 200)
        staged_url = reverse("butler_turn_reply_audio", args=[self.h.pk, staged_turn.pk])
        self.assertEqual(c_alex.get(staged_url).status_code, 404)
        res_no_sha = worker.post(
            reverse("butler_turn_result", args=[staged_turn.pk]),
            data=json.dumps({"status": "completed", "reply_text": "Ohne Audio-Bindung"}),
            content_type="application/json", **auth,
        )
        self.assertEqual(res_no_sha.status_code, 200)
        staged_turn.refresh_from_db()
        self.assertIsNone(staged_turn.reply_audio_data)
        self.assertEqual(c_alex.get(staged_url).status_code, 404)

        # Case 4: Atomic multipart /result/ rejects audio for FAILED status or non-voice turn (409).
        fail_turn, _ = create_butler_turn(self.alex, input_text="Fail", want_voice_reply=True)
        bad_fail = worker.post(
            reverse("butler_turn_result", args=[fail_turn.pk]),
            data={
                "result": json.dumps({"status": "failed", "reply_text": "Fehler"}),
                "reply_audio": SimpleUploadedFile("reply.wav", wav_done, content_type="audio/wav"),
            },
            **auth,
        )
        self.assertEqual(bad_fail.status_code, 409)
        fail_turn.refresh_from_db()
        self.assertIsNone(fail_turn.reply_audio_data)


@skipUnless(connection.vendor == "postgresql", "real concurrent PostgreSQL transaction test")
class ConcurrentChatAndButlerTests(TransactionTestCase):
    def test_simultaneous_device_heartbeats_for_one_member(self):
        household = Household.objects.create(name="Poll concurrency")
        user = get_user_model().objects.create_user(username="poll_concurrency")
        member = Membership.objects.create(household=household, user=user)
        credentials = [issue_device(user, member.pk, name, scope=CalendarDevice.Scope.FULL_ASSISTANT)
                       for name in ("Phone", "Tablet")]
        for device in CalendarDevice.objects.filter(member=member):
            ButlerDeviceGrant.objects.create(device=device)
        barrier = Barrier(2)

        def poll(auth):
            try:
                barrier.wait(timeout=5)
                response = _https_client().get(
                    reverse("butler_pending") + "?heartbeat=1", HTTP_AUTHORIZATION=_basic(*auth))
                return response.status_code, response.json()
            finally:
                connections.close_all()

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(poll, credentials))
        self.assertEqual(results, [(200, {"schema_version": 1, "heartbeat": True})] * 2)
        self.assertEqual(ButlerDeviceGrant.objects.filter(
            device__member=member, last_polled_at__isnull=False).count(), 2)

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

        issue_device(u, member.pk, "Concurrent Butler", scope=CalendarDevice.Scope.FULL_ASSISTANT)
        ButlerDeviceGrant.objects.create(
            device=CalendarDevice.objects.get(member=member, scope=CalendarDevice.Scope.FULL_ASSISTANT),
            last_polled_at=timezone.now(),
        )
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

    def test_m3_late_committing_message_waits_for_household_lock_and_stays_unread(self):
        """PostgreSQL M3 regression: an earlier-started, later-committed message must count as unread."""
        User = get_user_model()
        h = Household.objects.create(name="Order Haushalt")
        ua = User.objects.create_user(username="order_alex", password="Password123!", first_name="Alex")
        un = User.objects.create_user(username="order_nicole", password="Password123!", first_name="Nicole")
        alex = Membership.objects.create(household=h, user=ua)
        nicole = Membership.objects.create(household=h, user=un)

        first_msg, _ = post_message(alex, "Erste Nachricht")
        mark_read_through(alex, first_msg.pk)
        started = Barrier(2)
        errors = []

        def late_sender():
            try:
                m = Membership.objects.get(pk=nicole.pk)
                started.wait(timeout=5)
                # Must wait on Household FOR UPDATE lock held by Alex's concurrent transaction
                # and stamp its created_at AFTER Alex's transaction commits!
                post_message(m, "Spät committete Nachricht von Nicole")
            except Exception as err:
                errors.append(err)
            finally:
                connections.close_all()

        worker = Thread(target=late_sender, daemon=True)
        try:
            with transaction.atomic():
                Household.objects.select_for_update().filter(pk=h.pk).first()
                worker.start()
                started.wait(timeout=5)
                sleep(0.08)
                alex_second = ChatMessage.objects.create(
                    household=h, author=alex, body="Alex während Sperre", created_at=timezone.now()
                )
                mark_read_through(alex, alex_second.pk)
        finally:
            worker.join(10)

        self.assertEqual(errors, [])
        # Nicole's transaction committed AFTER Alex marked alex_second read -> MUST be 1 unread, never 0!
        self.assertEqual(unread_count(alex), 1)
