from datetime import date
from unittest.mock import patch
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

    def test_task_deadlines_follow_the_task_in_every_calendar_view(self):
        day = date(2027, 1, 2)
        task = Task.objects.create(owner=self.ma, title="Own deadline", due=day, visibility="private")
        shared = Task.objects.create(owner=self.mb, title="Shared deadline", due=day)
        Task.objects.create(owner=self.mb, title="Foreign private deadline", due=day, visibility="private")
        Task.objects.create(owner=self.ma, title="Completed deadline", due=day, done=True)
        Task.objects.create(owner=self.ma, title="Undated task")
        for mode in ("day", "week", "month"):
            page = self.client.get(self.dashboard + "?section=calendar&from=2027-01-02&view=" + mode)
            self.assertContains(page, "Own deadline")
            self.assertContains(page, "Shared deadline")
            for hidden in ("Foreign private deadline", "Completed deadline", "Undated task"):
                self.assertNotContains(page, hidden)
            rows = [row for d, events, deadlines in page.context["days"] if d == day for row in deadlines]
            self.assertEqual({row.pk for row in rows}, {task.pk, shared.pk})
        self.assertEqual(Event.objects.count(), 0)
        edit = reverse("item_detail", args=[self.h.pk, "task", task.pk])
        response = self.client.post(edit, {"title": task.title, "visibility": "private",
            "revision": 1, "due": "2027-01-03"})
        self.assertEqual(response.status_code, 302)
        page = self.client.get(self.dashboard + "?section=calendar&view=day&from=2027-01-02")
        self.assertNotContains(page, "Own deadline")
        page = self.client.get(self.dashboard + "?section=calendar&view=day&from=2027-01-03")
        self.assertContains(page, "Own deadline")
        self.client.force_login(self.b)
        self.assertNotContains(self.client.get(self.dashboard + "?section=calendar&view=day&from=2027-01-03"), "Own deadline")
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(reverse("mark", args=[self.h.pk, "task", task.pk]),
            {"revision": 2, "done": "true"}).status_code, 302)
        self.assertNotContains(self.client.get(self.dashboard + "?section=calendar&view=day&from=2027-01-03"), "Own deadline")
        self.assertEqual(Event.objects.count(), 0)

    def test_briefing_link_opens_exact_calendar_day(self):
        response = self.client.get(reverse("home") + "?briefing_date=2027-01-02")
        self.assertRedirects(response, self.dashboard + "?view=day&from=2027-01-02&section=calendar",
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("home") + "?briefing_date=invalid").status_code, 400)
        other = Household.objects.create(name="Second briefing household")
        Membership.objects.create(user=self.a, household=other)
        foreign = Household.objects.create(name="Other member household")
        Membership.objects.create(user=self.b, household=foreign)
        for choose in ("", "&choose=1"):
            page = self.client.get(reverse("home") + "?briefing_date=2027-01-02" + choose)
            self.assertEqual(page.status_code, 200)
            for household in (self.h, other):
                link = reverse("dashboard", args=[household.pk])
                self.assertContains(page, link + "?view=day&amp;from=2027-01-02&amp;section=calendar")
                day = self.client.get(link + "?view=day&from=2027-01-02&section=calendar")
                self.assertEqual(day.context["start"], date(2027, 1, 2))
            self.assertNotContains(page, str(foreign.pk))
        self.assertEqual(self.client.get(reverse("home") + "?briefing_date=invalid&choose=1").status_code, 400)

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


    def test_list_removal_owner_confirmation_revision_csrf_and_navigation(self):
        from django.test import Client
        from .models import CreationReceipt
        from uuid import uuid4
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.a)
        for kind, model, section in (("task", Task, "tasks"), ("shopping", ShoppingItem, "shopping")):
            create = reverse("add", args=[self.h.pk, kind])
            operation = uuid4()
            data = {"title": "Synthetic deletion fixture", "visibility": "private",
                    "operation_id": str(operation)}
            self.assertEqual(self.client.post(create, data).status_code, 302)
            item = model.objects.get(title=data["title"])
            other = model.objects.create(owner=self.mb, title="Other shared fixture")
            url = reverse("item_detail", args=[self.h.pk, kind, item.pk]) + "?view=day&from=2027-01-02&section=" + section
            remove = {"action": "remove", "revision": 1, "confirm": "yes"}
            self.assertContains(self.client.get(url), "Eintrag endgültig löschen")
            self.assertTrue(model.objects.filter(pk=item.pk).exists())
            self.assertEqual(self.client.post(url, {"action": "remove", "revision": 1}).status_code, 400)
            self.assertEqual(self.client.post(url, {**remove, "action": "unknown"}).status_code, 400)
            self.assertEqual(self.client.post(url, {**remove, "revision": 2}).status_code, 409)
            self.assertEqual(csrf.post(url, remove, secure=True).status_code, 403)
            self.client.force_login(self.b)
            self.assertEqual(self.client.post(url, remove).status_code, 404)
            self.client.force_login(self.a)
            foreign = reverse("item_detail", args=[self.h.pk, kind, other.pk])
            self.assertEqual(self.client.post(foreign, remove).status_code, 404)
            self.assertTrue(model.objects.filter(pk=item.pk).exists())
            self.assertTrue(model.objects.filter(pk=other.pk).exists())
            response = self.client.post(url, remove)
            self.assertRedirects(response, self.dashboard + "?view=day&from=2027-01-02&section=" + section,
                                 fetch_redirect_response=False)
            self.assertFalse(model.objects.filter(pk=item.pk).exists())
            self.assertEqual(self.client.post(url, remove).status_code, 404)
            self.assertTrue(CreationReceipt.objects.filter(member=self.ma, operation_id=operation).exists())
            self.assertEqual(self.client.post(create, data).status_code, 302)
            self.assertFalse(model.objects.filter(pk=item.pk).exists())
            self.assertFalse(model.objects.filter(title=data["title"]).exists())

    def test_mobile_direct_section_links_and_household_authority(self):
        for section in ("tasks", "shopping", "calendar"):
            self.assertRedirects(self.client.get(reverse("home") + "?section=" + section),
                                 self.dashboard + "?section=" + section, fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("home") + "?section=external").status_code, 400)
        other = Household.objects.create(name="Another accessible household")
        Membership.objects.create(user=self.a, household=other)
        foreign = Household.objects.create(name="Other member's household")
        Membership.objects.create(user=self.b, household=foreign)
        page = self.client.get(reverse("home") + "?section=shopping")
        self.assertContains(page, self.dashboard + "?section=shopping")
        self.assertContains(page, reverse("dashboard", args=[other.pk]) + "?section=shopping")
        self.assertNotContains(page, str(foreign.pk))

    def test_dated_tasks_first_before_ui_cap_and_honest_count(self):
        Task.objects.bulk_create([Task(owner=self.ma, title=f"Undated {n}") for n in range(201)])
        today = date(2027, 1, 2)
        Task.objects.create(owner=self.ma, title="Tomorrow", due=date(2027, 1, 3))
        Task.objects.create(owner=self.mb, title="Due today", due=today)
        Task.objects.create(owner=self.ma, title="Past due", due=date(2027, 1, 1), visibility="private")
        Task.objects.create(owner=self.mb, title="Other private", due=date(2027, 1, 1), visibility="private")
        with patch("familiengewebe.planner.views.timezone.localdate", return_value=today):
            page = self.client.get(self.dashboard + "?section=today")
        self.assertEqual([row.title for row in page.context["open_tasks"][:3]],
                         ["Past due", "Due today", "Tomorrow"])
        self.assertContains(page, "Heute fällig")
        self.assertContains(page, "überfällig")
        self.assertContains(page, "200+ offen")
        self.assertNotContains(page, "Other private")
        self.assertTrue(page.context["task_open_more"])

    def test_list_search_precedes_cap_keeps_scope_and_mark_navigation(self):
        ShoppingItem.objects.bulk_create([ShoppingItem(owner=self.ma, title=f"Other {n}") for n in range(201)])
        item = ShoppingItem.objects.create(owner=self.ma, title="Needle bread")
        ShoppingItem.objects.create(owner=self.mb, title="Needle private", visibility="private")
        search = "?section=shopping&view=day&from=2027-01-02&q=needle"
        page = self.client.get(self.dashboard + search)
        self.assertEqual([row.pk for row in page.context["open_shopping"]], [item.pk])
        self.assertNotContains(page, "Needle private")
        self.assertFalse(page.context["shopping_open_more"])
        mark = reverse("mark", args=[self.h.pk, "shopping", item.pk])
        response = self.client.post(mark + search, {"revision":1, "done":"true"})
        self.assertRedirects(response, self.dashboard + "?view=day&from=2027-01-02&section=shopping&q=needle",
                             fetch_redirect_response=False)
        page = self.client.get(response.url)
        self.assertContains(page, "Needle bread")
        self.assertContains(page, "Keine offenen Treffer")
        self.assertEqual([row.pk for row in page.context["done_shopping"]], [item.pk])
        self.assertEqual(self.client.get(self.dashboard + "?section=shopping&q=" + "a"*201).status_code, 400)
