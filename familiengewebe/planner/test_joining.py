from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .joining import digest
from .models import Household, Membership


class Terminal(StringIO):
    def isatty(self):
        return True


class JoinTests(TestCase):
    def setUp(self):
        self.home = Household.objects.create(name="Test")
        self.other = Household.objects.create(name="Elsewhere")
        self.url = reverse("join_household")
        self.code = self.issue()

    def issue(self):
        out = Terminal()
        call_command("household_invite", str(self.home.pk), stdout=out)
        return out.getvalue().splitlines()[-1]

    def submit(self, code, name="newuser", **overrides):
        data = {"first_name": "Neu", "username": name, "password1": "Example%Test731", "password2": "Example%Test731",
                "code": code, "household": str(self.other.pk), "is_superuser": "1"}
        return self.client.post(self.url, {**data, **overrides}, secure=True)

    def test_scoped_one_use(self):
        self.assertContains(self.client.get(reverse("login"), secure=True), self.url)
        self.assertIn("no-store", self.client.get(self.url, secure=True)["Cache-Control"])
        self.home.refresh_from_db()
        self.assertEqual(self.home.join_digest, digest(self.code))
        self.assertFalse(get_user_model().objects.exists())
        self.assertRedirects(self.submit(self.code.lower().replace("-", " ")), reverse("home"),
                             fetch_redirect_response=False)
        member = Membership.objects.get()
        self.assertEqual(member.household, self.home)
        self.assertEqual(member.user.first_name, "Neu")
        self.assertFalse(member.user.is_superuser or member.user.is_staff)
        self.assertEqual(str(member.user.pk), self.client.session["_auth_user_id"])
        self.assertEqual(self.client.get(reverse("dashboard", args=[self.other.pk]), secure=True).status_code, 404)
        self.client.logout()
        self.assertEqual(self.submit(self.code, "second").status_code, 400)
        self.assertEqual(Membership.objects.count(), 1)
        self.assertTrue(self.client.login(username="newuser", password="Example%Test731"))

    def test_no_enumeration_or_password_echo(self):
        get_user_model().objects.create_user("taken")
        invalid = self.submit("wrong", "taken")
        self.assertEqual(invalid.status_code, 400)
        self.assertNotContains(invalid, "taken", status_code=400)
        failed = self.submit(self.code, password2="not-matching")
        self.assertNotContains(failed, self.code, status_code=400)
        self.assertNotContains(failed, "Example%Test731", status_code=400)
        self.assertEqual(self.submit(self.code, "taken").status_code, 400)
        self.assertEqual(self.submit(self.code).status_code, 302)

    def test_replacement_expiry_revoke_and_restore(self):
        code = self.issue()
        self.assertEqual(self.submit(self.code).status_code, 400)
        Household.objects.filter(pk=self.home.pk).update(join_until=timezone.now())
        self.assertEqual(self.submit(code).status_code, 400)
        current = self.issue()
        call_command("household_invite", str(self.home.pk), revoke=True, stdout=StringIO())
        self.assertEqual(self.submit(current).status_code, 400)
        current = self.issue()
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(self.submit(current).status_code, 400)
        self.assertFalse(Membership.objects.exists())

    def test_atomic_conflict_and_replacement_during_validation(self):
        with patch.object(Membership.objects, "create", side_effect=IntegrityError):
            self.assertEqual(self.submit(self.code).status_code, 409)
        self.assertFalse(get_user_model().objects.exists())
        from .joining import JoinForm
        original = JoinForm.save

        def replace(form, **kwargs):
            self.issue()
            return original(form, **kwargs)

        with patch.object(JoinForm, "save", replace):
            self.assertEqual(self.submit(self.code).status_code, 400)
        self.assertFalse(get_user_model().objects.exists())

    def test_login_budget_csrf_and_terminal(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url, {"code": self.code}, secure=True).status_code, 403)
        with self.assertRaises(CommandError):
            call_command("household_invite", str(self.home.pk), stdout=StringIO())
        for _ in range(6):
            self.assertEqual(self.submit("wrong").status_code, 400)
        self.assertEqual(self.submit("wrong").status_code, 429)
        self.assertEqual(self.submit(self.code).status_code, 302)
        self.assertEqual(self.submit(self.issue(), "extra").status_code, 302)
        self.assertEqual(Membership.objects.count(), 1)
