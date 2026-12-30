import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../mobile/scriptable/familienkalender.js', import.meta.url), 'utf8');
assert.match(source, /await main\(\);\s*Script\.complete\(\);\s*$/);
const body = source.replace(/await main\(\);\s*Script\.complete\(\);\s*$/, '');
// Exercise the exact installable source without executing Scriptable's entrypoint.
class Stack {
  constructor() { this.children = []; this.spacing = 0; }
  addStack() { const s = new Stack(); this.children.push(s); return s; }
  addText(text) { const t = { text, leftAlignText() { this.leftAligned = true; } }; this.children.push(t); return t; }
  addSpacer() {}
  layoutHorizontally() { this.horizontal = true; }
  layoutVertically() { this.horizontal = false; }
  centerAlignContent() {}
  topAlignContent() {}
  setPadding(...padding) { this.padding = padding; }
}
class Color { constructor(hex) { this.hex=hex; } static dynamic(a) { return a; } }
class Size { constructor(width, height) { Object.assign(this, {width, height}); } }
const keychain = new Map();
const ctx = vm.createContext({
  ListWidget: Stack, Color, Size, Font: { semiboldSystemFont: n => n, systemFont: n => n },
  Device: { screenSize: () => ({width:820,height:1180}) },
  Keychain: { contains: k => keychain.has(k), get: k => keychain.get(k) }
});
vm.runInContext(body + '\nthis.api={nextRefresh, project, planDays, planTasks, listPlans, makeWidget, widgetMetrics, formatShoppingLine, overflowText, loadConfig, endpoint, credentials, dayEntries, dayCellPlan, adaptiveMetrics, listRowBudget, orderedEvents, formatTaskLine, fetchSnapshot, berlinDate, listRowHeight, minimumDayWidth};', ctx);
const api = ctx.api;
const now = new Date('2026-03-29T10:00:00Z'); // Berlin DST transition
const group = (items = [], truncated = false) => ({items,truncated});
const allDay = (title, start, end) => ({title,start,end,all_day:true});
const snapshot = (events=[], tasks=[], shopping=[], shoppingTruncated=false) => ({
  schema_version:1, display_zone:'Europe/Berlin', from:'2026-03-29', to_exclusive:'2026-04-05',
  events:group(events), tasks:group(tasks), shopping:group(shopping,shoppingTruncated)
});
const labels = node => node.children ? node.children.flatMap(labels) : [node.text];
const widget = (data, family) => api.makeWidget({home:'https://example.invalid/'},data,null,family);
const json = x => JSON.parse(JSON.stringify(x));

