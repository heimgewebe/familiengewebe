"""The only WSGI ingress is the shared private Unix socket."""
bind = "unix:/run/familiengewebe/gunicorn.sock"
umask = 0o077
workers = 1
threads = 4
timeout = 30
graceful_timeout = 25
secure_scheme_headers = {"X-FORWARDED-PROTO": "https"}
accesslog = None
# The application owns the DAV mount; clients cannot override WSGI paths.
forwarder_headers = ""
