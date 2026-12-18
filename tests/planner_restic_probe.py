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
import django, json, secrets, os
django.setup()
from django.contrib.auth import get_user_model
from django.conf import settings
from django.test import Client
from django.urls import reverse
from familiengewebe.planner.models import Household, Membership, Event, Task, ShoppingItem
from familiengewebe.planner.calendar_devices import issue_device
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.executor import MigrationExecutor
from django.db import connection
source_schema = os.environ["FAMILY_PROBE_SOURCE_SCHEMA"]
applied = set(MigrationRecorder.Migration.objects.filter(app="planner").values_list("name", flat=True))
if source_schema == "0008_assistant_scope":
    assert source_schema in applied and "0009_personal_assistant_scope" not in applied
    historical_apps = MigrationExecutor(connection).loader.project_state(
        [("planner", source_schema)]).apps
    # Do not use any current planner ORM model against the historical schema.
    SeedHousehold = historical_apps.get_model("planner", "Household")
    SeedMembership = historical_apps.get_model("planner", "Membership")
    HistoricalEvent = historical_apps.get_model("planner", "Event")
    SeedTask = historical_apps.get_model("planner", "Task")
    SeedShopping = historical_apps.get_model("planner", "ShoppingItem")
    SeedDevice = historical_apps.get_model("planner", "CalendarDevice")
else:
    assert all(name in applied for app, name in MigrationExecutor(connection).loader.graph.leaf_nodes("planner"))
    SeedHousehold, SeedMembership, SeedTask, SeedShopping = Household, Membership, Task, ShoppingItem
password = secrets.token_urlsafe(24)
u = get_user_model().objects.create_user(username='synthetic-recovery', password=password)
h = SeedHousehold.objects.create(name='Synthetic recovery household')
m = SeedMembership.objects.create(user_id=u.pk, household_id=h.pk)
if source_schema == "current":
    m.display_color = "#12AB34"
    m.theme_colors = {"Travel": "#AABBCC", "Family": "#345678"}
    m.save(update_fields=["display_color", "theme_colors"])
def seed_event(owner, title, visibility, revision=1):
    values = dict(owner_id=owner.pk, title=title, visibility=visibility,
                  start="2027-01-02", end="2027-01-03", revision=revision)
    if source_schema == "0008_assistant_scope":
        HistoricalEvent.objects.create(**values, series_end=values["end"])
    else:
        if title == "shared fixture":
            values.update(important=True, warning_minutes=60)
        if title == "private fixture":
            values.update(color="#FEDCBA", important=True, warning_minutes=90)
            values.update(frequency="daily", repeat_count=2, occurrence_overrides={
                "2027-01-03": {"title": "Moved private fixture", "start": "2027-02-01",
                               "end": "2027-02-02", "start_at": None, "end_at": None, "zone": ""}})
        Event.objects.create(**values)
for title, visibility in [('shared fixture', 'shared'), ('private fixture', 'private')]:
    seed_event(m, title, visibility)
    if source_schema == "current" and title == "private fixture":
        from datetime import date
        from unittest.mock import patch
        from familiengewebe.planner.services import completion, update_item
        recurring = Task.objects.create(owner=m, title=title, visibility=visibility,
                                        due=date(2027, 1, 2), frequency="weekly",
                                        color="#AABBCC", important=True, warning_minutes=120)
        with patch("familiengewebe.planner.services.timezone.localdate", return_value=date(2027, 1, 2)):
            assert completion(m, Task, recurring.pk, recurring.revision, True)
        recurring.refresh_from_db()
        assert update_item(m, Task, recurring.pk, recurring.revision,
                           {"title": "completed private fixture", "visibility": recurring.visibility,
                            "due": recurring.due, "frequency": recurring.frequency})
    else:
        SeedTask.objects.create(owner_id=m.pk, title=title, visibility=visibility)
    appearance = ({"color": "#C486AA", "important": True}
                  if source_schema == "current" and title == "shared fixture" else {})
    SeedShopping.objects.create(owner_id=m.pk, title=title, visibility=visibility, **appearance)