test('open shopping titles and optional quantities, done rows excluded', () => {
  const d = api.project(snapshot([],[],[{title:' Testbrot  ',quantity:' 2 Stück '},
    {title:'Testapfel',quantity:''},{title:'Abgehakt',done:true}]),now);
  assert.deepEqual(json(d.shopping), [{title:'Testbrot',quantity:'2 Stück'},{title:'Testapfel',quantity:''}]);
  const texts = labels(widget(d,'extraLarge'));
  assert.ok(texts.includes('Einkäufe'));
  assert.ok(texts.includes('Testbrot · 2 Stück'));
  assert.ok(texts.includes('Testapfel'));
  assert.ok(!texts.includes('Abgehakt'));
  assert.ok(texts.some(x => x.startsWith('Keine offenen Aufgaben')));
});
test('task deadlines projected on their day; events preserved, no extra event record', () => {
  const d = api.project(snapshot([
    allDay('Mehrtagestermin','2026-03-28','2026-03-30'),
    {title:'Uhrzeitprobe',start:'2026-03-29',end:'2026-03-30',start_at:'2026-03-29T08:30:00Z',all_day:false}
  ],[{title:'Fälligkeit',due:'2026-03-29'},{title:'Später',due:'2026-04-01'},
    {title:'Überfällig',due:'2026-03-28'},{title:'Ohne Frist',due:null},
    {title:'Ungültige Frist',due:'2026-02-30'},{title:'Abgehakt',due:'2026-03-29',done:true}]),now);
  assert.equal(d.days[0].events.length,2);
  assert.equal(d.days[0].events[1].time,'10:30');
  assert.equal(d.days[0].deadlines[0].title,'Fälligkeit');
  assert.equal(d.days[3].deadlines[0].title,'Später');
  assert.equal(d.tasks.length,5);
  assert.equal(d.days.flatMap(x => x.deadlines).length,2);
  const texts=labels(widget(d,'extraLarge'));
  assert.ok(texts.includes('Mehrtagestermin'));
  assert.ok(texts.includes('Fällig'));
  assert.ok(texts.includes('Fälligkeit'));
  assert.ok(texts.includes('28.03. · Überfällig'));
  assert.ok(texts.includes('Uhrzeitprobe') || texts.includes('+1 weitere'));
});
test('empty shopping consumes no column; keep existing tasks and widget identity behavior', () => {
  const d=api.project(snapshot([], [{title:'Testaufgabe',due:null}]),now);
  const plan=api.listPlans(d,685,4);
  assert.equal(plan.length,1);
  assert.equal(plan[0].width,685);
  const w=widget(d,'extraLarge');
  assert.ok(labels(w).includes('Aufgaben'));
  assert.ok(labels(w).includes('Testaufgabe'));
  assert.ok(!labels(w).includes('Einkäufe'));
  assert.equal(w.url,'https://example.invalid/');
  assert.ok(+w.refreshAfterDate-Date.now()>14*60000);
});
test('large, medium, small and extraLarge retain visible labels, bounded row units and widths', () => {
  const tasks=Array.from({length:50},(_,i)=>({title:'Aufgabe '+i+' '+ 'W'.repeat(i%3===0?145:5),due:null}));
  const shopping=Array.from({length:50},(_,i)=>({title:'Artikel '+i+' '+ 'Ä'.repeat(i%4===0?135:4),quantity:'M'.repeat(100)}));
  const d=api.project(snapshot([],tasks,shopping,true),now);
  for (const screen of [{width:820,height:1180},{width:768,height:1024}]) {
    for (const family of ['extraLarge','large','medium','small']) {
      const m=api.widgetMetrics(family,screen);
      const cells=api.planDays(d.days,m.width);
      assert.ok(cells.reduce((n,c)=>n+c.width,0)+4*(cells.length-1)<=m.width);
      const rows=family==='medium'?1:Math.min(m.taskRows,4);
      if (rows) {
        const plans=api.listPlans(d,m.width,rows);
        assert.equal(plans.length,2);
        assert.equal(plans.reduce((n,x)=>n+x.width,0)+8,m.width);
        for (const spec of plans) {
          assert.ok(spec.plan.shown>=1);
          assert.ok(spec.plan.shown<50);
          assert.ok(spec.plan.rows.reduce((n,row)=>n+row.lines,0)<=rows);
          for (const row of spec.plan.rows) {
            assert.ok(row.used<=spec.width);
          }
        }
      }
      const texts=labels(widget(d,family));
      assert.ok(texts.some(x=>x.startsWith('Einkäufe')));
      assert.ok(texts.some(x=>x.startsWith('Artikel ')));
      assert.ok(texts.some(x=>x.includes('≥')));
      assert.ok(!texts.some(x=>x.includes('unvollständig')||x.includes('Kalenderdaten begrenzt')));
      assert.ok(!texts.some(x=>x.includes('M'.repeat(25))));
    }
  }
});
test('truncation means at least one more, never an exact fabricated total',()=>{
  assert.equal(api.overflowText(0,true),'≥1 weitere');
  assert.equal(api.overflowText(4,true),'≥5 weitere');
  assert.equal(api.overflowText(4,false),'+4 weitere');
  assert.equal(api.overflowText(0,false),'');
  const d=api.project(snapshot([],[],[],true),now);
  assert.equal(d.incomplete,true);
  assert.ok(labels(widget(d,'extraLarge')).includes('≥1 weitere'));
});
test('device credential namespace and HTTPS endpoint compatibility retained',()=>{
  keychain.set('net.heimgewebe.familiengewebe.scriptable.widget.v1', JSON.stringify({
    url:'https://example.invalid/api/v1/widget/snapshot/',login:'synthetic-device',secret:'synthetic-only'
  }));
  assert.equal(api.loadConfig().home,'https://example.invalid/');
  assert.throws(()=>api.endpoint('http://example.invalid/api/v1/widget/snapshot/'));
  assert.throws(()=>api.endpoint('https://example.invalid/api/v1/widget/snapshot/?days=31'));
  keychain.clear();
  assert.equal(api.loadConfig(),null);
});
test('invalid range and oversized response rejected, no stale calendar',()=>{
  assert.throws(()=>api.project({...snapshot(),from:'2026-03-28'},now));
  assert.throws(()=>api.project(snapshot([],[],Array.from({length:51},()=>({title:'Test'}))),now));
  assert.throws(()=>api.project({...snapshot(),display_zone:'UTC'},now));
});

