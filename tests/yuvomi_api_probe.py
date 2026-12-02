import subprocess,json,time,uuid
from tests.yuvomi_verify import IMAGE as image, verify_image
verify_image()
name='familiengewebe-probe-'+uuid.uuid4().hex[:12]
def run(*a,timeout=60,check=True):
 r=subprocess.run(['podman',*a],capture_output=True,text=True,timeout=timeout,check=False)
 if check and r.returncode: print('podman error:',r.stderr[-3000:],flush=True);raise SystemExit(r.returncode)
 return r
assert not run('ps','-a','--filter','name=familiengewebe-probe-','--format','{{.Names}}').stdout.strip(), 'prior probe container exists'
assert run('info','--format','{{.Host.Security.Rootless}}').stdout.strip()=='true'
run('image','exists',image)
started=False
try:
 r=run('run','-d','--name',name,'--network','none','--cap-drop','all','--security-opt','no-new-privileges','--user','1000:1000','--read-only','--mount','type=tmpfs,destination=/data,tmpfs-mode=1777','--mount','type=tmpfs,destination=/backups,tmpfs-mode=1777','--read-only-tmpfs=false','--tmpfs','/tmp:rw,mode=1777','--env','NODE_ENV=production','--env','DB_PATH=/data/yuvomi.db','--entrypoint','node',image,'server/index.js')
 started=True
 print('isolated container started',flush=True)
 for _ in range(60):
  r=run('exec',name,'node','-e',"fetch('http://127.0.0.1:3000/health').then(r=>{if(!r.ok)process.exit(1);return r.json()}).then(x=>console.log(JSON.stringify(x))).catch(()=>process.exit(1))",timeout=8,check=False)
  if r.returncode==0: break
  time.sleep(1)
 else:
  print(run('logs','--tail','30',name,check=False).stdout[-3000:],flush=True)
  raise RuntimeError('health not ready')
 print('health PASS',r.stdout[:500],flush=True)
 js=r"""
const assert=require('node:assert/strict');
const crypto=require('node:crypto');
const base='http://127.0.0.1:3000/api/v1';
class Client{
 constructor(){this.cookies=new Map();this.csrf='';this.token=null}
 async req(method,path,body,expected){
  const headers={'Content-Type':'application/json'};
  if(this.token) headers.Authorization='Bearer '+this.token;
  else {headers.Cookie=[...this.cookies].map(([k,v])=>k+'='+v).join('; '); if(this.csrf)headers['X-CSRF-Token']=this.csrf}
  const r=await fetch(base+path,{method,headers,body:body===undefined?undefined:JSON.stringify(body),redirect:'manual'});
  for(const c of r.headers.getSetCookie()){const p=c.split(';')[0];const i=p.indexOf('=');this.cookies.set(p.slice(0,i),p.slice(i+1))}
  if(this.cookies.has('csrf-token'))this.csrf=decodeURIComponent(this.cookies.get('csrf-token'));
  if(r.headers.get('x-csrf-token'))this.csrf=r.headers.get('x-csrf-token');
  let data;try{data=await r.json()}catch{data={}}
  if(!this.token&&data.csrfToken)this.csrf=data.csrfToken;
  if(!expected.includes(r.status))throw Error(method+' '+path+' got '+r.status+' expected '+expected+' reason '+String(data.reason||data.error||'').slice(0,200));
  return data;
 }
}
(async()=>{
 const admin=new Client(); const a=new Client(),b=new Client();
 const pw=()=>crypto.randomBytes(24).toString('hex');
 const pa=pw(),pb=pw(),pd=pw();
 await admin.req('POST','/auth/setup',{username:'probe-admin',display_name:'Probe Admin',password:pd,timezone:'Europe/Berlin'},[200,201]);
 await admin.req('POST','/auth/login',{username:'probe-admin',password:pd},[200]);
 await admin.req('GET','/auth/me',undefined,[200]);
 await admin.req('POST','/auth/users',{username:'probe-a',display_name:'Probe A',password:pa},[200,201]);
 await admin.req('POST','/auth/users',{username:'probe-b',display_name:'Probe B',password:pb},[200,201]);
 const ua=await a.req('POST','/auth/login',{username:'probe-a',password:pa},[200]);
 const ub=await b.req('POST','/auth/login',{username:'probe-b',password:pb},[200]);
 const aid=ua.user?.id, bid=ub.user?.id; assert(Number.isInteger(aid)&&Number.isInteger(bid)&&aid!==bid);
 console.log('PASS synthetic accounts and separate sessions');
 const ta=await admin.req('POST','/auth/api-tokens',{name:'Probe A limited',subject_user_id:aid,scopes:['tasks:write','calendar:write','shopping:write']},[201]);
 const tb=await admin.req('POST','/auth/api-tokens',{name:'Probe B limited',subject_user_id:bid,scopes:['tasks:read','calendar:read','shopping:read']},[201]);
 const ca=new Client(),cb=new Client(); ca.token=ta.token; cb.token=tb.token; assert(ca.token&&cb.token);
 console.log('PASS user-bound scoped credentials');
 const privateTask=await ca.req('POST','/tasks',{title:'Probe private A',visibility:'private'},[201]);
 const sharedTask=await ca.req('POST','/tasks',{title:'Probe shared',visibility:'all'},[201]);
 const pid=privateTask.data.id, sid=sharedTask.data.id;
 const listA=await ca.req('GET','/tasks',undefined,[200]);
 const listB=await cb.req('GET','/tasks',undefined,[200]);
 assert(JSON.stringify(listA).includes('Probe private A'));
 assert(!JSON.stringify(listB).includes('Probe private A'));assert(JSON.stringify(listB).includes('Probe shared'));
 await cb.req('GET','/tasks/'+pid,undefined,[403,404]);
 await b.req('GET','/tasks/'+pid,undefined,[403,404]);
 await b.req('PATCH','/tasks/'+pid+'/status',{status:'done'},[403,404]);
 await cb.req('POST','/tasks',{title:'No write'},[403]);
 await ca.req('PATCH','/tasks/'+sid+'/status',{status:'done'},[200]);
 console.log('PASS task visibility and read-only deny, shared mutation');
 for(const path of ['/auth/users','/auth/api-tokens','/health','/budget','/documents','/search?q=Probe','/dashboard']){
  await ca.req('GET',path,undefined,[403,404]);
 }
 await ca.req('POST','/auth/api-tokens',{name:'escalation'},[403]);
 console.log('PASS unrelated modules and credential escalation denied');
 const sl=await ca.req('POST','/shopping',{name:'Probe list'},[201]);
 const li=sl.data.id;
 const si=await ca.req('POST','/shopping/'+li+'/items',{name:'Probe milk'},[201]);
 assert(si.data.id);
 const il=await cb.req('GET','/shopping/'+li+'/items',undefined,[200]);
 assert(JSON.stringify(il).includes('Probe milk'));
 console.log('PASS shared shopping');
 const ev=await ca.req('POST','/calendar',{title:'Probe shared event',start_datetime:'2026-12-05T10:00:00',end_datetime:'2026-12-05T11:00:00',visibility:'all'},[201]);
 assert(ev.data.id);
 const evp=await ca.req('POST','/calendar',{title:'Probe private event A',start_datetime:'2026-12-05T12:00:00',end_datetime:'2026-12-05T13:00:00',visibility:'private'},[201]);
 assert(evp.data.id);
 const q='/calendar?start=2026-12-01&end=2026-12-31';
 const ea=await ca.req('GET',q,undefined,[200]);const eb=await cb.req('GET',q,undefined,[200]);
 assert(JSON.stringify(ea).includes('Probe private event A'));assert(!JSON.stringify(eb).includes('Probe private event A'));assert(JSON.stringify(eb).includes('Probe shared event'));
 console.log('PASS calendar visibility');
 await admin.req('DELETE','/auth/api-tokens/'+ta.data.id,undefined,[200,204]);
 await ca.req('GET','/tasks',undefined,[401,403]);
 console.log('PASS token revocation');
})().catch(e=>{console.error(e.message);process.exit(1)});
"""
 r=run('exec',name,'node','-e',js,timeout=100,check=False)
 print(r.stdout,flush=True)
 if r.returncode:
  print('probe failure:',r.stderr[-1800:],flush=True);raise SystemExit(r.returncode)
finally:
 if run('container','exists',name,check=False).returncode==0:
  r=run('rm','-f',name,timeout=30,check=False)
  print('container removal rc',r.returncode,flush=True)
  if r.returncode: raise RuntimeError('Probe container cleanup failed')
