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
  // iOS does not document the least length of a flexible spacer; assume 8 pt.
  addSpacer(size) { this.children.push({spacer:size ?? 8, flexible:size === undefined}); }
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
  Keychain: { contains: k => keychain.has(k), get: k => keychain.get(k), set: (k,v) => keychain.set(k,v), remove: k => keychain.delete(k) }
});
vm.runInContext(body + '\nthis.api={nextRefresh, project, planDays, planTasks, planLists, planLayout, measureCell, makeWidget, widgetMetrics, formatShoppingLine, overflowText, loadConfig, endpoint, credentials, dayEntries, textWidth, wrappedLines, lineHeight, rowHeight, orderedEvents, formatTaskLine, fetchSnapshot, berlinDate, pageData, readView, saveView, loadView, viewKey, clearConfig};', ctx);
const api = ctx.api;
const now = new Date('2026-03-29T10:00:00Z'); // Berlin DST transition
const group = (items = [], truncated = false) => ({items,truncated});
const allDay = (title, start, end) => ({title,start,end,all_day:true});
const snapshot = (events=[], tasks=[], shopping=[], shoppingTruncated=false) => ({
  schema_version:1, display_zone:'Europe/Berlin', from:'2026-03-29', to_exclusive:'2026-04-05',
  events:group(events), tasks:group(tasks), shopping:group(shopping,shoppingTruncated)
});
const labels = node => node.children ? node.children.flatMap(labels) : 'text' in node ? [node.text] : [];
const widget = (data, family) => api.makeWidget({home:'https://example.invalid/'},data,null,family);
const IPAD = {width:820,height:1180}, IPHONE = {width:393,height:852};
const onScreen = (screen, run) => {
  const old = ctx.Device.screenSize; ctx.Device.screenSize = () => screen;
  try { return run(); } finally { ctx.Device.screenSize = old; }
};
// Height of the drawn stacks, independent of the planner's own sums: every
// text at its full line limit plus the padding, spacing and spacers drawn.
const drawnHeight = node => {
  if ('spacer' in node) return node.spacer;
  if ('text' in node) return node.lineLimit*api.lineHeight(node.font);
  const [top,,bottom] = node.padding || [0,0,0], inner = node.children.map(drawnHeight);
  const content = node.horizontal ? Math.max(0,...inner) : inner.reduce((a,b)=>a+b,0)+node.spacing*Math.max(0,inner.length-1);
  return node.size && node.size.height ? node.size.height : top+bottom+content;
};
const cellContent = cell => drawnHeight({...cell,size:null,spacing:cell.spacing,children:cell.children.filter(c=>!('spacer' in c))});
const checkLayout = (d, family, screen, note = '') => {
  const plan = api.planLayout(d,family,screen), {calendar, lists, box} = plan;
  const w = onScreen(screen,()=>widget(d,family));
  assert.equal(calendar.cells.reduce((n,c)=>n+c.width,0)+4*(calendar.cells.length-1),box.width,note+' strip ends flush');
  assert.ok(lists,note+' lists keep room');
  assert.ok(drawnHeight(w)<=box.height+16,note+' nothing drawn below the widget');
  for (const cell of w.children[0].children) assert.ok(drawnHeight({...cell,size:null})<=cell.size.height-1,note+' no day squeezes its text');
  const cells = w.children[0].children;
  assert.equal(Math.max(...cells.map(cellContent))+2,calendar.height,note+' strip is as tall as its fullest day');
  for (const cell of calendar.cells) for (const chip of cell.chips || []) {
    const word = Math.max(...chip.entry.title.split(/ |(?<=\p{L}-)(?=\p{L})/u).map(t=>api.textWidth(t,11,true)));
    assert.ok(Math.min(150,word,box.width-18)<=cell.width-18,note+' whole words in the calendar');
  }
  // Free height never remains below a visible day that hides or cuts an entry,
  // unless a single long word needs more width than the day has.
  const spare = box.height-6-calendar.height-lists.height;
  for (const cell of calendar.cells) {
    const hidden = api.dayEntries(cell.day).filter(e=>!(cell.chips || []).some(chip=>chip.entry===e && !chip.cut));
    const fits = hidden.filter(e=>Math.max(...e.title.split(' ').map(t=>api.textWidth(t,11,true)))<=cell.width-18);
    const chip = Math.max(0,...fits.map(e=>19+13.5*api.wrappedLines(e.title,cell.width-18,11,true)));
    if (fits.length) assert.ok(spare+calendar.height<cellContent(cells[calendar.cells.indexOf(cell)])+2+chip,note+' free height completes the visible days');
  }
  const texts = labels(w);
  calendar.cells.forEach((cell,i)=>{
    const hidden = api.dayEntries(cell.day).length-(cell.chips || []).length;
    assert.deepEqual(labels(cells[i]).filter(t=>/^\+\d+ weitere$/.test(t)),hidden?[`+${hidden} weitere`]:[],note+' exact count per day');
  });
  for (const spec of lists.specs) {
    const hidden = spec.items.length-spec.plan.shown;
    assert.equal(spec.plan.rows.reduce((n,row)=>n+row.items.length,0),spec.plan.shown);
    assert.ok(spec.plan.rows.every(row=>row.used<=spec.width));
    const at = texts.indexOf(spec.title), count = texts[at+1];
    assert.equal(texts.lastIndexOf(spec.title),at);
    assert.equal(count.replace(' weitere',''),spec.truncated?`≥${hidden+1}`:hidden?`+${hidden}`:String(spec.items.length),note+' one count per list');
  }
  return plan;
};
const json = x => JSON.parse(JSON.stringify(x));