test('urgent tasks precede undated tasks, today is explicit, timestamp is fetch time',()=>{
  const d=api.project(snapshot([],[
    {title:'Ohne Frist',due:null},{title:'Später',due:'2026-04-04'},
    {title:'Heute',due:'2026-03-29'},{title:'Alt',due:'2026-03-27'}]),now);
  assert.deepEqual(json(d.tasks.map(x=>[x.title,x.urgency])),[
    ['Alt','overdue'],['Heute','today'],['Später','later'],['Ohne Frist','undated']]);
  assert.equal(d.fetchedAt,+now);
  const texts=labels(widget(d,'extraLarge'));
  assert.ok(texts.includes('!'));
  assert.ok(texts.includes('Heute · Heute'));
  const stamp=new Intl.DateTimeFormat('de-DE',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'Europe/Berlin'}).format(now);
  assert.ok(texts.includes(stamp));
});

test('sparse calendar yields space to lists only within the existing height budget',()=>{
  const tasks=Array.from({length:50},(_,i)=>({title:'Aufgabe '+i+' '+ 'W'.repeat(50),due:null}));
  const screen={width:820,height:1180};
  for (const family of ['extraLarge','large']) {
    const data=api.project(snapshot([],tasks),now);
    const base=api.widgetMetrics(family,screen), chosen=api.adaptiveMetrics(data,family,screen);
    assert.ok(chosen.height<base.height);
    assert.ok(chosen.taskRows>4);
    const rowHeight=chosen.listStyle ? api.listRowHeight(chosen.listStyle.font) : 28;
    assert.ok(chosen.height+rowHeight*chosen.taskRows+(chosen.listStyle?8:0)<=base.height+28*4);
    assert.ok(api.listPlans(data,chosen.width,chosen.taskRows,chosen.listStyle)[0].plan.shown>api.listPlans(data,base.width,4,chosen.listStyle)[0].plan.shown);
    const dense=api.project(snapshot([allDay('Erster','2026-03-29','2026-03-30'),allDay('Zweiter','2026-03-29','2026-03-30')],tasks),now);
    const full=api.adaptiveMetrics(dense,family,screen);
    assert.ok(api.dayCellPlan(full.height,2).limit>=1);
    assert.ok(api.dayCellPlan(full.height,2).requiredHeight<=full.height);
    assert.ok(full.height+full.taskRows*api.listRowHeight(full.listStyle.font)+8<=base.height+28*4);
  }
  const sparse=api.project(snapshot([],[]),now);
  assert.equal(api.adaptiveMetrics(sparse,'extraLarge',screen).height,70);
});

test('open end shows ab and never expires early',()=>{
  const start_at='2026-03-29T08:00:00Z';
  for (const extra of [{open_end:true},{}]) {
    const event={title:'Fest',start:'2026-03-29',end:'2026-03-30',start_at,end_at:start_at,all_day:false,...extra};
    const row=api.project(snapshot([event]),now).days[0].events[0];
    assert.match(row.time,/^ab /);
    assert.equal(row.past,false);
  }
});

test('finished events remain available but the next timed event takes precedence only on complete data',()=>{
  const events=[
    {title:'Vorbei',start:'2026-03-29',end:'2026-03-30',start_at:'2026-03-29T08:00:00Z',end_at:'2026-03-29T09:00:00Z',all_day:false},
    {title:'Nächster',start:'2026-03-29',end:'2026-03-30',start_at:'2026-03-29T11:00:00Z',end_at:'2026-03-29T12:00:00Z',all_day:false},
    allDay('Ganztag','2026-03-29','2026-03-30')];
  const d=api.project(snapshot(events),now);
  assert.equal(d.days[0].events[0].past,true);
  assert.equal(api.orderedEvents(d.days[0])[0].title,'Nächster');
  assert.equal(api.orderedEvents(d.days[0])[0].next,true);
  assert.ok(labels(widget(d,'extraLarge')).includes('→ 13:00'));
  const truncated=snapshot(events); truncated.events.truncated=true;
  const partial=api.project(truncated,now);
  assert.ok(!partial.days[0].events.some(e=>e.next));
  assert.ok(!labels(widget(partial,'extraLarge')).includes('→ 13:00'));
});

test('list tap targets are credential-free same-origin and small retains one target',()=>{
  const d=api.project(snapshot([],[{title:'Aufgabe'}],[{title:'Einkauf'}]),now);
  const urls=node=>[...(node.url?[node.url]:[]),...(node.children||[]).flatMap(urls)];
  const full=urls(widget(d,'extraLarge'));
  assert.ok(full.includes('https://example.invalid/?section=tasks'));
  assert.ok(full.includes('https://example.invalid/?section=shopping'));
  assert.deepEqual(urls(widget(d,'small')),['https://example.invalid/']);
});


