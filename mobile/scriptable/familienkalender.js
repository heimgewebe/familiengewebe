// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: deep-green; icon-glyph: calendar-alt;
// Familiengewebe: read-only presentation of the existing shared widget API.
// Version 16: page on through the calendar for years, « returns to today.
// No remote script updates or additional credentials.
// Keep the existing credential namespace; do not re-enroll this device.
const VERSION = 16;
const KEY = 'net.heimgewebe.familiengewebe.scriptable.widget.v2';
const LEGACY_KEYS = [
  'net.heimgewebe.familiengewebe.scriptable.widget.v1',
  'net.heimgewebe.familiengewebe.scriptable.widget.v2',
];
const DAY = 86400000;
const WEEKDAY = new Intl.DateTimeFormat('de-DE', { weekday: 'short', timeZone: 'UTC' });
const MONTH = new Intl.DateTimeFormat('de-DE', { month: 'long', timeZone: 'UTC' });
const CLOCK = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Europe/Berlin' });
const STAMP = new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Berlin' });
const BERLIN = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'Europe/Berlin' });

function fail(message) { throw new Error(message); }
function day(s) {
  if (typeof s !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(s)) fail('Ungültige Kalenderdaten');
  const d = new Date(s + 'T00:00:00Z');
  if (!Number.isFinite(+d) || d.toISOString().slice(0, 10) !== s) fail('Ungültige Kalenderdaten');
  return +d;
}
function berlinDate(d) {
  const p = Object.fromEntries(BERLIN.formatToParts(d).map(x => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}`;
}
function dateAfter(from, days) { return new Date(day(from) + days*DAY).toISOString().slice(0,10); }
function endpoint(s) {
  s = String(s).trim();
  const m = /^(https:\/\/[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?(?::[0-9]{1,5})?)\/api\/v1\/widget\/snapshot\/$/.exec(s);
  if (!m) fail('Bitte die vollständige HTTPS-Widget-URL aus Familiengewebe verwenden.');
  return { url: s, home: m[1] + '/' };
}
function credentials(url, login, secret) {
  const address = endpoint(url);
  if (typeof login !== 'string' || !/^[\x21-\x39\x3b-\x7e]{1,100}$/.test(login) || typeof secret !== 'string' || !/^[\x21-\x7e]{1,100}$/.test(secret)) fail('Ungültige Gerätezugangsdaten');
  return { ...address, login, secret };
}
function readTitle(item, fallback = 'Eintrag') {
  if (!item || typeof item !== 'object') return fallback;
  for (const key of ['title', 'name', 'label', 'text', 'summary']) {
    const value = item[key];
    if (typeof value === 'string') {
      const s = value.trim().replace(/\s+/g, ' ');
      if (s) return s.slice(0, 150);
    }
  }
  return fallback;
}
function readOptionalDate(item) {
  if (!item || typeof item !== 'object') return null;
  for (const key of ['due', 'date', 'day', 'scheduled_for', 'start', 'start_date']) {
    const value = item[key];
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      try { day(value); return value; } catch (_) { return null; }
    }
  }
  return null;
}
// Short stable key, so that a page keeps its place when other entries change.
function entryKey(item, index) {
  return typeof item.id === 'string' && /^[0-9a-f]{8}/.test(item.id) ? item.id.slice(0,8) : '#' + String(index).padStart(7,'0');
}
function entryAssignment(item) {
  const a = item && item.assignment;
  if (!a || !['assigned','unavailable'].includes(a.state) || typeof a.label !== 'string') return undefined;
  const label = a.label.trim().replace(/\s+/g, ' ').slice(0, 60);
  if (!label) return undefined;
  return {label, color: a.state === 'assigned' && typeof a.color === 'string' && /^#[0-9a-f]{6}$/i.test(a.color) ? a.color : ''};
}
function assignmentTitle(item) {
  return item.assignment ? `${item.title} · ${item.assignment.label}` : item.title;
}
function entryAppearance(item, now) {
  // Optional additive metadata: an old backend keeps the neutral palette.
  const a = item && item.appearance;
  if (!a || typeof a !== 'object' || Array.isArray(a)) return undefined;
  const color = typeof a.color === 'string' && /^#[0-9a-f]{6}$/i.test(a.color) ? a.color : '';
  const important = a.important === true && a.done !== true && item.done !== true;
  const at = typeof a.attention_at === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(a.attention_at)
    ? Date.parse(a.attention_at) : NaN;
  const valid = Number.isFinite(at) && Number.isInteger(a.warning_minutes)
    && a.warning_minutes >= 1 && a.warning_minutes <= 10080 && typeof a.expires === 'boolean';
  const near = important && valid && +now < at && at - +now <= a.warning_minutes * 60000;
  const overdue = important && valid && +now >= at && !a.expires;
  // Ask iPadOS to redraw on entry to the warning window, then at the
  // deadline. The OS decides when to run. Skip elapsed edges on late wakes.
  const nextChange = important && valid && at > +now
    ? (near ? at : at - a.warning_minutes * 60000) : null;
  return {color, important, near, overdue, nextChange};
}
// The calendar days start at from, which is today unless a later page is shown.
function project(raw, now = new Date(), from = berlinDate(now)) {
  if (!raw || raw.schema_version !== 1 || raw.display_zone !== 'Europe/Berlin') fail('Unbekannter Kalender-Datenvertrag');
  const start = day(raw.from), end = day(raw.to_exclusive), n = (end - start) / DAY;
  if (![1, 7, 31].includes(n) || raw.from !== from) fail('Kalenderzeitraum ungültig oder veraltet');
  const groups = [raw.events, raw.tasks, raw.shopping];
  if (groups.some(g => !g || !Array.isArray(g.items) || typeof g.truncated !== 'boolean' || g.items.length > 50)) fail('Ungültige Kalenderdaten');

  const today = berlinDate(now), far = start - day(today) > 300*DAY;
  const days = Array.from({ length: n }, (_, i) => ({ date: new Date(start + i * DAY), events: [], deadlines: [], ...(far ? {far} : {}) }));
  const timed = [];
  const eventIncomplete = raw.events.truncated || (Number(raw.events.invalid_count) || 0) > 0;
  for (const e of raw.events.items) {
    if (!e || typeof e.title !== 'string' || typeof e.all_day !== 'boolean') fail('Ungültiger Termin');
    const a = day(e.start), b = day(e.end);
    if (b <= a || a >= end || b <= start) fail('Ungültiger Terminzeitraum');
    let time = 'Ganztägig', instant = null, finish = null;
    const projected = [];
    if (!e.all_day) {
      instant = new Date(e.start_at);
      if (typeof e.start_at !== 'string' || !Number.isFinite(+instant) || berlinDate(instant) !== e.start) fail('Ungültige Terminuhrzeit');
      time = CLOCK.format(instant);
      if (e.open_end === true || e.end_at === e.start_at) time = 'ab ' + time;
      else if (typeof e.end_at === 'string') {
        const endAt = new Date(e.end_at);
        if (Number.isFinite(+endAt) && +endAt > +instant) finish = +endAt;
      }
    }
    for (const d of days) {
      if (+d.date >= a && +d.date < b) {
        const entry = {
          title: e.title.trim().slice(0, 150) || 'Termin',
          time: e.all_day || +d.date === a ? time : 'Fortsetzung',
          past: finish !== null && finish <= +now,
          next: false, appearance: entryAppearance(e, now)
        };
        d.events.push(entry);
        if (+d.date === a) projected.push(entry);
      }
    }
    if (instant !== null && +instant >= +now && projected.length)
      timed.push({ instant: +instant, entry: projected[0] });
  }
  // The server sends the first 50 events: from the day of the last one on, more
  // may be missing. Later pages ask again from there.
  const capped = raw.events.truncated && raw.events.items.length === 50;
  const knownDays = capped ? Math.max(1, Math.max(...raw.events.items.map(e => day(e.start)-start))/DAY) : n;
  // Never claim a globally next event from an incomplete calendar projection.
  if (!eventIncomplete && from === today && timed.length) {
    timed.sort((a,b) => a.instant - b.instant);
    timed[0].entry.next = true;
  }
  // The widget contract already excludes completed entries. Defensive filtering
  // also prevents displaying a completed row if supplied with an explicit flag.
  const tasks = raw.tasks.items.filter(item => item && item.done !== true)
    .map((item, index) => {
      const date = readOptionalDate(item);
      const urgency = !date ? 'undated' : date < today ? 'overdue' : date === today ? 'today' : 'later';
      return { key: entryKey(item, index), title: readTitle(item, 'Aufgabe'), date, urgency, appearance: entryAppearance(item, now), ...(entryAssignment(item) ? {assignment: entryAssignment(item)} : {}) };
    })
    .sort((a,b) => (a.date || '9999-12-31').localeCompare(b.date || '9999-12-31'));
  for (const task of tasks) {
    if (!task.date) continue;
    const index = (day(task.date) - start) / DAY;
    if (index >= 0 && index < days.length) {
      days[index].deadlines.push({ title: assignmentTitle(task), time: 'Fällig', deadline: true, appearance: task.assignment?.color ? {...task.appearance, color: task.assignment.color} : task.appearance });
    }
  }
  const shopping = raw.shopping.items.filter(item => item && item.done !== true)
    .map((item, index) => ({ key: entryKey(item, index), title: readTitle(item, 'Einkauf'),
      quantity: typeof item.quantity === 'string' ? item.quantity.trim().replace(/\s+/g, ' ').slice(0, 100) : '', appearance: entryAppearance(item, now), ...(entryAssignment(item) ? {assignment: entryAssignment(item)} : {}) }));
  return { days, knownDays, tasks, shopping, fetchedAt: +now, tasksTruncated: raw.tasks.truncated,
    shoppingTruncated: raw.shopping.truncated,
    calendarIncomplete: eventIncomplete, eventsInvalid: (Number(raw.events.invalid_count) || 0) > 0,
    incomplete: eventIncomplete || raw.tasks.truncated || raw.shopping.truncated };
}
async function fetchSnapshot(c, from = '') {
  // A legacy server explicitly rejects the additive selector. Only that
  // definite same-origin read response permits one neutral compatibility GET.
  for (const suffix of ['&appearance=1&assignment=1', '&appearance=1', '']) {
    const requestURL = c.url + "?days=31" + (from && '&from=' + from) + suffix;
    const r = new Request(requestURL);
    r.method = 'GET'; r.timeoutInterval = 10; r.allowInsecureRequest = false; r.onRedirect = () => null;
    r.headers = {
      'Accept': 'application/json',
      'Authorization': 'Basic ' + Data.fromString(c.login + ':' + c.secret).toBase64String(),
      'Cache-Control': 'no-cache'
    };
    let body;
    try { body = await r.loadString(); } catch (_) { fail('Keine Verbindung – Tailscale und HTTPS prüfen.'); }
    const code = r.response && r.response.statusCode;
    if (code === 401 || code === 403) fail('Gerätezugang ungültig oder widerrufen.');
    if (!r.response || r.response.url !== requestURL) fail('Kalenderabruf fehlgeschlagen.');
    if (typeof body !== 'string' || body.length > 524288) fail('Kalenderantwort zu groß oder ungültig.');
    let raw; try { raw = JSON.parse(body); } catch (_) { fail('Keine gültige Kalenderantwort.'); }
    if (suffix && code === 400 && raw && raw.error === 'invalid_query') continue;
    if (code !== 200) fail('Kalenderabruf fehlgeschlagen.');
    return from ? project(raw, new Date(), from) : project(raw);
  }
  fail('Kalenderabruf fehlgeschlagen.');
}
async function setup() {
  const a = new Alert();
  a.title = 'Familiengewebe verbinden';
  a.message = 'In Familiengewebe: Einstellungen → Kalender- und Widget-Geräte verwalten → Native Widgets. Einen eigenen Gerätezugang anlegen und hier eintragen. Nicht das normale Kontopasswort verwenden.';
  a.addTextField('HTTPS-Widget-URL'); a.addTextField('Gerätebenutzer'); a.addSecureTextField('Gerätepasswort');
  a.addAction('Verbinden'); a.addCancelAction('Abbrechen');
  if (await a.presentAlert() < 0) return null;
  const c = credentials(a.textFieldValue(0), a.textFieldValue(1).trim(), a.textFieldValue(2));
  const snapshot = await fetchSnapshot(c);
  Keychain.set(LEGACY_KEYS.find(key => Keychain.contains(key)) || KEY, JSON.stringify({ url: c.url, login: c.login, secret: c.secret }));
  return { c, snapshot };
}
function loadConfig() {
  for (const key of LEGACY_KEYS) {
    if (Keychain.contains(key)) {
      const c = JSON.parse(Keychain.get(key));
      return credentials(c.url, c.login, c.secret);
    }
  }
  return null;
}
function clearConfig() {
  for (const key of [...LEGACY_KEYS, ...PAGED.map(viewKey)]) if (Keychain.contains(key)) Keychain.remove(key);
}
// Paging. Widgets cannot scroll; a tap on an arrow runs this script again and
// iOS redraws the widget without opening the app (Scriptable 1.8, iOS 17).
// Every arrow carries the complete view it leads to, so a double tap cannot
// skip a page. Only positions and key prefixes are stored, never titles.
// Each page asks for its own 31 days, so the calendar only ends at MAX_DAYS.
const PAGED = ['large','extraLarge'], VIEW_MINUTES = 10, MAX_DAYS = 3660;
// Stacks can be tapped from Scriptable 1.8 on.
function canPage(family) { return PAGED.includes(family) && typeof new ListWidget().addStack().setAction === 'function'; }
function viewKey(family) { return 'net.heimgewebe.familiengewebe.scriptable.view.' + family; }
function firstView(from) { return {from, days:[0], tasks:[], shopping:[]}; }
function readView(text) {
  try {
    const v = JSON.parse(text);
    const pages = list => Array.isArray(list) && list.length <= 50 && list.every(s => typeof s === 'string' && /^(?:[0-9a-f#]{8}){1,50}$/.test(s));
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v.from) || !pages(v.tasks) || !pages(v.shopping)) return null;
    if (!Array.isArray(v.days) || v.days[0] !== 0 || !v.days.every((n,i) => Number.isInteger(n) && n < MAX_DAYS && (!i || n > v.days[i-1]))) return null;
    return {from:v.from, days:v.days, tasks:v.tasks, shopping:v.shopping, ...(Number.isFinite(v.at) ? {at:v.at} : {})};
  } catch (_) { return null; }
}
function saveView(family, id, now = Date.now()) {
  const view = PAGED.includes(family) && typeof id === 'string' ? readView(id) : null;
  if (view) Keychain.set(viewKey(family), JSON.stringify({...view, at:now}));
}
// Back to today after a while or on the next day.
function loadView(family, from, now = Date.now()) {
  if (!PAGED.includes(family)) return null;
  try {
    const view = Keychain.contains(viewKey(family)) ? readView(Keychain.get(viewKey(family))) : null;
    if (view && view.from === from && now >= view.at && now-view.at < VIEW_MINUTES*60000) return view;
  } catch (_) { /* A lost position is no reason to lose the widget. */ }
  return firstView(from);
}
function isPaged(view) { return view.days.length > 1 || view.tasks.length > 0 || view.shopping.length > 0; }
// The part of the data a view shows; its days start at the view's last day.
// List pages that became empty are dropped.
function pageData(data, view) {
  const left = MAX_DAYS-view.days[view.days.length-1], days = data.days.slice(0,Math.min(data.knownDays,left));
  const rest = (items, pages) => {
    for (pages = [...pages]; ; pages.pop()) {
      const seen = new Set(pages.flatMap(s => s.match(/.{8}/g))), left = items.filter(item => !seen.has(item.key));
      if (left.length || !pages.length) return {pages, left};
    }
  };
  const tasks = rest(data.tasks,view.tasks), shopping = rest(data.shopping,view.shopping);
  return {...data, days, last:days.length === left,
    calendarIncomplete:data.eventsInvalid || data.calendarIncomplete && data.knownDays === 1,
    tasks:tasks.left, shopping:shopping.left,
    total:{tasks:data.tasks.length, shopping:data.shopping.length},
    view:{from:view.from, days:view.days, tasks:tasks.pages, shopping:shopping.pages}};
}
function palette() {
  // Always dark on the Home Screen, even when iPadOS uses light appearance.
  return {
    bg: new Color('#11161D'),
    fg: new Color('#F2F6FB'),
    muted: new Color('#B9C5D2'),
    accent: new Color('#A6E5CD'),
    accentSoft: new Color('#243A38'),
    card: new Color('#273440'),
    card2: new Color('#1D2732'),
    weekend: new Color('#18212B'),
    overdue: new Color('#FFC0AE'),
    overdueSoft: new Color('#462C2E')
  };
}
function tintedChip(appearance) {
  if (!appearance || !/^#[0-9a-f]{6}$/i.test(appearance.color)) return null;
  const rgb = [1,3,5].map(i => parseInt(appearance.color.slice(i,i+2),16));
  const slate = [35, 46, 58];
  const tint = rgb.map((n,i) => Math.round(slate[i] * 0.70 + n * 0.30));
  const hex = ns => '#' + ns.map(n => n.toString(16).padStart(2,'0')).join('');
  return {bg: new Color(hex(tint)), fg: new Color('#FFFFFF')};
}
function txt(parent, s, size, color, bold = false, lines = 1, opacity = 1) {
  const t = parent.addText(String(s));
  t.font = bold ? Font.semiboldSystemFont(size) : Font.systemFont(size);
  t.textColor = color;
  t.textOpacity = opacity;
  t.lineLimit = lines;
  t.minimumScaleFactor = 0.72;
  t.leftAlignText();
  return t;
}
// Scriptable exposes screen size and widget family, not the measured widget.
// Apple HIG canvas dimensions (iPad) and widget dimensions (iPhone), in pt:
// https://developer.apple.com/design/human-interface-guidelines/widgets
// Newer screens are missing there; they use the next smaller listed one.
const IPAD_CANVAS = {
  '768x1024':[141,305.5,634.5], '744x1133':[141,305.5,634.5],
  '810x1080':[146,320.5,669], '820x1180':[155,342,715.5],
  '834x1112':[150,327.5,682], '834x1194':[155,342,715.5],
  '954x1373':[162,350,726], '970x1389':[162,350,726],
  '1024x1366':[170,378.5,795], '1192x1590':[188,412,860],
};
const IPHONE_CANVAS = {
  '320x568':[141,292,311], '360x780':[155,329,345],
  '375x667':[148,321,324], '375x812':[155,329,345],
  '390x844':[158,338,354], '393x852':[158,338,354],
  '414x736':[159,348,357], '414x896':[169,360,379],
  '428x926':[170,364,382], '430x932':[170,364,382],
};
function screenKey(screen) {
  return `${Math.round(Math.min(screen.width,screen.height))}x${Math.round(Math.max(screen.width,screen.height))}`;
}
function canvasFor(screen, table) {
  const exact = table[screenKey(screen)];
  if (exact) return exact;
  const short = Math.min(screen.width,screen.height), long = Math.max(screen.width,screen.height);
  let best = null;
  for (const [key, size] of Object.entries(table)) {
    const [w,h] = key.split('x').map(Number);
    if (w <= short && h <= long && (!best || size[1] > best[1])) best = size;
  }
  return best;
}
const PAD_Y = 8, PAD_X = 12;
// Usable points inside the widget padding, less a small rounding allowance.
function widgetMetrics(family, screen) {
  const ipad = Math.min(screen.width,screen.height) >= 700;
  const [small, medium, tall] = canvasFor(screen, ipad ? IPAD_CANVAS : IPHONE_CANVAS) || IPHONE_CANVAS['320x568'];
  const [w,h] = family === 'extraLarge' ? (ipad ? [tall,medium] : [medium,tall])
    : family === 'large' ? [medium, ipad ? medium : tall]
    : family === 'medium' ? [medium, small] : [small, small];
  return {width: Math.floor(w-2*PAD_X-2), height: Math.floor(h-2*PAD_Y-2)};
}
const GAP = 4;
function orderedEvents(d) {
  // Prefer upcoming/running events to ended timed events, and retain all-day
  // entries and deadlines rather than removing past appointments altogether.
  return [...d.events].sort((a,b) => Number(b.next) - Number(a.next) || Number(a.past) - Number(b.past));
}
function dayEntries(d) { return [...orderedEvents(d), ...d.deadlines]; }
// Text metrics. Widths are rounded-up advances per glyph class plus a safety
// margin; heights are the system font's line height, rounded up to a pixel.
const widths = new Map();
function textWidth(text, font, bold = false) {
  let em = widths.get(text);
  if (em === undefined) {
    em = 0;
    for (const ch of text) {
      if (/[\s.,:;!|'·()/iljI-]/u.test(ch)) em += 0.30;
      else if (/[ftr1]/u.test(ch)) em += 0.40;
      else if (/[mwMW@%]/u.test(ch)) em += 0.94;
      else if (/[A-ZÄÖÜ&+→]/u.test(ch)) em += 0.74;
      else if (/[a-zäöüß0-9•–]/u.test(ch)) em += 0.62;
      else em += 1.25;
    }
    widths.set(text, em);
  }
  return Math.ceil(em * font * (bold ? 1.07 : 1.03));
}
function lineHeight(font) { return Math.ceil(font*2.386)/2; }
// Parts that stay on one line. Text also wraps after a hyphen between letters.
function wordParts(word) { return word.replace(/(\p{L}-)(?=\p{L})/gu,'$1\n').split('\n'); }
function longestWord(text, font) {
  return Math.max(...text.split(' ').flatMap(wordParts).map(w => textWidth(w,font,true)));
}
// Lines after wrapping at words. A word wider than the line breaks inside.
function wrappedLines(text, width, font, bold = false) {
  const space = textWidth(' ', font, bold);
  let lines = 1, used = 0;
  for (const word of text.split(' ')) wordParts(word).forEach((part,i) => {
    const w = textWidth(part, font, bold), before = i ? 0 : space;
    if (used && used+before+w <= width) { used += before+w; return; }
    if (used) lines++;
    const extra = Math.max(0, Math.ceil(w/Math.max(1,width))-1);
    lines += extra; used = extra ? width : w;
  });
  return lines;
}
// Calendar strip. Every number below is also used for drawing.
const CELL_PAD = 4, CELL_INSET = 5, CELL_GAP = 2, CHIP_PAD = 3, CHIP_INSET = 4;
const DATE_FONT = 12, MONTH_FONT = 10, TIME_FONT = 9, TITLE_FONT = 11, MAX_TITLE_LINES = 4, MAX_WORD = 150;
// A stack that is even slightly too low makes iOS shrink and cut a title. Real
// lines may be a little taller than planned, and a flexible spacer keeps an
// undocumented minimum, so it is only drawn where that much room is free.
const CELL_SLACK = 2, FLEX_ROOM = 14;
const EMPTY_WIDTH = 34, WIDEST = 148, CHIP_FRAME = 2*(CELL_INSET+CHIP_INSET);
function weekday(d) { return d.weekday || (d.weekday = WEEKDAY.format(d.date).replace(/\.$/, '')); }
function dateText(d) { return `${weekday(d)} ${d.date.getUTCDate()}.`; }
function entryMark(e) {
  const a = e.appearance;
  return a && (a.near || a.overdue) ? '! ' : a && a.important ? '★ ' : '';
}
function timeText(e) { return entryMark(e) + (e.next ? `→ ${e.time}` : e.time); }
// Entries drawn in a day. When both types occur, keep one appointment and one
// explicitly labelled task deadline. No event records are created.
function visibleEntries(d, limit) {
  const entries = dayEntries(d);
  if (limit < 2 || !d.events.length || !d.deadlines.length) return entries.slice(0,limit);
  const first = entries[0], deadline = d.deadlines[0];
  return [first, deadline, ...entries.filter(e => e !== first && e !== deadline)].slice(0,limit);
}
// Narrowest chip that keeps whole words and needs no more lines than at cap.
// Only a single word beyond MAX_WORD may break.
function wordWidth(e) {
  return Math.min(MAX_WORD,longestWord(e.title,TITLE_FONT));
}
function entryWidth(e, cap) {
  e.widths = e.widths || {};
  if (e.widths[cap]) return e.widths[cap];
  let width = Math.max(textWidth(timeText(e),TIME_FONT,true), wordWidth(e));
  const most = Math.max(cap,width), lines = wrappedLines(e.title,most,TITLE_FONT,true);
  while (width < most && wrappedLines(e.title,width,TITLE_FONT,true) > lines) width += 2;
  return e.widths[cap] = width;
}
function measureCell(cell) {
  const d = cell.day, total = dayEntries(d).length;
  if (!total) return CELL_SLACK + 2*CELL_PAD + lineHeight(10) + CELL_GAP + lineHeight(14) + (cell.monthLabel ? CELL_GAP+lineHeight(MONTH_FONT) : 0);
  const inner = cell.width - 2*CELL_INSET;
  cell.monthBeside = !!cell.monthLabel && textWidth(dateText(d),DATE_FONT,true)+4+textWidth(cell.monthLabel,MONTH_FONT) <= inner;
  let height = CELL_SLACK + 2*CELL_PAD + lineHeight(DATE_FONT) + (cell.monthLabel && !cell.monthBeside ? CELL_GAP+lineHeight(MONTH_FONT) : 0);
  cell.chips = visibleEntries(d,cell.limit).map(entry => {
    const needed = wrappedLines(entry.title,cell.width-CHIP_FRAME,TITLE_FONT,true);
    return {entry, lines:Math.min(cell.maxLines,needed), cut:needed > cell.maxLines};
  });
  for (const chip of cell.chips) height += CELL_GAP + 2*CHIP_PAD + lineHeight(TIME_FONT) + chip.lines*lineHeight(TITLE_FONT);
  if (total > cell.chips.length) height += CELL_GAP + lineHeight(10);
  return height;
}
// Days from today on while they fit. Today may use its own cap and limit; at
// the widest cap it also keeps the month beside the date and saves that line.
function planDays(days, budget, {cap:dayCap = 124, limit:dayLimit = 4, todayCap = dayCap, todayLimit = dayLimit, maxLines = MAX_TITLE_LINES} = {}) {
  const cells = [];
  let used = 0, month = '';
  for (const d of days) {
    const key = d.date.getUTCFullYear()+'-'+d.date.getUTCMonth();
    const monthLabel = key===month ? '' : MONTH.format(d.date) + (d.far ? ' '+d.date.getUTCFullYear() : '');
    const cap = cells.length ? dayCap : todayCap, limit = cells.length ? dayLimit : todayLimit;
    const entries = visibleEntries(d,limit);
    let width = Math.max(EMPTY_WIDTH, monthLabel ? textWidth(monthLabel,MONTH_FONT)+2*(entries.length ? CELL_INSET : 3) : 0);
    if (entries.length) {
      width = Math.max(width, textWidth(dateText(d),DATE_FONT,true)+2*CELL_INSET,
        ...entries.map(e => entryWidth(e,cap)+CHIP_FRAME));
      if (monthLabel && cap === WIDEST) width = Math.max(width, textWidth(dateText(d),DATE_FONT,true)+4+textWidth(monthLabel,MONTH_FONT)+2*CELL_INSET);
      if (dayEntries(d).length > entries.length) width = Math.max(width, textWidth('+99 weitere',10)+2*CELL_INSET);
    }
    width = Math.min(width,budget);
    const cost = width + (cells.length ? GAP : 0);
    if (used + cost > budget) break;
    cells.push({day:d, width, monthLabel, limit, maxLines}); used += cost; month = key;
  }
  // Width too small for a further day first shortens the tallest day, then
  // goes to all days alike, so the strip ends flush with the lists.
  let spare = budget - used;
  const heights = cells.map(measureCell);
  while (spare > 0) {
    const top = Math.max(...heights), at = heights.indexOf(top), before = cells[at].width;
    let step = 0;
    if (dayEntries(cells[at].day).length) {
      for (let add=2; add<=spare && !step; add+=2) {
        cells[at].width = before+add;
        if (measureCell(cells[at]) < top) step = add;
      }
    }
    cells[at].width = before+step;
    heights[at] = measureCell(cells[at]);
    if (!step) break;
    spare -= step;
  }
  const share = Math.floor(spare/cells.length);
  cells.forEach((cell,i) => { cell.width += share + (i < spare-share*cells.length ? 1 : 0); });
  // Shorter days with hidden entries use the height the tallest one needs.
  const plan = {cells, height:Math.max(...cells.map(measureCell))};
  return growDays(plan,plan.height);
}
// Complete titles, then show further entries, while a day stays within room.
function growDays(plan, room) {
  for (const cell of plan.cells) {
    const grow = key => {
      cell[key]++;
      if (measureCell(cell) <= room && cell.chips.every(chip => wordWidth(chip.entry) <= cell.width-CHIP_FRAME)) return true;
      cell[key]--; measureCell(cell);
      return false;
    };
    measureCell(cell);
    while ((cell.chips || []).some(chip => chip.cut) && grow('maxLines')
      || cell.limit < dayEntries(cell.day).length && grow('limit'));
  }
  plan.height = Math.max(...plan.cells.map(measureCell));
  return plan;
}
// Worth of the n-th entry of a day, compared with one list title. Today counts
// more, and each further entry of the same day less, so that a single packed
// day does not push the lists out of the widget.
const TODAY_WORTH = [6,4,2.5,2,1.5,1.5], DAY_WORTH = [2.4,1.6,1.1,0.8,0.6,0.6], EMPTY_WORTH = 0.4;
function calendarValue(plan) {
  return plan.cells.reduce((sum,cell,i) => sum + EMPTY_WORTH
    + (cell.chips || []).reduce((n,chip,k) => n + ((i ? DAY_WORTH : TODAY_WORTH)[k] || 0.3) - (chip.cut ? 2.5 : 0),0),0);
}
// Entries of the visible days that are hidden or shortened.
function incompleteEntries(plan) {
  return plan.cells.reduce((sum,cell) => sum + dayEntries(cell.day).length - (cell.chips || []).filter(chip => !chip.cut).length,0);
}
function calendarPlans(days, budget, family) {
  const density = Math.max(1, ...days.map(d => dayEntries(d).length)), today = dayEntries(days[0]).length;
  // Low widgets may shorten a calendar title to keep a list row.
  const forms = family === 'small' || family === 'medium' ? [{maxLines:2},{maxLines:1}] : [{}];
  const plans = new Map(); // Many settings lead to the same strip.
  for (const form of forms) for (const cap of [60,84,104,124,WIDEST]) for (let limit=1; limit<=Math.min(5,density); limit++) {
    for (const todayCap of [cap,WIDEST]) for (const todayLimit of today > limit ? [limit,limit+2] : [limit]) {
      const plan = planDays(days,budget,{cap,limit,todayCap,todayLimit,...form});
      plans.set(plan.cells.map(cell => `${cell.width}/${cell.limit}/${cell.maxLines}`).join(' '),plan);
    }
  }
  return [...plans.values()].sort((a,b) => a.height-b.height);
}
function formatTaskLine(item) {
  if (item.urgency === 'today') return `Heute · ${assignmentTitle(item)}`;
  if (item.date) {
    const parts = item.date.split('-');
    return `${parts[2]}.${parts[1]}. · ${assignmentTitle(item)}`;
  }
  return assignmentTitle(item);
}
function formatShoppingLine(item) {
  // Put the title first so a long quantity cannot hide the article name.
  return item.quantity && item.quantity.length <= 24 ? `${assignmentTitle(item)} · ${item.quantity}` : assignmentTitle(item);
}
// Fill the rest of a stack without ever squeezing its text.
function fillRest(stack, rest) {
  if (rest >= FLEX_ROOM) stack.addSpacer();
  else if (rest > 0) stack.addSpacer(rest);
}
function addDayCell(parent, cell, height, p, isFirst) {
  const d = cell.day, total = dayEntries(d).length, occupied = total > 0;
  const col = parent.addStack();
  col.layoutVertically();
  col.size = new Size(cell.width, height);
  const weekend = d.date.getUTCDay() === 0 || d.date.getUTCDay() === 6;
  col.backgroundColor = isFirst ? p.accentSoft : weekend ? p.weekend : p.card2;
  col.cornerRadius = 9;
  const inset = occupied ? CELL_INSET : 3;
  col.setPadding(CELL_PAD, inset, CELL_PAD, inset);
  col.spacing = CELL_GAP;
  if (!occupied) {
    txt(col, weekday(d), 10, isFirst ? p.accent : p.muted, true);
    txt(col, `${d.date.getUTCDate()}.`, 14, isFirst ? p.accent : p.fg, true);
    if (cell.monthLabel) txt(col, cell.monthLabel, MONTH_FONT, p.muted);
    fillRest(col, height-measureCell(cell)-CELL_GAP);
    return;
  }
  const head = cell.monthBeside ? col.addStack() : col;
  if (cell.monthBeside) { head.layoutHorizontally(); head.centerAlignContent(); head.spacing = 4; }
  txt(head, dateText(d), DATE_FONT, isFirst ? p.accent : p.fg, true);
  if (cell.monthLabel) txt(head, cell.monthLabel, MONTH_FONT, p.muted);
  for (const {entry:e, lines} of cell.chips) {
    const chip = col.addStack();
    chip.layoutVertically();
    chip.size = new Size(cell.width-2*CELL_INSET, 0);
    const look = tintedChip(e.appearance);
    const attention = e.appearance && (e.appearance.near || e.appearance.overdue);
    chip.backgroundColor = look ? look.bg : e.deadline || e.next ? p.accentSoft : p.card;
    if (attention) { chip.borderWidth = 2; chip.borderColor = p.overdue; }
    else if (e.next) { chip.borderWidth = 1; chip.borderColor = p.accent; }
    chip.cornerRadius = 6;
    chip.setPadding(CHIP_PAD, CHIP_INSET, CHIP_PAD, CHIP_INSET);
    chip.spacing = 0;
    txt(chip, timeText(e), TIME_FONT, look ? look.fg : e.past ? p.muted : p.accent, true);
    txt(chip, e.title, TITLE_FONT, look ? look.fg : e.past ? p.muted : p.fg, !e.past, lines);
  }
  if (total > cell.chips.length) txt(col, `+${total - cell.chips.length} weitere`, 10, p.muted);
  fillRest(col, height-measureCell(cell)-CELL_GAP);
}
// Lists: chips wrap at the available width, rows are paid for in points.
const TASK_GAP = 5, ROW_GAP = 4, ROW_PAD = 3, TASK_INSET = 6, MARK_GAP = 4;
const LIST_GAP = 8, SECTION_GAP = 6, META_FONT = 10;
const ARROW_WIDTH = 34, ARROW_HEIGHT = 22, ARROW_GAP = 4, BAR_WIDTH = 24;
function itemMark(item, fallback) {
  const a = item.appearance;
  return item.urgency === 'overdue' || a && (a.near || a.overdue) ? '!' : a && a.important ? '★' : fallback;
}
function rowHeight(lines, font) { return lines*lineHeight(font) + 2*ROW_PAD; }
function isUrgent(item) { return item.urgency === 'overdue' || item.urgency === 'today'; }
// Label and widths of an item, measured once per font: many splits are tried.
function measureItem(item, format, font, bullet) {
  item.sizes = item.sizes || {};
  if (item.sizes[font]) return item.sizes[font];
  const mark = itemMark(item,bullet), label = format(item), plain = assignmentTitle(item);
  const measure = text => ({label:text, width:textWidth(text,font,true),
    word:longestWord(text,font)});
  return item.sizes[font] = {mark, ...measure(label),
    // Two mark gaps: a wrapped chip ends with a flexible spacer.
    overhead:2*TASK_INSET + textWidth(mark,font,true) + 2*MARK_GAP,
    // A quantity is dropped before an article name wraps.
    short:format === formatShoppingLine ? measure(plain) : null};
}
function planTasks(items, width, budget, format = formatTaskLine, font = 12, bullet = '•') {
  const rows = [];
  let height = 0, shown = 0, shortened = 0, missed = 0;
  for (const item of items) {
    const size = measureItem(item,format,font,bullet), {mark, overhead} = size, urgent = isUrgent(item);
    const {label, width:labelWidth, word} = size.short && size.width+overhead > width ? size.short : size;
    const ideal = labelWidth+overhead;
    let lines = ideal <= width ? 1 : wrappedLines(label,width-overhead,font,true);
    const gap = rows.length ? ROW_GAP : 0;
    // No break inside a word where a wider column could keep it whole.
    const tooLong = lines > (urgent ? 5 : 3) || lines > 1 && word+overhead > width && width < 240, tooHigh = height+gap+rowHeight(lines,font) > budget;
    const chip = {key:item.key, label, mark, lines, width:Math.min(ideal,width), urgency:item.urgency, appearance:item.appearance, assignment:item.assignment};
    // Dated tasks stay in order; everything else may fill an earlier gap.
    let row = !tooLong && (item.date ? rows.slice(-1) : rows).find(r => r.lines === lines && r.used+TASK_GAP+chip.width <= width);
    if (!row) {
      if (tooLong || tooHigh) {
        // A title without room counts as hidden instead of being cut. Only an
        // urgent first task is shortened rather than left out.
        const room = Math.floor((budget-2*ROW_PAD)/lineHeight(font));
        if (rows.length || !urgent || room < 1) { if (urgent) missed++; continue; }
        lines = chip.lines = Math.min(3,room); shortened++;
      }
      row = {items:[], used:-TASK_GAP, lines};
      rows.push(row); height += rowHeight(lines,font)+gap;
    }
    row.items.push(chip); row.used += TASK_GAP+chip.width; shown++;
  }
  return {rows, shown, height, shortened, missed};
}
function overflowText(hidden, truncated, compact = false) {
  const suffix = compact ? '' : ' weitere';
  return truncated ? `≥${hidden + 1}${suffix}` : hidden ? `+${hidden}${suffix}` : '';
}
function listSpec(kind, data, width, budget, font) {
  const tasks = kind === 'tasks';
  const items = tasks ? data.tasks : data.shopping, truncated = tasks ? data.tasksTruncated : data.shoppingTruncated;
  const spec = {kind, title:tasks ? 'Aufgaben' : 'Einkäufe', width, items, truncated, font, headFont:font < 12 || budget < 80 ? 11 : 13};
  const plan = head => planTasks(items,width,budget-head-ROW_GAP,tasks ? formatTaskLine : formatShoppingLine,font,tasks ? '•' : '–');
  let head = lineHeight(spec.headFont);
  spec.plan = plan(head);
  spec.pages = data.view ? data.view[kind] : [];
  spec.total = data.view ? data.total[kind] : items.length;
  // Arrows appear only where there is something to turn to.
  if (data.view && (spec.pages.length || spec.plan.shown < items.length)) {
    head = Math.max(head,ARROW_HEIGHT);
    spec.plan = plan(head);
    spec.arrows = [...(spec.pages.length ? ['up'] : []), ...(spec.plan.shown && spec.plan.shown < items.length ? ['down'] : [])];
  } else spec.arrows = [];
  // The count alone already says that a list is empty.
  spec.note = !items.length && !truncated && head+ROW_GAP+lineHeight(font) <= budget;
  spec.height = head + (spec.note ? ROW_GAP+lineHeight(font) : spec.plan.shown ? ROW_GAP+spec.plan.height : 0);
  return spec;
}
// One count per list: hidden entries, or the total when all are visible. The
// short form is used where the long one, or the time beside it, has no room.
function listHeader(spec, stamps = []) {
  const hidden = spec.items.length-spec.plan.shown;
  // On later pages the position says more than the rest.
  const before = spec.total-spec.items.length, range = `${before+1}${spec.plan.shown > 1 ? `–${before+spec.plan.shown}` : ''}`, all = `${spec.total}${spec.truncated ? '+' : ''}`;
  const counts = spec.pages.length ? [`${range} von ${all}`,`${range}/${all}`] : hidden || spec.truncated ? [overflowText(hidden,spec.truncated),overflowText(hidden,spec.truncated,true)] : [String(spec.items.length)];
  const free = spec.width-textWidth(spec.title,spec.headFont,true)-4-spec.arrows.length*(ARROW_WIDTH+ARROW_GAP);
  for (const stamp of [...stamps,'']) {
    for (const count of counts) {
      if (textWidth(count,META_FONT)+(stamp ? 8+textWidth(stamp,META_FONT) : 0) <= free) return {count, stamp};
    }
  }
  return {count:counts[counts.length-1], stamp:'', tight:true};
}
function stampText(data) {
  return `${STAMP.format(new Date(data.fetchedAt))}${data.calendarIncomplete ? ' · Kalenderdaten begrenzt' : ''}`;
}
// Best use of the points below the calendar strip.
function planLists(data, width, budget, family) {
  const compact = family === 'small' || family === 'medium';
  const hasTasks = !!(data.tasks.length || data.tasksTruncated), hasShopping = !!(data.shopping.length || data.shoppingTruncated);
  const stamp = stampText(data), note = hasShopping && !hasTasks ? `Keine offenen Aufgaben · ${stamp}` : stamp;
  let best = null;
  const consider = (layout, font, specs, penalty = 0) => {
    // The time goes to the last heading with room for it.
    const heads = specs.map(s => listHeader(s,[note,stamp]).stamp);
    let headAt = heads.length-1;
    while (headAt > 0 && !heads[headAt]) headAt--;
    const inHead = heads[headAt];
    const height = (layout === 'vertical' ? specs.reduce((n,s) => n+s.height,(specs.length-1)*SECTION_GAP) : Math.max(...specs.map(s => s.height)))
      + (inHead ? 0 : ROW_GAP+lineHeight(META_FONT));
    if (height > budget) return;
    // Both lists should show something, urgent tasks first, then most titles.
    const value = specs.reduce((n,s) => n + s.plan.shown + 4*(1-0.6**s.plan.shown) - 2*s.plan.missed
      - (s.items.length && !s.plan.shown ? 20 : 8*s.plan.shortened),0)
      // With arrows both lists stay reachable: share the room, keep headings whole.
      - (data.view ? specs.reduce((n,s) => n + 10*(1-s.plan.shown/Math.max(1,s.items.length))**2 + (s.arrows.length && listHeader(s).tight ? 15 : 0),0) : 0)
      + 0.5*font - (layout === 'vertical' ? 0.1 : 0) - height/1000 - penalty;
    if (!best || value > best.value) best = {layout, font, specs, height, value, inHead, headAt, stamp};
  };
  const foot = ROW_GAP+lineHeight(META_FONT);
  for (const font of compact ? [12,11] : [14,13,12]) {
    // Try the full height first; keep room for a separate time line as well.
    for (const room of [budget,budget-foot]) {
      if (room !== budget && best && best.font === font && best.inHead) break;
      if (!hasTasks || !hasShopping) {
        consider('vertical',font,[listSpec(hasShopping ? 'shopping' : 'tasks',data,width,room,font)]);
        continue;
      }
      // Without room for both sections a small widget keeps the shopping list.
      if (family === 'small') consider('vertical',font,[listSpec('shopping',data,width,room,font)],10);
      const row = rowHeight(1,font)+ROW_GAP, head = lineHeight(13);
      for (let h=head+row; h<=room-SECTION_GAP-head; h+=row) {
        const tasks = listSpec('tasks',data,width,h,font);
        consider('vertical',font,[tasks,listSpec('shopping',data,width,room-SECTION_GAP-tasks.height,font)]);
        if (tasks.plan.shown === data.tasks.length) break;
      }
      const available = width-LIST_GAP;
      const least = width < 280 ? 94 : 110;
      for (let w=least; w<=available-least; w+=24) {
        consider('horizontal',font,[listSpec('tasks',data,w,room,font),listSpec('shopping',data,available-w,room,font)]);
      }
    }
  }
  return best;
}
const STRIP_GAP = 6, CHIP_HEIGHT = CELL_GAP + 2*CHIP_PAD + lineHeight(TIME_FONT) + lineHeight(TITLE_FONT);
// One height budget for the whole widget. The strip is exactly as tall as its
// fullest visible day. Points the lists cannot use complete the visible days;
// a further day should not cost an entry that the free height could have shown.
function planLayout(data, family, screen, later = !!data.view) {
  const box = widgetMetrics(family,screen), listPlans = new Map();
  const earlier = !!data.view && data.view.days.length > 1;
  const strip = box.width-(earlier ? BAR_WIDTH+GAP : 0)-(later ? BAR_WIDTH+GAP : 0);
  let best = null, smallest = null;
  for (const calendar of calendarPlans(data.days,strip,family)) {
    if (!smallest) smallest = calendar;
    if (calendar.height > box.height) break;
    const budget = box.height-calendar.height-STRIP_GAP;
    if (!listPlans.has(budget)) listPlans.set(budget,planLists(data,box.width,budget,family));
    const lists = listPlans.get(budget);
    if (!lists) continue;
    growDays(calendar,box.height-STRIP_GAP-lists.height);
    const spare = box.height-STRIP_GAP-lists.height-calendar.height;
    const wasted = Math.min(incompleteEntries(calendar),Math.floor(spare/CHIP_HEIGHT));
    const value = calendarValue(calendar)+lists.value-4*wasted;
    if (!best || value > best.value) best = {value, calendar, lists, box, spare};
  }
  best = best || {calendar:smallest, lists:null, box, spare:box.height-smallest.height};
  // Nothing follows the very last day: give the arrow's width back to the days.
  if (later && data.last && best.calendar.cells.length === data.days.length) return planLayout(data,family,screen,false);
  return {...best, earlier, later};
}
// A sized stack with a background is the button: iOS draws it as it is.
function addArrow(parent, sign, label, view, width, height, font, p) {
  const arrow = parent.addStack();
  arrow.layoutHorizontally(); arrow.centerAlignContent();
  arrow.size = new Size(width, height);
  arrow.backgroundColor = p.accentSoft; arrow.cornerRadius = 7;
  arrow.addSpacer(); txt(arrow, sign, font, p.accent, true); arrow.addSpacer();
  arrow.setAction(label, {id:JSON.stringify(view)});
}
function addList(parent, spec, p, stamp, home, view) {
  const box = parent.addStack();
  box.layoutVertically(); box.size = new Size(spec.width, 0); box.spacing = ROW_GAP;
  // Section URLs are same-origin, contain no credentials, and retain browser
  // session authentication and the normal household chooser.
  if (home) box.url = home + '?section=' + spec.kind;
  const header = box.addStack(); header.layoutHorizontally(); header.centerAlignContent();
  const {count} = listHeader(spec,[stamp]);
  txt(header, spec.title, spec.headFont, p.accent, true);
  header.addSpacer(4); txt(header, count, META_FONT, p.muted);
  header.addSpacer();
  if (stamp) txt(header, stamp, META_FONT, p.muted);
  for (const way of spec.arrows) {
    header.addSpacer(ARROW_GAP);
    const shown = spec.plan.rows.flatMap(row => row.items.map(item => item.key)).join('');
    const pages = way === 'up' ? spec.pages.slice(0,-1) : [...spec.pages,shown];
    addArrow(header, way === 'up' ? '▲' : '▼', `${spec.title}: ${way === 'up' ? 'zurück' : 'weitere'}`, {...view,[spec.kind]:pages}, ARROW_WIDTH, ARROW_HEIGHT, 11, p);
  }
  if (spec.note) txt(box, 'Keine offenen Aufgaben.', spec.font, p.muted);
  for (const packed of spec.plan.rows) {
    const row = box.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = TASK_GAP;
    for (const item of packed.items) {
      const chip = row.addStack(); chip.layoutHorizontally(); chip.centerAlignContent();
      // One line takes its natural width; only wrapped titles need a fixed one.
      if (item.lines > 1) chip.size = new Size(item.width, 0);
      chip.setPadding(ROW_PAD, TASK_INSET, ROW_PAD, TASK_INSET); chip.spacing = MARK_GAP;
      const overdue = item.urgency === 'overdue', today = item.urgency === 'today';
      const a = item.appearance, look = tintedChip(item.assignment?.color ? {...a,color:item.assignment.color} : a);
      const attention = a && (a.near || a.overdue);
      chip.backgroundColor = look ? look.bg : overdue ? p.overdueSoft : today ? p.accentSoft : spec.kind === 'shopping' ? p.card2 : p.card;
      chip.cornerRadius = 8;
      if (attention) { chip.borderWidth = 2; chip.borderColor = p.overdue; }
      txt(chip, item.mark, spec.font, look ? look.fg : overdue ? p.overdue : p.accent, true);
      txt(chip, item.label, spec.font, look ? look.fg : overdue ? p.overdue : p.fg, today || overdue || attention, item.lines);
      if (item.lines > 1) chip.addSpacer();
    }
    row.addSpacer();
  }
}
function addLists(parent, lists, p, home, view) {
  const box = parent.addStack();
  if (lists.layout === 'vertical') { box.layoutVertically(); box.spacing = SECTION_GAP; }
  else { box.layoutHorizontally(); box.topAlignContent(); box.spacing = LIST_GAP; }
  lists.specs.forEach((spec,i) => addList(box, spec, p, i === lists.headAt ? lists.inHead : '', home, view));
  if (!lists.inHead) { parent.addSpacer(ROW_GAP); txt(parent, lists.stamp, META_FONT, p.muted); }
}
// iOS never refreshes before this time and may take longer. It grants roughly
// 40 to 70 refreshes a day, so asking more often than every 15 minutes only
// uses them up early. After a failed request the widget is empty: ask sooner.
function nextRefresh(data, now = Date.now(), failed = false) {
  let next = now + (failed ? 5 : 15) * 60000;
  function consider(item) {
    const change = item.appearance && item.appearance.nextChange;
    if (Number.isFinite(change) && change > now) next = Math.min(next, change);
  }
  if (data) {
    for (const day of data.days) day.events.forEach(consider);
    data.tasks.forEach(consider); // Includes tasks outside the displayed days.
  }
  return new Date(next);
}
function makeWidget(c, data, message, family, view = null) {
  const w = new ListWidget();
  const p = palette();
  w.backgroundColor = p.bg;
  w.setPadding(PAD_Y, PAD_X, PAD_Y, PAD_X);
  w.spacing = 0; // Gaps are explicit so that planned and drawn height agree.
  w.refreshAfterDate = nextRefresh(data, Date.now(), Boolean(c) && !data);
  if (c) w.url = c.home;
  if (!data) {
    w.addSpacer(); txt(w, message || 'Bitte in Scriptable verbinden.', 13, p.muted, false, 4); w.addSpacer();
    return w;
  }
  // Without tappable stacks (Scriptable before 1.8) nothing changes.
  if (view && canPage(family)) {
    data = pageData(data, view);
    if (isPaged(data.view)) w.refreshAfterDate = new Date(Math.min(+w.refreshAfterDate, (view.at || Date.now()) + VIEW_MINUTES*60000));
  }
  const {calendar, lists, spare, earlier, later} = planLayout(data, family, Device.screenSize());
  const row = w.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = GAP;
  const days = data.view ? data.view.days : [0], start = days[days.length-1];
  const turn = (sign, label, next, bar = row, height = calendar.height) => addArrow(bar, sign, label, {...data.view,days:next}, BAR_WIDTH, height, 16, p);
  if (earlier && days.length > 2) {
    // Far from today a second arrow leads straight back.
    const bar = row.addStack(), half = (calendar.height-GAP)/2;
    bar.layoutVertically(); bar.spacing = GAP; bar.size = new Size(BAR_WIDTH, calendar.height);
    turn('‹', 'Frühere Tage', days.slice(0,-1), bar, half);
    turn('«', 'Zurück zu heute', [0], bar, half);
  } else if (earlier) turn('‹', 'Frühere Tage', days.slice(0,-1));
  calendar.cells.forEach((cell, i) => addDayCell(row, cell, calendar.height, p, i === 0 && start === 0));
  if (later) turn('›', 'Spätere Tage', [...days,start+calendar.cells.length]);
  if (lists) {
    w.addSpacer(STRIP_GAP);
    // A small widget has a single tap target.
    addLists(w, lists, p, family === 'small' ? null : c && c.home, data.view);
  }
  fillRest(w, spare);
  return w;
}
async function main() {
  let c = null, data = null, message = null, view = null;
  const screen = Device.screenSize();
  const previewFamily = Math.min(screen.width,screen.height) >= 700 ? 'extraLarge' : 'large';
  const family = config.widgetFamily || previewFamily;
  try {
    // A tap runs the script with the arrow's id. Keep the position first, then
    // draw as usual: iOS may show this run or the reload that follows.
    const action = typeof args === 'undefined' ? null : args.widgetAction;
    if (action) saveView(family, action.id);
  } catch (_) { /* The widget still shows the first page. */ }
  try {
    const from = berlinDate(new Date());
    if (canPage(family)) view = loadView(family, from);
    c = loadConfig();
    if (config.runsInApp && !config.runsInWidget) {
      if (c) {
        const a = new Alert();
        a.title = `Familienkalender · V${VERSION}`;
        a.addAction('Vorschau');
        a.addAction('Gerätezugang ändern');
        a.addDestructiveAction('Lokal entfernen');
        a.addCancelAction('Abbrechen');
        const choice = await a.presentAlert();
        if (choice < 0) return;
        if (choice === 2) { clearConfig(); c = null; return; }
        if (choice === 1) {
          const x = await setup(); if (!x) return; c = x.c; data = x.snapshot;
        }
      } else {
        const x = await setup(); if (!x) return; c = x.c; data = x.snapshot;
      }
    }
    if (config.runsInAccessoryWidget) message = 'Nur Startbildschirm-Widget verwenden.';
    else if (c && data) view = view && firstView(from); // Just connected.
    else if (c) {
      const start = view ? view.days[view.days.length-1] : 0;
      data = await fetchSnapshot(c, start ? dateAfter(from, start) : '');
    }
  } catch (e) {
    message = typeof e.message === 'string' && /^(Bitte die|Ungültig|Unbekannter|Kalender|Keine |Gerätezugang)/.test(e.message) ? e.message : 'Einrichtung oder Abruf fehlgeschlagen.';
    data = null;
  }
  const w = makeWidget(c, data, message, family, view);
  if (config.runsInWidget) Script.setWidget(w);
  else if (config.runsInApp) {
    if (previewFamily === 'extraLarge') await w.presentExtraLarge();
    else await w.presentLarge();
  }
}
await main();
Script.complete();
