import uuid
from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import CreationReceipt, Event, Household, Membership, ShoppingItem, Task


class OfflineSyncTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="a")
        self.b = User.objects.create_user(username="b")
        self.h = Household.objects.create(name="Synthetic")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.other = Membership.objects.create(user=self.a, household=Household.objects.create(name="Other"))
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.a)
        self.url = reverse("offline_sync", args=[self.h.pk])
        self.binding = self.client.get(reverse("snapshot", args=[self.h.pk]), secure=True)[
            "X-Familiengewebe-Offline-Binding"]
        bootstrap = self.client.get(self.url, secure=True,
                                    HTTP_X_FAMILIENGEWEBE_OFFLINE_BINDING=self.binding)
        self.assertEqual(bootstrap.status_code, 200)
        self.csrf = bootstrap.json()["csrf"]

    def post(self, payload, **overrides):
        headers = {"HTTP_X_FAMILIENGEWEBE_OFFLINE_BINDING": self.binding,
                   "HTTP_X_CSRFTOKEN": self.csrf, "HTTP_REFERER": "https://testserver/"}
        return self.client.post(self.url, payload, content_type="application/json",
                                secure=True, **{**headers, **overrides})

    def create(self, kind, **fields):
        return {"action": "create", "kind": kind, "operation_id": str(uuid.uuid4()),
                "fields": fields}

    def change(self, row, kind, action, **fields):
        return {"action": action, "kind": kind, "operation_id": str(uuid.uuid4()),
                "item_id": str(row.pk), "revision": row.revision, **fields}

    def test_create_replay_and_payload_conflict(self):
        for kind, model, fields in [
            ("task", Task, {"title": "Synthetic task", "due": "2026-12-05"}),
            ("shopping", ShoppingItem, {"title": "Synthetic shop", "quantity": "2"}),
            ("event", Event, {"title": "Synthetic event", "start": "2026-12-05", "end": "2026-12-06"}),
        ]:
            with self.subTest(kind=kind):
                payload = self.create(kind, **fields)
                first = self.post(payload)
                self.assertEqual(first.status_code, 200, first.content)
                self.assertEqual(self.post(payload).json(), first.json())
                row = model.objects.get(pk=first.json()["item_id"])
                self.assertEqual(row.owner, self.ma)
                self.assertEqual(row.visibility, "shared")
                self.assertEqual(model.objects.count(), 1)
                self.assertEqual(self.post({**payload, "fields": {**fields, "title": "Changed"}}).status_code, 409)
        self.assertEqual(CreationReceipt.objects.count(), 3)

    def test_recurring_completion_replay_creates_one_successor(self):
        row = Task.objects.create(owner=self.mb, title="Synthetic recurring", due=date(2027, 1, 2),
                                  frequency="weekly")
        payload = self.change(row, "task", "completion", done=True)
        result = self.post(payload)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(self.post(payload).json(), result.json())
        row.refresh_from_db()
        successor = Task.objects.get(pk=row.next_task_id)
        self.assertEqual((successor.owner, successor.visibility, successor.frequency),
                         (row.owner, row.visibility, "weekly"))
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(Task.objects.filter(done=False).count(), 1)
        self.assertEqual(self.post(self.change(row, "task", "completion", done=False)).status_code, 200)
        self.assertEqual(Task.objects.count(), 1)

    def test_completion_and_event_rename_replay(self):
        for model, kind in [(Task, "task"), (ShoppingItem, "shopping")]:
            row = model.objects.create(owner=self.mb, title="Shared")
            payload = self.change(row, kind, "completion", done=True)
            result = self.post(payload)
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(self.post(payload).json(), result.json())
            row.refresh_from_db()
            self.assertTrue(row.done)
            self.assertEqual(row.revision, 2)
            self.assertEqual(self.post({**payload, "done": False}).status_code, 409)
        row = Event.objects.create(owner=self.ma, title="Shared", start=date(2026, 12, 5), end=date(2026, 12, 6))
        payload = self.change(row, "event", "rename", title="Updated")
        result = self.post(payload)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(self.post(payload).json(), result.json())
        row.refresh_from_db()
        self.assertEqual((row.title, row.revision), ("Updated", 2))

    def test_cas_conflict_does_not_consume_operation_or_mutate(self):
        row = Task.objects.create(owner=self.ma, title="Shared")
        payload = self.change(row, "task", "completion", done=True)
        Task.objects.filter(pk=row.pk).update(revision=2)
        self.assertEqual(self.post(payload).status_code, 409)
        self.assertFalse(CreationReceipt.objects.filter(operation_id=payload["operation_id"]).exists())
        row.refresh_from_db()
        self.assertFalse(row.done)
        self.assertEqual(row.revision, 2)

    def test_shared_only_and_same_household(self):
        for owner, visibility in [(self.ma, "private"), (self.mb, "private"), (self.other, "shared")]:
            row = Task.objects.create(owner=owner, visibility=visibility, title="Not permitted")
            self.assertEqual(self.post(self.change(row, "task", "completion", done=True)).status_code, 404)
            row.refresh_from_db()
            self.assertFalse(row.done)
        row = Event.objects.create(owner=self.mb, title="Other owner's event",
                                   start=date(2026, 12, 5), end=date(2026, 12, 6))
        self.assertEqual(self.post(self.change(row, "event", "rename", title="No")).status_code, 404)
        for key, value in [("visibility", "private"), ("owner", self.ma.pk), ("revision", 1)]:
            payload = self.create("task", title="No", **{key: value})
            self.assertEqual(self.post(payload).status_code, 400)
        self.assertEqual(CreationReceipt.objects.count(), 0)

    def test_csrf_session_revocation_and_invalid_payload(self):
        payload = self.create("task", title="Synthetic")
        self.assertEqual(self.post(payload, HTTP_X_CSRFTOKEN="").status_code, 403)
        self.assertEqual(self.post(payload, HTTP_X_FAMILIENGEWEBE_OFFLINE_BINDING="0" * 64).status_code, 403)
        self.assertEqual(self.post({**payload, "operation_id": "invalid"}).status_code, 400)
        self.assertEqual(self.post(self.create("task", title="")).status_code, 400)
        Membership.objects.filter(pk=self.ma.pk).update(active=False)
        self.assertEqual(self.post(payload).status_code, 404)
        self.assertEqual(Task.objects.count(), 0)
        self.assertEqual(CreationReceipt.objects.count(), 0)

    def test_replay_after_visibility_change_never_writes_private(self):
        row = Task.objects.create(owner=self.ma, title="Shared")
        payload = self.change(row, "task", "completion", done=True)
        self.assertEqual(self.post(payload).status_code, 200)
        Task.objects.filter(pk=row.pk).update(visibility="private", done=False, completed_at=None, revision=3)
        self.assertEqual(self.post(payload).status_code, 404)
        row.refresh_from_db()
        self.assertFalse(row.done)
        self.assertEqual(row.revision, 3)

    def test_shared_completion_with_wrong_kind_or_boolean(self):
        row = Task.objects.create(owner=self.ma, title="Shared")
        payload = self.change(row, "task", "completion", done=True)
        for bad in [{**payload, "done": "true"}, {**payload, "revision": True},
                    {**payload, "kind": "unknown"}, {**payload, "extra": 1}]:
            self.assertEqual(self.post(bad).status_code, 400)
        row.refresh_from_db()
        self.assertFalse(row.done)
        self.assertEqual(CreationReceipt.objects.count(), 0)
