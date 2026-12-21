"""Familienweber invitation intake, with synthetic messages only."""
import base64
import json
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from unittest.mock import patch

from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from . import invitation_api
from .calendar_devices import Scope, authenticate_device, issue_device
from .models import Document, DocumentLink, Event, EventInfo, Household, Membership
from .test_documents import invitation, reply


class InvitationAssistantTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a, self.b = [User.objects.create_user(username=n) for n in ("a", "b")]
        self.h = Household.objects.create(name="Test")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.url = reverse("invitation_assistant")
        self.auth = self.credentials(self.a, self.ma, Scope.FULL_ASSISTANT)

    @staticmethod
    def credentials(user, member, scope):
        login, secret = issue_device(user, member.pk, "Familienweber", scope=scope)
        return "Basic " + base64.b64encode(f"{login}:{secret}".encode()).decode()

    def post(self, request, message=None, auth=None):
        message = invitation() if message is None else message
        return self.client.post(self.url, {"request": json.dumps(request),
                                           "message": SimpleUploadedFile("x.eml", message)},
                                secure=True, HTTP_AUTHORIZATION=auth or self.auth)

    def create(self, message=None, **changes):
        body = {"action": "create", "operation_id": str(uuid4()), "visibility": "shared",
                "fields": {"title": "Goldene Testfeier", "start": "2027-06-12", "start_time": "14:30",
                           "open_end": True},
                "info": {"location": "Testsaal", "program": "14:30 Empfang", "reply_due": "2027-05-01"},
                **changes}
        return self.post(body, message)

    def test_preview_stores_privately_and_suggests(self):
        result = self.post({"action": "preview"}).json()
        self.assertEqual(result["status"], "new")
        self.assertEqual(result["suggestions"]["fields"]["start"], "2027-06-12")
        self.assertEqual(result["suggestions"]["fields"]["start_time"], "14:30")
        self.assertEqual([a["filename"] for a in result["attachments"]], ["karte.png"])
        self.assertFalse(Event.objects.exists())
        self.assertEqual(set(Document.objects.values_list("visibility", flat=True)), {"private"})

    def test_create_shares_only_the_card_and_is_idempotent(self):
        first = self.create(share="card").json()
        self.assertEqual(first["status"], "created")
        event = Event.objects.get()
        self.assertTrue(event.open_end)
        self.assertEqual(EventInfo.objects.get(event=event).location, "Testsaal")
        self.assertEqual(Document.objects.get(kind="image").visibility, "shared")
        self.assertEqual(Document.objects.get(kind="eml").visibility, "private")
        self.assertEqual({d["kind"]: d["visibility"] for d in first["documents"]}, {"image": "shared", "eml": "private"})
        again = self.create().json()
        self.assertEqual((again["status"], again["event_id"]), ("known", first["event_id"]))
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(self.post({"action": "preview"}).json()["status"], "known")

    def test_only_selected_attachment_shared_never_mail_or_others(self):
        mail = invitation(extra=b"%PDF-1.4 test")
        preview = self.post({"action": "preview"}, mail).json()
        selected = next(p["id"] for p in preview["attachments"] if p["kind"] == "pdf")
        for invalid in ([preview["document_id"]], [str(uuid4())], [selected, selected]):
            self.assertEqual(self.create(mail, share_ids=invalid).status_code, 400)
        self.assertFalse(Event.objects.exists())
        self.assertEqual(self.create(mail, share_ids=[selected], info={"reply": "yes"}).status_code, 200)
        self.assertEqual(EventInfo.objects.get().reply, "yes")
        self.assertEqual(list(Document.objects.filter(visibility="shared").values_list("kind", flat=True)), ["pdf"])
        Document.objects.filter(pk=selected).update(visibility="private")
        self.assertEqual(self.create(mail, share_ids=[selected]).json()["status"], "known")
        self.assertFalse(Document.objects.filter(visibility="shared").exists())

    def test_no_implicit_sharing_or_ambiguous_card(self):
        from email import message_from_bytes, policy
        from .test_documents import PNG
        mail = message_from_bytes(invitation(), policy=policy.default)
        mail.add_attachment(PNG + b"2", maintype="image", subtype="png", filename="other.png")
        self.assertEqual(self.create(mail.as_bytes(), share="card").status_code, 400)
        self.assertEqual(self.create(mail.as_bytes()).status_code, 200)
        self.assertEqual(Document.objects.filter(kind="image").count(), 2)
        self.assertFalse(Document.objects.filter(visibility="shared").exists())

    def test_private_event_shares_nothing(self):
        self.create(visibility="private")
        self.assertEqual(set(Document.objects.values_list("visibility", flat=True)), {"private"})

    def test_reply_joins_the_event_as_followup(self):
        self.create()
        result = self.post({"action": "preview"}, reply()).json()
        self.assertEqual(result["status"], "followup")
        self.assertEqual(EventInfo.objects.get().reply, "open")
        self.assertEqual(DocumentLink.objects.filter(document__kind="eml").count(), 2)

    def test_followup_comparison_survives_repeat_without_overwriting(self):
        self.create()
        raw = reply().replace(b"Wir kommen gern.", b"Neuer Beginn 16 Uhr. Datum 12.06.2027 oder 15.06.2027.")
        for status in ("followup", "known"):
            result = self.post({"action": "preview"}, raw).json()
            self.assertEqual(result["status"], status)
            comparison = result["comparison"]
            self.assertTrue(comparison["warnings"])
            self.assertEqual(comparison["changes"], [{"field": "start_time", "label": "Beginn",
                                                       "current": "14:30", "mentioned": "16:00"}])
            self.assertEqual(comparison["event_revision"], 1)

    def test_conflicting_references_never_pick_a_first_event(self):
        self.create()
        self.create(invitation("<second@example.invalid>"))
        message = reply("<inv-1@example.invalid> <second@example.invalid>")
        before = (Document.objects.count(), DocumentLink.objects.count())
        for result in (self.post({"action": "preview"}, message), self.create(message)):
            self.assertEqual(result.status_code, 400)
            self.assertIn("references", result.json()["fields"])
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual((Document.objects.count(), DocumentLink.objects.count()), before)

    def test_two_references_to_one_event_and_foreign_reference(self):
        self.create()
        other = self.credentials(self.b, self.mb, Scope.FULL_ASSISTANT)
        response = self.post({"action": "create", "operation_id": str(uuid4()), "visibility": "private",
                              "fields": {"title": "Foreign", "start": "2027-06-11"}},
                             invitation("<other@example.invalid>"), auth=other)
        self.assertEqual(response.status_code, 200)
        self.post({"action": "preview"}, reply())
        message = reply("<inv-1@example.invalid> <reply-1@example.invalid> <other@example.invalid>")
        message = message.replace(b"Message-ID: <reply-1", b"Message-ID: <reply-2")
        result = self.post({"action": "preview"}, message).json()
        self.assertEqual(result["status"], "followup")
        self.assertEqual(result["event_id"], str(Event.objects.get(owner=self.ma).pk))

    def test_invalid_fields_create_nothing(self):
        result = self.create(fields={"title": "", "start": "2027-06-12"})
        self.assertEqual(result.status_code, 400)
        self.assertIn("title", result.json()["fields"])
        self.assertFalse(Event.objects.exists())

    def test_scope_and_request_shape(self):
        calendar_only = self.credentials(self.a, self.ma, Scope.CALENDAR_ASSISTANT)
        self.assertEqual(self.post({"action": "preview"}, auth=calendar_only).status_code, 401)
        self.assertEqual(self.post({"action": "preview"}, auth="Basic eDp5").status_code, 401)
        self.assertEqual(self.post({"action": "preview", "x": 1}).status_code, 400)
        self.assertEqual(self.post({"action": "preview"}, b"%PDF-1.4 not a mail").status_code, 400)
        self.assertEqual(self.create(share="all").status_code, 400)
        self.assertFalse(Document.objects.filter(kind="pdf").exists())

    def test_same_operation_with_other_mail_conflicts(self):
        operation = str(uuid4())
        self.assertEqual(self.create(operation_id=operation).status_code, 200)
        other = self.create(invitation("<inv-2@example.invalid>"), operation_id=operation,
                            fields={"title": "Andere Feier", "start": "2027-07-01"})
        self.assertEqual(other.status_code, 409)
        self.assertEqual(Event.objects.count(), 1)

    def test_same_operation_and_fields_with_other_mail_conflicts(self):
        operation = str(uuid4())
        first = self.create(operation_id=operation).json()
        other = self.create(invitation("<inv-2@example.invalid>"), operation_id=operation)
        self.assertEqual(other.status_code, 409)
        self.assertEqual(Event.objects.count(), 1)
        self.assertFalse(DocumentLink.objects.filter(document__filename="einladung.eml",
                                                     event_id=first["event_id"]).count() > 1)

    def test_credential_lock_runs_inside_a_transaction(self):
        # PostgreSQL rejects select_for_update outside a transaction; the
        # test transaction of TestCase would hide that, so check explicitly.
        seen, baseline = [], len(transaction.get_connection().savepoint_ids)

        def checked(*args, **kwargs):
            seen.append(len(transaction.get_connection().savepoint_ids) > baseline)
            return authenticate_device(*args, **kwargs)

        with patch.object(invitation_api, "authenticate_device", checked):
            self.assertEqual(self.post({"action": "preview"}).status_code, 200)
        self.assertEqual(seen, [True])
