from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Household, Membership


class PwaTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="a")
        self.b = User.objects.create_user(username="b")
        self.h = Household.objects.create(name="Synthetic private household")
        Membership.objects.create(user=self.a, household=self.h)
        Membership.objects.create(user=self.b, household=self.h)
        self.snapshot = reverse("snapshot", args=[self.h.pk])

    def test_public_shell_never_contains_session_data(self):
        self.client.force_login(self.a)
        page = self.client.get(reverse("offline"), secure=True)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, self.h.name)
        self.assertNotContains(page, "csrfmiddlewaretoken")
        self.assertNotContains(page, self.client.session.session_key)
        self.assertEqual(page["Cache-Control"], "no-store")
        self.assertIn("script-src 'self'", page["Content-Security-Policy"])
        self.assertIn("worker-src 'self'", page["Content-Security-Policy"])
        worker = self.client.get(reverse("service_worker"), secure=True)
        self.assertEqual(worker.status_code, 200)
        self.assertEqual(worker["Service-Worker-Allowed"], "/")
        self.assertEqual(worker["Cache-Control"], "no-store")
        self.assertTrue(worker["Content-Type"].startswith("application/javascript"))
        self.assertNotContains(worker, "__PWA_ASSET_VERSION__")
        self.assertNotContains(worker, self.client.session.session_key)
        anonymous = self.client_class()
        self.assertEqual(anonymous.get(reverse("offline"), secure=True).content, page.content)
        self.assertEqual(anonymous.get(reverse("service_worker"), secure=True).content, worker.content)

    def test_session_binding_and_logout(self):
        self.assertEqual(self.client.get(self.snapshot, secure=True).status_code, 302)
        self.client.force_login(self.a)
        response = self.client.get(self.snapshot, secure=True)
        self.assertEqual(response.status_code, 200)
        binding = response["X-Familiengewebe-Offline-Binding"]
        self.assertRegex(binding, r"^[0-9a-f]{64}$")
        self.assertNotEqual(binding, self.client.session.session_key)
        self.assertContains(self.client.get(reverse("dashboard", args=[self.h.pk]), secure=True),
                            'data-offline-binding="' + binding + '"')
        self.assertEqual(self.client.get(self.snapshot, secure=True)["X-Familiengewebe-Offline-Binding"], binding)
        result = self.client.post(reverse("logout"), secure=True)
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result["Clear-Site-Data"], '"storage"')
        self.assertEqual(self.client.get(self.snapshot, secure=True).status_code, 302)
        self.client.force_login(self.b)
        self.assertNotEqual(self.client.get(self.snapshot, secure=True)["X-Familiengewebe-Offline-Binding"], binding)
        Membership.objects.filter(user=self.b, household=self.h).update(active=False)
        self.assertEqual(self.client.get(self.snapshot, secure=True).status_code, 404)
