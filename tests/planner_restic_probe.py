"""Synthetic encrypted stream recovery; no existing database or repository.

Run with Python/Django, PostgreSQL 17 and Restic supporting
backup --stdin-from-command (tested with 0.18.1) on PATH.
"""
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import subprocess
import sys
import tempfile


SEED = """
import django, json, secrets
django.setup()
from django.contrib.auth import get_user_model
from django.conf import settings
from django.test import Client
from django.urls import reverse
from familiengewebe.planner.models import Household, Membership, Event, Task, ShoppingItem
from familiengewebe.planner.calendar_devices import issue_device
password = secrets.token_urlsafe(24)
u = get_user_model().objects.create_user(username='synthetic-recovery', password=password)
h = Household.objects.create(name='Synthetic recovery household')
m = Membership.objects.create(user=u, household=h)
for title, visibility in [('shared fixture', 'shared'), ('private fixture', 'private')]:
    Event.objects.create(owner=m, title=title, visibility=visibility, start='2027-01-02', end='2027-01-03')
    Task.objects.create(owner=m, title=title, visibility=visibility)
    ShoppingItem.objects.create(owner=m, title=title, visibility=visibility)
client = Client()
assert client.login(username=u.username, password=password)
assert client.get(reverse('snapshot', args=[h.pk]), {'from':'2027-01-02','days':'7'}, secure=True).status_code == 200
print(json.dumps({'password':password, 'session':client.cookies[settings.SESSION_COOKIE_NAME].value,
                  'household':str(h.pk), 'dav':issue_device(u,m.pk,'Synthetic CalDAV'),
                  'widget':issue_device(u,m.pk,'Synthetic widget',scope='widget')}))
"""

VERIFY = """
import django, json, sys
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import Client
from django.conf import settings
from django.urls import reverse
from django.core.management import call_command
from familiengewebe.planner.models import Household, Membership, Event, Task, ShoppingItem, CalendarDevice
from familiengewebe.planner.calendar_devices import authenticate_device, issue_device
from base64 import b64encode
f = json.load(sys.stdin)
h = Household.objects.get(pk=f['household'])
u = get_user_model().objects.get(username='synthetic-recovery')
m = Membership.objects.get(user=u,household=h)
assert h.name == 'Synthetic recovery household'
for model in (Event, Task, ShoppingItem):
    assert set(model.objects.values_list('title','visibility')) == {('shared fixture','shared'),('private fixture','private')}
path = reverse('snapshot', args=[h.pk])
query = {'from':'2027-01-02','days':'7'}
old = Client()
old.cookies[settings.SESSION_COOKIE_NAME] = f['session']
assert old.get(path,query,secure=True).status_code == 200
assert authenticate_device(*f['dav']) == m
assert authenticate_device(*f['widget'],scope='widget') == m
assert CalendarDevice.objects.filter(revoked_at__isnull=True).count() == 2
call_command('invalidate_restored_access', confirm_restored_database=True)
assert not Session.objects.exists()
assert not CalendarDevice.objects.filter(revoked_at__isnull=True).exists()
assert old.get(path,query,secure=True).status_code == 302
assert authenticate_device(*f['dav']) is None
assert authenticate_device(*f['widget'],scope='widget') is None
def widget(credential):
    header = 'Basic ' + b64encode((':'.join(credential)).encode()).decode()
    return Client().get(reverse('widget_snapshot'),query,secure=True,HTTP_AUTHORIZATION=header)
assert widget(f['widget']).status_code == 401
fresh = Client()
assert fresh.login(username=u.username,password=f['password'])
response = fresh.get(path,query,secure=True)
assert response.status_code == 200
for k in ('events','tasks','shopping'):
    assert [x['title'] for x in response.json()[k]['items']] == ['shared fixture']
assert widget(issue_device(u,m.pk,'Fresh synthetic widget',scope='widget')).status_code == 200
print('PASS independent reconstructed PostgreSQL cluster: complete rows, old sessions and both device scopes invalidated, fresh login and widget access')
"""


