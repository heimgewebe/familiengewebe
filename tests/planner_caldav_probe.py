"""Disposable real-client probe of the production WSGI CalDAV adapter.
Run through planner_caldav_probe.sh. All accounts, credentials and data synthetic.
"""
import os
import sys
import pathlib
import tempfile
import hashlib
import urllib.request
import urllib.error
import zipfile
import io
import threading
import base64
import datetime
from wsgiref.simple_server import make_server,WSGIRequestHandler
sys.path.append(sys.argv[1]+"/lib/python3.13/site-packages")
# Never open an existing or production database from this executable probe.
pg_probe = os.environ.get("FAMILIENGEWEBE_CALDAV_PROBE_PG") == "1"
if pg_probe:
    socket_dir = pathlib.Path(os.environ["PGHOST"])
    if (os.environ.get("PGDATABASE") != "family_caldav_probe"
            or not socket_dir.is_absolute() or socket_dir.name != "socket"
            or not socket_dir.parent.name.startswith("familiengewebe-pg-")
            or socket_dir.parent.stat().st_mode & 0o077
            or os.environ.get("FAMILIENGEWEBE_LOCAL_DEMO") == "1"):
        raise RuntimeError("fresh private PostgreSQL probe cluster required")
else:
    if os.environ.get("FAMILIENGEWEBE_LOCAL_DEMO")!="1":
        raise RuntimeError("local synthetic probe only")
    db=pathlib.Path(os.environ["FAMILIENGEWEBE_PLANNER_DB"])
    if db.exists() or not db.is_absolute() or db.parent.stat().st_mode & 0o077:
        raise RuntimeError("fresh private database required")
