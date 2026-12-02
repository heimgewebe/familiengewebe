from datetime import date
from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse
from .models import Household, Membership, Event, Task, ShoppingItem


class HouseholdTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a, self.b, self.c = [User.objects.create_user(username=n) for n in ("a", "b", "c")]
        self.h = Household.objects.create(name="Test household")
        self.other = Household.objects.create(name="Other household")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.mc = Membership.objects.create(user=self.c, household=self.other)
        self.client.force_login(self.a)
        self.home = reverse("dashboard", args=[self.h.pk])
        self.snap = reverse("snapshot", args=[self.h.pk]) + "?from=2027-01-01"
        self.add = lambda kind: reverse("add", args=[self.h.pk, kind])
        self.mark = lambda kind, row: reverse("mark", args=[self.h.pk, kind, row.pk])

    def test_create_and_visibility(self):
        for vis in ("shared", "private"):
            r = self.client.post(self.add("event"), {"title": vis+" event", "visibility": vis,
                "start": "2027-01-02", "end": "2027-01-03"})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(self.client.post(self.add("task"), {"title": vis+" task", "visibility": vis}).status_code, 302)
            self.assertEqual(self.client.post(self.add("shopping"), {"title": vis+" milk", "visibility": vis, "quantity": "2"}).status_code, 302)
        page = self.client.get(self.home+"?from=2027-01-01")
        self.assertContains(page, "private event")
        self.assertContains(page, "private task")
        self.assertContains(page, "private milk")
        self.client.force_login(self.b)
        page = self.client.get(self.home+"?from=2027-01-01")
        for kind in ("event", "task", "milk"):
            self.assertContains(page, "shared "+kind)
            self.assertNotContains(page, "private "+kind)
        self.client.force_login(self.a)
        result = self.client.get(self.snap)
        self.assertEqual(result.status_code, 200)
        for group in ("events", "tasks", "shopping"):
            self.assertEqual(len(result.json()[group]["items"]), 1)
        self.assertNotContains(result, "private")
        self.assertEqual(result["Cache-Control"], "no-store")

    def test_cross_household_and_inactive(self):
        self.client.force_login(self.c)
        self.assertEqual(self.client.get(self.home).status_code, 404)
        self.assertEqual(self.client.get(self.snap).status_code, 404)
        self.assertEqual(self.client.post(self.add("task"), {"title":"Wrong","visibility":"shared"}).status_code, 404)
        self.client.force_login(self.b)
        self.mb.active = False
        self.mb.save()
        self.assertEqual(self.client.get(self.home).status_code, 404)

    def test_completion_cas_and_private_denial(self):
        shared = Task.objects.create(owner=self.ma, title="Shared")
        private = Task.objects.create(owner=self.ma, title="Private", visibility="private")
        other = Task.objects.create(owner=self.mc, title="Other")
        self.client.force_login(self.b)
        for row in (private, other):
            self.assertEqual(self.client.post(self.mark("task", row), {"revision":1,"done":"true"}).status_code, 404)
        self.assertEqual(self.client.post(self.mark("task", shared), {"revision":1,"done":"true"}).status_code, 302)
        self.assertEqual(self.client.post(self.mark("task", shared), {"revision":1,"done":"false"}).status_code, 409)
        shared.refresh_from_db()
        self.assertTrue(shared.done)
        self.assertEqual(shared.revision, 2)

    def test_calendar_overlap_and_validation(self):
        for title, start, end in [("Spans", date(2026,12,30), date(2027,1,2)),
                ("Outside",date(2027,1,8),date(2027,1,9))]:
            Event.objects.create(owner=self.ma, title=title,start=start,end=end)
        self.assertEqual([x["title"] for x in self.client.get(self.snap).json()["events"]["items"]], ["Spans"])
        self.assertEqual(self.client.post(self.add("event"), {"title":"Invalid","visibility":"shared",
            "start":"2027-01-03","end":"2027-01-03"}).status_code, 400)
        self.assertEqual(self.client.get(self.home+"?from=bad").status_code, 400)

    def test_auth_csrf_and_no_actor_override(self):
        anon = Client()
        self.assertEqual(anon.get(self.snap).status_code,302)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.a)
        data = {"title":"Not allowed", "visibility":"shared","owner":self.mc.pk}
        self.assertEqual(secure.post(self.add("task"),data).status_code,403)
        secure.get(self.home)
        data["csrfmiddlewaretoken"] = secure.cookies["csrftoken"].value
        self.assertEqual(secure.post(self.add("task"),data).status_code,302)
        self.assertEqual(Task.objects.get().owner,self.ma)
        self.assertEqual(self.client.get(self.add("task")).status_code,405)
