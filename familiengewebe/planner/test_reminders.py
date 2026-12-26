from datetime import date, datetime, time, timedelta, timezone
from io import StringIO
import json
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.urls import reverse

from .calendar_core import HOUSEHOLD_ZONE, local_instant
from .forms import ShoppingForm, TaskForm
from .models import ChangeNotice, Event, EventInfo, Household, Membership, ShoppingItem, Task
from .reminders import alarms, claim, due
from .services import (OperationConflict, completion, create_entry, update_event, update_item)
from .tests import PlannerClient


@override_settings(ALLOWED_HOSTS=["family.example.invalid", "testserver"])
class ReminderTests(TestCase):
    client_class = PlannerClient
    day = date(2031, 5, 15)

    def setUp(self):
        home = Household.objects.create(name="Test")
        self.a, self.b = [Membership.objects.create(household=home,
            user=get_user_model().objects.create_user(username=n)) for n in ("one", "two")]

    def test_settings_tell_each_member_whether_the_sender_serves_them(self):
        def panel(member):
            self.client.force_login(member.user)
            return self.client.get(reverse("dashboard", args=[member.household_id]) + "?section=settings", secure=True)

        self.assertContains(panel(self.b), "noch kein Versand eingerichtet")
        with override_settings(ALLOWED_HOSTS=["family.example.invalid"]):
            call_command("family_changes", member_id=self.b.pk, stdout=StringIO())
            self.b.refresh_from_db()
            self.assertIsNone(self.b.push_checked_at)
            call_command("family_changes", member_id=self.b.pk, claim_reminders=True, stdout=StringIO())
            self.b.refresh_from_db()
            first = self.b.push_checked_at
            call_command("family_changes", member_id=self.b.pk, claim_reminders=True, stdout=StringIO())
            self.b.refresh_from_db()
            self.assertEqual(self.b.push_checked_at, first)
        self.assertContains(panel(self.b), f"family-recv-{self.b.pk}")
        self.assertContains(panel(self.a), "noch kein Versand eingerichtet")
        self.assertNotContains(panel(self.a), "family-recv-")
        Membership.objects.filter(pk=self.b.pk).update(push_checked_at=first - timedelta(hours=4))
        self.assertContains(panel(self.b), "Uhr nicht mehr")

    def entry(self, model, clock=None, **extra):
        fields = dict(owner=self.a, title="Personal", **extra)
        if model is Event:
            fields.update(start=self.day, end=self.day + timedelta(days=1))
            if clock:
                at = local_instant(self.day, clock, HOUSEHOLD_ZONE)
                fields.update(start_at=at, end_at=at + timedelta(minutes=15),
                              zone="Europe/Berlin", end=self.day)
        else:
            fields.update(due=self.day, due_time=clock)
        return model.objects.create(**fields)

    def tick(self, clock=time(9)):
        return local_instant(self.day, clock, HOUSEHOLD_ZONE) - timedelta(hours=1)

    def test_all_six_date_and_clock_cases_with_three_leads(self):
        for model in (Task, ShoppingItem, Event):
            for clock in (None, time(16, 25)):
                with self.subTest(model=model, clock=clock):
                    row = self.entry(model, clock)
                    target = local_instant(self.day, clock or time(9), HOUSEHOLD_ZONE)
                    for lead in (72, 24, 1):
                        tick = target - timedelta(hours=lead)
                        self.assertTrue(due(self.a, ["events", "tasks", "shopping"],
                                            tick - timedelta(seconds=1), tick))
                        self.assertFalse(due(self.a, ["events", "tasks", "shopping"],
                                             tick, tick + timedelta(minutes=1)))
                    row.delete()

    def test_custom_and_off_and_undated(self):
        for model in (ShoppingItem, Task):
            model.objects.create(owner=self.a, title="No date")
        self.entry(Event, reminder="off")
        self.entry(ShoppingItem, warning_minutes=20)
        self.assertFalse(claim(self.a.pk, self.tick()))
        self.assertTrue(claim(self.a.pk, self.tick() + timedelta(minutes=40)))

    def test_private_preferences_restart_and_late_poll(self):
        self.entry(Task, visibility="private")
        tick = self.tick()
        self.assertFalse(claim(self.b.pk, tick))
        self.a.notify_tasks = False
        self.a.save(update_fields=["notify_tasks"])
        self.assertFalse(claim(self.a.pk, tick))
        self.a.notify_tasks = True
        self.a.save(update_fields=["notify_tasks"])
        self.assertTrue(claim(self.a.pk, tick + timedelta(seconds=52)))
        self.assertFalse(claim(self.a.pk, tick + timedelta(seconds=96)))
        self.assertFalse(claim(self.a.pk, tick))
        self.entry(Event)
        self.assertFalse(claim(self.b.pk, tick + timedelta(minutes=3)))
        self.b.active = False
        self.b.save(update_fields=["active"])
        self.assertFalse(claim(self.b.pk, tick))

    def test_short_notice_and_reschedule(self):
        tick = self.tick()
        with patch("django.utils.timezone.now", return_value=tick + timedelta(seconds=2)):
            row = self.entry(ShoppingItem)
            self.assertFalse(claim(self.a.pk, tick + timedelta(seconds=5)))
            self.assertTrue(update_item(self.a, ShoppingItem, row.pk, 1, {
                "title": row.title, "visibility": "shared", "quantity": "",
                "due": self.day, "due_time": time(10)}))
        self.assertFalse(claim(self.a.pk, tick + timedelta(seconds=30)))
        self.assertTrue(claim(self.a.pk, tick + timedelta(hours=1)))

    def test_completion_cancellation_and_move(self):
        for model in (Task, ShoppingItem):
            row = self.entry(model)
            self.assertTrue(completion(self.a, model, row.pk, 1, True))
        event = self.entry(Event, frequency="daily", repeat_count=2)
        self.assertTrue(update_event(self.a, event.pk, 1, {"cancelled_dates": [self.day.isoformat()]}))
        self.assertFalse(claim(self.a.pk, self.tick()))
        self.assertTrue(claim(self.a.pk, self.tick() + timedelta(days=1)))
        self.assertTrue(update_event(self.a, event.pk, 2, {"removed": True}))
        self.assertFalse(claim(self.b.pk, self.tick() + timedelta(days=1)))

    def test_renamed_moved_occurrence(self):
        from .reminders import recent
        day = self.day + timedelta(days=5)
        self.entry(Event, frequency="weekly", repeat_count=2, occurrence_overrides={
            self.day.isoformat(): {"title": "Moved", "start": day.isoformat(),
                "end": (day + timedelta(days=1)).isoformat(), "start_at": None, "end_at": None, "zone": ""}})
        self.assertFalse(claim(self.a.pk, self.tick()))
        tick = self.tick() + timedelta(days=5)
        self.assertTrue(claim(self.a.pk, tick))
        self.a.refresh_from_db()
        self.assertEqual(recent(self.a, tick), [("Termin", "Moved", tick + timedelta(hours=1))])

    def test_following_task_inherits_time_and_option(self):
        row = self.entry(Task, time(10), frequency="weekly", reminder="off")
        self.assertTrue(completion(self.a, Task, row.pk, 1, True))
        successor = Task.objects.get(done=False)
        self.assertEqual((successor.due_time, successor.reminder), (time(10), "off"))

    def test_reply_only_while_open(self):
        row = self.entry(Event)
        info = EventInfo.objects.create(event=row, reply="open", reply_due=self.day - timedelta(days=6))
        tick = self.tick() - timedelta(days=6)
        self.assertTrue(claim(self.a.pk, tick))
        info.reply = "yes"
        info.save()
        self.assertFalse(claim(self.b.pk, tick))

    def test_form_receipt_and_missing_day(self):
        payload = {"title": "X", "visibility": "shared", "operation_id": uuid4(), "due_time": "12:00"}
        for cls in (TaskForm, ShoppingForm):
            self.assertIn("due_time", cls(payload).errors)
        payload.update(due=self.day, reminder="off")
        form = ShoppingForm(payload)
        self.assertTrue(form.is_valid(), form.errors)
        key = create_entry(self.a, form)
        self.assertEqual(ShoppingItem.objects.get(pk=key).due_time, time(12))
        changed = ShoppingForm(dict(payload, due_time="12:01"))
        self.assertTrue(changed.is_valid())
        with self.assertRaises(OperationConflict):
            create_entry(self.a, changed)

    def test_list_editor_cas_and_legacy_post(self):
        self.client.force_login(self.a.user)
        row = self.entry(ShoppingItem, time(12))
        url = reverse("item_detail", args=[self.a.household_id, "shopping", row.pk])
        self.assertContains(self.client.get(url), 'name="reminder"', count=1)
        fields = {"title": "X", "quantity": "", "action": "edit", "revision": 1, "visibility": "shared"}
        self.assertEqual(self.client.post(url, fields).status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.due_time, time(12))
        fields.update(appearance_edit="1", reminder="off", due=self.day.isoformat(), due_time="13:20")
        self.assertEqual(self.client.post(url, fields).status_code, 409)
        self.assertEqual(self.client.post(url, dict(fields, revision=2)).status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.due_time, row.reminder), (time(13, 20), "off"))

    def test_after_login_live_visibility_and_declined_event(self):
        from .reminders import recent
        event = self.entry(Event)
        EventInfo.objects.create(event=event, reply="no")
        self.assertFalse(claim(self.a.pk, self.tick()))
        row = self.entry(Task)
        self.assertTrue(claim(self.b.pk, self.tick()))
        self.b.refresh_from_db()
        self.assertEqual(recent(self.b, self.tick())[0][:2], ("Aufgabe", row.title))
        row.visibility = "private"
        row.save()
        self.assertEqual(recent(self.b, self.tick()), [])

    def test_dst_calendar_day(self):
        target = datetime(2027, 3, 28, 7, tzinfo=timezone.utc)
        self.assertEqual(list(alarms(target, None))[1], target - timedelta(hours=23))

    @override_settings(ALLOWED_HOSTS=["family.example.invalid"])
    def test_timer_generic_and_read_only_preview(self):
        row = self.entry(Task)
        ChangeNotice.objects.create(member=self.a, category="tasks")
        def render(*args):
            out = StringIO()
            call_command("family_changes", "--member-id", str(self.a.pk), *args, stdout=out)
            self.assertNotIn(row.title, out.getvalue())
            return json.loads(out.getvalue())
        with patch("django.utils.timezone.now", return_value=self.tick()):
            self.assertEqual(render(), {"generations": []})
            self.assertIn("Erinnerung", render("--claim-reminders")["body"])
            self.assertEqual(render("--claim-reminders"), {"generations": []})
        self.assertEqual(ChangeNotice.objects.count(), 1)


class ConcurrentReminderTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_only_one_timer_can_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import connections

        member = Membership.objects.create(household=Household.objects.create(name="Test"),
            user=get_user_model().objects.create_user(username="one"))
        day = date(2031, 2, 1)
        ShoppingItem.objects.create(owner=member, title="Test", due=day)
        now = local_instant(day, time(8), HOUSEHOLD_ZONE)
        barrier = Barrier(2, timeout=10)

        def run():
            try:
                barrier.wait()
                return claim(member.pk, now)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(run) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=15) for f in results), [False, True])
