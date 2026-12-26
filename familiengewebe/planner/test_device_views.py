from io import StringIO
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse
from .calendar_devices import authenticate_device, issue_device
from .models import CalendarDevice, Household, Membership


class DeviceViewTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="a")
        self.b = User.objects.create_user(username="b")
        self.h = Household.objects.create(name="Synthetic household")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.path = reverse("calendar_devices", args=[self.h.pk])

    def test_owner_enrollment_once_and_revocation(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.a)
        page = client.get(self.path, secure=True)
        csrf = page.cookies["csrftoken"].value
        self.assertEqual(client.post(self.path, {"action": "issue", "label": "Tablet"},
                                     secure=True).status_code, 403)
        issued = client.post(self.path, {"action": "issue", "label": "Tablet",
                                        "csrfmiddlewaretoken": csrf},
                             secure=True, HTTP_REFERER="https://testserver" + self.path)
        self.assertEqual(issued.status_code, 200)
        login, secret = issued.context["device_login"], issued.context["device_password"]
        self.assertEqual(issued["Cache-Control"], "no-store")
        self.assertEqual(authenticate_device(login, secret), self.ma)
        self.assertContains(issued, "/dav/" + login + "/shared/")
        self.assertNotContains(client.get(self.path, secure=True), secret)
        row = CalendarDevice.objects.get()
        self.client.force_login(self.b)
        self.assertNotContains(self.client.get(self.path, secure=True), "Tablet")
        self.assertEqual(self.client.post(self.path, {"action": "revoke", "device_id": row.pk, "confirm": "yes"},
                                          secure=True).status_code, 404)
        self.assertIsNotNone(authenticate_device(login, secret))
        self.assertEqual(client.post(self.path, {"action": "revoke", "device_id": row.pk, "confirm": "yes",
                                                "csrfmiddlewaretoken": csrf},
                                     secure=True, HTTP_REFERER="https://testserver" + self.path).status_code, 302)
        self.assertIsNone(authenticate_device(login, secret))
        self.assertEqual(self.client.post(self.path, {"action": "issue", "label": ""},
                                          secure=True).status_code, 400)

    def test_nonmember_and_anonymous(self):
        other = Household.objects.create(name="Other")
        self.assertEqual(self.client.get(self.path, secure=True).status_code, 302)
        self.client.force_login(self.a)
        other_path = reverse("calendar_devices", args=[other.pk])
        self.assertEqual(self.client.post(other_path, {"action": "issue", "label": "Tablet"},
                                          secure=True).status_code, 404)
        self.assertFalse(CalendarDevice.objects.exists())

    def test_recovery_invalidates_all_recovered_access(self):
        login, secret = issue_device(self.a, self.ma.pk, "Restored tablet")
        session = SessionStore()
        session["synthetic"] = True
        session.save()
        with self.assertRaises(CommandError):
            call_command("invalidate_restored_access", stdout=StringIO())
        self.assertIsNotNone(authenticate_device(login, secret))
        self.assertTrue(Session.objects.filter(session_key=session.session_key).exists())
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertIsNone(authenticate_device(login, secret))
        self.assertFalse(Session.objects.exists())
        when = CalendarDevice.objects.get().revoked_at
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(CalendarDevice.objects.get().revoked_at, when)
        new_login, new_secret = issue_device(self.a, self.ma.pk, "New tablet")
        self.assertEqual(authenticate_device(new_login, new_secret), self.ma)