test('sparse real-world shape uses compact readable lists without changing calendar or links',()=>{
  const raw={...snapshot([],[
    {title:'Fällige Aufgabe',due:'2026-04-03'},{title:'Zweite Aufgabe'},{title:'Dritte Aufgabe'}
  ],[{title:'Erster Artikel'},{title:'Zweiter Artikel'},{title:'Dritter Artikel'}]),
    to_exclusive:'2026-04-29'};
  const d=api.project(raw,now),screen={width:820,height:1180};
  const m=api.adaptiveMetrics(d,'extraLarge',screen);
  const base=api.widgetMetrics('extraLarge',screen);
  assert.ok(m.listStyle.font>=13 && m.listStyle.font<=14);
  assert.equal(m.listStyle.stacked,false);
  assert.ok(m.height<=118 && api.dayCellPlan(m.height,1).limit===1);
  assert.ok(m.height+api.listRowHeight(m.listStyle.font)*m.taskRows+8<=base.height+28*4);
  assert.deepEqual(json(api.planDays(d.days,m.width)),json(api.planDays(d.days,base.width)));
  const specs=api.listPlans(d,m.width,m.taskRows,m.listStyle);
  assert.deepEqual(json(specs.map(s=>s.plan.shown)),[3,3]);
  for (const spec of specs) {
    for (const row of spec.plan.rows) {
      assert.ok(row.used<=spec.width);
      assert.ok(row.items.every(item=>item.width<spec.width));
    }
  }
  const w=widget(d,'extraLarge');
  const nodes=node=>node.children?[node,...node.children.flatMap(nodes)]:[node];
  const all=nodes(w);
  assert.ok(all.some(n=>n.text==='03.04. · Fällige Aufgabe' && n.font===m.listStyle.font));
  assert.ok(all.some(n=>n.text==='Fällig'));
  assert.ok(all.some(n=>n.text==='Zweiter Artikel' && n.font===m.listStyle.font));
  assert.ok(all.some(n=>n.url==='https://example.invalid/?section=tasks'));
  assert.ok(all.some(n=>n.url==='https://example.invalid/?section=shopping'));
});

test('demand layout keeps actual entries readable, bounds height and reports overflow across sparse and busy calendars',()=>{
  const screen={width:820,height:1180};
  for (const family of ['extraLarge','large']) {
    for (const eventCount of [0,1,3]) {
      for (const size of [1,3,7,30,50]) {
        const events=Array.from({length:eventCount},(_,i)=>allDay('Termin '+i,'2026-03-29','2026-03-30'));
        const tasks=Array.from({length:size},(_,i)=>({title:'Aufgabe '+i+' '+ 'W'.repeat(i%2?7:45)}));
        const shopping=Array.from({length:size},(_,i)=>({title:'Artikel '+i+' '+ 'Ä'.repeat(i%3?5:70)}));
        const d=api.project(snapshot(events,tasks,shopping,size===50),now);
        const b=api.widgetMetrics(family,screen),m=api.adaptiveMetrics(d,family,screen);
        const density=Math.max(...api.planDays(d.days,b.width).map(c=>api.dayEntries(c.day).length));
        const chosen=api.listPlans(d,m.width,m.taskRows,m.listStyle);
        const rowHeight=api.listRowHeight(m.listStyle.font);
        const extra=m.listStyle.layout==='vertical'?24:(b.width<360?16:8);
        assert.ok(m.height+m.taskRows*rowHeight+extra<=b.height+28*4);
        if (density===0) assert.equal(m.height,70);
        if (density===1) assert.ok(m.height<=118 && api.dayCellPlan(m.height,1).limit===1);
        if (density>1) {
          const dayPlan=api.dayCellPlan(m.height,density);
          assert.ok(dayPlan.limit>=1 && dayPlan.requiredHeight<=m.height);
        }
        const rowUnits=chosen.map(s=>s.plan.rows.reduce((n,row)=>n+row.lines,0));
        if(m.listStyle.layout==='vertical') assert.ok(rowUnits.reduce((a,b)=>a+b,0)<=m.taskRows);
        else assert.ok(rowUnits.every(n=>n<=m.taskRows));
        for (const spec of chosen) {
          assert.ok(spec.plan.rows.every(row=>row.used<=spec.width));
          assert.ok(spec.plan.rows.flatMap(row=>row.items).every(item=>item.lines<=3));
          if(spec.plan.shown<spec.items.length) assert.ok(api.overflowText(spec.items.length-spec.plan.shown,spec.truncated).includes('weitere'));
        }
      }
    }
  }
});

