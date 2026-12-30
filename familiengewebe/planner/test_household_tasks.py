from datetime import date, timedelta
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from .briefing import build_briefing
from .calendar_core import next_task_due
from .models import Task, Event, Household, Membership
from .services import set_responsibility, update_event, update_item, completion
from .test_recurring_tasks import household
from .tests import PlannerClient


class DailyPlanTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        self.author, self.other = household()
        self.client.force_login(self.author.user)
        self.home = self.author.household_id
        self.day = date(2027, 1, 8)
        self.event = Event.objects.create(owner=self.author, title="Calendar fixture", start=self.day,
                                          end=self.day + timedelta(days=1))
        self.url = reverse("prepare_event", args=[self.home, self.event.pk])
        self.fields = dict(revision=1, operation_id=str(uuid4()), title="Prepare", lead_days=2)

    def test_shared_task_filters_before_limit_and_navigation(self):
        Task.objects.bulk_create([Task(owner=self.author, title=f"Visit {i}", visibility="private")
                                  for i in range(201)])
        task = Task.objects.create(owner=self.other, title="Visit tomorrow")
        Task.objects.create(owner=self.author, title="Visit later", assignee=self.other)
        url = reverse("dashboard", args=[self.home]) + "?section=tasks&q=Visit&responsibility="
        page = self.client.get(url + "unassigned")
        self.assertEqual(page.context["open_tasks"], [task])
        self.assertContains(page, 'aria-label="Zuständigkeit"')
        self.assertNotContains(page, "Visit 0")
        claim = reverse("responsibility", args=[self.home, task.pk]) + "?" + page.context["nav_query"]
        response = self.client.post(claim, {"action":"claim", "revision":1}, follow=True)
        self.assertEqual(response.context["list_query"], "Visit")
        self.assertEqual(response.context["task_role"], "unassigned")
        self.assertEqual(response.context["open_tasks"], [])
        self.assertContains(response, "Keine offenen Treffer.")
        self.assertEqual(self.client.get(url + "mine").context["open_tasks"], [task])
        self.assertEqual(self.client.get(url + "other").status_code, 400)

    def test_self_claim_only_and_revision(self):
        task = Task.objects.create(owner=self.author, title="Claim", due=self.day)
        url = reverse("responsibility", args=[self.home, task.pk])
        self.client.force_login(self.other.user)
        self.assertContains(self.client.get(url), 'Zuweisen an')
        self.assertEqual(self.client.post(url, {"action":"claim", "revision":1}).status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.assignee, task.owner), (self.other, self.author))
        self.assertFalse(set_responsibility(self.author, task.pk, 1, True))
        self.assertFalse(set_responsibility(self.author, task.pk, 2, True))
        self.assertTrue(set_responsibility(self.other, task.pk, 2, False))
        self.assertTrue(set_responsibility(self.author, task.pk, 3, True))
        self.assertFalse(set_responsibility(self.other, task.pk, 4, False))
        self.assertTrue(update_item(self.author, Task, task.pk, 4, dict(
            title="Claim", due=self.day, visibility="private", frequency="none")))
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)
        self.assertFalse(set_responsibility(self.author, task.pk, 5, True))
        self.assertFalse(set_responsibility(self.other, task.pk, 5, True))

    def test_owner_task_edit_has_assignment_without_username_leak(self):
        task = Task.objects.create(owner=self.author, title="Assign")
        page = self.client.get(reverse("item_detail", args=[self.home, "task", task.pk]))
        self.assertContains(page, 'Zuweisen an')
        self.assertContains(page, 'name="assignee"')
        self.assertContains(page, '>Du</option>')
        self.assertNotContains(page, '>' + self.other.user.username + '</option>')

    def test_assign_shared_task_to_another_member(self):
        task = Task.objects.create(owner=self.author, title="Assign")
        url = reverse("responsibility", args=[self.home, task.pk])
        self.client.post(url, {"action": "assign", "revision": 1, "assignee": self.other.pk})
        task.refresh_from_db()
        self.assertEqual((task.assignee_id, task.revision), (self.other.pk, 2))
        self.client.post(url, {"action": "assign", "revision": 1, "assignee": self.author.pk})
        task.refresh_from_db()
        self.assertEqual(task.assignee_id, self.other.pk)
        outside = Membership.objects.create(user=self.author.user, household=Household.objects.create(name="Elsewhere"))
        self.client.post(url, {"action": "assign", "revision": 2, "assignee": outside.pk})
        task.refresh_from_db()
        self.assertEqual((task.assignee_id, task.revision), (self.other.pk, 2))

    def test_foreign_household_done_and_private_excluded(self):
        outside = Membership.objects.create(user=self.author.user, household=Household.objects.create(name="Z"))
        for owner, values in ((outside, {}), (self.author, {"done":True}),
                              (self.author, {"visibility":"private"})):
            row = Task.objects.create(owner=owner, title="x", **values)
            self.assertFalse(set_responsibility(self.other, row.pk, 1, True))
        self.client.force_login(self.other.user)
        self.assertEqual(self.client.post(self.url, self.fields).status_code, 404)

    def test_preparation_follows_date_until_personal_edit(self):
        for _ in range(2):
            self.assertEqual(self.client.post(self.url, self.fields).status_code, 302)
        row = Task.objects.get()
        self.assertEqual(row.due, date(2027,1,6))
        self.assertEqual(self.client.post(self.url, dict(self.fields, lead_days=3)).status_code, 409)
        self.assertTrue(update_event(self.author, self.event.pk, 1, {
            "start": date(2027,1,10), "end": date(2027,1,11)}))
        row.refresh_from_db()
        self.assertEqual((row.due, row.revision), (self.day, 2))
        self.assertEqual(self.client.post(self.url, self.fields).status_code, 409)
        self.assertTrue(update_item(self.author, Task, row.pk, 2, dict(title="Custom", due=self.day,
                                                     visibility="shared", frequency="none")))
        self.assertTrue(update_event(self.author, self.event.pk, 2, {"removed":True}))
        row.refresh_from_db()
        self.assertIsNone(row.preparation_for_id)
        self.assertEqual(row.title, "Custom")

        self.assertEqual(row.due, self.day)

    def test_removed_event_retires_only_its_generated_deadline(self):
        self.client.post(self.url, self.fields)
        row = Task.objects.get()
        self.assertTrue(set_responsibility(self.other, row.pk, 1, True))
        self.assertTrue(update_event(self.author, self.event.pk, 1, {"removed": True}))
        row.refresh_from_db()
        self.assertEqual((row.visibility, row.assignee_id, row.preparation_for_id, row.due,
                          row.lead_days, row.done, row.revision), ("private", None, None, None, None, False, 3))
        body = build_briefing(self.author, "morning", today=self.day)["body"]
        self.assertIn("Überfällig: 0", body)
        self.assertIn("ohne Frist: 1", body)

    def test_private_preparation_never_published_implicitly(self):
        self.assertTrue(update_event(self.author, self.event.pk, 1, {"visibility":"private"}))
        self.assertEqual(self.client.post(self.url, dict(self.fields, revision=2, visibility="shared")).status_code, 302)
        self.assertTrue(update_event(self.author, self.event.pk, 2, {"visibility":"shared"}))
        self.assertEqual(Task.objects.get().visibility, "private")
        self.assertIsNone(Task.objects.get().preparation_for_id)

    def test_withdrawing_shared_event_drops_claim_and_keeps_preparation_private(self):
        self.client.post(self.url, self.fields)
        row = Task.objects.get()
        self.assertTrue(set_responsibility(self.other, row.pk, 1, True))
        self.assertTrue(update_event(self.author, self.event.pk, 1, {"visibility":"private"}))
        row.refresh_from_db()
        self.assertEqual((row.visibility, row.assignee_id, row.preparation_for_id), ("private", None, None))
        self.assertFalse(set_responsibility(self.other, row.pk, 2, True))

    def test_briefing_and_priority_before_limit(self):
        Task.objects.bulk_create([Task(title="Later", owner=self.author, due=self.day) for i in range(203)])
        Task.objects.create(title="Important", owner=self.author, important=True, due=self.day)
        Task.objects.create(title="Other", owner=self.other, visibility="private", important=True, due=self.day)
        page = self.client.get(reverse("home")+"?briefing_date=2027-01-08", follow=True)
        self.assertEqual(page.context["open_tasks"][0].title, "Important")
        self.assertNotContains(page, "Other")
        report = build_briefing(self.author, "morning", today=self.day)["body"]
        self.assertIn("ohne Zusage: 204", report)
        self.assertNotIn("Important", report)

    def test_reminder_uses_visible_open_tasks_only(self):
        for member in (self.author, self.other):
            Task.objects.create(owner=member, visibility="private", title="Never forward",
                                due=self.day, important=True, warning_minutes=300)
        report = build_briefing(self.author, "morning", today=self.day)["body"]
        self.assertIn("Bis zum nächsten Briefing beachten · Termine 0, Aufgaben 1", report)
        self.assertNotIn("Never forward", report)
        Task.objects.filter(owner=self.author).update(done=True)
        self.assertNotIn("Bis zum nächsten", build_briefing(self.author, "morning", today=self.day)["body"])

    def test_routine_dates_and_no_duplicate_successor(self):
        for frequency, result in (("fort14",22), ("weekday",11), ("after7",15)):
            self.assertEqual(next_task_due(self.day, frequency, self.day), date(2027,1,result))
        self.assertEqual(next_task_due(self.day, "firstsu", self.day), date(2027,2,7))
        self.assertEqual(next_task_due(self.day, "after7", date(2027,1,4)), date(2027,1,11))
        task = Task.objects.create(owner=self.author, title="routine", frequency="fort14", due=self.day)
        self.assertTrue(completion(self.author, Task, task.pk, 1, True))
        self.assertFalse(completion(self.author, Task, task.pk, 1, True))
        self.assertEqual(Task.objects.count(), 2)


@skipUnless(connection.vendor == "postgresql", "real concurrent database sessions")
class ClaimRace(TransactionTestCase):
    def test_only_one_can_take(self):
        people = household()
        row = Task.objects.create(owner=people[0], title="One claim")
        barrier = Barrier(2)

        def claim(member):
            try:
                barrier.wait(timeout=8)
                return set_responsibility(member, row.pk, 1, True)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(claim, people)), [False, True])
        row.refresh_from_db()
        self.assertEqual(row.revision, 2)
        self.assertIn(row.assignee, people)
