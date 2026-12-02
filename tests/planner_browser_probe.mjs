import assert from "node:assert/strict";
const [debug,base,home,file,phrase,mode]=process.argv.slice(2);
const pages=await (await fetch("http://127.0.0.1:"+debug+"/json/list")).json();
const ws=new WebSocket(pages.find(p=>p.type==="page").webSocketDebuggerUrl);
await new Promise((ok,fail)=>{ws.addEventListener("open",ok,{once:true});ws.addEventListener("error",fail,{once:true});});
let seq=0;const pending=new Map();
ws.addEventListener("message",ev=>{const m=JSON.parse(ev.data),p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.fail(new Error(m.error.message)):p.ok(m.result);});
function cdp(method,params={}){return new Promise((ok,fail)=>{const id=++seq,timer=setTimeout(()=>{pending.delete(id);fail(new Error("CDP timeout "+method));},8000);pending.set(id,{ok,fail,timer});ws.send(JSON.stringify({id,method,params}));});}
async function ev(expression){const r=await cdp("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error("Browser evaluation failed");return r.result.value;}
async function wait(expr){for(let i=0;i<100;i++){try{if(await ev(expr))return;}catch{}await new Promise(r=>setTimeout(r,100));}console.log("DOM diagnostic", await ev("JSON.stringify({path:location.pathname,title:document.title,body:document.body.innerText.slice(0,800),form:!!document.querySelector(\"main form\")})"));throw Error("Browser assertion timed out: "+expr);}
async function nav(path){await cdp("Page.navigate",{url:base+path});await wait("document.readyState==='complete' && location.pathname==="+JSON.stringify(path.split("?")[0]));}
async function login(user){await nav("/login/");await wait("!!document.querySelector('[name=username]')");await ev("document.querySelector('[name=username]').value="+JSON.stringify(user)+";document.querySelector('[name=password]').value="+JSON.stringify(phrase)+";document.querySelector('main form button').click()");await wait("document.body.innerText.includes('Synthetic Browser Household')&&!location.pathname.includes('login')");}
try{
await cdp("Page.enable"); await cdp("Network.enable"); ws.addEventListener("message",ev=>{const m=JSON.parse(ev.data);if(m.method==="Network.responseReceived"&&m.params.type==="Document"){const r=m.params.response;console.log("Document response",r.status,new URL(r.url).pathname);}});
await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
await login("browser-a");
await nav(home+"?from=2027-01-02");
await wait("!!document.querySelector('form[action*=\"/add/event/\"]')");
await ev("(()=>{const f=document.querySelector('form[action*=\"/add/event/\"]');f.closest('details').open=true;f.querySelector('[name=title]').value='Browser synthetic event';f.querySelector('[name=visibility]').value='private';f.querySelector('[name=start]').value='2027-01-02';f.querySelector('[name=end]').value='2027-01-03';f.requestSubmit();})()");
await wait("document.querySelector('.week').innerText.includes('Browser synthetic event')");
if(mode==="--with-import"){
  await nav(home+"calendar/import/");
  await wait("!!document.querySelector('#calendar')");
  const root=await cdp("DOM.getDocument");
  const node=await cdp("DOM.querySelector",{nodeId:root.root.nodeId,selector:"#calendar"});
  await cdp("DOM.setFileInputFiles",{nodeId:node.nodeId,files:[file]});
  assert(await ev("document.querySelector('[name=visibility][value=private]').checked"));
  await ev("document.querySelector('form[enctype]').requestSubmit()");
  await wait("!!document.querySelector('[name=token]')&&document.body.innerText.includes('Browser synthetic import')");
  assert(await ev("document.documentElement.scrollWidth <= innerWidth"));
  await ev("document.querySelector('form:has([name=token])').requestSubmit()");
  await wait("document.body.innerText.includes('Import abgeschlossen')");
}

await nav(home+"?from=2027-01-02");
await wait("document.body.innerText.includes('Browser synthetic event')");
assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
await cdp("Emulation.setDeviceMetricsOverride",{width:1280,height:800,deviceScaleFactor:1,mobile:false});
assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
await ev("document.querySelector('header form').requestSubmit()");
await wait("location.pathname==='/login/'");
await login("browser-b");
await nav(home+"?from=2027-01-02");
assert(!(await ev("document.body.innerText.includes('Browser synthetic event')")));
assert(!(await ev("document.body.innerText.includes('Browser synthetic import')")));
console.log("PASS actual Chrome mobile/desktop login, event creation, private calendar, logout and second-member exclusion");
}finally{ws.close();}
