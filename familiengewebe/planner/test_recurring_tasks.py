"""Recurring tasks share one transactional completion path with every client."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
import json
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import close_old_connections, connection
from django.http import Http404
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from .calendar_core import next_task_due
from .forms import TaskForm
from .models import CreationReceipt, Household, Membership, Task
from .services import completion, create_entry, OperationConflict


def household():
    user = get_user_model().objects.create_user(username="repeat-owner")
    other = get_user_model().objects.create_user(username="repeat-other")
    home = Household.objects.create(name="Synthetic")
    return (Membership.objects.create(user=user, household=home),
            Membership.objects.create(user=other, household=home))


class RecurringTaskTests(TestCase):
    def setUp(self):
        self.owner, self.other = household()
        self.today = date(2027, 2, 1)
        self.clock = patch("familiengewebe.planner.services.timezone.localdate", return_value=self.today)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def task(self, **fields):
        return Task.objects.create(owner=self.owner, title="Synthetic routine",
            **{"due": date(2027, 1, 1), "frequency": "weekly", **fields})

    def test_anchored_next_due_and_no_backfill(self):
        self.assertEqual(next_task_due(date(2027, 1, 1), "weekly", self.today), date(2027, 2, 5))
        self.assertEqual(next_task_due(date(2027, 1, 31), "monthly", self.today), date(2027, 3, 31))
        self.assertEqual(next_task_due(date(2028, 2, 29), "yearly", self.today), date(2032, 2, 29))
        self.assertEqual(next_task_due(date(2027, 4, 1), "daily", self.today), date(2027, 4, 2))
        row = self.task()
        self.assertTrue(completion(self.other, Task, row.pk, 1, True))
        row.refresh_from_db()
        self.assertTrue(row.done)
        self.assertIsNotNone(row.completed_at)
        successor = Task.objects.get(pk=row.next_task_id)
        self.assertEqual((successor.due, successor.owner, successor.visibility, successor.frequency),
                         (date(2027, 2, 5), row.owner, row.visibility, row.frequency))
        self.assertFalse(completion(self.other, Task, row.pk, 1, True))
        self.assertTrue(completion(self.other, Task, row.pk, 2, True))
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(Task.objects.filter(done=False).count(), 1)

    def test_undo_only_untouched_successor(self):
        row = self.task()
        self.assertTrue(completion(self.owner, Task, row.pk, 1, True))
        self.assertTrue(completion(self.owner, Task, row.pk, 2, False))
        row.refresh_from_db()
        self.assertFalse(row.done)
        self.assertIsNone(row.completed_at)
        self.assertIsNone(row.next_task_id)
        self.assertEqual(Task.objects.count(), 1)
        self.assertTrue(completion(self.owner, Task, row.pk, 3, True))
        row.refresh_from_db()
        successor = Task.objects.get(pk=row.next_task_id)
        Task.objects.filter(pk=successor.pk).update(revision=2, title="Edited successor")
        self.assertFalse(completion(self.owner, Task, row.pk, 4, False))
        successor.delete()
        self.assertFalse(completion(self.owner, Task, row.pk, 4, False))
        row.refresh_from_db()
        self.assertTrue(row.done)
        self.assertEqual(row.revision, 4)

    def test_private_and_shared_only_scope(self):
        row = self.task(visibility="private")
        with self.assertRaises(Http404):
            completion(self.other, Task, row.pk, 1, True)
        with self.assertRaises(Http404):
            completion(self.owner, Task, row.pk, 1, True, shared_only=True)
        self.assertTrue(completion(self.owner, Task, row.pk, 1, True))
        row.refresh_from_db()
        self.assertEqual(Task.objects.get(pk=row.next_task_id).visibility, "private")

    def test_form_requires_date_and_old_receipts_remain_valid(self):
        key = uuid4()
        raw = {"title": "Synthetic", "visibility": "shared", "operation_id": key}
        self.assertFalse(TaskForm({**raw, "frequency": "weekly"}).is_valid())
        form = TaskForm(raw)
        self.assertTrue(form.is_valid(), form.errors)
        # Exact pre-migration canonical receipt for an ordinary task.
        row = Task.objects.create(owner=self.owner, title=raw["title"])
        payload = {"title": raw["title"], "visibility": "shared", "due": None, "done": False}
        digest = hashlib.sha256(json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True,
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        CreationReceipt.objects.create(member=self.owner, operation_id=key, kind="task",
                                       item_id=row.pk, payload_digest=digest)
        self.assertEqual(create_entry(self.owner, form), row.pk)
        changed = TaskForm({**raw, "frequency": "weekly", "due": "2027-01-01"})
        self.assertTrue(changed.is_valid(), changed.errors)
        with self.assertRaises(OperationConflict):
            create_entry(self.owner, changed)
        recurring = self.task()
        old_edit = TaskForm({"title": "Renamed", "visibility": "shared", "due": recurring.due},
                            instance=recurring)
        self.assertTrue(old_edit.is_valid(), old_edit.errors)
        self.assertEqual(old_edit.instance.frequency, "weekly")

    def test_web_create_complete_and_calendar_projection(self):
        self.client.force_login(self.owner.user)
        home = self.owner.household_id
        response = self.client.post(reverse("add", args=[home, "task"]), {
            "title": "Synthetic routine", "visibility": "shared", "frequency": "daily",
            "due": "2027-02-01", "operation_id": str(uuid4())}, secure=True)
        self.assertEqual(response.status_code, 302)
        row = Task.objects.get()
        response = self.client.post(reverse("mark", args=[home, "task", row.pk]),
                                    {"revision": row.revision, "done": "true"}, secure=True)
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        successor = Task.objects.get(pk=row.next_task_id)
        self.assertEqual(successor.due, date(2027, 2, 2))
        response = self.client.get(reverse("dashboard", args=[home])+"?section=tasks", secure=True)
        self.assertContains(response, "Wiederholung")
        from .services import task_deadlines
        self.assertEqual(list(task_deadlines(self.owner, self.today, date(2027, 2, 3))), [successor])

    def test_completed_recurring_definition_cannot_be_reanchored(self):
        row = self.task()
        self.assertTrue(completion(self.owner, Task, row.pk, 1, True))
        row.refresh_from_db()
        for fields in ({"frequency": "none", "due": row.due},
                       {"frequency": "weekly", "due": date(2027, 1, 2)}):
            form = TaskForm({"title": row.title, "visibility": row.visibility, **fields}, instance=row)
            self.assertFalse(form.is_valid())


class RecurringTaskConcurrencyTests(TransactionTestCase):
    def test_two_writers_one_successor(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locking")
        owner, other = household()
        row = Task.objects.create(owner=owner, title="Synthetic concurrent task",
                                  frequency="weekly", due=date(2027, 1, 1))
        barrier = Barrier(2)

        def finish(member):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return completion(member, Task, row.pk, 1, True)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(finish, (owner, other)))
        self.assertCountEqual(result, [True, False])
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(Task.objects.filter(done=False).count(), 1)

    def test_offline_owner_and_member_completion_no_membership_lock_cycle(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locking")
        owner, other = household()
        row = Task.objects.create(owner=owner, title="Synthetic offline routine",
                                  frequency="weekly", due=date(2027, 1, 1))
        home = owner.household_id
        url = reverse("offline_sync", args=[home])
        owner_ready, task_locked = Event(), Event()

        def ordered_completion(member, *args, **kwargs):
            # Each request already holds its own membership lock. Force the
            # non-owner to take the task lock before the owner can acquire it.
            if member.pk == owner.pk:
                owner_ready.set()
                if not task_locked.wait(10):
                    raise AssertionError("Non-owner did not acquire the task lock")
            else:
                if not owner_ready.wait(10):
                    raise AssertionError("Owner did not acquire the membership lock")
                Task.objects.select_for_update().get(pk=row.pk)
                task_locked.set()
            return completion(member, *args, **kwargs)

        def finish(member):
            close_old_connections()
            try:
                client = Client(enforce_csrf_checks=True)
                client.force_login(member.user)
                binding = client.get(reverse("snapshot", args=[home]), secure=True)[
                    "X-Familiengewebe-Offline-Binding"]
                bootstrap = client.get(url, secure=True,
                                       HTTP_X_FAMILIENGEWEBE_OFFLINE_BINDING=binding)
                response = client.post(url, {
                    "action": "completion", "kind": "task", "operation_id": str(uuid4()),
                    "item_id": str(row.pk), "revision": 1, "done": True,
                }, content_type="application/json", secure=True,
                    HTTP_X_FAMILIENGEWEBE_OFFLINE_BINDING=binding,
                    HTTP_X_CSRFTOKEN=bootstrap.json()["csrf"],
                    HTTP_REFERER="https://testserver/")
                return response.status_code
            finally:
                close_old_connections()

        with patch("familiengewebe.planner.offline_sync.completion", ordered_completion):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(finish, (owner, other)))
        self.assertCountEqual(results, [200, 409])
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(Task.objects.filter(done=False).count(), 1)
        self.assertEqual(CreationReceipt.objects.count(), 1)

    def test_assistant_completion_no_membership_lock_cycle(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locking")
        from base64 import b64encode
        from .calendar_devices import authenticate_device, issue_device

        owner, other = household()
        # The two writer implementations share authentication, but acquire the
        # target row at different points. Exercise both and the personal variant.
        for endpoint, scope in (
            ("assistant_access", "assistant"),
            ("personal_assistant_access", "personal_assist"),
            ("calendar_assistant", "personal_full"),
        ):
            with self.subTest(scope=scope):
                row = Task.objects.create(owner=owner, title="Synthetic " + scope,
                                          frequency="weekly", due=date(2027, 1, 1))
                credentials = {m.pk: issue_device(m.user, m.pk, "Synthetic", scope=scope)
                               for m in (owner, other)}
                operations = {m.pk: uuid4() for m in (owner, other)}
                owner_ready, task_locked = Event(), Event()

                def ordered_auth(*args, **kwargs):
                    member = authenticate_device(*args, **kwargs)
                    if member is not None and kwargs.get("lock"):
                        # Both requests already hold their own authenticated
                        # membership lock. Reproduce the problematic order.
                        if member.pk == owner.pk:
                            owner_ready.set()
                            if not task_locked.wait(10):
                                raise AssertionError("Non-owner did not lock task")
                        else:
                            if not owner_ready.wait(10):
                                raise AssertionError("Owner did not lock membership")
                            Task.objects.select_for_update().get(pk=row.pk)
                            task_locked.set()
                    return member

                def finish(member):
                    close_old_connections()
                    try:
                        header = "Basic " + b64encode(
                            ":".join(credentials[member.pk]).encode()).decode()
                        return Client().post(reverse(endpoint), {
                            "action": "completion", "kind": "task",
                            "operation_id": str(operations[member.pk]),
                            "item_id": str(row.pk), "revision": 1, "done": True,
                        }, content_type="application/json", secure=True,
                            HTTP_AUTHORIZATION=header).status_code
                    finally:
                        close_old_connections()

                with patch("familiengewebe.planner.widget_views.authenticate_device", ordered_auth):
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        results = list(pool.map(finish, (owner, other)))
                self.assertEqual(results, [409, 200])
                row.refresh_from_db()
                self.assertTrue(row.done)
                successor = Task.objects.get(pk=row.next_task_id)
                self.assertEqual((successor.owner_id, successor.visibility, successor.frequency),
                                 (owner.pk, row.visibility, "weekly"))
                self.assertFalse(successor.done)
                self.assertEqual(Task.objects.filter(title=row.title).count(), 2)
                self.assertEqual(CreationReceipt.objects.filter(
                    operation_id__in=operations.values()).count(), 1)
