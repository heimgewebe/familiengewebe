"""Bound password attempts per normalized login and across the deployment.

No network-provided identity is trusted here. Attempts are recorded in the
database, so the limit survives restarts and holds across Gunicorn workers.
Only a SHA-256 digest of the normalized login is stored; rows older than the
window are deleted on every decision.
"""
from datetime import timedelta
from hashlib import sha256
from unicodedata import normalize

from django.contrib.auth.views import LoginView
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone

from .models import LoginAttempt, LoginThrottle


def login_key(username):
    # Keep no plaintext identifier and never trust client IP headers.
    return sha256(normalize("NFKC", username.strip()).casefold().encode(
        "utf-8", errors="replace")).hexdigest()


class LoginBudget:
    def __init__(self, *, per_login=6, total=30, seconds=60, clock=timezone.now):
        self.per_login = per_login
        self.total = total
        self.seconds = seconds
        self.clock = clock

    def admit(self, username):
        key = login_key(username)
        with transaction.atomic():
            # Writing the single throttle row first serializes concurrent
            # decisions: a row lock on PostgreSQL, and on SQLite (which ignores
            # SELECT FOR UPDATE) the write lock is taken before any read, so a
            # competing request waits instead of failing on a lock upgrade.
            if not LoginThrottle.objects.filter(id=1).update(id=1):
                LoginThrottle.objects.get_or_create(id=1)
            now = self.clock()
            LoginAttempt.objects.filter(at__lte=now - timedelta(seconds=self.seconds)).delete()
            recent = LoginAttempt.objects.all()
            if recent.count() >= self.total or recent.filter(key=key).count() >= self.per_login:
                return False
            LoginAttempt.objects.create(key=key, at=now)
            return True


budget = LoginBudget()


class PrivateLoginView(LoginView):
    def post(self, request, *args, **kwargs):
        if not budget.admit(request.POST.get("username", "")):
            response = HttpResponse(
                "Zu viele Anmeldeversuche. Bitte in einer Minute erneut versuchen.",
                status=429,
                content_type="text/plain; charset=utf-8",
            )
            response["Retry-After"] = str(budget.seconds)
            response["Cache-Control"] = "no-store"
            return response
        return super().post(request, *args, **kwargs)
