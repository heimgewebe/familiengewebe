from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .housing import PREFIX
from .models import Household, Membership, Task
from .tests import PlannerClient


class HousingTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        self.home = Household.objects.create(name="Test")
        self.member = Membership.objects.create(household=self.home,
            user=get_user_model().objects.create_user(username="reader"))
        self.client.force_login(self.member.user)
        self.base = reverse("dashboard", args=[self.home.pk])
        self.url = self.base + "?section=wohnungssuche"
        self.task = Task.objects.create(owner=self.member, title=PREFIX + "Hof https://example.org/hof")

    def test_isolation_and_source(self):
        other = Membership.objects.create(household=self.home,
            user=get_user_model().objects.create_user(username="other"))
        Task.objects.create(owner=other, visibility="private", title=PREFIX + "Privater Fund")
        Task.objects.create(owner=other, title="Andere Aufgabe")
        Task.objects.create(owner=other, title=PREFIX + "Test javascript:alert(1)")
        page = self.client.get(self.url)
        self.assertNotContains(page, "Privater Fund")
        self.assertNotContains(page, "Andere Aufgabe")
        self.assertNotContains(page, 'href="javascript:')
        self.assertContains(page, 'href="https://example.org/hof"')
        self.assertContains(self.client.get(self.base + "?section=tasks"), "Wohnungssuche →")
        self.assertNotContains(self.client.get(self.url + "&q=keinErgebnis"), "example.org")
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_completion_and_reopen_use_same_task(self):
        url = reverse("mark", args=[self.home.pk, "task", self.task.pk]) + "?section=wohnungssuche&q=Hof"
        for done in (True, False):
            response = self.client.post(url, {"done": str(done).lower(), "revision": self.task.revision})
            self.assertIn("section=wohnungssuche", response.url)
            self.assertIn("q=Hof", response.url)
            self.task.refresh_from_db()
            self.assertEqual(self.task.done, done)
        self.assertEqual(Task.objects.count(), 1)
