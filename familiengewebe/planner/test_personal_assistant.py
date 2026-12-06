"""Personal assistant scope: explicit consent, membership-bound calendar, no scope escalation."""
from base64 import b64encode
from datetime import date
from io import StringIO
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from .calendar_devices import issue_device, revoke_device
from .models import CalendarDevice, Event, Household, Membership, ShoppingItem, Task


class PersonalAssistantTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="a")
        self.b = User.objects.create_user(username="b")
        self.h = Household.objects.create(name="Synthetic")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.other = Membership.objects.create(user=self.a, household=Household.objects.create(name="Other"))
        self.personal = reverse("personal_assistant_access")
        self.shared = reverse("assistant_access")
        self.credentials = issue_device(self.a, self.ma.pk, "Personal", scope="personal_assist")
        self.common_credentials = issue_device(self.a, self.ma.pk, "Shared", scope="assistant")
        self.client = Client(enforce_csrf_checks=True)

    def auth(self, credentials):
        return "Basic " + b64encode(":".join(credentials).encode()).decode()

    def get(self, path=None, credentials=None, **kw):
        return self.client.get(path or self.personal, {"from": "2027-01-02", "days": "7", **kw},
                               secure=True, HTTP_AUTHORIZATION=self.auth(credentials or self.credentials))

    def post(self, payload, path=None, credentials=None, **kw):
        return self.client.post(path or self.personal, payload, content_type="application/json",
                                secure=True, HTTP_AUTHORIZATION=self.auth(credentials or self.credentials), **kw)

    def create(self, **overrides):
        return {"action": "create_private_event", "kind": "event", "operation_id": str(uuid4()),
                "fields": {"title": "Synthetic private event", "start": "2027-01-02", "end": "2027-01-03"},
                **overrides}

    def test_explicit_projection_and_scope_isolation(self):
        for owner, visibility, title in [
            (self.ma, "shared", "Own shared"),
            (self.mb, "shared", "Other shared"),
            (self.ma, "private", "Own private"),
            (self.mb, "private", "Other private"),
            (self.other, "private", "Foreign private"),
            (self.other, "shared", "Foreign shared"),
        ]:
            Event.objects.create(owner=owner, visibility=visibility, title=title,
                                 start=date(2027, 1, 2), end=date(2027, 1, 3))
            Task.objects.create(owner=owner, visibility=visibility, title=title)
            ShoppingItem.objects.create(owner=owner, visibility=visibility, title=title)
        default = self.get()
        shared = self.get(self.shared, self.common_credentials)
        self.assertEqual(default.status_code, 200)
        self.assertEqual(default.json(), shared.json())
        response = self.get(scope="visible")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual({(r["title"], r["visibility"]) for r in response.json()["events"]["items"]},
                         {("Own shared", "shared"), ("Other shared", "shared"), ("Own private", "private")})
        for group in ("tasks", "shopping"):
            self.assertEqual({r["title"] for r in response.json()[group]["items"]}, {"Own shared", "Other shared"})
        self.assertEqual(self.get(self.shared, self.common_credentials, scope="visible").status_code, 400)
        self.assertEqual(self.get(self.shared, self.credentials).status_code, 401)
        self.assertEqual(self.get(self.personal, self.common_credentials).status_code, 401)
        self.assertEqual(self.get(scope="visible", member=str(self.mb.pk)).status_code, 400)
        self.assertEqual(self.get(scope="private").status_code, 400)
        for scope in ("widget", "personal_widget", "caldav"):
            creds = issue_device(self.a, self.ma.pk, scope, scope=scope)
            self.assertEqual(self.get(credentials=creds, scope="visible").status_code, 401)
            self.assertEqual(self.post(self.create(), credentials=creds).status_code, 401)

    def test_private_creation_replay_and_visibility(self):
        raw = self.create()
        response = self.post(raw)
        self.assertEqual(response.status_code, 200)
        receipt = response.json()
        self.assertEqual(receipt["visibility"], "private")
        row = Event.objects.get(pk=receipt["item_id"])
        self.assertEqual((row.owner, row.visibility), (self.ma, "private"))
        self.assertEqual(self.post(raw).json(), receipt)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(self.post({**raw, "action": "create"}).status_code, 409)
        self.assertEqual(self.post({**raw, "fields": {**raw["fields"], "title": "Different"}}).status_code, 409)
        self.assertEqual(self.post(raw, self.shared, self.common_credentials).status_code, 400)
        self.assertEqual(self.post(raw, self.personal, self.common_credentials).status_code, 401)
        self.assertEqual(self.post(self.create(kind="task", fields={"title": "No"})).status_code, 400)
        self.assertEqual(self.post(self.create(fields={**raw["fields"], "owner": str(self.mb.pk)})).status_code, 400)
        self.assertEqual(self.post(self.create(fields={**raw["fields"], "visibility": "shared"})).status_code, 400)
        self.assertEqual(self.post(self.create(), HTTP_ORIGIN="https://other.invalid").status_code, 400)
        self.assertEqual(self.get().json()["events"]["items"], [])
        self.assertEqual(self.get(scope="visible").json()["events"]["items"][0]["id"], receipt["item_id"])
        other = issue_device(self.b, self.mb.pk, "Other", scope="personal_assist")
        self.assertEqual(self.get(credentials=other, scope="visible").json()["events"]["items"], [])
        self.assertEqual(Event.objects.count(), 1)
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        self.assertEqual(self.post(self.create()).status_code, 401)
        self.ma.active = True
        self.ma.save(update_fields=["active"])
        revoke_device(self.a, self.credentials[0])
        self.assertEqual(self.post(self.create()).status_code, 401)
        self.assertEqual(self.get(scope="visible").status_code, 401)
        self.assertEqual(Event.objects.count(), 1)

    def test_personal_enrollment_and_restore(self):
        client = Client()
        client.force_login(self.a)
        issued = client.post(reverse("calendar_devices", args=[self.h.pk]),
                             {"action": "issue", "scope": "personal_assist", "label": "Personal chat"}, secure=True)
        self.assertEqual(issued.status_code, 200)
        self.assertContains(issued, self.personal)
        self.assertEqual(issued["Cache-Control"], "no-store")
        credentials = (issued.context["device_login"], issued.context["device_password"])
        self.assertEqual(CalendarDevice.objects.get(pk=credentials[0][7:]).scope, "personal_assist")
        self.assertEqual(self.get(credentials=credentials, scope="visible").status_code, 200)
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(self.get(credentials=credentials, scope="visible").status_code, 401)
        self.assertEqual(self.post(self.create(), credentials=credentials).status_code, 401)
