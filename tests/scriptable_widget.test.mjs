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
  addText(text) { const t = { text }; this.children.push(t); return t; }
  addSpacer() {}
  layoutHorizontally() { this.horizontal = true; }
  layoutVertically() { this.horizontal = false; }
  centerAlignContent() {}
  topAlignContent() {}
  setPadding(...padding) { this.padding = padding; }
}
class Color { static dynamic(a) { return a; } }
class Size { constructor(width, height) { Object.assign(this, {width, height}); } }
const keychain = new Map();
const ctx = vm.createContext({
  ListWidget: Stack, Color, Size, Font: { semiboldSystemFont: n => n, systemFont: n => n },
  Device: { screenSize: () => ({width:820,height:1180}) },
  Keychain: { contains: k => keychain.has(k), get: k => keychain.get(k) }
});
vm.runInContext(body + '\nthis.api={project, planDays, planTasks, listPlans, makeWidget, widgetMetrics, formatShoppingLine, overflowText, loadConfig, endpoint, credentials, dayEntries, adaptiveMetrics, listRowBudget, orderedEvents, formatTaskLine};', ctx);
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
  assert.ok(texts.includes('+1 weitere'));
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
  assert.ok(+w.refreshAfterDate-Date.now()>29*60000);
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
      assert.ok(texts.some(x=>x.startsWith('Artikel 0')));
      assert.ok(texts.some(x=>x.includes('≥')));
      assert.ok(texts.some(x=>x.includes('unvollständig')));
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
    assert.ok(chosen.height+28*chosen.taskRows<=base.height+28*4);
    assert.ok(api.listPlans(data,chosen.width,chosen.taskRows)[0].plan.shown>api.listPlans(data,base.width,4)[0].plan.shown);
    const dense=api.project(snapshot([allDay('Erster','2026-03-29','2026-03-30'),allDay('Zweiter','2026-03-29','2026-03-30')],tasks),now);
    const full=api.adaptiveMetrics(dense,family,screen);
    assert.equal(full.height,base.height);
    assert.equal(full.taskRows,4);
  }
  const sparse=api.project(snapshot([],[]),now);
  assert.equal(api.adaptiveMetrics(sparse,'extraLarge',screen).height,api.widgetMetrics('extraLarge',screen).height);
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
