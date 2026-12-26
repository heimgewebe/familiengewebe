from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Household, Membership, Task
from .tests import PlannerClient

OLD, NEW = "Example%Test731", "Another%Test842"


class AccountTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        self.home = Household.objects.create(name="Account fixture")
        self.a, self.b = [Membership.objects.create(household=self.home, user=get_user_model().objects.create_user(
            username=name, password=OLD)) for name in ("account-a", "account-b")]
        self.client.force_login(self.a.user)
        self.path = reverse("account", args=[self.home.pk])

    def change(self, old=OLD, client=None):
        return (client or self.client).post(self.path, {"action": "password", "old_password": old,
                                                        "new_password1": NEW, "new_password2": NEW})

    def test_own_name_appears_to_others_as_responsible(self):
        self.assertEqual(self.client.post(self.path, {"action": "name", "first_name": " "}).status_code, 400)
        self.assertEqual(self.client.post(self.path, {"action": "name", "first_name": "Alex"}).status_code, 302)
        Task.objects.create(owner=self.b, title="Shared", assignee=self.a)
        self.client.force_login(self.b.user)
        self.assertContains(self.client.get(reverse("dashboard", args=[self.home.pk]) + "?section=tasks"),
                            "Zuständig · Alex")
        self.assertContains(self.client.get(self.path), "Alex")
        self.assertNotContains(self.client.get(self.path), "account-a")

    def test_members_of_other_households_stay_hidden(self):
        other = Membership.objects.create(household=Household.objects.create(name="Elsewhere"),
            user=get_user_model().objects.create_user("elsewhere", first_name="Fremd"))
        self.assertNotContains(self.client.get(self.path), "Fremd")
        self.assertEqual(self.client.get(reverse("account", args=[other.household_id])).status_code, 404)

    def test_password_change_ends_other_sessions_only(self):
        second = PlannerClient()
        second.force_login(self.a.user)
        self.assertEqual(self.change().status_code, 302)
        self.assertEqual(self.client.get(self.path).status_code, 200)
        self.assertEqual(second.get(self.path).status_code, 302)
        self.a.user.refresh_from_db()
        self.assertTrue(self.a.user.check_password(NEW))

    def test_wrong_old_password_is_bounded(self):
        for _ in range(6):
            self.assertEqual(self.change("wrong").status_code, 400)
        self.assertEqual(self.change().status_code, 429)
        self.a.user.refresh_from_db()
        self.assertTrue(self.a.user.check_password(OLD))

    def test_member_invites_with_password_once(self):
        denied = self.client.post(self.path, {"action": "invite", "password": "wrong"})
        self.assertEqual(denied.status_code, 400)
        self.home.refresh_from_db()
        self.assertIsNone(self.home.join_digest)
        page = self.client.post(self.path, {"action": "invite", "password": OLD})
        code = page.context["invite_code"]
        self.assertContains(page, code)
        self.assertIn("no-store", page["Cache-Control"])
        later = self.client.get(self.path)
        self.assertNotContains(later, code)
        self.assertContains(later, "Code widerrufen")
        joined = PlannerClient().post(reverse("join_household"), {"code": code, "first_name": "Clara",
            "username": "clara", "password1": NEW, "password2": NEW})
        self.assertEqual(joined.status_code, 302)
        self.assertContains(self.client.get(self.path), "Clara")
        self.assertNotContains(self.client.get(self.path), "Code widerrufen")

    def test_invitation_is_revocable_bounded_and_scoped(self):
        self.client.post(self.path, {"action": "invite", "password": OLD})
        page = self.client.post(self.path, {"action": "revoke_invite"}, follow=True)
        self.assertContains(page, "gilt nicht mehr")
        self.home.refresh_from_db()
        self.assertIsNone(self.home.join_digest)
        other = Household.objects.create(name="Elsewhere")
        self.assertEqual(self.client.post(reverse("account", args=[other.pk]),
                                          {"action": "invite", "password": OLD}).status_code, 404)
        for _ in range(5):
            self.client.post(self.path, {"action": "invite", "password": "wrong"})
        self.assertEqual(self.client.post(self.path, {"action": "invite", "password": OLD}).status_code, 429)
        self.home.refresh_from_db()
        self.assertIsNone(self.home.join_digest)
