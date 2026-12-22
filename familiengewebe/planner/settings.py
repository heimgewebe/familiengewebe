"""Own planner development settings; production configuration fails closed."""
import os
from pathlib import Path
from django.core.management.utils import get_random_secret_key
from django.core.exceptions import ImproperlyConfigured

LOCAL = os.environ.get("FAMILIENGEWEBE_LOCAL_DEMO") == "1"
DEBUG = False
SECRET_KEY = os.environ.get("FAMILIENGEWEBE_SECRET_KEY")
if not SECRET_KEY:
    if not LOCAL:
        raise ImproperlyConfigured("Set a private deployment secret")
    SECRET_KEY = get_random_secret_key()
if not LOCAL and len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("Deployment secret too short")
ALLOWED_HOSTS = ["127.0.0.1", "localhost"] if LOCAL else [
    h.strip() for h in os.environ.get("FAMILIENGEWEBE_HOSTS", "").split(",") if h.strip()
]
if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("Explicit deployment hosts required")
ROOT_URLCONF = "familiengewebe.planner.urls"
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.staticfiles", "familiengewebe.planner",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "familiengewebe.planner.import_views.bound_import_body",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "familiengewebe.planner.views.private_responses",
]
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates",
              "APP_DIRS": True, "OPTIONS": {"context_processors": [
                  "django.template.context_processors.request",
                  "django.contrib.auth.context_processors.auth",
                  "familiengewebe.planner.pwa_views.offline_context",
              ]}}]
if LOCAL:
    path = os.environ.get("FAMILIENGEWEBE_PLANNER_DB")
    if not path or not Path(path).is_absolute():
        raise ImproperlyConfigured("Absolute private demo database path required")
    if not Path(path).parent.is_dir() or Path(path).parent.stat().st_mode & 0o077:
        raise ImproperlyConfigured("Private demo database directory required")
    db_path = Path(path)
    if db_path.is_symlink():
        raise ImproperlyConfigured("Private regular database required")
    if not db_path.exists():
        try:
            db_path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
    if db_path.is_symlink() or not db_path.is_file() or db_path.stat().st_mode & 0o077:
        raise ImproperlyConfigured("Private regular database required")
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": path}}
else:
    # Production admission remains separate: no implicit default database.
    for key in ("PGDATABASE", "PGUSER", "PGHOST"):
        if not os.environ.get(key):
            raise ImproperlyConfigured("Explicit PostgreSQL configuration required")
    DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["PGDATABASE"], "USER": os.environ["PGUSER"],
        "HOST": os.environ["PGHOST"], "PORT": os.environ.get("PGPORT", "5432"),
        "PASSWORD": os.environ.get("PGPASSWORD", "")}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "de"
TIME_ZONE = "Europe/Berlin"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
STATIC_URL = "/static/"
STATIC_ROOT = os.environ.get("FAMILIENGEWEBE_STATIC_ROOT")
if not LOCAL and (not STATIC_ROOT or not Path(STATIC_ROOT).is_absolute()):
    raise ImproperlyConfigured("Explicit absolute deployment static root required")
if LOCAL and not STATIC_ROOT:
    STATIC_ROOT = "/tmp/familiengewebe-static"
# Renew the two-week expiry on use: active members stay signed in, and their
# offline data, bound to the session, survives. Unused sessions still expire.
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not LOCAL
CSRF_COOKIE_SECURE = not LOCAL
SECURE_SSL_REDIRECT = not LOCAL
SECURE_CONTENT_TYPE_NOSNIFF = True
# Keep same-origin Referer for Django CSRF; never send it cross-origin.
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
