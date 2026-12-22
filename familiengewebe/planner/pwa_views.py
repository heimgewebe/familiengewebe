"""Fixed, non-personalized PWA assets and session-cache binding."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from django.contrib.auth.views import LogoutView
from django.http import HttpResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.http import require_GET

ASSETS = Path(__file__).parent / "static" / "planner"
OFFLINE_ASSETS = (
    "offline.html", "offline.js", "planner.css", "manifest.webmanifest",
    "icon-192.png", "icon-512.png",
)


def offline_binding(request):
    """Opaque cache identity, never an authentication token or raw session key."""
    if not request.user.is_authenticated or not request.session.session_key:
        return ""
    return salted_hmac("familiengewebe.offline.v1", request.session.session_key,
                       algorithm="sha256").hexdigest()


@lru_cache(maxsize=1)
def asset_version():
    """One version for all stylesheets and scripts of online pages.

    The service worker serves only URLs without a query from its cache, so a
    versioned page never mixes new HTML with the previous release's assets.
    """
    digest = sha256()
    for path in sorted([*ASSETS.glob("*.css"), *ASSETS.glob("*.js")]):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def offline_context(request):
    return {"offline_binding": offline_binding(request), "asset_version": asset_version()}


class PrivateLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        # JS clears the app's cache before submitting; the browser can also
        # clear origin storage even when the script did not run.
        response["Clear-Site-Data"] = '"storage"'
        return response


@require_GET
def offline_page(request):
    return HttpResponse((ASSETS / "offline.html").read_bytes(),
                        content_type="text/html; charset=utf-8")


@require_GET
def service_worker(request):
    # Derive the cache version from the actual shipped assets. No separate
    # manually maintained version or cache manifest.
    digest = sha256()
    for name in OFFLINE_ASSETS:
        digest.update(name.encode("ascii") + b"\0" + (ASSETS / name).read_bytes())
    worker = (ASSETS / "service-worker.js").read_text(encoding="utf-8")
    digest.update(worker.encode("utf-8"))
    response = HttpResponse(worker.replace("__PWA_ASSET_VERSION__", digest.hexdigest()),
                            content_type="application/javascript; charset=utf-8")
    response["Service-Worker-Allowed"] = "/"
    return response