other = get_user_model().objects.create_user(username="synthetic-other")
other_member = SeedMembership.objects.create(user_id=other.pk, household_id=h.pk)
seed_event(other_member, "foreign fixture", "private", revision=7)
SeedTask.objects.create(owner_id=other_member.pk, title="foreign fixture", visibility="private", revision=7)
SeedShopping.objects.create(owner_id=other_member.pk, title="foreign fixture", visibility="private", revision=7)
client = Client()
assert client.login(username=u.username, password=password)
# The current application is not run against the historical Event schema.
# Its actual readback is verified after the restored database is upgraded.
if source_schema == "current":
    assert client.get(reverse('snapshot', args=[h.pk]), {'from':'2027-01-02','days':'7'}, secure=True).status_code == 200
scopes = ["caldav", "widget", "personal_widget", "assistant"]
if source_schema == "current":
    scopes += ["personal_assist", "calendar_assist", "personal_full"]
if source_schema == "current":
    devices = {scope: issue_device(u, m.pk, "Synthetic " + scope, scope=scope)
               for scope in scopes}
else:
    # Historical fixtures only: issue ephemeral test identities with the exact
    # historical row shape and the existing compatible digest contract.
    # The current issue_device ORM path cannot run on pre-0014 Membership.
    from familiengewebe.planner.calendar_devices import _digest
    devices = {}
    for scope in scopes:
        value = secrets.token_urlsafe(32)
        row = SeedDevice.objects.create(member_id=m.pk, label="Synthetic " + scope,
                                        scope=scope, secret_digest=_digest(value, scope))
        devices[scope] = ("device-" + row.pk.hex, value)
print(json.dumps({'source_schema':source_schema, 'password':password, 'session':client.cookies[settings.SESSION_COOKIE_NAME].value,
                  'household':str(h.pk), 'devices':devices}))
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
from familiengewebe.planner.calendar_core import expand
private_series = Event.objects.get(owner=m, title="private fixture")
if f["source_schema"] == "current":
    assert private_series.occurrence_overrides["2027-01-03"]["start"] == "2027-02-01"
    assert private_series.series_end.isoformat() == "2027-02-02"
    occurrences = list(expand(private_series))
    assert [(o.occurrence_date, o.start.isoformat()) for o in occurrences] == [
        ("2027-01-02", "2027-01-02"), ("2027-01-03", "2027-02-01")]
    # The restored current schema contains appearance and completion history.
    # The first guard must reject a real downgrade before losing either.
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.exceptions import IrreversibleError
    try:
        MigrationExecutor(connection).migrate([("planner", "0013_task_recurrence")])
    except IrreversibleError as error:
        assert "farben" in str(error).casefold() and "verlieren" in str(error)
    else:
        raise AssertionError("Downgrade discarded appearance settings")
    # An earlier reverse step may already have succeeded before the protected
    # migration. Restore the full schema before the current ORM reads it.
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    # The earlier loss guards must remain effective even though 0014 stops
    # the complete downgrade first. Check each on its own historical model.
    from importlib import import_module
    from types import SimpleNamespace
    editor = SimpleNamespace(connection=connection)
    task_apps = MigrationExecutor(connection).loader.project_state(
        [("planner", "0013_task_recurrence")]).apps
    try:
        import_module("familiengewebe.planner.migrations.0013_task_recurrence").protect_task_history(
            task_apps, editor)
    except IrreversibleError as error:
        assert "Erledigungshistorie" in str(error)
    else:
        raise AssertionError("Task history guard accepted loss")
    old_apps = MigrationExecutor(connection).loader.project_state(
        [("planner", "0012_occurrence_overrides")]).apps
    try:
        import_module("familiengewebe.planner.migrations.0012_occurrence_overrides").protect_overrides(
            old_apps, SimpleNamespace(connection=connection))
    except IrreversibleError:
        pass
    else:
        raise AssertionError("Occurrence override guard accepted loss")
    private_series.refresh_from_db()
    assert private_series.occurrence_overrides["2027-01-03"]["start"] == "2027-02-01"
    print("PASS downgrade refuses loss of appearance, task history and occurrence overrides")
    assert m.display_color == "#12AB34"
    assert m.theme_colors == {"Travel": "#AABBCC", "Family": "#345678"}
    shared_event = Event.objects.get(owner=m, title="shared fixture")
    assert shared_event.color == "" and shared_event.important and shared_event.warning_minutes == 60
    assert list(expand(shared_event))[0].appearance["color"] == "#12AB34"
    assert private_series.color == "#FEDCBA" and private_series.important and private_series.warning_minutes == 90
    assert all(o.appearance["color"] == "#FEDCBA" and o.appearance["important"] and
               o.appearance["warning_minutes"] == 90 for o in list(expand(private_series)))
    purchase = ShoppingItem.objects.get(owner=m, title="shared fixture")
    assert purchase.color == "#C486AA" and purchase.important and purchase.warning_minutes is None
    assert purchase.appearance["attention_at"] == ""
    print("PASS restored personal and theme colors, explicit entry colors, importance and warning intervals")
