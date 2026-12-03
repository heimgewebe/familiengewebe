from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse

from .login import LoginBudget


class LoginBudgetTests(SimpleTestCase):
    def test_normalization_and_expiry(self):
        now = [0]
        limit = LoginBudget(per_login=2, total=3, seconds=60,
                            clock=lambda: now[0])
        self.assertTrue(limit.admit("Alice"))
        self.assertTrue(limit.admit("ＡＬＩＣＥ"))
        self.assertFalse(limit.admit("alice"))
        self.assertTrue(limit.admit("other"))
        self.assertFalse(limit.admit("another"))
        self.assertEqual(len(limit.attempts), 3)
        now[0] = 60
        self.assertTrue(limit.admit("alice"))
        self.assertEqual(len(limit.attempts), 1)

    def test_whitespace_variants_share_login_budget(self):
        limit = LoginBudget(per_login=1, total=30)
        self.assertTrue(limit.admit("alice"))
        for variant in ("alice ", " alice", "\talice\n", "ＡＬＩＣＥ", "\u00a0alice\u00a0"):
            self.assertFalse(limit.admit(variant), repr(variant))

    def test_threads_share_a_budget(self):
        limit = LoginBudget(per_login=6, total=30)
        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = list(pool.map(limit.admit, ["same"] * 40))
        self.assertEqual(sum(admitted), 6)

    def test_exhausted_login_returns_no_store_429_without_authentication(self):
        with patch("familiengewebe.planner.login.budget", LoginBudget(per_login=0)):
            response = self.client.post(reverse("login"),
                                        {"username": "not-a-real-user", "password": "no"},
                                        secure=True)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(response["Cache-Control"], "no-store")
