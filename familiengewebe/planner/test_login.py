from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest import skipUnless
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from .login import LoginBudget
from .models import LoginAttempt, LoginThrottle

BASE = datetime(2027, 1, 1, tzinfo=timezone.utc)


class LoginBudgetTests(TestCase):
    def test_normalization_and_expiry(self):
        now = [BASE]
        limit = LoginBudget(per_login=2, total=3, seconds=60, clock=lambda: now[0])
        self.assertTrue(limit.admit("Alice"))
        self.assertTrue(limit.admit("ＡＬＩＣＥ"))
        self.assertFalse(limit.admit("alice"))
        self.assertTrue(limit.admit("other"))
        self.assertFalse(limit.admit("another"))
        self.assertEqual(LoginAttempt.objects.count(), 3)
        now[0] = BASE + timedelta(seconds=60)
        self.assertTrue(limit.admit("alice"))
        self.assertEqual(LoginAttempt.objects.count(), 1)

    def test_whitespace_variants_share_login_budget(self):
        limit = LoginBudget(per_login=1, total=30)
        self.assertTrue(limit.admit("alice"))
        for variant in ("alice ", " alice", "\talice\n", "ＡＬＩＣＥ", "\u00a0alice\u00a0"):
            self.assertFalse(limit.admit(variant), repr(variant))

    def test_no_plaintext_login_is_stored(self):
        LoginBudget().admit("synthetic-person")
        self.assertNotIn("synthetic", LoginAttempt.objects.get().key)

    def test_budget_survives_a_new_limiter_instance(self):
        # A process restart creates a new limiter; the database keeps the window.
        self.assertTrue(LoginBudget(per_login=1).admit("alice"))
        self.assertFalse(LoginBudget(per_login=1).admit("alice"))

    def test_exhausted_login_returns_no_store_429_without_authentication(self):
        with patch("familiengewebe.planner.login.budget", LoginBudget(per_login=0)):
            response = self.client.post(reverse("login"),
                                        {"username": "not-a-real-user", "password": "no"},
                                        secure=True)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(response["Cache-Control"], "no-store")


@skipUnless(connection.vendor == "postgresql", "real concurrent database sessions")
class ConcurrentLoginBudgetTests(TransactionTestCase):
    def test_concurrent_sessions_share_a_budget(self):
        LoginThrottle.objects.get_or_create(id=1)  # flushed by earlier transaction tests
        limit = LoginBudget(per_login=6, total=30)

        def admit(name):
            close_old_connections()
            try:
                return limit.admit(name)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = list(pool.map(admit, ["same"] * 40))
        self.assertEqual(sum(admitted), 6)