else:
    assert private_series.occurrence_overrides == {} and private_series.series_start is None

for model in (Event, Task, ShoppingItem):
    expected = {('shared fixture','shared'), ('private fixture','private'), ('foreign fixture','private')}
    if model is Task and f["source_schema"] == "current":
        expected.add(("completed private fixture", "private"))
    assert set(model.objects.values_list('title','visibility')) == expected
    assert model.objects.filter(owner=m).count() == len(expected) - 1
    foreign = model.objects.get(title="foreign fixture")
    assert foreign.owner_id != m.pk and foreign.owner.household_id == h.pk and foreign.revision == 7
if f["source_schema"] == "current":
    history = Task.objects.get(owner=m, title="completed private fixture")
    successor = Task.objects.get(owner=m, title="private fixture")
    assert history.done and history.completed_at and history.frequency == "weekly"
    assert history.next_task_id == successor.pk and history.due.isoformat() == "2027-01-02"
    assert not successor.done and successor.completed_at is None and successor.frequency == "weekly"
    assert successor.due.isoformat() == "2027-01-09" and successor.visibility == "private"
    assert (history.color, history.important, history.warning_minutes) == ("#AABBCC", True, 120)
    assert (successor.color, successor.important, successor.warning_minutes) == ("#AABBCC", True, 120)
    assert history.appearance["done"] and not successor.appearance["done"]
    print("PASS restored recurring task, actual completion history and inherited appearance")
else:
    assert not Task.objects.exclude(frequency="none").exists()
    assert not Task.objects.filter(completed_at__isnull=False).exists()
    assert not Membership.objects.exclude(display_color="", theme_colors={}).exists()
    for model in (Event, Task, ShoppingItem):
        assert not model.objects.exclude(color="", important=False, warning_minutes__isnull=True).exists()
    print("PASS historical entries receive neutral appearance defaults after upgrade")
path = reverse('snapshot', args=[h.pk])
query = {'from':'2027-01-02','days':'7'}
old = Client()
old.cookies[settings.SESSION_COOKIE_NAME] = f['session']
assert old.get(path,query,secure=True).status_code == 200
assert set(CalendarDevice.objects.filter(revoked_at__isnull=True).values_list("scope", flat=True)) == set(f["devices"])
for scope, credential in f["devices"].items():
    assert authenticate_device(*credential, scope=scope) == m
call_command('invalidate_restored_access', confirm_restored_database=True)
assert not Session.objects.exists()
assert not CalendarDevice.objects.filter(revoked_at__isnull=True).exists()
assert old.get(path,query,secure=True).status_code == 302
for scope, credential in f["devices"].items():
    assert authenticate_device(*credential, scope=scope) is None
def widget(credential):
    header = 'Basic ' + b64encode((':'.join(credential)).encode()).decode()
    return Client().get(reverse('widget_snapshot'),query,secure=True,HTTP_AUTHORIZATION=header)
assert widget(f['devices']['widget']).status_code == 401
fresh = Client()
assert fresh.login(username=u.username,password=f['password'])
response = fresh.get(path,query,secure=True)
assert response.status_code == 200
for k in ('events','tasks','shopping'):
    assert [x['title'] for x in response.json()[k]['items']] == ['shared fixture']