test('optional personal colors and time-critical importance are independent; old API is neutral',()=>{
  const base={color:"#C486AA",important:true,warning_minutes:60,attention_at:"2026-03-29T10:30:00Z",expires:false,done:false};
  const d=api.project(snapshot([],[
    {title:"Near",appearance:base},{title:"Ordinary",appearance:{...base,important:false}},
    {title:"Past",appearance:{...base,attention_at:"2026-03-29T09:00:00Z"}},
    {title:"Invalid",appearance:{...base,color:"url(bad)",attention_at:"invalid"}}
  ],[{title:"Old client"}]),now);
  const a=d.tasks.find(x=>x.title==="Near").appearance;
  assert.equal(a.color,"#C486AA"); assert.equal(a.near,true);assert.equal(a.overdue,false);
  assert.equal(d.tasks.find(x=>x.title==="Ordinary").appearance.near,false);
  assert.equal(d.tasks.find(x=>x.title==="Past").appearance.overdue,true);
  assert.equal(d.tasks.find(x=>x.title==="Invalid").appearance.color,"");
  assert.equal(d.tasks.find(x=>x.title==="Invalid").appearance.near,false);
  assert.equal(d.shopping[0].appearance,undefined);
  const w=widget(d,"extraLarge");
  const nodes=node=>node.children?[node,...node.children.flatMap(nodes)]:[node];
  const all=nodes(w);
  assert.ok(all.some(n=>n.borderWidth===2 && n.backgroundColor && n.backgroundColor.hex!=="#E8F0E8"));
  assert.ok(all.some(n=>n.text==="Near" && n.leftAligned===true));
});


test('V9 requests optional appearance and falls back only to a definite legacy read rejection', async()=>{
  const c=api.credentials('https://example.invalid/api/v1/widget/snapshot/','synthetic-device','synthetic-only');
  const start=api.berlinDate(new Date());
  const end=new Date(Date.parse(start+'T00:00:00Z')+31*86400000).toISOString().slice(0,10);
  const raw={...snapshot(),from:start,to_exclusive:end};
  const calls=[];
  let responses=[];
  ctx.Data={fromString:()=>({toBase64String:()=> 'synthetic'})};
  ctx.Request=class {
    constructor(url){this.url=url;calls.push(url);}
    async loadString(){
      const next=responses.shift();
      this.response={statusCode:next.code,url:next.url||this.url};
      return JSON.stringify(next.body);
    }
  };
  responses=[{code:200,body:raw}];
  await api.fetchSnapshot(c);
  assert.deepEqual(calls.splice(0),[c.url+'?days=31&appearance=1&assignment=1']);
  responses=[{code:400,body:{error:'invalid_query'}},{code:400,body:{error:'invalid_query'}},{code:200,body:raw}];
  await api.fetchSnapshot(c);
  assert.deepEqual(calls.splice(0),[c.url+'?days=31&appearance=1&assignment=1',c.url+'?days=31&appearance=1',c.url+'?days=31']);
  responses=[{code:401,body:{error:'device_unauthorized'}}];
  await assert.rejects(api.fetchSnapshot(c));
  assert.equal(calls.splice(0).length,1);
  responses=[{code:400,body:{error:'invalid_range'}}];
  await assert.rejects(api.fetchSnapshot(c));
  assert.equal(calls.splice(0).length,1);
  responses=[{code:400,body:{error:'invalid_query'},url:'https://other.invalid/'}];
  await assert.rejects(api.fetchSnapshot(c));
  assert.equal(calls.splice(0).length,1);
});

test('request redraw at the nearest important edge without postponing the regular refresh', () => {
  const at = +now + 11 * 60000;
  const appearance = {important:true, attention_at:new Date(at).toISOString(),
    warning_minutes:5, expires:true};
  const event = {...allDay('Event','2026-03-29','2026-03-30'),appearance,
    all_day:false, start_at:appearance.attention_at};
  const make = ms => api.project(snapshot([event]),new Date(ms));
  assert.equal(+api.nextRefresh(make(+now),+now),at-5*60000);
  assert.equal(+api.nextRefresh(make(at-5*60000),at-5*60000),at);
  assert.equal(+api.nextRefresh(make(at+1),at+1),at+1+15*60000);
  const t = {title:'Task',appearance:{...appearance,expires:false,warning_minutes:10}};
  const tasks = api.project(snapshot([event],[t]),now);
  assert.equal(+api.nextRefresh(tasks,+now),+now+60000);
  t.done = true;
  assert.equal(+api.nextRefresh(api.project(snapshot([],[t]),now),+now),+now+15*60000);
  assert.equal(+api.nextRefresh(null,+now),+now+15*60000);
  assert.equal(+api.nextRefresh(null,+now,true),+now+5*60000);
});

