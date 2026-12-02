import subprocess,uuid,time,json
from familiengewebe.yuvomi_client import FamilyPlanner, FamilyUnavailable, MemberAccess
from tests.yuvomi_verify import IMAGE, verify_image
import secrets, http.cookiejar
verify_image()
name='familiengewebe-probe-'+uuid.uuid4().hex[:12]
net=name+'-net'
image=IMAGE
def run(*a,check=True,timeout=45):
 r=subprocess.run(['podman',*a],capture_output=True,text=True,timeout=timeout)
 if check and r.returncode: print('podman error:',r.stderr[-2000:],flush=True);raise SystemExit(r.returncode)
 return r
assert run('info','--format','{{.Host.Security.Rootless}}').stdout.strip()=='true'
assert not run('ps','-a','--filter','name=familiengewebe-probe-','--format','{{.Names}}').stdout.strip()
try:
 run('network','create','--internal',net)
 info=json.loads(run('network','inspect',net).stdout)[0]
 assert info['internal'] is True
 run('run','-d','--name',name,'--network',net,'--publish','127.0.0.1::3000','--cap-drop','all','--security-opt','no-new-privileges','--user','1000:1000','--read-only','--read-only-tmpfs=false','--mount','type=tmpfs,destination=/data,tmpfs-mode=1777','--mount','type=tmpfs,destination=/backups,tmpfs-mode=1777','--tmpfs','/tmp:rw,mode=1777','--env','NODE_ENV=production','--env','DB_PATH=/data/yuvomi.db','--entrypoint','node',image,'server/index.js')
 port=run('port',name,'3000/tcp').stdout.strip()
 assert port.startswith('127.0.0.1:'),port
 routes=run('exec',name,'node','-e',"console.log(require('node:fs').readFileSync('/proc/net/route','utf8'))").stdout
 assert not any(l.split()[1]=='00000000' for l in routes.splitlines()[1:] if len(l.split())>1),routes
 print('isolated internal network and loopback publish PASS',port,flush=True)
 import urllib.request
 for _ in range(25):
  try:
   with urllib.request.urlopen('http://'+port+'/health',timeout=2) as res:
    assert res.status==200
   break
  except Exception:time.sleep(1)
 else:raise RuntimeError('loopback health unavailable')
 print('host loopback health PASS',flush=True)

 origin='http://'+port
 class Session:
  def __init__(self):
   self.jar=http.cookiejar.CookieJar()
   self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(self.jar))
   self.csrf=''
  def call(self,method,path,body=None):
   headers={'Content-Type':'application/json','Accept':'application/json'}
   if self.csrf:headers['X-CSRF-Token']=self.csrf
   req=urllib.request.Request(origin+'/api/v1'+path,data=None if body is None else json.dumps(body).encode(),headers=headers,method=method)
   try:
    with self.opener.open(req,timeout=10) as response:
     result=json.load(response)
     self.csrf=response.headers.get('X-CSRF-Token') or result.get('csrfToken') or next((c.value for c in self.jar if c.name=='csrf-token'),self.csrf)
     return result
   except urllib.error.HTTPError as error:
    error.close()
    raise RuntimeError(f'{method} {path}: HTTP {error.code}') from None
 admin=Session()
 a=Session()
 b=Session()
 pa,pb,pc=[secrets.token_urlsafe(24) for _ in range(3)]
 admin.call('POST','/auth/setup',{'username':'probe-admin','display_name':'Probe Admin','password':pc,'timezone':'Europe/Berlin'})
 admin.call('POST','/auth/login',{'username':'probe-admin','password':pc})
 admin.call('GET','/auth/me')
 for username,pw in [('probe-a',pa),('probe-b',pb)]:
  admin.call('POST','/auth/users',{'username':username,'display_name':username,'password':pw})
 aid=a.call('POST','/auth/login',{'username':'probe-a','password':pa})['user']['id']
 bid=b.call('POST','/auth/login',{'username':'probe-b','password':pb})['user']['id']
 a.call('GET','/auth/me')
 b.call('GET','/auth/me')
 li=a.call('POST','/shopping',{'name':'Shared probe list'})['data']['id']
 for title,visibility,day in [('Shared future','all','2027-01-05'),('Private future','private','2027-01-05'),('Outside range','all','2027-02-05')]:
  a.call('POST','/calendar',{'title':title,'visibility':visibility,'start_datetime':day+'T10:00:00','end_datetime':day+'T11:00:00'})
 a.call('POST','/tasks',{'title':'Private task marker','visibility':'private'})
 ca=admin.call('POST','/auth/api-tokens',{'name':'Probe A','subject_user_id':aid,'scopes':['calendar:read','tasks:write','shopping:write']})
 cb=admin.call('POST','/auth/api-tokens',{'name':'Probe B','subject_user_id':bid,'scopes':['calendar:read','tasks:read','shopping:read']})
 mapping={'ha-a':MemberAccess(ca['token'],li),'ha-b':MemberAccess(cb['token'],li)}
 client=FamilyPlanner(origin,mapping.get,local_test=True)
 for who in ['ha-a','ha-b']:
  rows=client.calendar(who,'2027-01-01','2027-01-10')['items']
  assert [r['title'] for r in rows]==['Shared future'],rows
 print('PASS actual upstream explicit nondefault date range and shared-only projection',flush=True)
 task=client.add_task('ha-a','Adapter shared task','2027-01-06')
 assert task['title']=='Adapter shared task' and task['due_date']=='2027-01-06'
 for who in ['ha-a','ha-b']:
  rows=client.tasks(who)['items']
  assert 'Adapter shared task' in [r['title'] for r in rows]
  assert 'Private task marker' not in [r['title'] for r in rows]
 item=client.add_shopping('ha-a','Adapter milk','2')
 assert item['name']=='Adapter milk'
 assert 'Adapter milk' in [r['name'] for r in client.shopping('ha-b')['items']]
 for who in ['ha-b','unknown']:
  try:client.add_task(who,'Forbidden marker')
  except FamilyUnavailable:pass
  else:raise AssertionError('write was allowed')
 assert 'Forbidden marker' not in [r['title'] for r in client.tasks('ha-a')['items']]
 admin.call('DELETE','/auth/api-tokens/'+str(ca['data']['id']))
 try:client.tasks('ha-a')
 except FamilyUnavailable:pass
 else:raise AssertionError('revoked credential worked')
 print('PASS actual adapter shared tasks, shopping, member boundaries and revoked access',flush=True)

finally:
 if run('container','exists',name,check=False).returncode==0:
  assert run('rm','-f',name).returncode==0
  print('container removed',flush=True)
 if run('network','exists',net,check=False).returncode==0:
  assert run('network','rm',net).returncode==0
  print('network removed',flush=True)
