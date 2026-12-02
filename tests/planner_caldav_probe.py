"""Disposable read-only CalDAV feasibility probe; not a deployable service.
Run through planner_caldav_probe.sh. All accounts, credentials and data synthetic.
"""
import os,sys,pathlib,tempfile,hashlib,urllib.request,urllib.error,zipfile,io,threading,base64,secrets,hmac,types,datetime,collections
from contextlib import contextmanager
from email.utils import format_datetime
from wsgiref.simple_server import make_server,WSGIRequestHandler
sys.path.append(sys.argv[1]+"/lib/python3.13/site-packages")
# Never open an existing or production database from this executable probe.
if os.environ.get("FAMILIENGEWEBE_LOCAL_DEMO")!="1":
    raise RuntimeError("local synthetic probe only")
db=pathlib.Path(os.environ["FAMILIENGEWEBE_PLANNER_DB"])
if db.exists() or not db.is_absolute() or db.parent.stat().st_mode & 0o077:
    raise RuntimeError("fresh private database required")
os.environ["DJANGO_SETTINGS_MODULE"]="familiengewebe.planner.settings"
import django
django.setup()
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db import transaction,connections
from familiengewebe.planner.models import Household,Membership,Event
from familiengewebe.planner.calendar_core import expand
from familiengewebe.planner.ical_export import serialize_calendar
from icalendar import Calendar
with tempfile.TemporaryDirectory(prefix="family-dav-module-") as directory:
    raw=urllib.request.urlopen("https://files.pythonhosted.org/packages/7d/32/eb086f9bb5a7339296c57a9376728c701075aaafff20e3761e2f9c33f884/radicale-3.9.2-py3-none-any.whl",timeout=20).read(1048576)
    assert hashlib.sha256(raw).hexdigest()=="88a28c460af1f1c09745fefe1fb91aaf1b631499240eaaef5796a347b4c965ba"
    root=pathlib.Path(directory)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        z.extractall(root)
    sys.path.insert(0,directory)
    from radicale import config,auth,rights,storage,item
    from radicale.app import Application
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
    # Synthetic process-local credential store only; not a production credential implementation.
    principals={}
    credentials={}
    for m in (ma,mb,mc):
        login=f"device-{m.pk}"
        secret=secrets.token_urlsafe(32)
        principals[login]=m.pk
        credentials[login]=secret
    def member(login):
        pk=principals.get(login)
        return Membership.objects.filter(pk=pk,active=True,user__is_active=True).first() if pk is not None else None
    class Auth(auth.BaseAuth):
        def _login(self,login,password):
            expected=credentials.get(login)
            return login if expected and hmac.compare_digest(password,expected) and member(login) else ""
    class Rights(rights.BaseRights):
        def authorization(self,user,user_groups,path):
            if not member(user): return ""
            p=path.strip("/")
            if p=="" or p==user: return "R"
            if p==user+"/shared": return "r"
            return ""
    def stable_items(collection):
        login=collection.path.split("/")[0]
        m=member(login)
        if not m: return []
        rows=list(Event.objects.filter(owner__household=m.household,visibility="shared",removed=False).order_by("pk")[:1001])
        if len(rows)>1000: raise ValueError("projection cap")
        result=[]
        for row in rows:
            for occurrence in expand(row):
                if len(result)>=5000: raise ValueError("projection cap")
                # Existing export uses a changing DTSTAMP; normalize only this feasibility
                # projection to a stable persisted timestamp and content-derived ETag.
                cal=Calendar.from_ical(serialize_calendar([occurrence]))
                cal.subcomponents[0]["DTSTAMP"]=cal.subcomponents[0]["DTSTAMP"].__class__(row.created_at)
                text=cal.to_ical().decode("utf-8")
                href=hashlib.sha256(occurrence.id.encode()).hexdigest()+".ics"
                result.append(item.Item(collection=collection,href=href,text=text,last_modified=format_datetime(row.created_at.astimezone(datetime.timezone.utc),usegmt=True)))
        return sorted(result,key=lambda r:r.href)
    class Collection(storage.BaseCollection):
        def __init__(self,path):
            self._path=path
            self._items=None
        @property
        def path(self): return self._path
        def get_meta(self,key=None):
            m={"tag":"VCALENDAR","D:displayname":"Familienkalender","C:supported-calendar-component-set":"VEVENT"} if self.path.endswith("/shared") else {}
            return m if key is None else m.get(key)
        @property
        def last_modified(self):
            return "Thu, 01 Jan 1970 00:00:00 GMT"
        def get_all(self):
            if not self.tag: return iter(())
            if self._items is None: self._items=stable_items(self)
            return iter(self._items)
        def get_multi(self,hrefs):
            d={i.href:i for i in self.get_all()}
            return ((h,d.get(h)) for h in dict.fromkeys(hrefs))
        def sync(self,old_token=""):
            # Scope-bind a content token. No delta store; changed snapshots require
            # the RFC 6578 invalid-token/full-resync fallback.
            digest=hashlib.sha256((self.path+"\0"+self.etag).encode()).hexdigest()
            current="http://radicale.org/ns/sync/"+digest
            if old_token:
                if old_token!=current: raise ValueError("Invalid or expired sync token")
                return current,iter(())
            return current,(i.href for i in self.get_all())
        def upload(self,*args,**kwargs): raise PermissionError("read only")
        def delete(self,*args,**kwargs): raise PermissionError("read only")
        def set_meta(self,*args,**kwargs): raise PermissionError("read only")
    class Storage(storage.BaseStorage):
        @contextmanager
        def acquire_lock(self,mode,user="",*args,**kwargs):
            with transaction.atomic():
                yield
        def discover(self,path,depth="0",child_context_manager=None,user_groups=None):
            p=path.strip("/")
            parts=p.split("/") if p else []
            if not parts:
                yield Collection("")
                # No principal enumeration; current-user-principal discovery works
                # via explicit authenticated principal URI.
                return
            if not member(parts[0]): return
            if len(parts)==1:
                yield Collection(p)
                if depth!="0": yield Collection(p+"/shared")
            elif len(parts)==2 and parts[1]=="shared":
                col=Collection(p)
                yield col
                if depth!="0": yield from col.get_all()
            elif len(parts)==3 and parts[1]=="shared":
                col=Collection("/".join(parts[:2]))
                for h,i in col.get_multi([parts[2]]):
                    if i is not None: yield i
        def create_collection(self,href,items=None,props=None):
            # Virtual principals need no writes. No creation of other resources.
            p=href.strip("/")
            if member(p) and items is None and not props:
                return Collection(p),{},[]
            raise PermissionError("read only")
        def move(self,*args,**kwargs): raise PermissionError("read only")
        def verify(self): return True
    module=types.ModuleType("family_probe_backend")
    module.Auth=Auth;module.Rights=Rights;module.Storage=Storage
    sys.modules[module.__name__]=module
    cfg=config.load()
    cfg.update({"auth":{"type":module.__name__,"cache_logins":False,"delay":0},
                "rights":{"type":module.__name__},"storage":{"type":module.__name__},
                "web":{"type":"none"},"server":{"max_content_length":262144},
                "sharing":{"permit_create_token":False,"permit_create_map":"false"},
                "logging":{"mask_passwords":True}}, "synthetic feasibility")
    app=Application(cfg)
    class Quiet(WSGIRequestHandler):
        def log_message(self,*args): pass
    with make_server("127.0.0.1",0,app,handler_class=Quiet) as server:
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        base=f"http://127.0.0.1:{server.server_port}"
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
        la,lb,lc=(f"device-{m.pk}" for m in (ma,mb,mc))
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
            assert s in (200,304)
            multi=f'<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><D:getetag/><C:calendar-data/></D:prop><D:href>{href}</D:href></C:calendar-multiget>'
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
            assert old_token and href in hrefs,(old_token,hrefs,href)
            s,h,x=request("REPORT",p,la,sync_with(old_token),{"Depth":"1"})
            assert s==207 and parse_sync(x)==(old_token,[]),(s,parse_sync(x))
            s,h,x=request("REPORT",f"/{lb}/shared/",lb,sync_with(old_token),{"Depth":"1"})
            assert s==403 and b"valid-sync-token" in x
            print("PASS initial and unchanged sync token; foreign collection token denied",flush=True)
            assert Event.objects.count()==3
            # Keep one unchanged appointment, so the client never needs to
            # disable its intentional protection against an empty remote.
            anchor=Event.objects.create(owner=ma,title="Unchanged synthetic anchor",visibility="shared",start=d,end=d+datetime.timedelta(days=1))
            import subprocess,json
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
            assert new_token!=old_token and href in hrefs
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
            assert empty_token!=new_token and href not in hrefs
            print("PASS changed/removed resources invalidate token; full resync shows exact current set",flush=True)
            client_run("sync","family")
            files=local_events()
            assert len(files)==1 and "Unchanged synthetic anchor" in files[0]
            print("PASS independent vdirsyncer deletes stale local copy, no force-delete option",flush=True)
            s,h,x=request("GET",href,la);assert s==404
            mb.active=False;mb.save(update_fields=["active"])
            s,h,x=request("REPORT",f"/{lb}/shared/",lb,query,{"Depth":"1"});assert s in (401,403,404)
            old=credentials.pop(la)
            s,h,x=request("GET",p,la,secret=old);assert s in (401,403,404)
            print("PASS real Radicale DAV discovery/query/multiget/get, stable and changed ETags, live DB update/removal, private/other household isolation, writes denied, membership and synthetic credential revocation",flush=True)
        finally:
            server.shutdown();t.join(5)
    connections.close_all()
print("PASS disposable adapter and database cleaned")