def main():
    if os.geteuid() == 0:
        raise RuntimeError("Run as unprivileged user in a disposable test")
    with tempfile.TemporaryDirectory(prefix="family-restic-proof-") as temp:
        root = Path(temp)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PG", "RESTIC", "FAMILIENGEWEBE_"))
               and k != "DJANGO_SETTINGS_MODULE"}
        env.update(FAMILIENGEWEBE_HOSTS="testserver",
                   FAMILIENGEWEBE_SECRET_KEY=secrets.token_urlsafe(64),
                   FAMILIENGEWEBE_STATIC_ROOT=str(root / "static"),
                   DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings",
                   PGUSER=pwd.getpwuid(os.getuid()).pw_name,
                   PGDATABASE="family_probe", PGPORT="5432")
        keyfile = root / "fixture-password"
        with open(keyfile, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            stream.write(secrets.token_urlsafe(32))
        env.update(RESTIC_REPOSITORY=str(root / "test-repo"),
                   RESTIC_PASSWORD_FILE=str(keyfile),
                   RESTIC_CACHE_DIR=str(root / "cache"))

        def run(*argv, **kw):
            return subprocess.run(argv, env=env, check=True, timeout=90, **kw)

        def cluster(name):
            data = root / name
            socket = root / (name + "-socket")
            socket.mkdir(mode=0o700)
            env["PGHOST"] = str(socket)
            run("initdb", "-D", str(data), "--no-locale", "--encoding=UTF8",
                "--auth-local=peer", "--auth-host=reject", "--username=" + env["PGUSER"],
                stdout=subprocess.DEVNULL)
            run("pg_ctl", "-D", str(data), "-l", str(root / (name + ".log")),
                "-o", f"-h '' -k {socket} -p 5432", "-w", "start", stdout=subprocess.DEVNULL)
            assert run("psql", "-d", "postgres", "-Atc", "SHOW listen_addresses",
                       capture_output=True, text=True).stdout.strip() == ""

        def stop(data):
            if (data / "postmaster.pid").exists():
                run("pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop", stdout=subprocess.DEVNULL)

        def snapshots():
            return json.loads(run("restic", "--json", "snapshots", "--host",
                                  "family-recovery-probe", "--tag", "family-recovery-probe",
                                  capture_output=True, text=True).stdout)

        original, restored = root / "original", root / "restored"
        try:
            run("restic", "init", stdout=subprocess.DEVNULL)
            cluster("original")
            run("createdb", "family_probe")
            run(sys.executable, "manage.py", "migrate", "--noinput", "--verbosity", "0")
            fixture = run(sys.executable, "-c", SEED, capture_output=True, text=True).stdout
            assert json.loads(fixture)["household"]
            backup = ["restic", "--json", "backup", "--stdin-from-command",
                      "--stdin-filename", "familiengewebe.dump", "--host",
                      "family-recovery-probe", "--tag", "family-recovery-probe", "--"]
            good = run(*backup, "pg_dump", "--format=custom", "--no-owner", "--no-acl",
                       capture_output=True, text=True)
            summary = [row for line in good.stdout.splitlines()
                       if (row := json.loads(line)).get("message_type") == "summary"]
            before = snapshots()
            assert len(summary) == len(before) == 1
            snapshot = before[0]["id"]
            assert snapshot.startswith(summary[0]["snapshot_id"])
            failed = subprocess.run([*backup, sys.executable, "-c",
                                     "import sys; sys.stdout.buffer.write(b'partial fixture'); sys.stdout.flush(); sys.exit(9)"],
                                    env=env, capture_output=True, timeout=90)
            assert failed.returncode != 0
            assert [row["id"] for row in snapshots()] == [snapshot]
            print("PASS encrypted Restic stream: failed source publishes no snapshot", flush=True)
            run("restic", "check", "--read-data", stdout=subprocess.DEVNULL)
            stop(original)
            shutil.rmtree(original)
            assert not original.exists()
            cluster("restored")
            run("createdb", "family_probe")
            with subprocess.Popen(["restic", "dump", snapshot, "/familiengewebe.dump"],
                                  env=env, stdout=subprocess.PIPE) as dump:
                try:
                    run("pg_restore", "--exit-on-error", "--no-owner", "--no-acl",
                        "--dbname=family_probe", stdin=dump.stdout)
                finally:
                    dump.stdout.close()
                assert dump.wait(timeout=30) == 0
            run(sys.executable, "manage.py", "migrate", "--check", "--noinput", "--verbosity", "0")
            run(sys.executable, "-c", VERIFY, input=fixture, text=True)
            print("PASS exact snapshot " + snapshot + "; no plaintext dump file", flush=True)
        finally:
            stop(restored)
            stop(original)
    print("PASS disposable repository and clusters removed", flush=True)


if __name__ == "__main__":
    main()