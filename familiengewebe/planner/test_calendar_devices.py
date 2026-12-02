from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from .models import CalendarDevice, Household, Membership
from .calendar_devices import issue_device, authenticate_device, device_membership, revoke_device


class CalendarDeviceTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="device-a")
        self.b = User.objects.create_user(username="device-b")
        h = Household.objects.create(name="Synthetic family")
        self.ma = Membership.objects.create(user=self.a, household=h)
        self.mb = Membership.objects.create(user=self.b, household=h)
        self.other = Membership.objects.create(user=self.a, household=Household.objects.create(name="Other"))

    def test_scope_and_digest_only(self):
        login, secret = issue_device(self.a, self.ma.pk, "Tablet")
        row = CalendarDevice.objects.get()
        self.assertEqual(row.member, self.ma)
        self.assertEqual(len(row.secret_digest), 64)
        self.assertNotEqual(row.secret_digest, secret)
        self.assertEqual(authenticate_device(login, secret), self.ma)
        self.assertEqual(device_membership(login), self.ma)
        for bad in ("", "x" * 43, "ä" * 43, "x" * 10000, None):
            self.assertIsNone(authenticate_device(login, bad))
        self.assertIsNone(authenticate_device("device-" + "0" * 32, secret))
        self.assertIsNone(authenticate_device(self.a.username, secret))
        second, other_secret = issue_device(self.a, self.other.pk, "Other household")
        self.assertEqual(authenticate_device(second, other_secret), self.other)
        self.assertIsNone(authenticate_device(second, secret))
        self.assertIsNone(authenticate_device(login, other_secret))

    def test_issue_requires_own_active_membership(self):
        for actor, member_id in [(self.a, self.mb.pk), (self.b, self.ma.pk),
                                  (AnonymousUser(), self.ma.pk)]:
            with self.assertRaises(PermissionError):
                issue_device(actor, member_id, "Tablet")
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        with self.assertRaises(PermissionError):
            issue_device(self.a, self.ma.pk, "Tablet")
        self.assertEqual(CalendarDevice.objects.count(), 0)

    def test_per_device_irreversible_revocation(self):
        login, secret = issue_device(self.a, self.ma.pk, "Tablet")
        second, other_secret = issue_device(self.a, self.ma.pk, "Phone")
        with self.assertRaises(PermissionError):
            revoke_device(self.b, login)
        self.assertEqual(authenticate_device(login, secret), self.ma)
        when = revoke_device(self.a, login)
        self.assertEqual(revoke_device(self.a, login), when)
        self.assertIsNone(authenticate_device(login, secret))
        self.assertIsNone(device_membership(login))
        self.assertEqual(authenticate_device(second, other_secret), self.ma)
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        self.assertIsNone(authenticate_device(second, other_secret))
        revoke_device(self.a, second)
        self.ma.active = True
        self.ma.save(update_fields=["active"])
        self.assertIsNone(authenticate_device(second, other_secret))

    def test_live_user_and_membership_denial(self):
        login, secret = issue_device(self.a, self.ma.pk, "Tablet")
        self.a.is_active = False
        self.a.save(update_fields=["is_active"])
        self.assertIsNone(authenticate_device(login, secret))
        self.assertIsNone(device_membership(login))
        with self.assertRaises(PermissionError):
            issue_device(self.a, self.ma.pk, "Another")