test('V12 scales the iPad calendar and lists to the known canvas, including landscape',()=>{
  const sizes=[
    [768,1024,604],[810,1080,639],[820,1180,685],[834,1194,685],
    [1024,1366,765],[1192,1590,830]
  ];
  const d=api.project({...snapshot([],Array.from({length:6},(_,i)=>({title:'Aufgabe '+i})),
    Array.from({length:3},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'},now);
  for(const [width,height,expected] of sizes){
    const base=api.widgetMetrics('extraLarge',{width,height});
    assert.equal(base.width,expected);
    assert.deepEqual(json(base),json(api.widgetMetrics('extraLarge',{width:height,height:width})));
    const m=api.adaptiveMetrics(d,'extraLarge',{width,height});
    assert.equal(m.height,70,'empty dates do not reserve height needed for lists');
    const cells=api.planDays(d.days,m.width);
    assert.ok(cells.reduce((sum,c)=>sum+c.width,0)+4*(cells.length-1)<=m.width);
    const specs=api.listPlans(d,m.width,m.taskRows,m.listStyle);
    if(m.listStyle.layout==='vertical') assert.ok(specs.every(s=>s.width===m.width));
    else assert.equal(specs.reduce((sum,s)=>sum+s.width,0)+8,m.width);
    assert.ok(specs.every(s=>s.plan.shown===s.items.length));
  }
});

test('V12 preserves bounded iPhone widgets and gives larger phones usable width',()=>{
  for(const [width,height,small,medium,largeHeight] of [
    [320,568,141,292,311],[375,812,155,329,345],
    [390,844,158,338,354],[414,896,169,360,379],[430,932,170,364,382]
  ]) {
    const screen={width,height}, s=api.widgetMetrics('small',screen),
      m=api.widgetMetrics('medium',screen), l=api.widgetMetrics('large',screen);
    assert.equal(s.width,small-28); assert.equal(m.width,medium-28);
    assert.equal(l.width,medium-28);
    assert.ok(l.height+28*4+16<=largeHeight);
    const d=api.project(snapshot([],Array.from({length:20},(_,i)=>({title:'Lange Aufgabe '+i})),
      [{title:'Artikel'}]),now);
    const chosen=api.adaptiveMetrics(d,'large',screen);
    const spec=api.listPlans(d,chosen.width,chosen.taskRows,chosen.listStyle);
    assert.ok(spec.every(x=>x.plan.rows.every(row=>row.used<=x.width)));
  }
  assert.equal(api.widgetMetrics('extraLarge',{width:999,height:1234}).width,600);
  assert.match(source,/else await w\.presentLarge\(\)/);
});
test('iPhone sparse calendar gives six task and four shopping titles readable space',()=>{
  const screen={width:393,height:852};
  const titles=['kurze Aufgabe','Termin koordinieren','Lange Aufgabenbezeichnung','Eintrag B','Nächste erledigen','Rest'];
  const shopping=['Lange Einkaufsliste','Milch kaufen','Ein Produkt mit längerem Namen','Lampe'];
  const d=api.project({...snapshot([],titles.map(title=>({title})),shopping.map(title=>({title}))),to_exclusive:'2026-04-29'},now);
  const m=api.adaptiveMetrics(d,'large',screen);
  assert.equal(m.height,70);
  const p=api.listPlans(d,m.width,m.taskRows,m.listStyle);
  assert.deepEqual(json(p.map(x=>x.plan.shown)),[6,4]);
  assert.deepEqual(json(p.flatMap(x=>x.plan.rows.flatMap(row=>row.items.map(i=>i.label)))),[...titles,...shopping]);
});

test('overflow counts omitted titles rather than pretending truncated labels are complete',()=>{
  const style={font:14,strictTitles:true,layout:'vertical',stacked:false};
  const impossible={title:'W'.repeat(150),date:null};
  const d=api.project(snapshot([],[impossible,{title:'Kurzer Eintrag'},{title:'Noch ein kurzer Eintrag'}],
    [{title:'Einkauf'}]),now);
  const plans=api.listPlans(d,280,3,style);
  const tasks=plans[0];
  assert.ok(!tasks.plan.rows.flatMap(row=>row.items).some(i=>i.label===impossible.title));
  assert.ok(tasks.plan.shown>0);
  assert.ok(api.overflowText(tasks.items.length-tasks.plan.shown,tasks.truncated).includes('weitere'));
  assert.ok(plans.every(p=>p.plan.rows.every(row=>row.used<=p.width)));
});

test('asymmetric demand can choose stacked sections or allocate wider shopping space',()=>{
  const screen={width:393,height:852};
  const d=api.project(snapshot([],[{title:'Kurz'}],
    Array.from({length:7},(_,i)=>({title:'Lange Einkaufsbezeichnung '+i}))),now);
  const m=api.adaptiveMetrics(d,'large',screen), p=api.listPlans(d,m.width,m.taskRows,m.listStyle);
  assert.equal(p[0].plan.shown,1);
  assert.ok(p[1].plan.shown>=4);
  assert.ok(m.listStyle.layout==='vertical'||p[1].width>=p[0].width);
});
test('later calendar entries do not consume visible layout space with a global overflow label',()=>{
  const screen={width:393,height:852};
  const d=api.project({...snapshot([
    allDay('Langer Kalendereintrag Nummer eins','2026-03-29','2026-03-30'),
    allDay('Langer Kalendereintrag Nummer zwei','2026-03-30','2026-03-31'),
    allDay('Langer Kalendereintrag Nummer sieben','2026-04-04','2026-04-05')
  ],[{title:'Aufgabe'}],[{title:'Einkauf'}]),to_exclusive:'2026-04-29'},now);
  const old=ctx.Device.screenSize;ctx.Device.screenSize=()=>screen;
  try {
    const m=api.adaptiveMetrics(d,'large',screen),cells=api.planDays(d.days,m.width);
    assert.ok(cells.length>=2 && cells.length<7);
    assert.equal(d.days.slice(cells.length).reduce((n,day)=>n+api.dayEntries(day).length,0),1);
    const baseline=api.project({...snapshot([
      allDay('Langer Kalendereintrag Nummer eins','2026-03-29','2026-03-30'),
      allDay('Langer Kalendereintrag Nummer zwei','2026-03-30','2026-03-31')
    ],[{title:'Aufgabe'}],[{title:'Einkauf'}]),to_exclusive:'2026-04-29'},now);
    const labelsShown=labels(widget(d,'large'));
    assert.deepEqual(labelsShown,labels(widget(baseline,'large')));
    assert.deepEqual(json(m),json(api.adaptiveMetrics(baseline,'large',screen)));
    assert.ok(!labelsShown.some(t=>t.includes('weitere Kalendereinträge')));
    assert.ok(!labelsShown.includes('Langer Kalendereintrag Nummer sieben'));
    const base=api.widgetMetrics('large',screen);
    const extra=m.listStyle.layout==='vertical'?24:16;
    assert.ok(m.height+m.taskRows*api.listRowHeight(m.listStyle.font)+extra<=base.height+28*4);
    const empty=api.project({...snapshot(),to_exclusive:'2026-04-29'},now);
    assert.ok(!labels(widget(empty,'large')).some(x=>x.includes('Kalendereinträge')));
  } finally {ctx.Device.screenSize=old;}
});
test('Codex counterexample reserves space for the date header, multiline chips and overflow',()=>{
  const screen={width:393,height:852};
  const events=Array.from({length:3},(_,i)=>allDay('Langer Kalendertermin mit mehreren Worten '+i,'2026-03-29','2026-03-30'));
  const d=api.project({...snapshot(events,Array.from({length:6},(_,i)=>({title:'Aufgabe '+i})),
    Array.from({length:4},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'},now);
  const old=ctx.Device.screenSize;ctx.Device.screenSize=()=>screen;
  try {
    assert.equal(api.dayCellPlan(150,3).limit,1,'150 points cannot fit two multiline chips plus overflow');
    assert.equal(api.dayCellPlan(176,3).limit,2);
    const m=api.adaptiveMetrics(d,'large',screen), plan=api.dayCellPlan(m.height,3);
    const shown=labels(widget(d,'large'));
    assert.ok(plan.requiredHeight<=m.height);
    assert.equal(shown.filter(t=>t.startsWith('Langer Kalendertermin')).length,plan.limit);
    if(plan.limit<3) assert.ok(shown.includes(`+${3-plan.limit} weitere`));
    const list=api.listPlans(d,m.width,m.taskRows,m.listStyle);
    assert.ok(list.every(z=>z.plan.shown>0));
  } finally {ctx.Device.screenSize=old;}
});

test('compact widgets preserve today and fetch time without a global calendar overflow summary',()=>{
  const screen={width:393,height:852};
  const today={title:'Termin heute',start:'2026-03-29',end:'2026-03-30',start_at:'2026-03-29T12:30:00Z',all_day:false};
  const distant=allDay('Späterer Termin','2026-04-20','2026-04-21');
  const old=ctx.Device.screenSize;ctx.Device.screenSize=()=>screen;
  try {
    for(const family of ['medium','small']) for(const shopping of [[],[{title:'Artikel'}]]) {
      const tasks=[{title:'Aufgabe eins'},{title:'Aufgabe zwei'}];
      const data=api.project({...snapshot([today,distant],tasks,shopping),to_exclusive:'2026-04-29'},now);
      const baseline=api.project({...snapshot([today],tasks,shopping),to_exclusive:'2026-04-29'},now);
      const result=labels(widget(data,family)), base=labels(widget(baseline,family));
      assert.ok(base.includes('Termin heute'));
      assert.ok(result.includes('Termin heute'),family+' retains today');
      assert.ok(result.some(t=>t.includes('14:30')));
      assert.deepEqual(result,base,family+' later calendar entries take no row or metadata space');
      assert.ok(result.some(t=>/\d{2}\.\d{2}\.?.*\d{2}:\d{2}/.test(t)),family+' shows fetch time');
      assert.ok(!result.some(t=>/^\+1 weitere (Termine )?· /.test(t)));
      assert.ok(!result.includes('Späterer Termin'));
    }
  } finally {ctx.Device.screenSize=old;}
});

test('compact busy days preserve at least one entry and exact local overflow',()=>{
  const screen={width:393,height:852};
  const events=[{title:'Erster Termin',start:'2026-03-29',end:'2026-03-30',start_at:'2026-03-29T12:30:00Z',all_day:false},
    allDay('Zweiter Termin','2026-03-29','2026-03-30'),allDay('Dritter Termin','2026-03-29','2026-03-30')];
  const old=ctx.Device.screenSize;ctx.Device.screenSize=()=>screen;
  try {
    assert.equal(api.dayCellPlan(82,3).limit,1);
    assert.ok(api.dayCellPlan(105,3).limit>=1);
    for(const family of ['medium','small']) for(const shopping of [[],[{title:'Artikel'}]]) {
      const data=api.project({...snapshot(events,[{title:'Aufgabe'}],shopping),to_exclusive:'2026-04-29'},now);
      const result=labels(widget(data,family));
      const shown=result.filter(t=>events.some(e=>e.title===t));
      assert.ok(shown.length>=1,family+' retains a visible appointment');
      if(shown.length<events.length) assert.ok(result.includes('+'+(events.length-shown.length)+' weitere'));
    }
  } finally {ctx.Device.screenSize=old;}
});

test('assignment shows a name and a valid independent color in widget chips', () => {
  const assignment = {state:'assigned', label:'Nicole', color:'#00AABB'};
  const data = api.project(snapshot([], [{title:'Wäsche', assignment}], [{title:'Milch',quantity:'1',assignment}]), now);
  assert.equal(api.formatTaskLine(data.tasks[0]), 'Wäsche · Nicole');
  assert.equal(api.formatShoppingLine(data.shopping[0]), 'Milch · Nicole · 1');
  assert.equal(data.tasks[0].assignment.color, '#00AABB');
});

test('unassigned rows preserve their original labels and packing', () => {
  const free = {state:'unassigned',label:'Unbesetzt',color:''};
  const items = Array.from({length:10}, (_,i)=>({title:'Artikel '+i, quantity:'', assignment:free}));
  const plain = items.map(({assignment,...item})=>item);
  const a = api.project(snapshot([],[],items),now);
  const b = api.project(snapshot([],[],plain),now);
  assert.deepEqual(JSON.parse(JSON.stringify(a.shopping)),JSON.parse(JSON.stringify(b.shopping)));
  assert.equal(api.formatShoppingLine(a.shopping[0]),'Artikel 0');
});

test('compact day widths and German month names only once per visible month',()=>{
  const d=api.project({...snapshot([allDay('Kurz','2026-03-29','2026-03-30'),allDay('Deutlich längerer Kalendereintrag','2026-03-30','2026-03-31')]),to_exclusive:'2026-04-29'},now);
  const cells=api.planDays(d.days,685), roomy=api.planDays(d.days,900);
  assert.ok(cells[0].width<cells[1].width);
  assert.deepEqual(json(cells.map(c=>c.width)),json(roomy.slice(0,cells.length).map(c=>c.width)));
  assert.deepEqual(json(cells.slice(0,5).map(c=>c.monthLabel)),['März','','','April','']);
  const texts=labels(widget(d,'extraLarge'));
  assert.equal(texts.filter(x=>x==='März').length,1);
  assert.equal(texts.filter(x=>x==='April').length,1);
});
test('one list count and no misleading global truncation indicator',()=>{
  const raw={...snapshot([allDay('Kurz','2026-03-29','2026-03-30')],Array.from({length:50},(_,i)=>({title:'Aufgabe '+i})),Array.from({length:4},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'};
  raw.tasks.truncated=true;
  const d=api.project(raw,now),m=api.adaptiveMetrics(d,'extraLarge',{width:820,height:1180});
  const texts=labels(widget(d,'extraLarge'));
  assert.equal(texts.filter(x=>/^≥/.test(x)).length,1);
  const taskSpec=api.listPlans(d,m.width,m.taskRows,m.listStyle).find(x=>x.title==='Aufgaben');
  assert.ok(taskSpec.plan.shown>11);
  assert.ok(texts.includes('≥'+(51-taskSpec.plan.shown)+' weitere'));
  assert.equal(m.height,70);
  assert.ok(!texts.some(x=>x.includes('unvollständig')||x.includes('Kalenderdaten begrenzt')));
  raw.events.truncated=true;
  assert.ok(labels(widget(api.project(raw,now),'extraLarge')).some(x=>x.includes('Kalenderdaten begrenzt')));
});

