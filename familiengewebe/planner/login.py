"""Bound password attempts in the single-process private production deployment.

No network-provided identity is trusted here. Attempts are limited per
normalized login and across the worker; entries expire within one minute.
The deliberately single Gunicorn worker shares this limiter across threads.
A restart resets the window; this is not a distributed rate limiter.
"""
from collections import deque
from hashlib import sha256
from threading import Lock
from time import monotonic
from unicodedata import normalize

from django.contrib.auth.views import LoginView
from django.http import HttpResponse


class LoginBudget:
    def __init__(self, *, per_login=6, total=30, seconds=60, clock=monotonic):
        self.per_login = per_login
        self.total = total
        self.seconds = seconds
        self.clock = clock
        self.attempts = deque()
        self.lock = Lock()

    def admit(self, username):
        # Keep no plaintext identifier and never trust client IP headers.
        key = sha256(normalize("NFKC", username.strip()).casefold().encode(
            "utf-8", errors="replace")).digest()
        with self.lock:
            now = self.clock()
            while self.attempts and self.attempts[0][0] <= now - self.seconds:
                self.attempts.popleft()
            if len(self.attempts) >= self.total:
                return False
            if sum(item[1] == key for item in self.attempts) >= self.per_login:
                return False
            self.attempts.append((now, key))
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