os.environ["DJANGO_SETTINGS_MODULE"]="familiengewebe.planner.settings"
import django
django.setup()
from django.db import connection
if pg_probe:
    if connection.vendor != "postgresql":
        raise RuntimeError("expected PostgreSQL")
    with connection.cursor() as cursor:
        cursor.execute("SHOW listen_addresses")
        assert cursor.fetchone()[0] == ""
        cursor.execute("SHOW data_directory")
        assert pathlib.Path(cursor.fetchone()[0]).resolve() == (socket_dir.parent/"data").resolve()
    assert not connection.introspection.table_names(), "nonempty database"
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db import connections
from familiengewebe.planner.models import Household,Membership,Event,CalendarDevice
from familiengewebe.planner.calendar_devices import issue_device, revoke_device
with tempfile.TemporaryDirectory(prefix="family-dav-module-") as directory:
    raw=urllib.request.urlopen("https://files.pythonhosted.org/packages/7d/32/eb086f9bb5a7339296c57a9376728c701075aaafff20e3761e2f9c33f884/radicale-3.9.2-py3-none-any.whl",timeout=20).read(1048576)
    assert hashlib.sha256(raw).hexdigest()=="88a28c460af1f1c09745fefe1fb91aaf1b631499240eaaef5796a347b4c965ba"
    root=pathlib.Path(directory)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        z.extractall(root)
    sys.path.insert(0,directory)
    from radicale import config
    call_command("migrate",verbosity=0)
    U=get_user_model()
    a,b,c=[U.objects.create_user(username=n) for n in ("synthetic-a","synthetic-b","synthetic-c")]
    h1=Household.objects.create(name="Synthetic family")
    h2=Household.objects.create(name="Synthetic other")
    ma=Membership.objects.create(user=a,household=h1)
    mb=Membership.objects.create(user=b,household=h1)
    mc=Membership.objects.create(user=c,household=h2)
    d=datetime.date(2027,1,2)
    common=Event.objects.create(owner=ma,title="Shared synthetic appointment",visibility="shared",start=d,end=d+datetime.timedelta(days=1))
    private=Event.objects.create(owner=ma,title="Never expose synthetic private",visibility="private",start=d,end=d+datetime.timedelta(days=1))
    other=Event.objects.create(owner=mc,title="Other household synthetic",visibility="shared",start=d,end=d+datetime.timedelta(days=1))
    # Synthetic enrollment, real persisted credential digests.
    credentials={}
    logins=[]
    for m in (ma,mb,mc):
        login,secret=issue_device(m.user,m.pk,"Synthetic test device")
        logins.append(login)
        credentials[login]=secret
        assert CalendarDevice.objects.get(pk=login[7:]).secret_digest!=secret
    sibling, sibling_secret=issue_device(a,ma.pk,"Synthetic second device")
    credentials[sibling]=sibling_secret
    from familiengewebe.planner.caldav import Storage
    from familiengewebe.planner.wsgi import application
    if pg_probe:
        # Force a committed writer between two reads in one storage transaction.
        # The next transaction must observe the update; the first must not.
        errors=[]
        def update_from_other_connection():
            try:
                Event.objects.filter(pk=common.pk).update(title="Concurrent synthetic change")
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                connections.close_all()
        snapshot_storage=Storage(config.load())
        with snapshot_storage.acquire_lock("r"):
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_isolation")
                assert cursor.fetchone()[0]=="repeatable read"
                cursor.execute("SHOW transaction_read_only")
                assert cursor.fetchone()[0]=="on"
            before=Event.objects.get(pk=common.pk).title
            worker=threading.Thread(target=update_from_other_connection,daemon=True)
            worker.start();worker.join(10)
            assert not worker.is_alive() and not errors
            assert Event.objects.get(pk=common.pk).title==before
        assert Event.objects.get(pk=common.pk).title=="Concurrent synthetic change"
        Event.objects.filter(pk=common.pk).update(title=before)
        print("PASS real PostgreSQL read-only repeatable snapshot across committed concurrent update",flush=True)
    def app(environ, start_response):
        # The private probe models the already-verified HTTPS termination.
        # The compose test exercises the actual proxy and Gunicorn socket.
        if pg_probe:
            environ["wsgi.url_scheme"] = "https"
        return application(environ, start_response)
    class Quiet(WSGIRequestHandler):
        def log_message(self,*args): pass
    with make_server("127.0.0.1",0,app,handler_class=Quiet) as server:
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        base=f"http://127.0.0.1:{server.server_port}/dav"
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def request(method,path,login=None,body=None,headers=None,secret=None):
            h=dict(headers or {})
            if login:
                value=credentials.get(login,"") if secret is None else secret
                h["Authorization"]="Basic "+base64.b64encode((login+":"+value).encode()).decode()
            if isinstance(body,str): body=body.encode()
            if body is not None: h.setdefault("Content-Type","application/xml")
            req=urllib.request.Request(base+path,data=body,headers=h,method=method)
            try: response=opener.open(req,timeout=10)
            except urllib.error.HTTPError as ex: response=ex
            with response:
                return response.status,response.headers,response.read(1048576)
        la,lb,lc=logins
        p=f"/{la}/shared/"
        propfind='<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:current-user-principal/><D:resourcetype/><C:calendar-home-set/><D:getetag/></D:prop></D:propfind>'
        query='<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter></C:filter></C:calendar-query>'
        try:
            s,h,x=request("PROPFIND","/",la,propfind,{"Depth":"0"}); print("principal root",s,flush=True);assert s==207 and f"/{la}/".encode() in x
            s,h,x=request("PROPFIND",f"/{la}/",la,propfind,{"Depth":"1"}); print("principal collection",s,flush=True);assert s==207 and p.encode() in x
            s,h,x=request("REPORT",p,la,query,{"Depth":"1"});print("calendar-query",s,flush=True);assert s==207 and b"Shared synthetic appointment" in x and b"Never expose" not in x and b"Other household" not in x
            href=p+hashlib.sha256(str(common.pk).encode()).hexdigest()+".ics"
            s,h,x=request("GET",href,la);assert s==200 and b"Shared synthetic appointment" in x
            etag=h["ETag"]; assert etag
            s,h,x=request("GET",href,la);assert s==200 and h["ETag"]==etag
            s,h,x=request("GET",href,la,headers={"If-None-Match":etag});print("conditional GET",s,flush=True)
            assert s == 304 and not x
            s,h,x=request("GET",href,la,headers={"X-Script-Name":"/wrong","X-Remote-User":lb})
            assert s==200 and b"Shared synthetic appointment" in x
            s,h,x=request("GET",href,None,headers={"X-Remote-User":la})
            assert s in (401,403,404) and b"Shared synthetic appointment" not in x
            multi=f'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><D:href>/dav{href}</D:href></C:calendar-multiget>'
            s,h,x=request("REPORT",p,la,multi,{"Depth":"1"});assert s==207 and b"Shared synthetic appointment" in x
            for login,path in [(None,p),(lb,p),(lc,p)]:
                s,h,x=request("GET",path,login);assert s in (401,403,404) and b"Shared synthetic appointment" not in x
            s,h,x=request("REPORT",f"/{lb}/shared/",lb,query,{"Depth":"1"});assert s==207 and b"Shared synthetic appointment" in x and b"Never expose" not in x
            s,h,x=request("REPORT",f"/{lc}/shared/",lc,query,{"Depth":"1"});assert s==207 and b"Other household synthetic" in x and b"Shared synthetic appointment" not in x
            for method,path,body,headers in [
                ("PUT",href,"bad",{"Content-Type":"text/calendar"}),("DELETE",href,None,{}),
                ("MKCALENDAR",f"/{la}/new/",None,{}),("PROPPATCH",p,'<D:propertyupdate xmlns:D="DAV:"/>',{}),
                ("MOVE",href,None,{"Destination":base+p+"moved.ics"})]:
                s,h,x=request(method,path,la,body,headers);print("denied",method,s,flush=True);assert s in (401,403,404,405)
            import xml.etree.ElementTree as ET
            sync='<D:sync-collection xmlns:D="DAV:"><D:sync-token/><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>'
            def parse_sync(body):
                tree=ET.fromstring(body)
                return tree.findtext("{DAV:}sync-token"),[e.text for e in tree.findall(".//{DAV:}response/{DAV:}href")]
            def sync_with(token):
                return sync.replace("<D:sync-token/>","<D:sync-token>"+token+"</D:sync-token>")
            s,h,x=request("REPORT",p,la,sync,{"Depth":"1"})
            assert s==207
            old_token,hrefs=parse_sync(x)
            assert old_token and ('/dav'+href) in hrefs,(old_token,hrefs,href)
            s,h,x=request("REPORT",p,la,sync_with(old_token),{"Depth":"1"})
            assert s==207 and parse_sync(x)==(old_token,[]),(s,parse_sync(x))
            s,h,x=request("REPORT",f"/{lb}/shared/",lb,sync_with(old_token),{"Depth":"1"})
            assert s==403 and b"valid-sync-token" in x
            print("PASS initial and unchanged sync token; foreign collection token denied",flush=True)
            assert Event.objects.count()==3
            # Keep one unchanged appointment, so the client never needs to
            # disable its intentional protection against an empty remote.
            anchor=Event.objects.create(owner=ma,title="Unchanged synthetic anchor",visibility="shared",start=d,end=d+datetime.timedelta(days=1))
            import subprocess
            import json
            client_root=root/"client"
            client_root.mkdir(mode=0o700)
            local=client_root/"calendar"
            local.mkdir(mode=0o700)
            (local/"shared").mkdir(mode=0o700)
            config_path=client_root/"config"
            config_path.write_text("[general]\nstatus_path = "+json.dumps(str(client_root/"status"))+"\n"
                "[pair family]\na = \"remote\"\nb = \"local\"\ncollections = [\"from a\"]\n"
                "[storage remote]\ntype = \"caldav\"\nurl = "+json.dumps(base+"/")+"\nusername = "+json.dumps(la)+"\npassword = "+json.dumps(credentials[la])+"\nread_only = true\n"
                "[storage local]\ntype = \"filesystem\"\npath = "+json.dumps(str(local))+"\nfileext = \".ics\"\n")
            config_path.chmod(0o600)
            client=str(pathlib.Path(sys.argv[2])/"bin"/"vdirsyncer")
            def client_run(*args):
                proc=subprocess.run([client,"-c",str(config_path),*args],capture_output=True,text=True,timeout=30,input="")
                if proc.returncode:
                    print("client failure",proc.returncode,(proc.stderr+proc.stdout)[-2000:].replace(credentials[la],"[redacted]"),flush=True)
                    raise RuntimeError("vdirsyncer failed")
            def local_events():
                return [p.read_text() for p in local.rglob("*.ics")]
            client_run("discover","family")
            client_run("sync","family")
            files=local_events()
            assert len(files)==2 and any("Shared synthetic appointment" in v for v in files)
            assert all("Never expose" not in v and "Other household" not in v for v in files)
            print("PASS independent vdirsyncer initial discovery and two-event sync",flush=True)
            common.title="Shared updated";common.revision+=1;common.save(update_fields=["title","revision"])
            s,h,x=request("GET",href,la);assert s==200 and b"Shared updated" in x and h["ETag"]!=etag
            s,h,x=request("REPORT",p,la,sync_with(old_token),{"Depth":"1"})
            assert s==403 and b"valid-sync-token" in x,(s,x[:160])
            s,h,x=request("REPORT",p,la,sync,{"Depth":"1"})
            assert s==207
            new_token,hrefs=parse_sync(x)
            assert new_token!=old_token and ('/dav'+href) in hrefs
            client_run("sync","family")
            files=local_events()
            assert len(files)==2 and any("Shared updated" in v for v in files) and all("Shared synthetic appointment" not in v for v in files)
            print("PASS independent vdirsyncer sees database edit",flush=True)
            common.removed=True;common.save(update_fields=["removed"])
            s,h,x=request("REPORT",p,la,sync_with(new_token),{"Depth":"1"})
            assert s==403 and b"valid-sync-token" in x
            s,h,x=request("REPORT",p,la,sync,{"Depth":"1"})
            assert s==207
            empty_token,hrefs=parse_sync(x)
            assert empty_token!=new_token and ('/dav'+href) not in hrefs
            print("PASS changed/removed resources invalidate token; full resync shows exact current set",flush=True)
            client_run("sync","family")
            files=local_events()
            assert len(files)==1 and "Unchanged synthetic anchor" in files[0]
            print("PASS independent vdirsyncer deletes stale local copy, no force-delete option",flush=True)
            s,h,x=request("GET",href,la);assert s==404
            from familiengewebe.planner.calendar_core import HOUSEHOLD_ZONE,expand,projection_window
            today=datetime.datetime.now(HOUSEHOLD_ZONE).date()
            began=today-datetime.timedelta(days=3653)
            endless=Event.objects.create(owner=ma,title="Endless synthetic series",visibility="shared",start=began,
                end=began+datetime.timedelta(days=1),frequency="weekly",repeat_count=None)
            window=projection_window(endless,today)
            expected=list(expand(endless,*window))
            assert 105<=len(expected)<=115 and expected[0].start<today-datetime.timedelta(days=350)
            assert expected[-1].start>today+datetime.timedelta(days=350)
            client_run("sync","family")
            files=local_events()
            assert len(files)==1+len(expected) and not any("RRULE" in v for v in files)
            endless.cancelled_dates=[expected[-1].occurrence_date];endless.revision+=1
            endless.save(update_fields=["cancelled_dates","revision"])
            client_run("sync","family")
            assert len(local_events())==len(expected)
            endless.removed=True;endless.save(update_fields=["removed"])
            client_run("sync","family")
            assert len(local_events())==1
            print("PASS independent vdirsyncer mirrors a bounded window of an endless series",flush=True)
            mb.active=False;mb.save(update_fields=["active"])
            s,h,x=request("REPORT",f"/{lb}/shared/",lb,query,{"Depth":"1"});assert s in (401,403,404)
            old=credentials[la]
            revoke_device(a,la)
            s,h,x=request("GET",p,la,secret=old);assert s in (401,403,404)
            s,h,x=request("REPORT",f"/{sibling}/shared/",sibling,query,{"Depth":"1"});assert s==207 and b"Unchanged synthetic anchor" in x
            a.is_active=False;a.save(update_fields=["is_active"])
            s,h,x=request("GET",f"/{sibling}/shared/",sibling);assert s in (401,403,404)
            print("PASS database-backed device revocation, unaffected sibling and inactive user denial",flush=True)
            a.is_active=True;a.save(update_fields=["is_active"])
            anchor.removed=True;anchor.save(update_fields=["removed"])
            s,h,x=request("REPORT",f"/{sibling}/shared/",sibling,sync,{"Depth":"1"})
            assert s==207 and parse_sync(x)[1]==[], (s,x[:160])
            print("PASS truly empty shared collection is valid; no synthetic anchor required",flush=True)
            print("PASS real Radicale DAV discovery/query/multiget/get, stable and changed ETags, live DB update/removal, private/other household isolation, writes denied, membership and persisted credential revocation",flush=True)
        finally:
            server.shutdown();t.join(5)
    connections.close_all()
print("PASS disposable adapter and database cleaned")
