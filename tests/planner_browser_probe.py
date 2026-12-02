"""Real Chrome regression; synthetic loopback only. Run with --with-import on import-capable revisions."""
import os,sys,subprocess,tempfile,select,secrets,time,shutil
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
        from familiengewebe.planner.models import Household,Membership
        call_command("migrate",verbosity=0)
        phrase=secrets.token_urlsafe(24)
        h=Household.objects.create(name="Synthetic Browser Household")
        for name in ("browser-a","browser-b"):
            user=get_user_model().objects.create_user(username=name,password=phrase)
            Membership.objects.create(user=user,household=h)
        connections.close_all()
        fixture=root/"calendar.ics"
        fixture.write_bytes(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Synthetic Probe//EN\r\nBEGIN:VEVENT\r\nUID:browser-probe@example.invalid\r\nSUMMARY:Browser synthetic import\r\nDTSTAMP:20261202T100000Z\r\nDTSTART;VALUE=DATE:20270102\r\nDTEND;VALUE=DATE:20270103\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        script=Path(__file__).with_name("planner_browser_probe.mjs")
        app=subprocess.Popen([sys.executable,"-m","tests.planner_http_probe","--serve"],stdout=subprocess.PIPE,text=True)
        chrome=None
        try:
            assert select.select([app.stdout],[],[],20)[0], "HTTP startup timeout"
            port=int(app.stdout.readline().strip())
            profile=root/"profile"
            with (root/"chrome.log").open("w+") as log:
                chrome=subprocess.Popen([shutil.which("google-chrome") or shutil.which("chromium"),"--headless","--no-first-run","--no-default-browser-check","--disable-background-networking","--remote-debugging-address=127.0.0.1","--remote-debugging-port=0",f"--user-data-dir={profile}","about:blank"],stdout=log,stderr=log)
                marker=profile/"DevToolsActivePort"
                for _ in range(150):
                    if marker.exists(): break
                    if chrome.poll() is not None: raise RuntimeError("Chrome exited")
                    time.sleep(.1)
                assert marker.exists()
                debug=marker.read_text().splitlines()[0]
                print("Browser version:",subprocess.check_output([shutil.which("google-chrome") or shutil.which("chromium"),"--version"],text=True).strip(),flush=True)
                result=subprocess.run(["node",str(script),debug,f"http://127.0.0.1:{port}",f"/h/{h.pk}/",str(fixture),phrase,"--with-import" if "--with-import" in sys.argv[1:] else ""],timeout=100)
                assert result.returncode==0
        finally:
            for proc in (chrome,app):
                if proc and proc.poll() is None:
                    proc.terminate()
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired: proc.kill();proc.wait()
            app.stdout.close()
    print("PASS disposable browser profile and synthetic DB removed")


if __name__ == "__main__":
    main()