test('open shopping titles and optional quantities, done rows excluded', () => {
  const d = api.project(snapshot([],[],[{title:' Testbrot  ',quantity:' 2 Stück '},
    {title:'Testapfel',quantity:''},{title:'Abgehakt',done:true}]),now);
  assert.deepEqual(json(d.shopping).map(({key,...item})=>item), [{title:'Testbrot',quantity:'2 Stück'},{title:'Testapfel',quantity:''}]);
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
  const {specs}=api.planLayout(d,'extraLarge',IPAD).lists;
  assert.deepEqual(json(specs.map(s=>[s.kind,s.width])),[['tasks',689]]);
  const w=widget(d,'extraLarge');
  assert.ok(labels(w).includes('Aufgaben'));
  assert.ok(labels(w).includes('Testaufgabe'));
  assert.ok(!labels(w).includes('Einkäufe'));
  assert.equal(w.url,'https://example.invalid/');
  assert.ok(+w.refreshAfterDate-Date.now()>14*60000);
});

test('large, medium, small and extraLarge retain visible labels within one height budget', () => {
  const tasks=Array.from({length:50},(_,i)=>({title:'Aufgabe '+i+' '+ 'W'.repeat(i%3===0?145:5),due:null}));
  const shopping=Array.from({length:50},(_,i)=>({title:'Artikel '+i+' '+ 'Ä'.repeat(i%4===0?135:4),quantity:'M'.repeat(100)}));
  const d=api.project(snapshot([],tasks,shopping,true),now);
  for (const screen of [IPAD,{width:768,height:1024}]) {
    for (const family of ['extraLarge','large','medium','small']) {
      const {lists,box}=checkLayout(d,family,screen,family);
      if (family!=='small') {
        assert.equal(lists.specs.length,2);
        if (lists.layout==='horizontal') assert.equal(lists.specs.reduce((n,x)=>n+x.width,0)+8,box.width);
      }
      for (const spec of lists.specs) assert.ok(spec.plan.shown>=1 && spec.plan.shown<50);
      const texts=onScreen(screen,()=>labels(widget(d,family)));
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

test('rows follow the free height: an emptier calendar gives lists more, and no further row would fit',()=>{
  const tasks=Array.from({length:50},(_,i)=>({title:'Aufgabe Nummer '+(10+i),due:null}));
  const events=n=>Array.from({length:n},(_,i)=>allDay('Termin '+i,'2026-03-29','2026-03-30'));
  for (const screen of [IPAD,IPHONE]) for (const family of screen===IPAD?['extraLarge','large']:['large']) {
    const shown=[0,1,3].map(n=>{
      const {calendar,lists,box}=checkLayout(api.project(snapshot(events(n),tasks),now),family,screen,family+n);
      const [spec]=lists.specs;
      assert.ok(spec.plan.shown<50);
      const free=box.height-calendar.height-6-lists.height;
      assert.ok(free<api.rowHeight(1,lists.font)+4,`${family}: ${free} pt left although titles are hidden`);
      return {shown:spec.plan.shown,height:calendar.height};
    });
    assert.ok(shown[0].shown>=shown[1].shown && shown[1].shown>=shown[2].shown);
    // A taller strip costs titles once it takes a whole list row.
    assert.ok(shown[0].shown>shown[2].shown || shown[2].height-shown[0].height<api.rowHeight(1,14)+4);
    assert.ok(shown[0].height<shown[1].height && shown[1].height<shown[2].height);
  }
  assert.equal(api.planLayout(api.project(snapshot(),now),'extraLarge',IPAD).calendar.height,55);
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


test('sparse real-world shape uses readable lists, complete titles and section links',()=>{
  const raw={...snapshot([],[
    {title:'Fällige Aufgabe',due:'2026-04-03'},{title:'Zweite Aufgabe'},{title:'Dritte Aufgabe'}
  ],[{title:'Erster Artikel'},{title:'Zweiter Artikel'},{title:'Dritter Artikel'}]),
    to_exclusive:'2026-04-29'};
  const d=api.project(raw,now), {lists,calendar}=checkLayout(d,'extraLarge',IPAD);
  assert.equal(lists.font,14);
  assert.ok(calendar.cells.length>=12,'empty days leave room for later ones');
  assert.deepEqual(json(lists.specs.map(s=>s.plan.shown)),[3,3]);
  assert.ok(lists.specs.every(s=>s.plan.rows.every(row=>row.lines===1)));
  const nodes=node=>node.children?[node,...node.children.flatMap(nodes)]:[node];
  const all=nodes(widget(d,'extraLarge'));
  assert.ok(all.some(n=>n.text==='03.04. · Fällige Aufgabe' && n.font===14));
  assert.ok(all.some(n=>n.text==='Fällig'));
  assert.ok(all.some(n=>n.text==='Zweiter Artikel' && n.font===14));
  assert.ok(all.some(n=>n.url==='https://example.invalid/?section=tasks'));
  assert.ok(all.some(n=>n.url==='https://example.invalid/?section=shopping'));
});

test('planned and drawn layout agree for sparse, busy and packed calendars in every size',()=>{
  const names=['Müll','Klavierunterricht','Elternabend in der Grundschule','Geburtstagsgeschenk besorgen'];
  const on=(i,o)=>{ const a=new Date(Date.parse('2026-03-29T00:00:00Z')+o*86400000), b=new Date(+a+86400000);
    return allDay(names[i%4],a.toISOString().slice(0,10),b.toISOString().slice(0,10)); };
  const calendars={empty:[],today:[0,1,2,3,4,5].map(i=>on(i,0)),later:[on(2,1),on(3,1),on(1,4)],
    packed:Array.from({length:45},(_,i)=>on(i,i%15))};
  for (const [screen,families] of [[IPAD,['extraLarge','large','medium','small']],[{width:1032,height:1376},['extraLarge']],
    [IPHONE,['large','medium','small']],[{width:320,height:568},['large','medium','small']]]) {
    for (const family of families) for (const [name,events] of Object.entries(calendars)) for (const size of [0,1,7,50]) {
      const tasks=Array.from({length:size},(_,i)=>({title:names[(i+1)%4]+' '+i,due:i<2?'2026-03-'+(28+i):null}));
      const shopping=Array.from({length:size},(_,i)=>({title:'Artikel '+i,quantity:i%3?'':'2 Packungen'}));
      const d=api.project({...snapshot(events,tasks,shopping,size===50),to_exclusive:'2026-04-29'},now);
      const {lists}=checkLayout(d,family,screen,`${screen.width} ${family} ${name} ${size}`);
      // The smallest iPhone's small widget has no room for a row below a busy day.
      if (size && !(screen.width===320 && family==='small')) for (const spec of lists.specs) assert.ok(spec.plan.shown>0,`${family} ${name} ${size} shows ${spec.kind}`);
    }
  }
});

test('overdue and today tasks are never displaced by shorter ones',()=>{
  const tasks=[{title:'Steuerunterlagen vollständig sortieren',due:'2026-03-27'},{title:'Müll rausbringen',due:'2026-03-29'},
    ...Array.from({length:12},(_,i)=>({title:'Kurz '+i}))];
  const d=api.project(snapshot([],tasks,Array.from({length:12},(_,i)=>({title:'Artikel '+i}))),now);
  for (const [screen,family] of [[IPAD,'extraLarge'],[IPAD,'large'],[IPHONE,'large'],[IPHONE,'medium']]) {
    const spec=checkLayout(d,family,screen,family).lists.specs.find(s=>s.kind==='tasks');
    assert.equal(spec.plan.rows[0].items[0].urgency,'overdue',family);
    if (family!=='medium') assert.equal(spec.plan.rows.flatMap(r=>r.items).filter(i=>['overdue','today'].includes(i.urgency)).length,2,family);
  }
});

test('spare width goes to a further day and hidden entries use height that is already there',()=>{
  const d=api.project({...snapshot([allDay('Elternabend in der Grundschule','2026-03-29','2026-03-30'),
    allDay('Silvester bei Oma','2026-03-31','2026-04-01'),allDay('Neujahr','2026-04-01','2026-04-02')]),to_exclusive:'2026-04-29'},now);
  const wide=api.planDays(d.days,320,{cap:148}), narrow=api.planDays(d.days,320,{cap:60});
  assert.ok(narrow.cells.length>wide.cells.length,'narrower wrapped titles make room for later days');
  const chosen=api.planLayout(d,'large',IPHONE).calendar;
  assert.ok(chosen.cells.length>=4);
  const busy=api.project(snapshot([allDay('Sehr langer Termin über mehrere Zeilen','2026-03-29','2026-03-30'),
    allDay('Yoga','2026-03-30','2026-03-31'),allDay('Chor','2026-03-30','2026-03-31')]),now);
  const {cells}=api.planDays(busy.days,200,{cap:60,limit:1});
  assert.equal(cells[1].chips.length,2);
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

test('scales to the known canvas including landscape; unlisted screens use the next smaller one',()=>{
  const sizes=[
    [768,1024,608],[810,1080,643],[820,1180,689],[834,1194,689],
    [1024,1366,769],[1192,1590,834],
    [834,1210,689],[1032,1376,769] // iPad Pro M4, not in Apple's table
  ];
  const d=api.project({...snapshot([],Array.from({length:6},(_,i)=>({title:'Aufgabe '+i})),
    Array.from({length:3},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'},now);
  for(const [width,height,expected] of sizes){
    const base=api.widgetMetrics('extraLarge',{width,height});
    assert.equal(base.width,expected);
    assert.deepEqual(json(base),json(api.widgetMetrics('extraLarge',{width:height,height:width})));
    const {calendar,lists}=checkLayout(d,'extraLarge',{width,height});
    assert.equal(calendar.height,55,'empty dates do not reserve height needed for lists');
    assert.ok(lists.specs.every(s=>s.plan.shown===s.items.length));
  }
  assert.deepEqual(json(api.widgetMetrics('large',{width:402,height:874})),json(api.widgetMetrics('large',IPHONE)));
  assert.ok(api.widgetMetrics('large',{width:300,height:500}).width>0);
});

test('bounded iPhone widgets give larger phones usable width',()=>{
  for(const [width,height,small,medium,largeHeight] of [
    [320,568,141,292,311],[375,812,155,329,345],
    [390,844,158,338,354],[414,896,169,360,379],[430,932,170,364,382]
  ]) {
    const screen={width,height}, size=f=>json(api.widgetMetrics(f,screen));
    assert.deepEqual(size('small'),{width:small-26,height:small-18});
    assert.deepEqual(size('medium'),{width:medium-26,height:small-18});
    assert.deepEqual(size('large'),{width:medium-26,height:largeHeight-18});
    const d=api.project(snapshot([],Array.from({length:20},(_,i)=>({title:'Lange Aufgabe '+i})),
      [{title:'Artikel'}]),now);
    checkLayout(d,'large',screen);
  }
  assert.match(source,/else await w\.presentLarge\(\)/);
});

test('iPhone sparse calendar gives six task and four shopping titles readable space',()=>{
  const titles=['kurze Aufgabe','Termin koordinieren','Lange Aufgabenbezeichnung','Eintrag B','Nächste erledigen','Rest'];
  const shopping=['Lange Einkaufsliste','Milch kaufen','Ein Produkt mit längerem Namen','Lampe'];
  const d=api.project({...snapshot([],titles.map(title=>({title})),shopping.map(title=>({title}))),to_exclusive:'2026-04-29'},now);
  const {calendar,lists}=checkLayout(d,'large',IPHONE);
  assert.equal(calendar.height,55);
  assert.deepEqual(json(lists.specs.map(x=>x.plan.shown)),[6,4]);
  assert.deepEqual(json(lists.specs.flatMap(x=>x.plan.rows.flatMap(row=>row.items.map(i=>i.label)))).sort(),[...titles,...shopping].sort());
});

test('a title without room is counted, not cut; gaps are filled without reordering dated tasks',()=>{
  const plan=(items,width,budget)=>api.planTasks(items,width,budget,api.formatTaskLine,14);
  const impossible={title:'W'.repeat(150),date:null};
  const p=plan([impossible,{title:'Kurzer Eintrag'},{title:'Noch ein kurzer Eintrag'}],240,80);
  assert.deepEqual(json(p.rows.flatMap(r=>r.items.map(i=>i.label))),['Kurzer Eintrag','Noch ein kurzer Eintrag']);
  assert.equal(p.shown,2);
  const article={title:'Frische Vollmilch',quantity:'Familienpackung'};
  const narrow=api.planTasks([article],115,80,api.formatShoppingLine,12,'–');
  assert.deepEqual(json(narrow.rows[0].items.map(i=>[i.label,i.lines])),[['Frische Vollmilch',2]],'a dropped quantity no longer counts');
  const long='Eine deutlich längere Aufgabe hier', dated=t=>({title:t,date:'2026-04-02',urgency:'later'});
  const free=plan([{title:'Kurz'},{title:long},{title:'Rest'}],300,80);
  assert.deepEqual(json(free.rows.map(r=>r.items.map(i=>i.label))),[['Kurz','Rest'],[long]]);
  const fixed=plan([dated('Kurz'),dated(long),dated('Rest')],320,120);
  assert.deepEqual(json(fixed.rows.map(r=>r.items.length)),[1,1,1]);
});

test('free height below the lists completes a full day before a further day is shown',()=>{
  // One day with several deadlines, single entries on others, short lists.
  const tasks=['Referat-Entwurf abgeben','Sozialkunde-Präsentation abgeben','anna schmidt'].map(title=>({title,due:'2026-04-03'}));
  for (const title of ['zelt','Lied fertigstellen','Stehlampe','hamburger hafen','martina','kopierladen','jonas','brief abholen','drogerie martina']) tasks.push({title});
  const events=[allDay('paul anrufen','2026-03-30','2026-03-31'),allDay('martina drogerie','2026-03-31','2026-04-01'),
    {title:'Chor',start:'2026-04-04',end:'2026-04-05',start_at:'2026-04-04T17:40:00Z',end_at:'2026-04-04T18:40:00Z',all_day:false},
    allDay('abo kündigen','2026-04-05','2026-04-06'),allDay('Zahnarzt','2026-04-06','2026-04-07')];
  const d=api.project({...snapshot(events,tasks,[{title:'dvd spieler'},{title:'rucksack leder'},{title:'stehlampe'},{title:'kerzen'}]),to_exclusive:'2026-04-29'},now);
  const {calendar,lists}=checkLayout(d,'extraLarge',IPAD);
  const full=calendar.cells.find(c=>c.day.deadlines.length===3);
  assert.equal(full.chips.length,3);
  assert.ok(calendar.cells.every(c=>api.dayEntries(c.day).length===(c.chips || []).length && (c.chips || []).every(chip=>!chip.cut)));
  assert.ok(calendar.cells.length>=8,'later days stay visible');
  assert.deepEqual(json(lists.specs.map(s=>s.plan.shown)),[12,4]);
  assert.ok(lists.inHead,'the time needs no line of its own');
  assert.ok(!labels(widget(d,'extraLarge')).some(t=>/weitere$/.test(t)));
});

test('hyphenated words wrap after the hyphen, numbers do not',()=>{
  const w=api.textWidth('Sozialkunde-',11,true)+2;
  assert.equal(api.wrappedLines('Zu Sozialkunde-Referat',w+api.textWidth('Zu ',11,true)+4,11,true),2);
  assert.equal(api.wrappedLines('10-12',api.textWidth('10-12',11,true)-1,11,true),2);
  assert.equal(api.wrappedLines('ab 2026-04',api.textWidth('ab 2026-',11,true)+4,11,true),2);
});

test('asymmetric demand can choose stacked sections or allocate wider shopping space',()=>{
  const d=api.project(snapshot([],[{title:'Kurz'}],
    Array.from({length:7},(_,i)=>({title:'Lange Einkaufsbezeichnung '+i}))),now);
  const {lists}=checkLayout(d,'large',IPHONE), p=lists.specs;
  assert.deepEqual(json(p.map(s=>s.plan.shown)),[1,7]);
  assert.ok(lists.layout==='vertical'||p[1].width>=p[0].width);
});

test('entries beyond the visible days change neither layout nor labels',()=>{
  const near=[allDay('Langer Kalendereintrag Nummer eins','2026-03-29','2026-03-30'),
    allDay('Langer Kalendereintrag Nummer zwei','2026-03-30','2026-03-31')];
  const make=events=>api.project({...snapshot(events,[{title:'Aufgabe'}],[{title:'Einkauf'}]),to_exclusive:'2026-04-29'},now);
  const base=make(near), far=make([...near,allDay('Später Eintrag','2026-04-20','2026-04-21')]);
  const plan=checkLayout(far,'large',IPHONE);
  assert.ok(plan.calendar.cells.length>=2 && plan.calendar.cells.length<20);
  assert.deepEqual(onScreen(IPHONE,()=>labels(widget(far,'large'))),onScreen(IPHONE,()=>labels(widget(base,'large'))));
  assert.equal(plan.calendar.height,api.planLayout(base,'large',IPHONE).calendar.height);
});

test('several long entries: drawn chips match the plan and hidden ones are counted once',()=>{
  const events=Array.from({length:3},(_,i)=>allDay('Langer Kalendertermin mit mehreren Worten '+i,'2026-03-29','2026-03-30'));
  const d=api.project({...snapshot(events,Array.from({length:6},(_,i)=>({title:'Aufgabe '+i})),
    Array.from({length:4},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'},now);
  const {calendar,lists}=checkLayout(d,'large',IPHONE);
  const shown=onScreen(IPHONE,()=>labels(widget(d,'large'))).filter(t=>t.startsWith('Langer Kalendertermin')).length;
  assert.equal(shown,calendar.cells[0].chips.length);
  assert.ok(shown>=2);
  assert.ok(lists.specs.every(z=>z.plan.shown===z.items.length));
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

test('day widths follow their content, German month names appear once per visible month',()=>{
  const d=api.project({...snapshot([allDay('Kurz','2026-03-29','2026-03-30'),allDay('Deutlich längerer Kalendereintrag','2026-03-30','2026-03-31')]),to_exclusive:'2026-04-29'},now);
  const {cells}=api.planDays(d.days,689);
  assert.ok(cells[0].width<cells[1].width && cells[2].width<cells[0].width);
  assert.equal(cells.reduce((n,c)=>n+c.width,0)+4*(cells.length-1),689);
  // Only width too small for one more day is spread, and evenly.
  assert.ok(cells.slice(4).every(c=>c.width<34+38/cells.length+1));
  assert.deepEqual(json(cells.slice(0,5).map(c=>c.monthLabel)),['März','','','April','']);
  const texts=labels(widget(d,'extraLarge'));
  assert.equal(texts.filter(x=>x==='März').length,1);
  assert.equal(texts.filter(x=>x==='April').length,1);
});

test('one list count and no misleading global truncation indicator',()=>{
  const raw={...snapshot([allDay('Kurz','2026-03-29','2026-03-30')],Array.from({length:50},(_,i)=>({title:'Aufgabe '+i})),Array.from({length:4},(_,i)=>({title:'Artikel '+i}))),to_exclusive:'2026-04-29'};
  raw.tasks.truncated=true;
  const d=api.project(raw,now), {calendar,lists}=checkLayout(d,'extraLarge',IPAD);
  const texts=labels(widget(d,'extraLarge'));
  assert.equal(texts.filter(x=>/^≥/.test(x)).length,1);
  const taskSpec=lists.specs.find(x=>x.title==='Aufgaben');
  assert.ok(taskSpec.plan.shown>30);
  assert.ok(calendar.height<70);
  assert.ok(!texts.some(x=>x.includes('unvollständig')||x.includes('Kalenderdaten begrenzt')));
  raw.events.truncated=true;
  assert.ok(labels(widget(api.project(raw,now),'extraLarge')).some(x=>x.includes('Kalenderdaten begrenzt')));
});

// Scriptable 1.8 and later: stacks can carry a widget action.
class TapStack extends Stack {
  addStack() { const s = new TapStack(); this.children.push(s); return s; }
  setAction(label, {id}) {
    assert.ok(label && id && this.size?.width && this.size?.height && this.backgroundColor,'iOS only reacts to a sized stack with a background');
    this.action = {label, id};
  }
}
const withTaps = run => { const old = ctx.ListWidget; ctx.ListWidget = TapStack; try { return run(); } finally { ctx.ListWidget = old; } };
const every = node => node.children ? [node,...node.children.flatMap(every)] : [node];
const arrows = w => Object.fromEntries(every(w).filter(n=>n.action).map(n=>[n.action.label,n.action.id]));
const manyDays = () => {
  const on=o=>new Date(Date.parse('2026-03-29T00:00:00Z')+o*86400000).toISOString().slice(0,10);
  return api.project({...snapshot(Array.from({length:20},(_,i)=>allDay('Termin '+i,on(i),on(i+1))),
    Array.from({length:50},(_,i)=>({id:(0xabc00000+i).toString(16)+'-0000-4000-8000-000000000000',title:'Aufgabe Nummer '+i,due:i<6?on(i-2):null})),
    Array.from({length:45},(_,i)=>({id:(0xdef00000+i).toString(16)+'-0000-4000-8000-000000000000',title:'Artikel Nummer '+i}))),to_exclusive:'2026-04-29'},now);
};
const page = (d, family, view) => {
  const w = withTaps(()=>api.makeWidget({home:'https://example.invalid/'},d,null,family,view));
  return {w, texts:labels(w), strip:labels(w.children[0]), lists:w.children.slice(1).flatMap(labels), arrows:arrows(w)};
};

test('arrows turn through every task and purchase exactly once and back again',()=>{
  const d=manyDays();
  for (const [screen,family] of [[IPAD,'extraLarge'],[IPAD,'large'],[IPHONE,'large'],[{width:320,height:568},'large']]) onScreen(screen,()=>{
    const box=api.widgetMetrics(family,screen);
    for (const [next,back,pattern,total] of [['Aufgaben: weitere','Aufgaben: zurück',/Aufgabe Nummer \d+$/,50],['Einkäufe: weitere','Einkäufe: zurück',/^Artikel Nummer \d+$/,45]]) {
      const seen=[], views=[api.loadView(family,'2026-03-29',+now)];
      for (let n=0; n<40; n++) {
        const {w,lists,arrows:a}=page(d,family,views.at(-1));
        seen.push(lists.filter(t=>pattern.test(t)));
        assert.ok(drawnHeight(w)<=box.height+16,`${family} page ${n} stays inside`);
        const strip=w.children[0], width=strip.children.reduce((sum,c)=>sum+c.size.width,0)+4*(strip.children.length-1);
        assert.equal(width,box.width,`${family} page ${n} strip ends flush`);
        for (const cell of strip.children) assert.ok(drawnHeight({...cell,size:null})<=cell.size.height+1);
        for (const title of ['Aufgaben','Einkäufe']) {
          const header=every(w).find(x=>x.children?.[0]?.text===title), taps=header.children.filter(c=>c.action);
          const used=api.textWidth(title,header.children[0].font,true)+4+api.textWidth(header.children[2].text,10)+taps.length*38;
          assert.ok(!taps.length || used<=box.width && every(w).some(x=>x.children?.includes(header) && used<=x.size.width),`${family} page ${n} ${title} heading is whole`);
        }
        assert.equal(back in a,n>0,'the way back exists from the second page on');
        if (n) assert.deepEqual(json(api.readView(a[back])),json(views.at(-2)),'back leads to the page before');
        if (!(next in a)) break;
        views.push(api.readView(a[next]));
        assert.ok(views.at(-1),'every arrow carries a valid view');
      }
      const all=seen.flat().map(t=>t.replace(/^.* · /,''));
      assert.equal(all.length,total,`${family} ${next}`);
      assert.equal(new Set(all).size,total);
      assert.ok(seen.length>1);
    }
  });
});

// The widget endpoint for any start day: 31 days, at most 50 events by start.
const START=Date.parse('2026-03-29T00:00:00Z'), iso=o=>new Date(START+o*86400000).toISOString().slice(0,10);
const serve = (offset, eventsOn) => {
  const events=Array.from({length:31},(_,i)=>eventsOn(offset+i).map(title=>allDay(title,iso(offset+i),iso(offset+i+1)))).flat();
  return {...snapshot([],[{id:'abc00000-0000',title:'Eine'}],[{id:'def00000-0000',title:'Zwei'}]),from:iso(offset),to_exclusive:iso(offset+31),events:group(events.slice(0,50),events.length>50)};
};
const turnTo = (family, view, eventsOn) => {
  const start=view.days.at(-1), result=page(api.project(serve(start,eventsOn),now,iso(start)),family,view);
  const cells=result.w.children[0].children.filter(c=>!c.action && !c.children.some(x=>x.action));
  return {...result, start, cells:cells.map(labels), strip:result.w.children[0]};
};

test('the calendar turns on for years without a gap, back again and straight to today',()=>{
  const sparse=o=>o%4 ? [] : ['Termin am Tag '+o];
  const busy=o=>Array.from({length:8},(_,i)=>`Termin ${i} am Tag ${o}`);
  const short=()=>[...'ABCDEFGHIJKL']; // More days fit than 50 events cover.
  for (const [screen,family,eventsOn,pages] of [[IPAD,'extraLarge',short,20],[IPAD,'extraLarge',sparse,60],[IPAD,'large',sparse,120],[IPHONE,'large',sparse,120],[IPAD,'extraLarge',busy,40],[IPHONE,'large',busy,40]]) onScreen(screen,()=>{
    const box=api.widgetMetrics(family,screen), views=[api.loadView(family,'2026-03-29',+now)];
    for (let n=0; n<pages; n++) {
      const {w,start,cells,strip,arrows:a}=turnTo(family,views.at(-1),eventsOn), note=`${family} page ${n}`;
      assert.ok(drawnHeight(w)<=box.height+16,note+' stays inside');
      assert.equal(strip.children.reduce((sum,c)=>sum+c.size.width,0)+4*(strip.children.length-1),box.width,note+' strip ends flush');
      for (const c of strip.children) assert.ok(drawnHeight({...c,size:null})<=c.size.height+1,note+' content fits');
      cells.forEach((texts,i)=>{
        const date=new Date(START+(start+i)*86400000), own=eventsOn(start+i);
        assert.ok(texts.some(t=>new RegExp(`(^| )${date.getUTCDate()}\\.$`).test(t)),note+' shows consecutive days');
        assert.equal(texts.some(t=>own.includes(t)),own.length>0,`${note} never shows day ${start+i} as empty by mistake`);
      });
      assert.equal('Frühere Tage' in a,n>0);
      assert.equal('Zurück zu heute' in a,n>1);
      if (n) assert.deepEqual(json(api.readView(a['Frühere Tage'])),json(views.at(-2)));
      if (n>1) assert.deepEqual(json(api.readView(a['Zurück zu heute'])).days,[0]);
      views.push(api.readView(a['Spätere Tage']));
      assert.equal(views.at(-1).days.at(-1),start+cells.length,'the next page starts on the following day');
    }
    if (eventsOn===sparse) assert.ok(views.at(-1).days.at(-1)>300,`${family} reaches ${views.at(-1).days.at(-1)} days`);
  });
});

test('distant months name their year and the calendar has an end',()=>{
  const none=()=>[], at=n=>api.readView(JSON.stringify({from:'2026-03-29',days:[0,n],tasks:[],shopping:[]}));
  assert.ok(turnTo('extraLarge',at(200),none).cells[0].includes('Oktober'));
  assert.ok(turnTo('extraLarge',at(400),none).cells[0].includes('Mai 2027'));
  const end=turnTo('extraLarge',at(3655),none);
  assert.equal(end.start+end.cells.length,3660);
  assert.ok(!('Spätere Tage' in end.arrows));
  assert.equal(at(3660),null);
});

test('a later page asks for its own days and marks neither a next event nor wrong due dates',()=>{
  const raw=serve(40,()=>[]);
  raw.events=group([{title:'Später',start:iso(41),end:iso(42),start_at:iso(41)+'T09:00:00Z',end_at:iso(41)+'T10:00:00Z',all_day:false}]);
  raw.tasks=group([{title:'Überfällig',due:iso(-1)},{title:'Heute',due:iso(0)},{title:'Bald',due:iso(5)},{title:'Dann',due:iso(42)}]);
  assert.throws(()=>api.project(raw,now),/veraltet/);
  const d=api.project(raw,now,iso(40));
  assert.deepEqual(json(d.tasks.map(t=>t.urgency)),['overdue','today','later','later']);
  assert.deepEqual(json(d.days.map(x=>x.deadlines.length).slice(0,4)),[0,0,1,0]);
  assert.equal(d.days[1].events[0].next,false);
});

test('a later page names its position and is not marked as today',()=>{
  const d=manyDays(), first=page(d,'extraLarge',api.loadView('extraLarge','2026-03-29',+now));
  const accent=w=>w.children[0].children.filter(c=>!c.action && c.backgroundColor.hex==='#243A38').length;
  assert.equal(accent(first.w),1);
  const tasks=page(d,'extraLarge',api.readView(first.arrows['Aufgaben: weitere']));
  const count=x=>x.lists.filter(t=>/Aufgabe Nummer/.test(t)).length;
  const range=tasks.lists.find(t=>/ von 50$|\/50$/.test(t));
  assert.ok(range.startsWith(`${count(first)+1}–${count(first)+count(tasks)}`),range);
  const later=page(d,'extraLarge',api.readView(first.arrows['Spätere Tage']));
  assert.equal(accent(later.w),0);
});

test('nothing to turn to, small families and older Scriptable versions show no arrows',()=>{
  const few=api.project(snapshot([],[{title:'Eine'}],[{title:'Zwei'}]),now), view=api.loadView('extraLarge','2026-03-29',+now);
  assert.deepEqual(Object.keys(page(few,'extraLarge',view).arrows),['Spätere Tage']);
  for (const family of ['small','medium']) {
    assert.equal(api.loadView(family,'2026-03-29',+now),null);
    assert.deepEqual(page(manyDays(),family,view).arrows,{});
  }
  const old=api.makeWidget({home:'https://example.invalid/'},manyDays(),null,'extraLarge',view);
  assert.deepEqual(labels(old),labels(widget(manyDays(),'extraLarge')));
});

test('a stored position survives changed entries, ends after ten minutes and rejects foreign input',()=>{
  const d=manyDays(), first=page(d,'large',api.loadView('large','2026-03-29',+now)), id=first.arrows['Aufgaben: weitere'];
  api.saveView('large',id,+now);
  assert.ok(!/Aufgabe/.test(keychain.get(api.viewKey('large'))),'no titles are stored');
  const view=api.loadView('large','2026-03-29',+now+60000);
  assert.equal(view.tasks.length,1);
  assert.equal(api.loadView('large','2026-03-29',+now+10*60000).tasks.length,0);
  assert.equal(api.loadView('large','2026-03-30',+now+60000).tasks.length,0);
  // An entry of the first page is done meanwhile: the second page stays.
  const before=json(api.pageData(d,view).tasks.map(t=>t.title));
  assert.deepEqual(json(api.pageData({...d,tasks:d.tasks.slice(1)},view).tasks.map(t=>t.title)),before);
  // All later entries are gone: fall back to the page before.
  assert.equal(api.pageData({...d,tasks:d.tasks.slice(0,2)},view).view.tasks.length,0);
  for (const bad of ['','null','{}','[]',42,undefined,'{"from":"2026-03-29","days":[0,9999],"tasks":[],"shopping":[]}','{"from":"2026-03-29","days":[0],"tasks":["<x>"],"shopping":[]}']) api.saveView('large',bad,+now+5);
  assert.equal(api.loadView('large','2026-03-29',+now+60000).tasks.length,1,'invalid taps change nothing');
  api.clearConfig();
  assert.ok(!keychain.has(api.viewKey('large')));
});

test('the complete script: a tap keeps the position, an unknown or failing tap still draws',async()=>{
  const from=api.berlinDate(new Date()), to=n=>new Date(Date.parse(from+'T00:00:00Z')+n*86400000).toISOString().slice(0,10);
  const raw={schema_version:1,display_zone:'Europe/Berlin',from,to_exclusive:to(31),events:group(),shopping:group(),
    tasks:group(Array.from({length:50},(_,i)=>({id:(0xabc00000+i).toString(16)+'-0000',title:'Aufgabe Nummer '+i})))};
  const store=new Map([['net.heimgewebe.familiengewebe.scriptable.widget.v2',JSON.stringify({url:'https://example.invalid/api/v1/widget/snapshot/',login:'a',secret:'b'})]]);
  const asked=[];
  const run=async(widgetAction,{broken=false}={})=>{
    let shown=null;
    const c=vm.createContext({ListWidget:TapStack,Color,Size,Font:ctx.Font,Device:{screenSize:()=>IPAD},console,
      args:{widgetAction},config:{runsInWidget:true,widgetFamily:'extraLarge'},Script:{setWidget:w=>{shown=w;},complete(){}},
      Data:{fromString:()=>({toBase64String:()=>'x'})},
      Keychain:{contains:k=>store.has(k),get:k=>store.get(k),set:(k,v)=>{ if(broken) throw new Error('locked'); store.set(k,v); }},
      Request:class { constructor(url){this.url=url;} async loadString(){ this.response={statusCode:200,url:this.url}; 
        const start=/[?&]from=([\d-]+)/.exec(this.url)?.[1] || from; asked.push(this.url);
        return JSON.stringify({...raw,from:start,to_exclusive:new Date(Date.parse(start+'T00:00:00Z')+31*86400000).toISOString().slice(0,10)}); } }});
    await vm.runInContext(`(async()=>{${source}\n})()`,c);
    return {texts:labels(shown),arrows:arrows(shown)};
  };
  const first=await run(null), id=first.arrows['Aufgaben: weitere'];
  assert.ok(first.texts.includes('Aufgabe Nummer 0'));
  assert.deepEqual((await run({id},{broken:true})).texts.filter(t=>/Nummer/.test(t)),first.texts.filter(t=>/Nummer/.test(t)));
  assert.deepEqual((await run({id:'fremd'})).texts.filter(t=>/Nummer/.test(t)),first.texts.filter(t=>/Nummer/.test(t)));
  const tapped=await run({id}), reload=await run(null);
  assert.ok(!tapped.texts.includes('Aufgabe Nummer 0') && tapped.texts.includes('Aufgabe Nummer 49') || 'Aufgaben: weitere' in tapped.arrows);
  assert.deepEqual(reload.texts.filter(t=>/Nummer/.test(t)),tapped.texts.filter(t=>/Nummer/.test(t)),'the reload after the tap shows the same page');
  assert.ok(asked.every(url=>!url.includes('from=')),'the first calendar page asks as before');
  asked.length=0;
  const later=await run({id:first.arrows['Spätere Tage']}), days=JSON.parse(first.arrows['Spätere Tage']).days;
  assert.deepEqual(asked,[`https://example.invalid/api/v1/widget/snapshot/?days=31&from=${to(days[1])}&appearance=1&assignment=1`],'one request per tap');
  assert.ok('Frühere Tage' in later.arrows && 'Spätere Tage' in later.arrows);
});
