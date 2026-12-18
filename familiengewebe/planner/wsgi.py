"""One existing Gunicorn worker; /dav/ uses device Basic auth, all else Django."""
from django.core.wsgi import get_wsgi_application
from django.conf import settings
from django.db import close_old_connections
from django.http.request import split_domain_port, validate_host

django_application = get_wsgi_application()

from .caldav import build_application, principal, MAX_REQUEST_BYTES  # noqa: E402 (after Django setup)

dav_application = build_application()
READ_METHODS = {"GET", "HEAD", "OPTIONS", "PROPFIND", "REPORT"}


def plain(start_response, status, headers=()):
    start_response(status, [("Content-Length", "0"), ("Cache-Control", "no-store"), *headers])
    return [b""]


def application(environ, start_response):
    path = environ.get("PATH_INFO", "")
    if path not in ("/.well-known/caldav", "/dav") and not path.startswith("/dav/"):
        return django_application(environ, start_response)

    domain, _ = split_domain_port(environ.get("HTTP_HOST", ""))
    if not domain or not validate_host(domain, settings.ALLOWED_HOSTS):
        return plain(start_response, "400 Bad Request")
    if environ.get("wsgi.url_scheme") != "https" and not settings.LOCAL:
        return plain(start_response, "403 Forbidden")
    method = environ.get("REQUEST_METHOD", "")
    if method not in READ_METHODS:
        return plain(start_response, "405 Method Not Allowed",
                     [("Allow", ", ".join(sorted(READ_METHODS)))])
    if path in ("/.well-known/caldav", "/dav"):
        return plain(start_response, "301 Moved Permanently", [("Location", "/dav/")])
    try:
        length = int(environ.get("CONTENT_LENGTH") or "0")
    except ValueError:
        return plain(start_response, "400 Bad Request")
    if not 0 <= length <= MAX_REQUEST_BYTES:
        return plain(start_response, "413 Payload Too Large")

    # The dispatcher, not a client-provided X-Script-Name or identity header,
    # owns the WSGI mount. The underlying application sees no session cookie.
    safe = dict(environ)
    safe["SCRIPT_NAME"] = "/dav"
    safe["PATH_INFO"] = path[4:]
    for key in ("HTTP_X_SCRIPT_NAME", "HTTP_X_REMOTE_USER", "HTTP_REMOTE_USER",
                "REMOTE_USER", "HTTP_COOKIE"):
        safe.pop(key, None)
    matched = False

    def respond(status, headers, exc_info=None):
        nonlocal matched
        headers = [(key, value) for key, value in headers
                   if key.lower() not in ("cache-control", "set-cookie")]
        # Radicale's exact version does not implement conditional GET in all
        # cases. Only after an authorized successful GET compare the ETag.
        if method in ("GET", "HEAD") and status.startswith("200 "):
            etag = next((value for key, value in headers if key.lower() == "etag"), "")
            candidates = [value.strip().removeprefix("W/") for value in
                          safe.get("HTTP_IF_NONE_MATCH", "").split(",")]
            if etag and (etag.removeprefix("W/") in candidates or "*" in candidates):
                matched = True
                status = "304 Not Modified"
                headers = [(key, value) for key, value in headers
                           if key.lower() not in ("content-length", "content-type")]
        return start_response(status, [*headers, ("Cache-Control", "no-store"),
                              ("X-Content-Type-Options", "nosniff")], exc_info)

    close_old_connections()
    token = principal.set(None)
    result = None
    try:
        result = dav_application(safe, respond)
        # Radicale produces a bounded concrete response. Consume before
        # releasing the per-request principal and Django connection.
        body = list(result)
        return [] if matched else body
    finally:
        if result is not None and hasattr(result, "close"):
            result.close()
        principal.reset(token)
        close_old_connections()
