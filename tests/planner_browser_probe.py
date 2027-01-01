"""Real Chrome regression; synthetic loopback only. Run with --with-import on import-capable revisions."""
import os
import sys
import subprocess
import tempfile
import select
import secrets
import time
import shutil
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory(prefix="family-real-browser-") as tmp:
        root=Path(tmp)
        os.environ.update(DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings", FAMILIENGEWEBE_LOCAL_DEMO="1", FAMILIENGEWEBE_PLANNER_DB=str(root/"db.sqlite3"), FAMILIENGEWEBE_SECRET_KEY=secrets.token_urlsafe(64))
        import django
        django.setup()
        from django.core.management import call_command
        from django.contrib.auth import get_user_model
        from django.db import connections
        from familiengewebe.planner.models import Household,Membership,Event,Task,ShoppingItem
        from django.utils import timezone
        from datetime import timedelta
        call_command("migrate",verbosity=0)
        phrase=secrets.token_urlsafe(24)
        h=Household.objects.create(name="Synthetic Browser Household")
        for name in ("browser-a","browser-b"):
            user=get_user_model().objects.create_user(username=name,password=phrase)
            member=Membership.objects.create(user=user,household=h)
            if name == "browser-a":
                from familiengewebe.planner.calendar_devices import issue_device
                from familiengewebe.planner.models import ButlerDeviceGrant, CalendarDevice
                issue_device(user, member.pk, "Browser voice probe", scope=CalendarDevice.Scope.FULL_ASSISTANT)
                probe_grant=ButlerDeviceGrant.objects.create(
                    device=CalendarDevice.objects.get(member=member, scope=CalendarDevice.Scope.FULL_ASSISTANT),
                    last_polled_at=timezone.now(),
                )
            if name == "browser-a" and "--with-offline" in sys.argv[1:]:
                day=timezone.localdate()
                for label,visibility in (("Offline shared","shared"),("Offline private","private")):
                    Event.objects.create(owner=member,title=label+" event",visibility=visibility,start=day,end=day+timedelta(days=1))
                    Task.objects.create(owner=member,title=label+" task",visibility=visibility)
                    ShoppingItem.objects.create(owner=member,title=label+" milk",visibility=visibility)
        connections.close_all()
        fixture=root/"calendar.ics"
        fixture.write_bytes(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Synthetic Probe//EN\r\nBEGIN:VEVENT\r\nUID:browser-probe@example.invalid\r\nSUMMARY:Browser synthetic import\r\nDTSTAMP:20261202T100000Z\r\nDTSTART;VALUE=DATE:20270102\r\nDTEND;VALUE=DATE:20270103\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        # Distinct source UID: both visibility choices must succeed independently.
        (root/"shared-calendar.ics").write_bytes(
            fixture.read_bytes().replace(b"browser-probe@example.invalid", b"browser-shared-probe@example.invalid")
            .replace(b"Browser synthetic import", b"Browser shared import"))
        script=Path(__file__).with_name("planner_browser_probe.mjs")
        app=None
        chrome=None
        runner=None
        def start_server(port=0):
            process=subprocess.Popen([sys.executable,"-m","tests.planner_http_probe","--serve",str(port)],stdout=subprocess.PIPE,text=True)
            try:
                assert select.select([process.stdout],[],[],20)[0], "HTTP startup timeout"
                actual=int(process.stdout.readline().strip())
                assert port in (0,actual)
                return process,actual
            except BaseException:
                process.terminate();process.wait(timeout=5);process.stdout.close()
                raise
        def stop_server(process):
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired: process.kill();process.wait()
            process.stdout.close()
        try:
            app,port=start_server()
            profile=root/"profile"
            with (root/"chrome.log").open("w+") as log:
                chrome=subprocess.Popen([shutil.which("google-chrome") or shutil.which("chromium"),"--headless","--no-first-run","--no-default-browser-check","--disable-background-networking","--remote-debugging-address=127.0.0.1","--remote-debugging-port=0",f"--user-data-dir={profile}","about:blank"],stdout=log,stderr=log)
                marker=profile/"DevToolsActivePort"
                for _ in range(300):
                    if marker.exists(): break
                    if chrome.poll() is not None: raise RuntimeError("Chrome exited")
                    time.sleep(.1)
                assert marker.exists()
                debug=marker.read_text().splitlines()[0]
                print("Browser version:",subprocess.check_output([shutil.which("google-chrome") or shutil.which("chromium"),"--version"],text=True).strip(),flush=True)
                runner=subprocess.Popen(["node",str(script),debug,f"http://127.0.0.1:{port}",f"/h/{h.pk}/",str(fixture),phrase,"--with-import" if "--with-import" in sys.argv[1:] else "", "--with-offline" if "--with-offline" in sys.argv[1:] else ""])
                deadline=time.monotonic()+120
                while runner.poll() is None:
                    if time.monotonic() > deadline:
                        raise RuntimeError("Browser probe timed out")
                    for action in ("stop","start","bump","race","revoke","reactivate","voice-off","voice-on"):
                        marker=root/(action+".request")
                        if marker.exists():
                            marker.unlink()
                            if action in ("voice-off", "voice-on"):
                                probe_grant.last_polled_at=timezone.now() if action=="voice-on" else None
                                probe_grant.save(update_fields=["last_polled_at"])
                                connections.close_all()
                            elif action == "stop":
                                assert app is not None
                                stop_server(app)
                                app=None
                            elif action == "start":
                                assert app is None
                                app,actual=start_server(port)
                                assert actual==port
                            elif action in ("bump", "race"):
                                from django.db.models import F
                                changes = {"revision": F("revision") + 1}
                                if action == "race":
                                    changes["title"] = "Changed elsewhere"
                                count=Task.objects.filter(owner__household=h, title="Offline shared task").update(**changes)
                                assert count==1
                                connections.close_all()
                            else:
                                assert app is not None
                                count=Membership.objects.filter(user__username="browser-a", household=h).update(active=action=="reactivate")
                                assert count==1
                                if action == "reactivate":
                                    assert not Task.objects.filter(owner__household=h, title="Revoked queued synthetic task").exists()
                                connections.close_all()
                            (root/(action+".ack")).touch()
                    time.sleep(.05)
                assert runner.returncode==0
        finally:
            # CDP Browser.close shuts down Chrome and its profile writers.
            # Give that graceful shutdown time before falling back to termination.
            if chrome and chrome.poll() is None:
                try: chrome.wait(timeout=10)
                except subprocess.TimeoutExpired: pass
            for proc in (runner,chrome,app):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired: proc.kill();proc.wait()
            if app is not None: app.stdout.close()
    print("PASS disposable browser profile and synthetic DB removed")


if __name__ == "__main__":
    main()
