import assert from "node:assert/strict";
import {existsSync,unlinkSync,writeFileSync} from "node:fs";
import {dirname,join} from "node:path";
const [debug,base,home,file,phrase,mode,offlineMode]=process.argv.slice(2);
const pages=await (await fetch("http://127.0.0.1:"+debug+"/json/list")).json();
const ws=new WebSocket(pages.find(p=>p.type==="page").webSocketDebuggerUrl);
await new Promise((ok,fail)=>{ws.addEventListener("open",ok,{once:true});ws.addEventListener("error",fail,{once:true});});
let seq=0;const pending=new Map();
ws.addEventListener("message",ev=>{const m=JSON.parse(ev.data),p=pending.get(m.id);if(!p)return;pending.delete(m.id);clearTimeout(p.timer);m.error?p.fail(new Error(m.error.message)):p.ok(m.result);});
function cdp(method,params={}){return new Promise((ok,fail)=>{const id=++seq,timer=setTimeout(()=>{pending.delete(id);fail(new Error("CDP timeout "+method));},8000);pending.set(id,{ok,fail,timer});ws.send(JSON.stringify({id,method,params}));});}
async function ev(expression){const r=await cdp("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error("Browser evaluation failed");return r.result.value;}
async function wait(expr){for(let i=0;i<100;i++){try{if(await ev(expr))return;}catch{}await new Promise(r=>setTimeout(r,100));}console.log("DOM diagnostic", await ev("JSON.stringify({path:location.pathname,title:document.title,body:document.body.innerText.slice(0,800),form:!!document.querySelector(\"main form\")})"));throw Error("Browser assertion timed out: "+expr);}
async function nav(path){await cdp("Page.navigate",{url:base+path});await wait("document.readyState==='complete' && location.pathname==="+JSON.stringify(path.split("?")[0]));}
async function login(user){await nav("/login/");await wait("!!document.querySelector('[name=username]')");await ev("document.querySelector('[name=username]').value="+JSON.stringify(user)+";document.querySelector('[name=password]').value="+JSON.stringify(phrase)+";document.querySelector('main form button').click()");await wait("location.pathname==="+JSON.stringify(home)+" && !!document.querySelector('.app-nav')");}
try{
await cdp("Page.enable"); await cdp("Network.enable"); ws.addEventListener("message",ev=>{const m=JSON.parse(ev.data);if(m.method==="Network.responseReceived"&&m.params.type==="Document"){const r=m.params.response;console.log("Document response",r.status,new URL(r.url).pathname);}});
await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
await login("browser-a");
await wait("document.querySelector('.app-nav [aria-current=page]')?.innerText==='Heute'");
assert(await ev("getComputedStyle(document.querySelector('.app-nav')).position==='fixed'"));
for (const [width,height,mobile] of [[320,740,true],[390,844,true],[601,820,false],[760,820,false],[820,1180,true],[1180,820,false]]) {
  await cdp("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile});
  await wait("innerWidth==="+width);
  assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
  assert(await ev("document.querySelector('.brand').innerText==='Familiengewebe' && !document.querySelector('.brand-mark')"));
  assert(await ev("!!document.querySelector('.today-heading h1') && !document.querySelector('.today-heading .eyebrow') && !document.querySelector('.today-heading').innerText.includes('Unser Tag') && !!document.querySelector('.today-heading .button')"));
  if(width>600) assert(await ev("(()=>{const b=document.querySelector('.brand').getBoundingClientRect(), n=document.querySelector('.app-nav').getBoundingClientRect(), s=document.querySelector('.settings-link').getBoundingClientRect();return b.right<=n.left && n.right<=s.left && Math.abs((b.top+b.bottom)-(n.top+n.bottom))<4 && Math.abs((s.top+s.bottom)-(n.top+n.bottom))<4})()"));
  else assert(await ev("getComputedStyle(document.querySelector('.app-nav')).position==='fixed'"));
}
await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
await nav(home+"?section=calendar");
await wait("!!document.querySelector('.calendar-week')");
assert(await ev("document.querySelector('.calendar-week .day:first-child').classList.contains('is-today')"));
const todayHref=await ev("document.querySelector('.calendar-week .day:first-child h2 a').getAttribute('href')");
assert.equal(await ev("document.querySelector('.segmented a:first-child').getAttribute('href')"),todayHref);
await ev("document.querySelector('.segmented a:last-child').click()");
await wait("!!document.querySelector('.calendar-month')");
assert.equal(await ev("document.querySelector('.segmented a:first-child').getAttribute('href')"),todayHref);
await ev("document.querySelector('.segmented a:first-child').click()");
await wait("!!document.querySelector('.calendar-day .is-today')");
await ev("document.querySelector('.week-nav a[aria-label=\"Vorheriger Zeitraum\"]').click()");
await wait("!!document.querySelector('.calendar-day .day:not(.is-today)')");
await ev("document.querySelector('.week-nav .quiet-link').click()");
await wait("!!document.querySelector('.calendar-day .is-today')");
await nav(home+"?section=tasks");
await wait("document.querySelector('h1').innerText==='Aufgaben'");
await ev("(()=>{const f=document.querySelector('form[action*=\"/add/task/\"]');f.querySelector('[name=title]').value='Browser quick task';f.requestSubmit()})()");
await wait("document.querySelector('[aria-label=\"Erledigen: Browser quick task\"]')!==null");
await ev("document.querySelector('[aria-label=\"Bearbeiten: Browser quick task\"]').click()");
await wait("document.querySelector('h1').innerText==='Aufgabe bearbeiten'");
await ev("(()=>{const f=document.querySelector('main form');f.querySelector('[name=title]').value='Browser edited task';f.querySelector('[name=visibility]').value='private';f.requestSubmit()})()");
await wait("!!document.querySelector('[aria-label=\"Erledigen: Browser edited task\"]')");
await ev("document.querySelector('[aria-label=\"Erledigen: Browser edited task\"]').click()");
await wait("!!document.querySelector('.item-done [aria-label=\"Wieder öffnen: Browser edited task\"]')");
await ev("document.querySelector('.completed').open=true;document.querySelector('[aria-label=\"Wieder öffnen: Browser edited task\"]').click()");
await wait("!!document.querySelector('[aria-label=\"Erledigen: Browser edited task\"]')");
await ev("document.querySelector('.claim-form button[value=claim]').click()");
await wait("!!document.querySelector('.claim-form button[value=release]') && document.body.innerText.includes('Zuständig')");
await ev("document.querySelector('.claim-form button[value=release]').click()");
await wait("!document.querySelector('.claim-form button[value=release]')");
console.log("PASS taking and releasing a shared task");
await nav(home+"?section=shopping");
await wait("document.querySelector('h1').innerText==='Einkauf'");
await ev("(()=>{const f=document.querySelector('form[action*=\"/add/shopping/\"]');f.querySelector('[name=title]').value='Browser quick shopping';f.elements.due.value='2031-02-13';f.elements.due_time.value='15:45';f.elements.reminder.value='off';f.requestSubmit()})()");
await wait("!!document.querySelector('[aria-label=\"Erledigen: Browser quick shopping\"]')");
assert(await ev("document.querySelector('.entry-list').innerText.includes('15:45 Uhr')"));
// Another device adds an article while this page stays open. Returning shows it without a reload.
await ev("(async()=>{window.sameDocument=true;const f=document.querySelector('form[action*=\"/add/shopping/\"]');const body=new URLSearchParams(new FormData(f));body.set('title','Browser other device');await fetch(f.getAttribute('action'),{method:'POST',body})})()");
await wait("!!document.querySelector('.offline-footer [data-refresh]')");
assert(!(await ev("document.querySelector('.entry-list').innerText.includes('Browser other device')")));
await ev("document.dispatchEvent(new Event('visibilitychange'))");
await wait("document.querySelector('.entry-list').innerText.includes('Browser other device')");
assert(await ev("window.sameDocument===true"));
console.log("PASS returning to an open list shows changes from another device");
// The combined view has no refresh link. Several actions in a row must still work there.
await nav(home);
await wait("!!document.querySelector('[aria-label=\"Erledigen: Browser other device\"]') && !document.querySelector('[data-refresh]')");
await ev("document.querySelector('[aria-label=\"Erledigen: Browser other device\"]').click()");
await wait("!!document.querySelector('.item-done [aria-label=\"Wieder öffnen: Browser other device\"]')");
await ev("document.querySelector('[aria-label=\"Wieder öffnen: Browser other device\"]').click()");
await wait("!!document.querySelector('[aria-label=\"Erledigen: Browser other device\"]')");
console.log("PASS consecutive list actions in the combined view");
// "Heute" opens without timed entries, then another device adds one. The clock must reach it.
const clock=await cdp("Page.addScriptToEvaluateOnNewDocument",{source:`
  window.shift=0; window.ticks=[];
  const now=Date.now.bind(Date), every=window.setInterval.bind(window);
  Date.now=()=>now()+window.shift*60000;
  window.setInterval=(run,wait)=>wait===60000 ? window.ticks.push(run) : every(run,wait);
  window.later=minutes=>{window.shift=minutes;window.ticks.forEach(run=>run())};`});
await nav(home+"?section=today");
await wait("!!document.querySelector('[data-refresh]') && !!document.querySelector('details.past')");
assert(await ev("!document.querySelector('[data-begins]') && !document.querySelector('[data-important=true]')"));
await ev(`(()=>{
  const at=minutes=>new Date(Date.now()+minutes*60000).toISOString();
  const row='<div class="event" id="synthetic-row" data-begins="'+at(30)+'" data-ends="'+at(90)+'">Synthetisch</div>';
  const real=window.fetch; window.answers=0;
  window.fetch=async(...args)=>{
    const page=(await (await real(...args)).text()).replace('<details class="past"',row+'<details class="past"');
    window.answers+=1; return new Response(page,{status:200});
  };
  document.dispatchEvent(new Event('visibilitychange'));
})()`);
await wait("document.querySelector('#synthetic-row .live-time')?.innerText.includes('in 30 Min.')");
await ev("document.querySelector('#synthetic-row').same=true;document.querySelector('[data-refresh]').click()");
await wait("window.answers===2 && [...document.querySelectorAll('[role=status]')].some(el=>el.textContent==='Ansicht aktualisiert.')");
assert(await ev("document.querySelector('#synthetic-row').same===true"));
await ev("window.later(20)");
assert(await ev("document.querySelector('#synthetic-row .live-time').innerText.includes('in 10 Min.')"));
await ev("window.later(40)");
assert(await ev("document.querySelector('#synthetic-row .live-time').innerText==='Jetzt'"));
await ev("window.later(100)");
assert(await ev("!!document.querySelector('details.past:not([hidden]) #synthetic-row') && !document.querySelector('.live-time')"));
await cdp("Page.removeScriptToEvaluateOnNewDocument",{identifier:clock.identifier});
console.log("PASS entries added by a refresh follow the clock");
await cdp("Page.navigate",{url:base+"/?section=shopping"});
await wait("location.pathname==="+JSON.stringify(home)+" && document.querySelector('h1')?.innerText==='Einkauf' && !!document.querySelector('.list-search')");
for (const [width,height,mobile] of [[320,740,true],[390,844,true],[820,1180,true]]) {
  await cdp("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile});
  await wait("innerWidth==="+width);
  assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
}
await ev("(()=>{const form=document.querySelector('.list-search');form.querySelector('[name=q]').value='Browser quick shopping';form.requestSubmit()})()");
await wait("new URLSearchParams(location.search).get('q')==='Browser quick shopping' && !!document.querySelector('.entry-list [aria-label=\"Erledigen: Browser quick shopping\"]')");
assert.equal(await ev("document.querySelectorAll('.entry-list .item').length"),1);
await ev("document.querySelector('#in-store').click()");
assert(await ev("document.querySelector('.check-button').getBoundingClientRect().height >= 52"));
await ev("document.querySelector('[aria-label=\"Erledigen: Browser quick shopping\"]').click()");
await wait("new URLSearchParams(location.search).get('q')==='Browser quick shopping' && document.querySelector('.completed')?.open && !!document.querySelector('[aria-label=\"Wieder öffnen: Browser quick shopping\"]')");
await ev("document.querySelector('[aria-label=\"Wieder öffnen: Browser quick shopping\"]').click()");
await wait("new URLSearchParams(location.search).get('q')==='Browser quick shopping' && !!document.querySelector('[aria-label=\"Erledigen: Browser quick shopping\"]')");
await wait("document.querySelector('#in-store')?.checked");
await ev("document.querySelector('#in-store').click()");
await ev("document.querySelector('.list-search a').click()");
await wait("!new URLSearchParams(location.search).has('q') && document.querySelector('h1')?.innerText==='Einkauf'");
console.log("PASS direct widget list link, mobile list search, scoped completion and undo");
await nav(home+"?section=calendar&view=month&from=2027-01-02");
await wait("!!document.querySelector('.calendar-month')");
for (const [width,height,mobile] of [[320,740,true],[390,844,true],[820,1180,true],[1180,820,false],[1280,800,false]]) {
  await cdp("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile});
  await wait("innerWidth==="+width);
  assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
  assert.equal(await ev("getComputedStyle(document.querySelector('.calendar-month')).gridTemplateColumns.split(' ').length"),7);
}
await cdp("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:"dark"}]});
assert(await ev("matchMedia('(prefers-color-scheme: dark)').matches"));
assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
await cdp("Emulation.setEmulatedMedia",{features:[]});
await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
await nav(home+"?section=calendar&view=day&from=2027-01-02&create=event");
await wait("document.querySelector('#new-event').open && document.querySelector('#new-event [name=start]').value==='2027-01-02'");
await ev("(()=>{const f=document.querySelector('#new-event form');f.querySelector('[name=title]').value='Browser inclusive event';f.querySelector('[name=visibility]').value='private';f.requestSubmit()})()");
await wait("document.querySelector('.week').innerText.includes('Browser inclusive event')");
await ev("document.querySelector('.week a.event-title').click()");
await wait("!!document.querySelector('form[action*=prepare]')");
await ev("(()=>{const f=document.querySelector('form[action*=prepare]'); f.closest('details').open=true; f.querySelector('[name=title]').value='Private preparation'; f.requestSubmit()})()");
await wait("document.body.innerText.includes('Private preparation')");
console.log("PASS creating a linked private preparation");
await nav(home+"?section=calendar&view=day&from=2027-01-03");
await wait("location.search.includes('2027-01-03') && !!document.querySelector('.calendar-day')");
assert(!(await ev("document.querySelector('.week').innerText.includes('Browser inclusive event')")));
console.log("PASS direct start, mobile navigation, quick create, edit, completion, single-day calendar form and responsive month");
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
  // Exercise explicit shared selection through the real multipart UI.
  await nav(home+"calendar/import/");
  await wait("!!document.querySelector('#calendar')");
  const sharedRoot=await cdp("DOM.getDocument");
  const sharedNode=await cdp("DOM.querySelector",{nodeId:sharedRoot.root.nodeId,selector:"#calendar"});
  await cdp("DOM.setFileInputFiles",{nodeId:sharedNode.nodeId,files:[join(dirname(file),"shared-calendar.ics")]});
  assert(await ev("document.querySelector('[name=visibility][value=private]').checked"));
  await ev("document.querySelector('[name=visibility][value=shared]').click();document.querySelector('form[enctype]').requestSubmit()");
  await wait("!!document.querySelector('[name=token]')&&document.body.innerText.includes('Browser shared import')");
  assert(await ev("document.querySelector('main').innerText.includes('Gemeinsam – alle Haushaltsmitglieder')"));
  await ev("document.querySelector('form:has([name=token])').requestSubmit()");
  await wait("document.body.innerText.includes('Import abgeschlossen')");
}

await nav(home+"?from=2027-01-02");
await wait("document.body.innerText.includes('Browser synthetic event')");
if(mode==="--with-import"){
  assert(await ev("document.querySelector('.week').innerText.includes('Browser synthetic import')"));
  assert(await ev("document.querySelector('.week').innerText.includes('Browser shared import')"));
}
assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
await cdp("Emulation.setDeviceMetricsOverride",{width:1280,height:800,deviceScaleFactor:1,mobile:false});
assert(await ev("document.documentElement.scrollWidth<=innerWidth"));
async function server(action){
  const ack=join(dirname(file),action+".ack");
  if(existsSync(ack))unlinkSync(ack);
  writeFileSync(join(dirname(file),action+".request"),"");
  for(let i=0;i<200;i++){
    if(existsSync(ack)){unlinkSync(ack);return;}
    await new Promise(r=>setTimeout(r,50));
  }
  throw Error("Synthetic server transition timed out: "+action);
}
if(offlineMode==="--with-offline"){
  const META="familiengewebe.offline.v1.session",DATA="familiengewebe.offline.v1.snapshot";
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && navigator.serviceWorker.controller !== null && !document.querySelector('#offline-save').disabled");
  assert(await ev("localStorage.getItem("+JSON.stringify(DATA)+")===null"));
  // The shell itself can be opened before explicit data enrollment.
  await nav("/offline/");
  await wait("document.querySelector('#offline-status').innerText.includes('Keine gültigen')");
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && !document.querySelector('#offline-save').disabled");
  await ev("document.querySelector('#offline-save').click()");
  await wait("document.querySelector('#offline-status').innerText.includes('24 Stunden gespeichert')");
  const saved=await ev("JSON.parse(localStorage.getItem("+JSON.stringify(DATA)+"))");
  assert(saved.projection.events.some(v=>v.includes("Offline shared event")));
  assert(saved.projection.tasks.includes("Offline shared task"));
  assert(saved.projection.shopping.includes("Offline shared milk"));
  assert(!JSON.stringify(saved).includes("Offline private"));
  assert(!JSON.stringify(saved).includes("Browser synthetic event"));
  const cached=await ev("(async()=>{const keys=await caches.keys();return (await Promise.all(keys.map(async key=>(await (await caches.open(key)).keys()).map(r=>new URL(r.url).pathname)))).flat()})()");
  assert(cached.includes("/offline/"));
  assert(cached.every(p=>p==="/offline/"||p.startsWith("/static/planner/")));
  // Page-local CDP emulation does not cover the service worker network.
  // Stop only this disposable harness HTTP process, leaving the browser live.
  await server("stop");
  await cdp("Page.navigate",{url:base+home});
  await wait("location.pathname==='/offline/' && document.body.innerText.includes('Offline shared task')");
  assert(!(await ev("document.body.innerText.includes('Offline private')")));
  assert(await ev("document.querySelector('#offline-status').innerText.includes('Stand:')"));
  // Explicit editing opt-in, actual offline mutation, persistent queue and replay.
  const QUEUE="familiengewebe.offline.v1.queue";
  await ev("Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Offline-Bearbeitung aktivieren').click()");
  await wait("document.querySelector('[data-offline-create=task]')!==null");
  const queueExpiry=await ev("JSON.parse(localStorage.getItem('"+QUEUE+"')).expiresAt");
  assert(await ev("document.querySelector('#offline-queue-expiry').dataset.expiresAt === "+JSON.stringify(String(queueExpiry))+" && document.querySelector('#offline-queue-expiry').textContent.includes('verfallen am')"));
  await ev("(()=>{const form=document.querySelector('[data-offline-create=task]');form.querySelector('[name=title]').value='Offline queued synthetic task';form.requestSubmit()})()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===1 && document.body.innerText.includes('Offline queued synthetic task')");
  await ev("Array.from(document.querySelectorAll('li')).find(li=>li.firstChild?.textContent.includes('Offline shared task') && li.querySelector('button')).querySelector('button').click()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===2 && document.querySelector('[data-offline-create=shopping]')!==null");
  assert(await ev("document.querySelector('#offline-queue').innerText.includes('Aufgabe erledigen · Offline shared task')"));
  await ev("(()=>{const form=document.querySelector('[data-offline-create=shopping]');form.querySelector('[name=title]').value='Offline queued synthetic shopping';form.querySelector('[name=quantity]').value='2';form.requestSubmit()})()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===3 && document.querySelector('[data-offline-create=event]')!==null");
  await ev("(()=>{const form=document.querySelector('[data-offline-create=event]');form.querySelector('[name=title]').value='Offline queued synthetic event';form.querySelector('[name=end]').value="+JSON.stringify(new Date(Date.parse(saved.projection.to+"T00:00:00Z")-86400000).toISOString().slice(0,10))+";form.requestSubmit()})()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===4 && document.querySelector('[data-offline-create=shopping]')!==null");
  await ev("Array.from(document.querySelectorAll('li')).find(li=>li.firstChild?.textContent.includes('Offline shared milk') && li.querySelector('button')).querySelector('button').click()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===5 && document.querySelector('[data-offline-create=event]')!==null");
  await ev("(()=>{const form=Array.from(document.querySelectorAll('li')).find(li=>li.firstChild?.textContent.includes('Offline shared event') && li.querySelector('form')).querySelector('form');form.querySelector('[name=title]').value='Offline renamed synthetic event';form.requestSubmit()})()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===6 && document.body.innerText.includes('Offline renamed synthetic event')");
  await nav("/offline/");
  await wait("document.body.innerText.includes('Offline queued synthetic task') && JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===6");
  await server("bump");
  await server("start");
  // Drop the first actual successful POST response after the server committed.
  await ev("(()=>{window.originalOfflineFetch=window.fetch;window.fetch=async(...args)=>{const response=await window.originalOfflineFetch(...args);if(!window.offlineDropped && args[1]?.method==='POST' && response.ok){window.offlineDropped=true;throw Error('synthetic lost response')}return response};document.querySelector('#offline-refresh').click()})()");
  await wait("window.offlineDropped===true && document.body.innerText.includes('Offline queued synthetic task')");
  assert(await ev("JSON.parse(localStorage.getItem('"+QUEUE+"')).items.length===6"));
  await ev("window.fetch=window.originalOfflineFetch;document.querySelector('#offline-refresh').click()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===1 && document.body.innerText.includes('Konflikt') && document.body.innerText.includes('Offline queued synthetic task')");
  assert(await ev("JSON.parse(localStorage.getItem('"+DATA+"')).projection.tasks.filter(t=>t==='Offline queued synthetic task').length===1"));
  assert(await ev("JSON.parse(localStorage.getItem('"+DATA+"')).projection.tasks.includes('Offline shared task')"));
  assert(await ev("document.querySelector('#offline-queue').innerText.includes('Konflikt – aktuellen Stand prüfen · Aufgabe erledigen · Offline shared task')"));
  assert(await ev("document.querySelector('#offline-queue-expiry').dataset.expiresAt === "+JSON.stringify(String(queueExpiry))+" && JSON.parse(localStorage.getItem('"+QUEUE+"')).expiresAt === "+queueExpiry));
  const synced=await ev("JSON.parse(localStorage.getItem('"+DATA+"')).projection");
  assert(synced.events.some(t=>t.includes("Offline queued synthetic event")));
  assert(synced.events.some(t=>t.includes("Offline renamed synthetic event")));
  assert(!synced.events.some(t=>t.includes("Offline shared event")));
  assert(synced.shopping.includes("Offline queued synthetic shopping · 2"));
  assert(!synced.shopping.includes("Offline shared milk"));
  // A second writer changes the target between the comparison and explicit retry.
  const storedQueue="JSON.parse(localStorage.getItem('"+QUEUE+"'))";
  const firstOp=await ev(storedQueue+".items[0].operation");
  const retry="Array.from(document.querySelectorAll('#offline-queue button')).find(b=>b.textContent==='Jetzt als erledigt markieren')";
  assert(await ev("document.querySelector('#offline-queue').innerText.includes('Aktueller Stand: Offline shared task')"));
  await server("race");
  await ev(retry+".click()");
  await wait("document.querySelector('#offline-queue')?.innerText.includes('Aktueller Stand: Changed elsewhere')");
  const again=await ev(storedQueue);
  assert.equal(again.items[0].status,"conflict");
  assert.notEqual(again.items[0].operation.operation_id,firstOp.operation_id);
  assert.equal(again.items[0].operation.revision,firstOp.revision+1);
  assert.equal(again.expiresAt,queueExpiry);
  await ev(retry+".click()");
  await wait(storedQueue+"?.items.length===0 && document.querySelector('[data-offline-create=task]')!==null");
  assert(!(await ev("JSON.parse(localStorage.getItem('"+DATA+"')).projection.tasks.includes('Changed elsewhere')")));
  console.log("PASS offline creates, rename, completion, lost response replay, repeated conflict and explicit retry");
  await server("stop");
  // Expiry removes the copy and queue; reinstate a fresh synthetic saved copy to test logout.
  await ev("(()=>{const key="+JSON.stringify(DATA)+";const v=JSON.parse(localStorage.getItem(key));v.savedAt=Date.now()-86400001;localStorage.setItem(key,JSON.stringify(v));document.querySelector('#offline-refresh').click()})()");
  await wait("document.querySelector('#offline-content').hidden && localStorage.getItem("+JSON.stringify(DATA)+")===null && localStorage.getItem("+JSON.stringify(QUEUE)+")===null");
  await server("start");
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && !document.querySelector('#offline-save').disabled");
  await ev("document.querySelector('#offline-save').click()");
  await wait("document.querySelector('#offline-status').innerText.includes('24 Stunden gespeichert')");
  await nav("/offline/");
  await wait("document.body.innerText.includes('Offline queued synthetic task')");
  await ev("document.querySelector('#offline-delete').click()");
  await wait("localStorage.getItem("+JSON.stringify(DATA)+")===null && document.querySelector('#offline-content').hidden");
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && !document.querySelector('#offline-save').disabled");
  await ev("document.querySelector('#offline-save').click()");
  await wait("document.querySelector('#offline-status').innerText.includes('24 Stunden gespeichert')");
  // A genuinely revoked membership invalidates the previously enrolled copy.
  await nav("/offline/");
  await wait("document.body.innerText.includes('Offline queued synthetic task')");
  await server("stop");
  await ev("Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Offline-Bearbeitung aktivieren').click()");
  await wait("document.querySelector('[data-offline-create=task]')!==null");
  await ev("(()=>{const form=document.querySelector('[data-offline-create=task]');form.querySelector('[name=title]').value='Revoked queued synthetic task';form.requestSubmit()})()");
  await wait("JSON.parse(localStorage.getItem('"+QUEUE+"'))?.items.length===1 && document.body.innerText.includes('Revoked queued synthetic task')");
  await server("start");
  await server("revoke");
  await ev("document.querySelector('#offline-refresh').click()");
  await wait("localStorage.getItem("+JSON.stringify(DATA)+")===null && localStorage.getItem("+JSON.stringify(QUEUE)+")===null && document.querySelector('#offline-content').hidden");
  await server("reactivate");
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && !document.querySelector('#offline-save').disabled");
  // Hold a genuine successful response in the page while local deletion
  // changes the epoch. Releasing it must not repopulate the deleted copy.
  await ev("(()=>{const original=window.fetch;window.fetch=async(...args)=>{const response=await original(...args);await new Promise(resolve=>{window.releaseOfflineResponse=resolve});return response};document.querySelector('#offline-save').click()})()");
  await wait("typeof window.releaseOfflineResponse==='function'");
  await ev("document.querySelector('#offline-delete').click();window.releaseOfflineResponse()");
  await wait("!document.querySelector('#offline-save').disabled && localStorage.getItem("+JSON.stringify(DATA)+")===null");
  await nav(home+"?section=settings");
  await wait("location.search.includes('section=settings') && !document.querySelector('#offline-save').disabled");
  await ev("document.querySelector('#offline-save').click()");
  await wait("document.querySelector('#offline-status').innerText.includes('24 Stunden gespeichert')");
  console.log("PASS actual service worker offline navigation, shared-only cache, expiry, explicit deletion, revoked membership and late response exclusion");
}
// Real browser verification of Familienchat & Butler drafts: session expiry (B5), lost-response edit & 409 recovery (B6), in-flight typing preservation (M9), and offline fault visibility (M11).
await nav(home+"?section=chat&butler=1");
await wait("!!document.querySelector('[data-chat-form]') && !!document.querySelector('[data-butler-form]')");
await wait("!document.querySelector('[data-assistant-choice]').hidden");
assert(await ev("document.querySelector('[data-assistant-link]').hidden && !document.querySelector('[data-assistant-link]').hasAttribute('href')"));
await ev("(()=>{document.querySelector('[data-assistant-input]').value='https://chatgpt.com.invalid/dots?id=synthetic';document.querySelector('[data-assistant-save]').click()})()");
assert(await ev("document.querySelector('[data-assistant-link]').hidden"));
await ev("(()=>{document.querySelector('[data-assistant-input]').value='https://chatgpt.com/dots?id=synthetic-dot-owner&message_id=synthetic-anchor';document.querySelector('[data-assistant-save]').click()})()");
assert.equal(await ev("document.querySelector('[data-assistant-link]').getAttribute('href')"),"https://chatgpt.com/dots?id=synthetic-dot-owner");
assert(await ev("!document.querySelector('[data-assistant-link]').hidden && document.querySelector('[data-assistant-link]').rel.includes('noreferrer')"));
await nav(home+"?section=chat&butler=1");
await wait("document.querySelector('[data-assistant-link]')?.getAttribute('href')==='https://chatgpt.com/dots?id=synthetic-dot-owner'");
assert(await ev("!!document.querySelector('[data-butler-form]')"));
console.log("PASS preferred personal assistant URL validation, local-only stored choice and local fallback");

await cdp("Network.deleteCookies",{name:"sessionid",url:base});
await ev("(()=>{const b=document.querySelector('#chat-body');b.value='Entwurf bei Sitzungsablauf';b.dispatchEvent(new Event('input'));document.querySelector('[data-chat-form]').requestSubmit()})()");
await wait("document.querySelector('[data-chat-status]').innerText.includes('Sitzung abgelaufen')");
assert.equal(await ev("document.querySelector('#chat-body').value"),"Entwurf bei Sitzungsablauf");
await ev("(()=>{const b=document.querySelector('#butler-input');b.value='Butler-Entwurf bei Sitzungsablauf';b.dispatchEvent(new Event('input'));document.querySelector('[data-butler-form]').requestSubmit()})()");
await wait("document.querySelector('[data-butler-status]').innerText.includes('Sitzung abgelaufen')");
assert.equal(await ev("document.querySelector('#butler-input').value"),"Butler-Entwurf bei Sitzungsablauf");
await login("browser-a");
await nav(home+"?section=chat&butler=1");
await wait("document.querySelector('#chat-body')?.value==='Entwurf bei Sitzungsablauf'");
assert.equal(await ev("document.querySelector('#butler-input').value"),"Butler-Entwurf bei Sitzungsablauf");
// B6: Server commits first message, response is lost, user edits text -> request_id rotates and send succeeds without 409 lockup.
const lostReqId=await ev("(()=>{const orig=window.fetch;let dropped=false;window.fetch=async(u,o)=>{if(!dropped&&String(u).includes('/chat/send/')){dropped=true;await orig(u,o);window.fetch=orig;throw new TypeError('simulated lost response')}return orig(u,o)};const req=document.querySelector('[data-chat-request-id]').value;document.querySelector('[data-chat-form]').requestSubmit();return req})()");
await wait("document.querySelector('[data-chat-status]').innerText.includes('Verbindung unterbrochen')");
await ev("(()=>{const b=document.querySelector('#chat-body');b.value='Geänderte zweite Fassung';b.dispatchEvent(new Event('input'))})()");
const rotatedReqId=await ev("document.querySelector('[data-chat-request-id]').value");
assert.notEqual(rotatedReqId,lostReqId);
await ev("document.querySelector('[data-chat-form]').requestSubmit()");
await wait("document.querySelector('[data-chat-log]').innerText.includes('Entwurf bei Sitzungsablauf') && document.querySelector('[data-chat-log]').innerText.includes('Geänderte zweite Fassung')");
// Explicit 409 conflict rotates request_id and preserves unsent text so immediate retry succeeds:
await ev("((oldId)=>{const b=document.querySelector('#chat-body');b.value='Nach 409 erholt';b.dispatchEvent(new Event('input'));document.querySelector('[data-chat-request-id]').value=oldId;document.querySelector('[data-chat-form]').requestSubmit()})( "+JSON.stringify(lostReqId)+" )");
await wait("document.querySelector('[data-chat-status]').innerText.includes('bereits angekommen')");
assert.equal(await ev("document.querySelector('#chat-body').value"),"Nach 409 erholt");
await ev("document.querySelector('[data-chat-form]').requestSubmit()");
await wait("document.querySelector('[data-chat-log]').innerText.includes('Nach 409 erholt') && document.querySelector('#chat-body').value===''");
// M9: Typing new text while send is in flight must NOT be wiped when response arrives:
await ev("(()=>{const orig=window.fetch;window.fetch=async(u,o)=>{if(String(u).includes('/chat/send/')){const r=await orig(u,o);await new Promise(res=>{window.releaseChatSend=res});window.fetch=orig;return r}return orig(u,o)};const b=document.querySelector('#chat-body');b.value='Gesendet vor Tippen';b.dispatchEvent(new Event('input'));document.querySelector('[data-chat-form]').requestSubmit()})()");
await wait("typeof window.releaseChatSend==='function'");
await ev("(()=>{const b=document.querySelector('#chat-body');b.value='Während Sendung getippt';b.dispatchEvent(new Event('input'));window.releaseChatSend()})()");
await wait("document.querySelector('[data-chat-log]').innerText.includes('Gesendet vor Tippen')");
assert.equal(await ev("document.querySelector('#chat-body').value"),"Während Sendung getippt");
console.log("PASS browser chat session-expiry draft survival, lost-response edit rotation, 409 recovery and in-flight typing preservation");
// A real unavailable household must not even prompt for a microphone.
await server("voice-off");
await nav(home+"?section=chat&butler=1");
await wait("!!document.querySelector('[data-butler-available=false]') && !!document.querySelector('[data-butler-mic]')");
await ev(`(() => {
  window.micAttempts = 0;
  Object.defineProperty(navigator.mediaDevices, "getUserMedia", {configurable:true, value:async () => {
    window.micAttempts++;
    throw new Error("offline microphone request");
  }});
  document.querySelector("[data-butler-mic]").click();
})()`);
await wait("!document.querySelector('[data-butler-mic]').disabled");
assert.equal(await ev("window.micAttempts"), 0);
await server("voice-on");
await nav(home+"?section=chat&butler=1");
await wait("!!document.querySelector('[data-butler-available=true]') && !!document.querySelector('[data-butler-mic]')");
/* Synthetic MediaRecorder: no microphone, client only. Failed transmission must
 * never splice an abandoned recording into a fresh typed question. */
await ev("(()=>{const form=document.querySelector('[data-butler-form]');window.voiceSent=[];window.voiceFail=true;window.voiceHold=false;const original=window.fetch;window.voiceOriginalFetch=original;window.fetch=async(u,o)=>{if(o?.method==='POST'&&String(u)===form.action){window.voiceSent.push({audio:o.body.has('audio'),id:o.body.get('request_id'),text:o.body.get('input_text')});if(window.voiceHold){window.voiceHold=false;await new Promise((_,reject)=>{window.releaseVoiceFailure=()=>reject(new TypeError('synthetic late voice failure'))})}if(window.voiceFail){window.voiceFail=false;throw new TypeError('synthetic voice failure')}}return original(u,o)};Object.defineProperty(navigator.mediaDevices,'getUserMedia',{configurable:true,value:async()=>({getTracks:()=>[{stop(){}}]})});window.MediaRecorder=class extends EventTarget{constructor(){super();this.mimeType='audio/webm';this.state='inactive'}start(){this.state='recording'}stop(){this.state='inactive';const event=new Event('dataavailable');event.data=new Blob(['synthetic recording'],{type:'audio/webm'});this.dispatchEvent(event);this.dispatchEvent(new Event('stop'))}};const b=document.querySelector('#butler-input');b.value='Erste gesprochene Anfrage';b.dispatchEvent(new Event('input'))})()");
// Keep each synthetic track observable, including a late permission response.
await ev(`(() => {
  window.probeTracks = [];
  Object.defineProperty(navigator.mediaDevices, "getUserMedia", {configurable:true, value:async () => {
    const track = {stopped:false, stop(){this.stopped=true;}};
    window.probeTracks.push(track);
    if (window.delayMic) await new Promise(resolve => { window.releaseMic=resolve; });
    return {getTracks:() => [track]};
  }});
})()`);
const micClick="document.querySelector('[data-butler-mic]').click()";
const stopClick="document.querySelector('[data-voice-stop]').click()";
const recording="document.querySelector('[data-butler-mic]').getAttribute('aria-pressed')==='true'";
const idleMic="!document.querySelector('[data-butler-mic]').disabled && document.querySelector('[data-voice-stop]').classList.contains('is-hidden')";
const stoppedCleanly=async()=>{
  await wait(idleMic+" && window.probeTracks.length && window.probeTracks.every(t=>t.stopped)");
  assert.equal(await ev("window.voiceSent.length"), 0);
};
for(const action of [
  stopClick,
  "window.dispatchEvent(new Event('pagehide'))",
  "Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'));delete document.hidden",
  "document.querySelector('[data-butler-close]').click()",
]){
  await ev(micClick);
  await wait(recording);
  await ev(action);
  await stoppedCleanly();
  if(await ev("document.querySelector('[data-butler-panel]').classList.contains('is-hidden')")){
    await ev("document.querySelector('[data-butler-toggle]').click()");
  }
}
await ev("window.delayMic=true;"+micClick);
await wait("typeof window.releaseMic==='function'");
await ev(stopClick);
await ev("window.delayMic=false;window.releaseMic()");
await stoppedCleanly();
console.log("PASS unavailable Butler, stop, pagehide, hidden, panel close and late media grants");
const recordSyntheticVoice=async()=>{
  await ev("document.querySelector('[data-butler-mic]').click()");
  await wait("document.querySelector('[data-butler-mic]').getAttribute('aria-pressed')==='true'");
  await ev("document.querySelector('[data-butler-mic]').click()");
};
await recordSyntheticVoice();
await wait("window.voiceSent.length===1 && !document.querySelector('[data-butler-retry-audio]').classList.contains('is-hidden')");
assert(await ev("window.voiceSent[0].audio"));
await ev("document.querySelector('[data-butler-retry-audio]').click()");
await wait("window.voiceSent.length===2 && document.querySelector('[data-butler-retry-audio]').classList.contains('is-hidden')");
assert(await ev("window.voiceSent[1].audio && window.voiceSent[1].id===window.voiceSent[0].id"));
// Stop following the pending response before starting a new recording.
await wait("document.querySelector('[data-voice-stop]').classList.contains('is-hidden')===false && document.querySelector('[data-butler-mic]').disabled");
await ev("document.querySelector('[data-voice-stop]').click()");
await wait("!document.querySelector('[data-butler-mic]').disabled");
await ev("(()=>{window.voiceFail=true;const b=document.querySelector('#butler-input');b.value='Alte Anfrage';b.dispatchEvent(new Event('input'))})()");
await recordSyntheticVoice();
await wait("window.voiceSent.length===3 && !document.querySelector('[data-butler-retry-audio]').classList.contains('is-hidden')");
await ev("(()=>{const b=document.querySelector('#butler-input');b.value='Nur neue getippte Frage';b.dispatchEvent(new Event('input'));document.querySelector('[data-butler-form]').requestSubmit()})()");
await wait("window.voiceSent.length===4");
assert(await ev("!window.voiceSent[3].audio && window.voiceSent[3].id!==window.voiceSent[2].id && window.voiceSent[3].text==='Nur neue getippte Frage'"));
await wait("document.querySelector('#butler-input').value==='' && document.querySelector('[data-butler-retry-audio]').classList.contains('is-hidden')");
await ev("(()=>{window.voiceHold=true;const b=document.querySelector('#butler-input');b.value='Später abgebrochene Aufnahme';b.dispatchEvent(new Event('input'))})()");
await recordSyntheticVoice();
await wait("typeof window.releaseVoiceFailure==='function' && window.voiceSent.length===5");
await ev("(()=>{const b=document.querySelector('#butler-input');b.value='Neue Frage während Versand';b.dispatchEvent(new Event('input'));window.releaseVoiceFailure()})()");
await wait("document.querySelector('[data-butler-status]').innerText.includes('Verbindung unterbrochen')");
assert(await ev("document.querySelector('[data-butler-retry-audio]').classList.contains('is-hidden')"));
await ev("document.querySelector('[data-butler-form]').requestSubmit()");
await wait("window.voiceSent.length===6");
assert(await ev("!window.voiceSent[5].audio && window.voiceSent[5].id!==window.voiceSent[4].id && window.voiceSent[5].text==='Neue Frage während Versand'"));
await wait("document.querySelector('#butler-input').value===''");
await ev("window.fetch=window.voiceOriginalFetch");
console.log("PASS browser explicit voice retry keeps identity; edited text and late failures never retain abandoned recording");
// Drive real playback controls with an isolated fake output and synthetic replies.
await ev(`(() => {
  const proto = AudioContext.prototype;
  window.playedSources = [];
  window.voiceReplyCount = 0;
  Object.defineProperty(proto, "state", {configurable:true, get(){return window.audioInterrupted ? "interrupted" : "running";}});
  proto.resume = () => new Promise(()=>{});
  proto.decodeAudioData = async () => ({duration: window.playedSources.length ? 0.1 : 60, reply:true});
  proto.createBufferSource = () => ({
    connect(){}, disconnect(){},
    start(){if(this.buffer.reply) window.playedSources.push(this);},
    stop(){this.stopped=true;}
  });
  const original=window.fetch;
  window.fetch=async (u,o)=>{
    if(String(u)==="/synthetic-reply.wav") return new Response(new Uint8Array([0]));
    if(o?.method==="POST" && String(u)===document.querySelector("[data-butler-form]").action){
      window.voiceReplyCount++;
      return Response.json({turn:{id:crypto.randomUUID(), status:"needs_clarification",
        can_reply_clarify:true, reply_text:"Welcher Tag?", want_voice_reply:true,
        has_reply_audio:true, reply_audio_url:"/synthetic-reply.wav"}});
    }
    return original(u,o);
  };
})()`);
await recordSyntheticVoice();
await wait("window.playedSources.length===1");
assert.equal(await ev("document.querySelector('[data-butler-status]').textContent"), "");
await ev(stopClick);
// This must be the explicit stop, not the missing-onended fallback.
assert(await ev(idleMic+" && window.playedSources[0].stopped && document.querySelector('[data-voice-state]').textContent==='Sprachgespräch beendet.'"));
await recordSyntheticVoice();
await wait("window.playedSources.length===2");
await ev("window.playedSources[1].onended()");
await wait(idleMic+" && document.querySelector('[data-voice-state]').textContent.includes('Rückfrage')");
const beforeFollowup=await ev("window.probeTracks.length");
await new Promise(r=>setTimeout(r,1700));
assert.equal(await ev("window.probeTracks.length"),beforeFollowup);
assert.equal(await ev("window.voiceReplyCount"),2);
await recordSyntheticVoice();
await wait("window.playedSources.length===3");
await wait(idleMic+" && window.playedSources[2].stopped && document.querySelector('[data-voice-state]').textContent.includes('Text')");
await ev("window.audioInterrupted=true");
await recordSyntheticVoice();
await wait(idleMic+" && window.voiceReplyCount===4 && document.querySelector('[data-voice-state]').textContent.includes('Text')");
assert(await ev("window.probeTracks.every(t=>t.stopped) && window.playedSources.length===3"));
await ev("window.fetch=window.voiceOriginalFetch;document.querySelector('[data-clear-reply]').click()");
console.log("PASS reply stop, explicit clarification tap, lost onended and interrupted audio fallback");
// A retry after a lost response may immediately return the finished turn.
await ev(`(() => {
  const form=document.querySelector('[data-butler-form]');
  const original=window.fetch;
  window.retryIds=[];
  window.fetch=async (u,o)=>{
    if(o?.method==="POST" && String(u)===form.action){
      window.retryIds.push(o.body.get("request_id"));
      if(window.retryIds.length===1) throw new TypeError("lost response");
      window.fetch=original;
      return Response.json({replayed:true, turn:{id:crypto.randomUUID(),status:"completed",reply_text:"Schon beantwortet"}});
    }
    return original(u,o);
  };
  const b=document.querySelector('#butler-input');
  b.value="Wiederholte Anfrage";
  b.dispatchEvent(new Event('input'));
  form.requestSubmit();
})()`);
await wait("document.querySelector('[data-butler-status]').textContent.includes('Verbindung unterbrochen')");
await ev("document.querySelector('[data-butler-form]').requestSubmit()");
await wait("document.querySelector('[data-butler-turns]').innerText.includes('Schon beantwortet')");
assert(await ev("window.retryIds.length===2 && window.retryIds[0] && window.retryIds[0]===window.retryIds[1]"));
assert.equal(await ev("document.querySelector('[data-butler-status]').textContent"), "");
console.log("PASS terminal replay clears sending status");
/* Same request identity invariant for human chat: an older actual successful
 * response cannot touch the newer message draft after its lost response. */
await ev("(()=>{const form=document.querySelector('[data-chat-form]');const orig=window.fetch;window.parallelChatSent=[];window.parallelChatOriginal=orig;window.fetch=async(u,o)=>{if(o?.method==='POST'&&String(u)===form.action){window.parallelChatSent.push({id:o.body.get('request_id'),text:o.body.get('body')});const response=await orig(u,o);if(window.parallelChatSent.length===1){await new Promise(resolve=>{window.releaseFirstChat=resolve});return response}if(window.parallelChatSent.length===2){await new Promise((_,reject)=>{window.releaseSecondChat=()=>reject(new TypeError('synthetic chat response lost'))})}return response}return orig(u,o)};const b=document.querySelector('#chat-body');b.value='Erste Chatnachricht verzögert';b.dispatchEvent(new Event('input'));form.requestSubmit()})()");
await wait("typeof window.releaseFirstChat==='function'");
await ev("(()=>{const b=document.querySelector('#chat-body');b.value='Zweite Chatnachricht Antwort verloren';b.dispatchEvent(new Event('input'));document.querySelector('[data-chat-form]').requestSubmit()})()");
await wait("typeof window.releaseSecondChat==='function'");
await ev("window.releaseFirstChat()");
await wait("document.querySelector('[data-chat-log]').innerText.includes('Erste Chatnachricht verzögert')");
await ev("window.releaseSecondChat()");
await wait("document.querySelector('[data-chat-status]').innerText.includes('Verbindung unterbrochen')");
assert.equal(await ev("document.querySelector('[data-chat-request-id]').value"),await ev("window.parallelChatSent[1].id"));
assert.equal(await ev("document.querySelector('#chat-body').value"),"Zweite Chatnachricht Antwort verloren");
await ev("document.querySelector('[data-chat-form]').requestSubmit()");
await wait("window.parallelChatSent.length===3");
assert(await ev("window.parallelChatSent[2].id===window.parallelChatSent[1].id"));
await wait("document.querySelector('#chat-body').value==='' && document.querySelector('[data-chat-log]').innerText.includes('Zweite Chatnachricht Antwort verloren')");
assert.equal(await ev("Array.from(document.querySelectorAll('[data-chat-log] .chat-body')).filter(el=>el.textContent==='Zweite Chatnachricht Antwort verloren').length"),1);
await ev("window.fetch=window.parallelChatOriginal");
console.log("PASS browser overlapping chat acknowledgements preserve newer identity and exactly one message");

/* A late successful acknowledgement of an older turn must not replace the
 * UUID of a newer in-flight turn whose actual response is lost. */
await ev("(()=>{const form=document.querySelector('[data-butler-form]');const orig=window.fetch;window.parallelSent=[];window.parallelOriginal=orig;window.fetch=async(u,o)=>{if(o?.method==='POST'&&String(u)===form.action){const id=o.body.get('request_id');const text=o.body.get('input_text');window.parallelSent.push({id,text});const response=await orig(u,o);if(window.parallelSent.length===1){await new Promise(resolve=>{window.releaseFirstButler=resolve});return response}if(window.parallelSent.length===2){await new Promise((_,reject)=>{window.releaseSecondButler=()=>reject(new TypeError('synthetic second response lost'))})}return response}return orig(u,o)};const b=document.querySelector('#butler-input');b.value='Erste Anfrage verzögert';b.dispatchEvent(new Event('input'));form.requestSubmit()})()");
await wait("typeof window.releaseFirstButler==='function'");
await ev("(()=>{const b=document.querySelector('#butler-input');b.value='Zweite Anfrage mit verlorener Antwort';b.dispatchEvent(new Event('input'));document.querySelector('[data-butler-form]').requestSubmit()})()");
await wait("typeof window.releaseSecondButler==='function'");
await ev("window.releaseFirstButler()");
await wait("document.querySelector('[data-butler-turns]').innerText.includes('Erste Anfrage verzögert')");
await ev("window.releaseSecondButler()");
await wait("document.querySelector('[data-butler-status]').innerText.includes('Verbindung unterbrochen')");
assert.equal(await ev("document.querySelector('[data-butler-request-id]').value"),await ev("window.parallelSent[1].id"));
assert.equal(await ev("document.querySelector('#butler-input').value"),"Zweite Anfrage mit verlorener Antwort");
await ev("document.querySelector('[data-butler-form]').requestSubmit()");
await wait("window.parallelSent.length===3");
assert(await ev("window.parallelSent[2].id===window.parallelSent[1].id"));
await wait("document.querySelector('#butler-input').value===''");
await ev("window.fetch=window.parallelOriginal");
console.log("PASS browser overlapping Butler acknowledgements preserve newer request identity");
await nav(home+"?section=settings");
await wait("!!document.querySelector('form[data-offline-logout]')");
await ev("document.querySelector('form[data-offline-logout]').requestSubmit()");
await wait("location.pathname==='/login/'");
if(offlineMode==="--with-offline") assert(await ev("localStorage.getItem('familiengewebe.offline.v1.snapshot')===null"));
await login("browser-b");
await nav(home+"?section=chat");
await wait("!!document.querySelector('[data-chat-log]')");
await wait("!document.querySelector('[data-assistant-choice]').hidden");
assert(await ev("document.querySelector('[data-assistant-link]').hidden && !document.querySelector('[data-assistant-link]').hasAttribute('href')"));
assert.equal(await ev("document.querySelector('[data-assistant-input]').value"),"");
console.log("PASS second member cannot inherit first member's personal assistant link");

assert.equal(await ev("document.querySelector('#chat-body').value"),"");
assert(await ev("document.querySelector('[data-chat-log]').innerText.includes('Nach 409 erholt')"));
await nav(home+"?from=2027-01-02");
assert(!(await ev("document.body.innerText.includes('Browser synthetic event')")));
assert(!(await ev("document.body.innerText.includes('Browser synthetic import')")));
if(mode==="--with-import"){
  assert(await ev("document.querySelector('.week').innerText.includes('Browser shared import')"));
  console.log("PASS actual browser private/shared ICS import and second-member visibility");
}
if(offlineMode==="--with-offline") { await nav("/offline/"); await wait("document.querySelector('#offline-status').innerText.includes('Keine gültigen')"); console.log("PASS logout and second-session offline exclusion"); }
console.log("PASS actual Chrome mobile/desktop login, event creation, private calendar, logout and second-member exclusion");
}finally{
  // Ask the browser to flush and close its own profile before the parent removes it.
  try { await cdp("Browser.close"); } catch { /* Chrome may close the socket before acknowledging. */ }
  ws.close();
}
