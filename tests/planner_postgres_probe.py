"""Real PostgreSQL development probe. Disposable Unix-socket cluster only."""
import os
from pathlib import Path
import pwd
import secrets
import subprocess
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory(prefix="familiengewebe-pg-") as directory:
        root = Path(directory)
        data, socket = root / "data", root / "socket"
        socket.mkdir(mode=0o700)
        user = pwd.getpwuid(os.getuid()).pw_name
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("PG") and not k.startswith("FAMILIENGEWEBE_")}
        env.update(PGHOST=str(socket), PGPORT="5432", PGUSER=user, PGDATABASE="family_probe",
                   FAMILIENGEWEBE_HOSTS="testserver",
                   FAMILIENGEWEBE_SECRET_KEY=secrets.token_urlsafe(64),
                   FAMILIENGEWEBE_STATIC_ROOT=str(root / "static"),
                   DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings")
        def run(*args, **kw):
            return subprocess.run(args, env=env, check=True, timeout=100, **kw)
        run("initdb", "-D", str(data), "--no-locale", "--encoding=UTF8",
            "--auth-local=peer", "--auth-host=reject", "--username="+user,
            stdout=subprocess.DEVNULL)
        try:
            run("pg_ctl", "-D", str(data), "-l", str(root / "postgres.log"),
                "-o", f"-h '' -k {socket} -p 5432", "-w", "start")
            if len(sys.argv) > 1:
                if len(sys.argv) != 4 or sys.argv[1] != "--caldav":
                    raise ValueError("expected --caldav <dependency-env> <client>")
                env["PGDATABASE"] = "family_caldav_probe"
                env["FAMILIENGEWEBE_CALDAV_PROBE_PG"] = "1"
                run("createdb", "family_caldav_probe")
                run(sys.executable, "-m", "tests.planner_caldav_probe", *sys.argv[2:])
                print("PASS real CalDAV adapter on isolated PostgreSQL", flush=True)
                return
            run("createdb", "family_probe")
            actual = run("psql", "-Atc", "SHOW listen_addresses", capture_output=True, text=True)
            assert actual.stdout.strip() == ""
            run(sys.executable, "manage.py", "migrate", "--noinput", "--verbosity", "0")
            run(sys.executable, "manage.py", "test", "familiengewebe.planner", "--verbosity", "2")
            print("PASS real PostgreSQL migrations, household isolation and HTTPS tests", flush=True)
            env["FAMILIENGEWEBE_PROBE_DEVICE_FILE"] = str(root / "synthetic-device.json")
            seed = ("import os,json,pathlib;from django.contrib.auth import get_user_model;"
                    "from familiengewebe.planner.calendar_devices import issue_device,revoke_device;"
                    "from familiengewebe.planner.models import Household,Membership,Event,Task,ShoppingItem;"
                    "u=get_user_model().objects.create_user(username='pg-probe');"
                    "h=Household.objects.create(name='PG synthetic');"
                    "m=Membership.objects.create(user=u,household=h);"
                    "Event.objects.create(owner=m,title='PG event',start='2027-01-01',end='2027-01-02');"
                    "Task.objects.create(owner=m,title='PG task');"
                    "ShoppingItem.objects.create(owner=m,title='PG milk');"
                    "active=issue_device(u,m.pk,'Synthetic active device');"
                    "revoked=issue_device(u,m.pk,'Synthetic revoked device');"
                    "revoke_device(u,revoked[0]);"
                    "pathlib.Path(os.environ['FAMILIENGEWEBE_PROBE_DEVICE_FILE']).write_text(json.dumps([active,revoked]))")
            run(sys.executable, "manage.py", "shell", "-c", seed)
            archive = root / "family.dump"
            run("pg_dump", "--format=custom", "--file", str(archive))
            run("createdb", "family_restored")
            run("pg_restore", "--exit-on-error", "--dbname=family_restored", str(archive))
            env["PGDATABASE"] = "family_restored"
            verify = ("import os,json,pathlib;from familiengewebe.planner.calendar_devices import authenticate_device;"
                      "from familiengewebe.planner.models import Household,Membership,Event,Task,ShoppingItem;"
                      "assert Household.objects.get().name=='PG synthetic';"
                      "assert Membership.objects.get().user.username=='pg-probe';"
                      "assert Event.objects.get().title=='PG event';"
                      "assert Task.objects.get().title=='PG task';"
                      "assert ShoppingItem.objects.get().title=='PG milk';"
                      "active,revoked=json.loads(pathlib.Path(os.environ['FAMILIENGEWEBE_PROBE_DEVICE_FILE']).read_text());"
                      "assert authenticate_device(*active)==Membership.objects.get();"
                      "assert authenticate_device(*revoked) is None")
            run(sys.executable, "manage.py", "shell", "-c", verify)
            print("PASS independent PostgreSQL database restore including active and revoked device credentials", flush=True)
        finally:
            # Only our freshly allocated data directory; never an existing system cluster.
            if (data / "postmaster.pid").exists():
                run("pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop")
    print("PASS disposable PostgreSQL cluster removed", flush=True)


if __name__ == "__main__":
    main()
