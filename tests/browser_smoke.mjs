import assert from "node:assert/strict";
const [debugPort, appPort] = process.argv.slice(2);
const pages = await (await fetch("http://127.0.0.1:" + debugPort + "/json/list")).json();
const page = pages.find(p => p.type === "page");
assert(page, "Chrome page unavailable");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((resolve,reject) => { ws.addEventListener("open",resolve,{once:true}); ws.addEventListener("error",reject,{once:true}); });
let seq = 0;
const pending = new Map();
ws.addEventListener("message", ev => {
  const message = JSON.parse(ev.data);
  const entry = pending.get(message.id);
  if (!entry) return;
  pending.delete(message.id);
  clearTimeout(entry.timer);
  message.error ? entry.reject(new Error(message.error.message)) : entry.resolve(message.result);
});
function cdp(method, params = {}) {
  const id = ++seq;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {pending.delete(id); reject(new Error("CDP timeout: " + method));}, 8000);
    pending.set(id, {resolve,reject,timer});
    ws.send(JSON.stringify({id,method,params}));
  });
}
async function evaluate(expression) {
  const out = await cdp("Runtime.evaluate", {expression, awaitPromise:true, returnByValue:true});
  if (out.exceptionDetails) throw new Error(out.exceptionDetails.exception?.description || "Browser evaluation failed");
  return out.result.value;
}
async function waitFor(expression) {
  for (let i=0;i<60;i++) {
    if (await evaluate(expression)) return;
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  throw new Error("Browser assertion timed out: " + expression);
}
try {
  await cdp("Page.enable");
  await cdp("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await cdp("Page.navigate",{url:"http://127.0.0.1:"+appPort+"/"});
  await waitFor("document.readyState === 'complete' && !!document.querySelector('#login-form')");
  await evaluate("document.querySelector('#token').value='Z'.repeat(40); document.querySelector('#login-form').requestSubmit()");
  await waitFor("document.querySelector('#status').textContent.includes('Authentication')");
  await evaluate("document.querySelector('#token').value='A'.repeat(40); document.querySelector('#login-form').requestSubmit()");
  await waitFor("!document.querySelector('#workspace').hidden");
  async function add(kind,title,date="") {
    await evaluate("document.querySelector('#kind').value="+JSON.stringify(kind)+";document.querySelector('#title').value="+JSON.stringify(title)+";document.querySelector('#date').value="+JSON.stringify(date)+";document.querySelector('#add').requestSubmit()");
    await waitFor("document.querySelector('#"+kind+"').textContent.includes("+JSON.stringify(title)+")");
  }
  await add("event","Synthetischer Termin","2026-12-05");
  await add("task","Synthetische Aufgabe");
  await add("shopping","Synthetische Milch");
  await evaluate("document.querySelector('#shopping li button').click()");
  await waitFor("!!document.querySelector('#shopping li.done')");
  await evaluate("document.querySelector('#shopping li button').click()");
  await waitFor("!!document.querySelector('#shopping li:not(.done)')");
  assert(await evaluate("document.documentElement.scrollWidth <= innerWidth"),"mobile layout overflows");
  await evaluate("document.querySelector('#logout').click()");
  await waitFor("document.querySelector('#workspace').hidden && !document.querySelector('#shopping').textContent");
  await evaluate("document.querySelector('#token').value='B'.repeat(40);document.querySelector('#login-form').requestSubmit()");
  await waitFor("!document.querySelector('#workspace').hidden && document.querySelector('#task').textContent.includes('Synthetische Aufgabe')");
  await cdp("Emulation.setDeviceMetricsOverride",{width:1280,height:800,deviceScaleFactor:1,mobile:false});
  assert(await evaluate("document.documentElement.scrollWidth <= innerWidth"),"desktop layout overflows");
  console.log("Browser smoke PASS: invalid login, valid login, calendar/task/shopping creation, complete/reopen, mobile and desktop layout, logout, second member.");
} finally { ws.close(); }
