# syntax=docker/dockerfile:1
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_SETTINGS_MODULE=familiengewebe.planner.settings
WORKDIR /app
COPY requirements-production.lock ./
RUN pip install --no-cache-dir --require-hashes --no-deps -r requirements-production.lock
COPY --chmod=0644 manage.py ./
COPY familiengewebe ./familiengewebe
COPY --chmod=0644 deploy/gunicorn.conf.py /app/gunicorn.conf.py
RUN chmod -R a+rX /app/familiengewebe \
 && install -d -o 10001 -g 10001 -m 0700 /run/familiengewebe \
 && FAMILIENGEWEBE_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')" \
    FAMILIENGEWEBE_HOSTS=build.invalid FAMILIENGEWEBE_STATIC_ROOT=/app/staticfiles \
    PGDATABASE=unused PGUSER=unused PGHOST=unused \
    python manage.py collectstatic --noinput \
 && chmod -R a+rX /app/staticfiles
USER 10001:10001
CMD ["sh", "-ec", "python manage.py migrate --check --noinput && exec gunicorn -c /app/gunicorn.conf.py familiengewebe.planner.wsgi:application"]

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS proxy
COPY --from=app /app/staticfiles /srv/static
COPY --chmod=0644 deploy/Caddyfile /etc/caddy/Caddyfile
USER 10001:10001
