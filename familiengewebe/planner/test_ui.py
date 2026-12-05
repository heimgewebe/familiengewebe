from datetime import date
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import Household, Membership, Event, Task, ShoppingItem
from .tests import PlannerClient


class DailyUITests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        User = get_user_model()
        self.a, self.b = [User.objects.create_user(username=n) for n in ("ui-a", "ui-b")]
        self.h = Household.objects.create(name="UI fixture")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.client.force_login(self.a)
        self.dashboard = reverse("dashboard", args=[self.h.pk])

    def test_direct_single_household_and_explicit_chooser(self):
        self.assertRedirects(self.client.get(reverse("home")),
                             self.dashboard + "?section=today",
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("home") + "?choose=1"),
                            "Meine Haushalte")
        other = Household.objects.create(name="Second fixture")
        Membership.objects.create(user=self.a, household=other)
        self.assertContains(self.client.get(reverse("home")), "Second fixture")

    def test_section_isolation_and_offline_settings(self):
        Task.objects.create(owner=self.ma, title="Task fixture")
        ShoppingItem.objects.create(owner=self.ma, title="Shopping fixture")
        Event.objects.create(owner=self.ma, title="Event fixture",
                             start=date(2027, 1, 2), end=date(2027, 1, 3))
        today = self.client.get(self.dashboard + "?section=today&from=2027-01-02")
        for title in ("Event fixture", "Task fixture", "Shopping fixture"):
            self.assertContains(today, title)
        self.assertEqual(today.context["mode"], "day")
        self.assertNotContains(today, 'id="offline-save"')
        for section, present, absent in (
            ("tasks", "Task fixture", "Shopping fixture"),
            ("shopping", "Shopping fixture", "Task fixture"),
            ("calendar", "Event fixture", "Task fixture"),
        ):
            page = self.client.get(self.dashboard + "?section=" + section + "&from=2027-01-02")
            self.assertContains(page, present)
            self.assertNotContains(page, absent)
        settings = self.client.get(self.dashboard + "?section=settings")
        self.assertContains(settings, 'id="offline-save"')
        self.assertContains(settings, 'id="offline-delete"')
        self.assertContains(settings, "begrenzte Änderungen")
        self.assertEqual(self.client.get(self.dashboard + "?section=invalid").status_code, 400)

    def test_inclusive_dates_and_legacy_post_contract(self):
        url = reverse("add", args=[self.h.pk, "event"]) + "?section=calendar&view=day&from=2027-01-02"
        result = self.client.post(url, {"title": "Inclusive", "visibility": "shared",
                                        "start": "2027-01-02", "end": "2027-01-02",
                                        "date_semantics": "inclusive"})
        self.assertEqual(result.status_code, 302)
        event = Event.objects.get(title="Inclusive")
        self.assertEqual(event.end, date(2027, 1, 3))
        detail = reverse("event_detail", args=[self.h.pk, event.pk])
        self.assertEqual(self.client.get(detail).context["form"].initial["end"], date(2027, 1, 2))
        result = self.client.post(url, {"title": "Legacy", "visibility": "shared",
                                        "start": "2027-01-02", "end": "2027-01-03"})
        self.assertEqual(result.status_code, 302)
        self.assertEqual(Event.objects.get(title="Legacy").end, date(2027, 1, 3))
        result = self.client.post(url, {"title": "Invalid", "visibility": "shared",
                                        "start": "2027-01-02", "end": "2027-01-01",
                                        "date_semantics": "inclusive"})
        self.assertEqual(result.status_code, 400)
        self.assertContains(result, "Termin hinzufügen", status_code=400)

    def test_list_edit_owner_only_revision_and_validation(self):
        for kind, model, section, extra in (
            ("task", Task, "tasks", {"due": "2027-01-02"}),
            ("shopping", ShoppingItem, "shopping", {"quantity": "3"}),
        ):
            item = model.objects.create(owner=self.ma, title="Before")
            url = reverse("item_detail", args=[self.h.pk, kind, item.pk]) + "?section=" + section
            data = {"title": "After", "visibility": "private", "revision": 1, **extra}
            self.assertContains(self.client.get(url), "Before")
            self.client.force_login(self.b)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(url, data).status_code, 404)
            self.client.force_login(self.a)
            self.assertEqual(self.client.post(url, {**data, "title": ""}).status_code, 400)
            self.assertEqual(self.client.post(url, data).status_code, 302)
            item.refresh_from_db()
            self.assertEqual((item.title, item.visibility, item.revision), ("After", "private", 2))
            self.assertEqual(self.client.post(url, data).status_code, 409)
            self.client.force_login(self.b)
            self.assertNotContains(self.client.get(self.dashboard + "?section=" + section), "After")
            self.client.force_login(self.a)
