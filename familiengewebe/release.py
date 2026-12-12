"""Run migrations and grant data access from the one-shot Compose release."""
import os
import secrets

import django
import psycopg
from psycopg import sql

ROLE = "familiengewebe_runtime"


def prepare_runtime():
    password = os.environ["FAMILIENGEWEBE_RUNTIME_PASSWORD"]
    if len(password) < 32 or password == os.environ["PGPASSWORD"]:
        raise RuntimeError("Require a separate strong runtime password")

    with psycopg.connect() as db:
        if db.execute("SELECT current_user").fetchone()[0] != "familiengewebe":
            raise RuntimeError("Use the database owner for release only")
        exists = db.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone()
        if not exists:
            # Never include the cleartext password in a SQL statement.
            verifier = db.pgconn.encrypt_password(password.encode(), ROLE.encode(), b"scram-sha-256")
            db.execute(sql.SQL("CREATE ROLE familiengewebe_runtime LOGIN PASSWORD {}")
                       .format(sql.Literal(verifier.decode())))
        else:
            # A release must never silently reset an existing login.
            with psycopg.connect(user=ROLE, password=password) as client:
                if client.execute("SELECT current_user").fetchone() != (ROLE,):
                    raise RuntimeError("Unexpected runtime identity")
        unsafe = db.execute("""
            SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                OR EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
                OR EXISTS (SELECT FROM pg_class WHERE relowner = r.oid)
                OR has_schema_privilege(r.oid, 'public', 'CREATE')
                OR has_database_privilege(r.oid, current_database(), 'CREATE')
            FROM pg_roles r WHERE rolname = %s
        """, (ROLE,)).fetchone()
        if unsafe != (False,):
            raise RuntimeError("Unsafe runtime role, inspect permissions before release")
        db.execute("GRANT USAGE ON SCHEMA public TO familiengewebe_runtime")
        db.execute("GRANT SELECT ON public.django_migrations TO familiengewebe_runtime")
        for (name,) in db.execute("""
            SELECT tablename FROM pg_tables WHERE schemaname = 'public'
              AND (starts_with(tablename, 'planner_') OR tablename IN ('auth_user','django_session'))
        """).fetchall():
            db.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON public.{} TO familiengewebe_runtime")
                       .format(sql.Identifier(name)))
        db.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO familiengewebe_runtime")


def main():
    # The release job needs Django's configuration, never the active signing key.
    os.environ.setdefault("FAMILIENGEWEBE_SECRET_KEY", secrets.token_urlsafe(64))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "familiengewebe.planner.settings")
    django.setup()
    from django.core.management import call_command
    call_command("migrate", interactive=False)
    prepare_runtime()


if __name__ == "__main__":
    main()
