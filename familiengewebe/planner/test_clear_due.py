"""A deadline can be removed for good without losing the entry itself."""
import json
from base64 import b64encode
from datetime import date, datetime, time, timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .calendar_core import HOUSEHOLD_ZONE
from .calendar_devices import issue_device
from .models import Event, Household, Membership, ShoppingItem, Task
from .reminders import due as due_reminders
from .services import create_preparation, set_responsibility
from .tests import PlannerClient


class ClearDueTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        home = Household.objects.create(name="Test")
        self.a, self.b = [Membership.objects.create(household=home,
            user=get_user_model().objects.create_user(username=n)) for n in ("one", "two")]
        self.client.force_login(self.a.user)

    def url(self, row):
        kind = "task" if isinstance(row, Task) else "shopping"
        return reverse("item_detail", args=[self.a.household_id, kind, row.pk])

    def post(self, row, **extra):
        """Send exactly what the rendered form would send."""
        form = self.client.get(self.url(row), secure=True).context["form"]
        data = {name: form[name].value() for name in form.fields}
        data = {name: value for name, value in data.items() if value not in (None, False, "")}
        return self.client.post(self.url(row), {"due": "", "due_time": "", "color": "", "warning_minutes": "", **data,
            "action": "edit", "revision": row.revision, "appearance_edit": "1", **extra}, secure=True)

    def task(self, **extra):
        return Task.objects.create(owner=self.a, title="Synthetisch", **{
            "due": date(2031, 5, 15), "due_time": time(18, 30), **extra})

    def test_the_action_removes_date_and_time_and_keeps_everything_else(self):
        row = self.task(color="#112233", important=True, reminder="off")
        self.assertTrue(set_responsibility(self.b, row.pk, 1, True))
        row.refresh_from_db()
        self.assertContains(self.client.get(self.url(row), secure=True), "Frist entfernen")
        self.assertEqual(self.post(row, clear_due="1").status_code, 302)
        before, revision = row, row.revision
        row = Task.objects.get(pk=row.pk)
        self.assertEqual((row.due, row.due_time, row.revision), (None, None, revision + 1))
        for name in ("title", "visibility", "color", "important", "reminder", "assignee_id", "done", "frequency"):
            self.assertEqual(getattr(row, name), getattr(before, name), name)
        self.assertNotContains(self.client.get(self.url(row), secure=True), "Frist entfernen")

    def test_other_edits_in_the_same_form_are_saved_not_lost(self):
        row = self.task()
        self.assertEqual(self.post(row, title="Neuer Titel", clear_due="1").status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.title, row.due), ("Neuer Titel", None))

    def test_a_repeating_task_says_so_and_stops_repeating(self):
        row = self.task(frequency="weekly")
        self.assertContains(self.client.get(self.url(row), secure=True), "Frist und Wiederholung entfernen")
        self.assertEqual(self.post(row, clear_due="1").status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.due, row.due_time, row.frequency), (None, None, "none"))
        self.client.post(reverse("mark", args=[self.a.household_id, "task", row.pk]),
                         {"revision": row.revision, "done": "true"}, secure=True)
        self.assertEqual(Task.objects.count(), 1)

    def test_a_repetition_is_never_dropped_silently(self):
        row = self.task(frequency="weekly")
        self.assertContains(self.post(row, due=""), "braucht eine Frist", status_code=400)
        fresh = self.task()
        # The label only announced the deadline, the new repetition is unsaved.
        self.assertContains(self.post(fresh, frequency="weekly", clear_due="1"), "braucht eine Frist", status_code=400)
        for item in (row, fresh):
            item.refresh_from_db()
            self.assertEqual((item.due, item.revision), (date(2031, 5, 15), 1))

    def test_finished_repetitions_keep_their_deadline(self):
        row = self.task(frequency="weekly", done=True)
        self.assertNotContains(self.client.get(self.url(row), secure=True), 'name="clear_due"')
        self.assertEqual(self.post(row, clear_due="1").status_code, 400)
        row.refresh_from_db()
        self.assertEqual(row.due, date(2031, 5, 15))

    def test_emptying_only_the_date_also_drops_its_unchanged_time(self):
        row = self.task()
        self.assertEqual(self.post(row, due="").status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.due, row.due_time), (None, None))
        # A newly typed time without a date is still a mistake to report.
        self.assertContains(self.post(row, due_time="09:00"), "Bitte auch ein Datum wählen", status_code=400)

    def test_shopping_date_can_be_removed(self):
        row = ShoppingItem.objects.create(owner=self.a, title="Synthetisch", quantity="2",
                                          due=date(2031, 5, 15), due_time=time(9))
        self.assertContains(self.client.get(self.url(row), secure=True), "Datum entfernen")
        self.assertEqual(self.post(row, clear_due="1").status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.due, row.due_time, row.quantity), (None, None, "2"))

    def test_a_stale_page_changes_nothing(self):
        row = self.task()
        Task.objects.filter(pk=row.pk).update(title="Anderes Gerät", revision=2)
        self.assertEqual(self.post(row, clear_due="1").status_code, 409)
        row.refresh_from_db()
        self.assertEqual((row.title, row.due), ("Anderes Gerät", date(2031, 5, 15)))

    def test_only_the_owner_can_remove_it(self):
        row = self.task()
        self.client.force_login(self.b.user)
        response = self.client.post(self.url(row), {"title": "x", "visibility": "shared", "revision": 1,
                                                    "clear_due": "1"}, secure=True)
        self.assertEqual(response.status_code, 404)
        row.refresh_from_db()
        self.assertIsNotNone(row.due)

    def test_a_preparation_becomes_independent(self):
        event = Event.objects.create(owner=self.a, title="Synthetisch", start=date(2031, 5, 16), end=date(2031, 5, 17))
        create_preparation(self.a, event, {"title": "Packen", "lead_days": 1, "revision": 1, "operation_id": uuid4()})
        row = Task.objects.get()
        self.assertContains(self.client.get(self.url(row)), "wird aber vom Termin gelöst")
        self.assertEqual(self.post(row, clear_due="1").status_code, 302)
        self.assertNotContains(self.client.get(self.url(row)), "vom Termin gelöst")
        row.refresh_from_db()
        self.assertEqual((row.due, row.preparation_for_id, row.lead_days), (None, None, None))

    def test_deadline_disappears_from_reminders_and_projections(self):
        row = self.task()
        moment = datetime(2031, 5, 15, 18, 0, tzinfo=HOUSEHOLD_ZONE)
        window = {"from": "2031-05-15", "days": "1"}
        def reminded():
            return due_reminders(self.b, ["tasks"], moment - timedelta(hours=2), moment)
        def projected():
            url = reverse("snapshot", args=[self.a.household_id])
            return self.client.get(url, window, secure=True).json()["tasks"]["items"]
        self.assertTrue(reminded())
        self.assertEqual([item["due"] for item in projected()], ["2031-05-15"])
        self.post(row, clear_due="1")
        self.assertFalse(reminded())
        self.assertEqual([(item["title"], item["due"]) for item in projected()], [("Synthetisch", None)])

    def test_assistant_uses_the_same_rules(self):
        token = issue_device(self.a.user, self.a.pk, "Synthetisch", scope="personal_full")
        def send(row, **fields):
            # Without the browser session: the device API rejects ambient cookies.
            return PlannerClient().post(reverse("calendar_assistant"), json.dumps({
                "action": "update", "kind": "task", "item_id": str(row.pk), "revision": row.revision,
                "operation_id": str(uuid4()), "fields": fields}), content_type="application/json",
                secure=True, HTTP_AUTHORIZATION="Basic " + b64encode(":".join(token).encode()).decode())
        row = self.task(frequency="weekly")
        self.assertEqual(send(row, due="").status_code, 400)
        response = send(row, due="", frequency="none")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(response.json()["item"]["due"])
        row.refresh_from_db()
        self.assertEqual((row.due, row.due_time, row.frequency), (None, None, "none"))
