import subprocess,time,tempfile,pathlib,uuid,os
from tests.yuvomi_verify import IMAGE as image, verify_image
verify_image()
def run(*a,timeout=60,check=True):
 r=subprocess.run(['podman',*a],capture_output=True,text=True,timeout=timeout)
 if check and r.returncode: print('podman error:',r.stderr[-2000:],flush=True);raise SystemExit(r.returncode)
 return r
assert run('info','--format','{{.Host.Security.Rootless}}').stdout.strip()=='true'
assert not run('ps','-a','--filter','name=familiengewebe-probe-','--format','{{.Names}}').stdout.strip()
client="const assert=require('node:assert/strict');\nconst crypto=require('node:crypto');\nconst base='http://127.0.0.1:3000/api/v1';\nclass Client{\n constructor(){this.cookies=new Map();this.csrf='';this.token=null}\n async req(method,path,body,expected){\n  const headers={'Content-Type':'application/json'};\n  if(this.token) headers.Authorization='Bearer '+this.token;\n  else {headers.Cookie=[...this.cookies].map(([k,v])=>k+'='+v).join('; '); if(this.csrf)headers['X-CSRF-Token']=this.csrf}\n  const r=await fetch(base+path,{method,headers,body:body===undefined?undefined:JSON.stringify(body),redirect:'manual'});\n  for(const c of r.headers.getSetCookie()){const p=c.split(';')[0];const i=p.indexOf('=');this.cookies.set(p.slice(0,i),p.slice(i+1))}\n  if(this.cookies.has('csrf-token'))this.csrf=decodeURIComponent(this.cookies.get('csrf-token'));\n  if(r.headers.get('x-csrf-token'))this.csrf=r.headers.get('x-csrf-token');\n  let data;try{data=await r.json()}catch{data={}}\n  if(!this.token&&data.csrfToken)this.csrf=data.csrfToken;\n  if(!expected.includes(r.status))throw Error(method+' '+path+' got '+r.status+' expected '+expected+' reason '+String(data.reason||data.error||'').slice(0,200));\n  return data;\n }\n}\n"
extra=r"""
const fs=require('node:fs');
const password='synthetic-recovery-'+crypto.randomBytes(24).toString('hex');
async function login(username,pw){
 const c=new Client();
 await c.req('POST','/auth/login',{username,password:pw},[200]);
 await c.req('GET','/auth/me',undefined,[200]);return c;
}
async function raw(c,method,path,body,more={}){
 const headers={Cookie:[...c.cookies].map(([k,v])=>k+'='+v).join('; '),'X-CSRF-Token':c.csrf,...more};
 const r=await fetch(base+path,{method,headers,body,redirect:'manual'});
 return r;
}
async function verify(c){
 const tasks=await c.req('GET','/tasks',undefined,[200]);
 assert(JSON.stringify(tasks).includes('Recovery marker task'));
 const lists=await c.req('GET','/shopping',undefined,[200]);
 assert(JSON.stringify(lists).includes('Recovery marker shopping'));
 const events=await c.req('GET','/calendar?start=2026-12-01&end=2026-12-31',undefined,[200]);
 assert(JSON.stringify(events).includes('Recovery marker event'));
}
"""
setup=r"""
(async()=>{
 const c=new Client();
 await c.req('POST','/auth/setup',{username:'probe-admin',display_name:'Recovery Probe',password},[200,201]);
 const admin=await login('probe-admin',password);
 await admin.req('POST','/tasks',{title:'Recovery marker task',visibility:'all'},[201]);
 await admin.req('POST','/shopping',{name:'Recovery marker shopping'},[201]);
 await admin.req('POST','/calendar',{title:'Recovery marker event',start_datetime:'2026-12-05T10:00:00',end_datetime:'2026-12-05T11:00:00',visibility:'all'},[201]);
 await verify(admin);
 const key=await admin.req('GET','/backup/database-key',undefined,[200]);assert(typeof key.data.key==='string'&&key.data.key.length>0);
 const file=await raw(admin,'GET','/backup/database');assert.equal(file.status,200);
 const buf=Buffer.from(await file.arrayBuffer());assert(buf.length>4096);assert.notEqual(buf.subarray(0,16).toString(),'SQLite format 3\x00');
 fs.writeFileSync('/backups/synthetic.db',buf,{mode:0o600});
 fs.writeFileSync('/backups/synthetic-key',key.data.key,{mode:0o600});
 fs.writeFileSync('/backups/synthetic-login',password,{mode:0o600});
 console.log('PASS encrypted backup and three domain markers');
})().catch(e=>{console.error(e.message);process.exit(1)});
"""
restart=r"""
(async()=>{
 const admin=await login('probe-admin',fs.readFileSync('/backups/synthetic-login','utf8'));
 await verify(admin);
 console.log('PASS independent process restart persisted task/shopping/calendar');
})().catch(e=>{console.error(e.message);process.exit(1)});
"""
restore=r"""
(async()=>{
 const c=new Client();
 await c.req('POST','/auth/setup',{username:'new-admin',display_name:'Restore Target',password},[200,201]);
 const admin=await login('new-admin',password);
 const fresh=await admin.req('GET','/backup/database-key',undefined,[200]);
 const oldkey=fs.readFileSync('/backups/synthetic-key','utf8');
 assert.notEqual(fresh.data.key,oldkey);
 const data=fs.readFileSync('/backups/synthetic.db');
 const noKey=await raw(admin,'POST','/backup/restore',data,{'Content-Type':'application/octet-stream'});
 assert.equal(noKey.status,400);
 const pre=await admin.req('GET','/tasks',undefined,[200]);assert(!JSON.stringify(pre).includes('Recovery marker task'));
 const result=await raw(admin,'POST','/backup/restore',data,{'Content-Type':'application/octet-stream','X-Backup-Key':Buffer.from(oldkey,'utf8').toString('base64')});
 if(result.status!==200){const d=await result.json();throw Error('restore '+result.status+' '+String(d.reason||d.error).slice(0,200))}
 const restored=await login('probe-admin',fs.readFileSync('/backups/synthetic-login','utf8'));
 await verify(restored);
 const key=await restored.req('GET','/backup/database-key',undefined,[200]);assert.equal(key.data.key,fresh.data.key);
 console.log('PASS fresh installation cross-key restore, negative missing-key test, re-encryption and original login/domain markers');
})().catch(e=>{console.error(e.message);process.exit(1)});
"""
with tempfile.TemporaryDirectory(prefix='familiengewebe-recovery-') as tmp:
 root=pathlib.Path(tmp)
 for p in ['source','target','backup']: (root/p).mkdir(mode=0o700)
 def stage(data,js):
  name='familiengewebe-probe-'+uuid.uuid4().hex[:12]
  try:
   run('run','-d','--name',name,'--network','none','--cap-drop','all','--security-opt','no-new-privileges','--userns','keep-id','--user',f'{os.getuid()}:{os.getgid()}','--read-only','--read-only-tmpfs=false','--tmpfs','/tmp:rw,mode=1777','--mount',f'type=bind,source={root/data},destination=/data','--mount',f'type=bind,source={root/"backup"},destination=/backups','--env','NODE_ENV=production','--env','DB_PATH=/data/yuvomi.db','--entrypoint','node',image,'server/index.js')
   for _ in range(45):
    r=run('exec',name,'node','-e',"fetch('http://127.0.0.1:3000/health').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))",timeout=8,check=False)
    if r.returncode==0:break
    time.sleep(1)
   else:raise RuntimeError('health not ready')
   r=run('exec',name,'node','-e',client+extra+js,timeout=100,check=False)
   print(r.stdout,flush=True)
   if r.returncode:print('probe failure:',r.stderr[-1800:],flush=True);raise SystemExit(r.returncode)
  finally:
   if run('container','exists',name,check=False).returncode==0:
    r=run('rm','-f',name,check=False);print('container removal rc',r.returncode,flush=True)
    if r.returncode: raise RuntimeError('Probe container cleanup failed')
 stage('source',setup)
 stage('source',restart)
 stage('target',restore)
print('temporary recovery directories removed',flush=True)