assert widget(issue_device(u,m.pk,'Fresh synthetic widget',scope='widget')).status_code == 200
full = issue_device(u, m.pk, "Fresh synthetic full", scope="personal_full")
common = issue_device(u, m.pk, "Fresh synthetic shared", scope="assistant")
def get(route, credential, query):
    header = "Basic " + b64encode((":".join(credential)).encode()).decode()
    return Client().get(reverse(route), query, secure=True, HTTP_AUTHORIZATION=header)
for scope, credential in f["devices"].items():
    if scope in ("calendar_assist", "personal_full"):
        assert get("calendar_assistant", credential, query).status_code == 401
events = get("calendar_assistant", full, query)
assert events.status_code == 200 and events["Cache-Control"] == "no-store"
assert {x["title"] for x in events.json()["events"]["items"]} == {"shared fixture", "private fixture"}
for kind, model in (("task", Task), ("shopping", ShoppingItem)):
    rows = get("calendar_assistant", full, {"kind": kind})
    assert rows.status_code == 200 and rows["Cache-Control"] == "no-store"
    expected_titles = {"shared fixture", "private fixture"}
    if model is Task and f["source_schema"] == "current":
        expected_titles.add("completed private fixture")
    assert {x["title"] for x in rows.json()["items"]} == expected_titles
    private = str(model.objects.get(title="private fixture").pk)
    foreign = str(model.objects.get(title="foreign fixture").pk)
    assert get("calendar_assistant", full, {"kind": kind, "item_id": foreign}).status_code == 404
    assert get("calendar_assistant", full, {"kind": kind, "item_id": private, "scope": "shared"}).status_code == 404
    assert get("calendar_assistant", common, {"kind": kind}).status_code == 401
shared = get("assistant_access", common, query)
assert shared.status_code == 200
for k in ("events", "tasks", "shopping"):
    assert [x["title"] for x in shared.json()[k]["items"]] == ["shared fixture"]
from uuid import uuid4
header = "Basic " + b64encode((":".join(full)).encode()).decode()
created = Client().post(reverse("calendar_assistant"),
    {"kind": "event", "action": "create", "operation_id": str(uuid4()),
     "visibility": "private", "fields": {"title": "New synthetic private", "start": "2027-01-04"}},
    content_type="application/json", secure=True, HTTP_AUTHORIZATION=header)
assert created.status_code == 200
new = created.json()["event"]
assert new["visibility"] == "private" and new["all_day"] and new["end"] == "2027-01-05"
assert Event.objects.get(pk=new["id"]).owner_id == m.pk
assert [x["title"] for x in get("assistant_access", common, query).json()["events"]["items"]] == ["shared fixture"]
print("PASS independent restored PostgreSQL: ownership/revisions, all old scopes invalidated, fresh private full and shared isolation")
"""


def main(source_schema):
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
                   PGDATABASE="family_probe", PGPORT="5432",
                   FAMILY_PROBE_SOURCE_SCHEMA=source_schema)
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
            if source_schema == "0008_assistant_scope":
                for app in ("auth", "sessions", "planner"):
                    target = [source_schema] if app == "planner" else []
                    run(sys.executable, "manage.py", "migrate", app, *target,
                        "--noinput", "--verbosity", "0")
            else:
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
            if source_schema != "current":
                run(sys.executable, "manage.py", "migrate", "--noinput", "--verbosity", "0")
            run(sys.executable, "manage.py", "migrate", "--check", "--noinput", "--verbosity", "0")
            run(sys.executable, "-c", VERIFY, input=fixture, text=True)
            print("PASS source schema " + source_schema + " restored to current; exact snapshot "
                  + snapshot + "; no plaintext dump file", flush=True)
        finally:
            stop(restored)
            stop(original)
    print("PASS disposable repository and clusters removed", flush=True)


if __name__ == "__main__":
    for source_schema in ("0008_assistant_scope", "current"):
        main(source_schema)
