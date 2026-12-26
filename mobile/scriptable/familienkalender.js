// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: deep-green; icon-glyph: calendar-alt;
// Familiengewebe: read-only presentation of the existing shared widget API.
// Version 11: device-aware width and balanced sparse/dense layout.
// No remote script updates or additional credentials.
// Keep the existing credential namespace; do not re-enroll this device.
const VERSION = 11;
const KEY = 'net.heimgewebe.familiengewebe.scriptable.widget.v2';
const LEGACY_KEYS = [
  'net.heimgewebe.familiengewebe.scriptable.widget.v1',
  'net.heimgewebe.familiengewebe.scriptable.widget.v2',
];
const DAY = 86400000;
const WEEKDAY = new Intl.DateTimeFormat('de-DE', { weekday: 'short', timeZone: 'UTC' });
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
function project(raw, now = new Date()) {
  if (!raw || raw.schema_version !== 1 || raw.display_zone !== 'Europe/Berlin') fail('Unbekannter Kalender-Datenvertrag');
  const start = day(raw.from), end = day(raw.to_exclusive), n = (end - start) / DAY;
  if (![1, 7, 31].includes(n) || raw.from !== berlinDate(now)) fail('Kalenderzeitraum ungültig oder veraltet');
  const groups = [raw.events, raw.tasks, raw.shopping];
  if (groups.some(g => !g || !Array.isArray(g.items) || typeof g.truncated !== 'boolean' || g.items.length > 50)) fail('Ungültige Kalenderdaten');

  const days = Array.from({ length: n }, (_, i) => ({ date: new Date(start + i * DAY), events: [], deadlines: [] }));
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
  // Never claim a globally next event from an incomplete calendar projection.
  if (!eventIncomplete && timed.length) {
    timed.sort((a,b) => a.instant - b.instant);
    timed[0].entry.next = true;
  }
  // The widget contract already excludes completed entries. Defensive filtering
  // also prevents displaying a completed row if supplied with an explicit flag.
  const tasks = raw.tasks.items.filter(item => item && item.done !== true)
    .map(item => {
      const date = readOptionalDate(item);
      const urgency = !date ? 'undated' : date < raw.from ? 'overdue' : date === raw.from ? 'today' : 'later';
      return { title: readTitle(item, 'Aufgabe'), date, urgency, appearance: entryAppearance(item, now) };
    })
    .sort((a,b) => (a.date || '9999-12-31').localeCompare(b.date || '9999-12-31'));
  for (const task of tasks) {
    if (!task.date) continue;
    const index = (day(task.date) - start) / DAY;
    if (index >= 0 && index < days.length) {
      days[index].deadlines.push({ title: task.title, time: 'Fällig', deadline: true, appearance: task.appearance });
    }
  }
  const shopping = raw.shopping.items.filter(item => item && item.done !== true)
    .map(item => ({ title: readTitle(item, 'Einkauf'),
      quantity: typeof item.quantity === 'string' ? item.quantity.trim().replace(/\s+/g, ' ').slice(0, 100) : '', appearance: entryAppearance(item, now) }));
  return { days, tasks, shopping, fetchedAt: +now, tasksTruncated: raw.tasks.truncated,
    shoppingTruncated: raw.shopping.truncated,
    incomplete: eventIncomplete || raw.tasks.truncated || raw.shopping.truncated };
}
async function fetchSnapshot(c) {
  // A legacy server explicitly rejects the additive selector. Only that
  // definite same-origin read response permits one neutral compatibility GET.
  for (const appearance of [true, false]) {
    const requestURL = c.url + "?days=31" + (appearance ? "&appearance=1" : "");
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
    if (appearance && code === 400 && raw && raw.error === 'invalid_query') continue;
    if (code !== 200) fail('Kalenderabruf fehlgeschlagen.');
    return project(raw);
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
  for (const key of LEGACY_KEYS) if (Keychain.contains(key)) Keychain.remove(key);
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
// Preserve the real-device 820x1180 reference with 24 pt padding plus a
// conservative rounding/layout allowance. Unknown screens keep V10 limits.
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
function widgetMetrics(family, screen) {
  const key = screenKey(screen), ipad = IPAD_CANVAS[key], iphone = IPHONE_CANVAS[key];
  const canvas = ipad || iphone;
  if (family === 'extraLarge') return {
    width: ipad ? Math.floor(ipad[2]-30) : 600,
    height: ipad ? Math.floor(184+ipad[1]-342) : 184, taskRows:4, columns:2
  };
  if (family === 'large') return {
    width: canvas ? Math.floor(canvas[1]-28) : 270,
    height: canvas ? Math.floor(178+(ipad ? ipad[1] : iphone[2])-342) : 178, taskRows:5, columns:1
  };
  if (family === 'medium') return {
    width: canvas ? Math.floor(canvas[1]-28) : 270, height:70, taskRows:2, columns:1
  };
  return {width:canvas ? Math.floor(canvas[0]-28) : 110, height:105, taskRows:0, columns:1};
}
const GAP = 4;
function orderedEvents(d) {
  // Prefer upcoming/running events to ended timed events, and retain all-day
  // entries and deadlines rather than removing past appointments altogether.
  return [...d.events].sort((a,b) => Number(b.next) - Number(a.next) || Number(a.past) - Number(b.past));
}
function dayEntries(d) { return [...orderedEvents(d), ...d.deadlines]; }
function minimumDayWidth(d) {
  const entries = dayEntries(d);
  if (!entries.length) return 34;
  const longest = entries.reduce((n, e) => Math.max(n, [...e.title].length), 0);
  return longest > 22 ? 110 : longest > 12 ? 94 : 80;
}
function planDays(days, budget) {
  const cells = [];
  let used = 0;
  for (const d of days) {
    const width = Math.min(minimumDayWidth(d), budget);
    const cost = width + (cells.length ? GAP : 0);
    if (used + cost > budget) break;
    cells.push({ day: d, width }); used += cost;
  }
  const recipients = cells.filter(c => dayEntries(c.day).length);
  const targets = recipients.length ? recipients : cells;
  if (targets.length) {
    const spare = Math.max(0, Math.floor(budget - used));
    const each = Math.floor(spare / targets.length);
    targets.forEach((c, i) => { c.width += each + (i < spare % targets.length ? 1 : 0); });
  }
  return cells;
}
function formatTaskLine(item) {
  if (item.urgency === 'today') return `Heute · ${item.title}`;
  if (item.date) {
    const parts = item.date.split('-');
    return `${parts[2]}.${parts[1]}. · ${item.title}`;
  }
  return item.title;
}
function formatShoppingLine(item) {
  // Put the title first so a long quantity cannot hide the article name.
  return item.quantity && item.quantity.length <= 24 ? `${item.title} · ${item.quantity}` : item.title;
}
function addDayCell(parent, cell, p, metrics, isFirst) {
  const d = cell.day, entries = dayEntries(d), occupied = entries.length > 0;
  const col = parent.addStack();
  col.layoutVertically();
  col.size = new Size(cell.width, metrics.height);
  const weekend = d.date.getUTCDay() === 0 || d.date.getUTCDay() === 6;
  col.backgroundColor = isFirst ? p.accentSoft : weekend ? p.weekend : p.card2;
  col.cornerRadius = 9;
  const compact = metrics.height < 100;
  col.setPadding(compact ? 4 : 6, occupied ? 5 : 3, compact ? 3 : 5, occupied ? 5 : 3);
  col.spacing = compact ? 1 : 2;
  const weekday = WEEKDAY.format(d.date).replace(/\.$/, '');
  const dateLabel = `${d.date.getUTCDate()}.${d.date.getUTCMonth()+1}.`;
  if (compact && occupied) {
    txt(col, `${weekday} ${dateLabel}`, 10, isFirst ? p.accent : p.fg, true);
  } else {
    txt(col, weekday, 11, isFirst ? p.accent : p.muted, true);
  }
  if (compact && !occupied) {
    txt(col, dateLabel, 11, isFirst ? p.accent : p.fg, true);
  } else if (!compact) {
    txt(col, `${d.date.getUTCDate()}.`, 20, isFirst ? p.accent : p.fg, true);
    txt(col, `${d.date.getUTCMonth()+1}.`, 10, p.muted);
  }
  if (!occupied) { col.addSpacer(); return; }
  const limit = metrics.height >= 150 ? 2 : 1;
  // When both types occur, keep one appointment and one explicitly labelled
  // task deadline visible on larger families. No event records are created.
  const visible = limit === 2 && d.events.length && d.deadlines.length
    ? [orderedEvents(d)[0], d.deadlines[0]] : entries.slice(0, limit);
  for (const e of visible) {
    const chip = col.addStack();
    chip.layoutVertically();
    const look = tintedChip(e.appearance);
    const attention = e.appearance && (e.appearance.near || e.appearance.overdue);
    chip.backgroundColor = look ? look.bg : e.deadline || e.next ? p.accentSoft : p.card;
    if (attention) { chip.borderWidth = 2; chip.borderColor = p.overdue; }
    else if (e.next) { chip.borderWidth = 1; chip.borderColor = p.accent; }
    chip.cornerRadius = 6;
    chip.setPadding(compact ? 2 : 3, 4, compact ? 2 : 3, 4);
    chip.spacing = 0;
    const mark = attention ? '! ' : e.appearance && e.appearance.important ? '★ ' : '';
    txt(chip, mark + (e.next ? `→ ${e.time}` : e.time), 9,
      look ? look.fg : e.past ? p.muted : p.accent, true);
    txt(chip, e.title, 11, look ? look.fg : e.past ? p.muted : p.fg, !e.past, metrics.height >= 150 ? 2 : 1);
  }
  if (entries.length > visible.length) txt(col, `+${entries.length - visible.length} weitere`, 10, p.muted);
  col.addSpacer();
}
// Compact flow layout: preserve prioritized order, wrap at available width.
const TASK_GAP = 5;
const TASK_FONT = 12;
const TASK_INSET = 12;
const TASK_MARK = 12;
const DEFAULT_LIST_STYLE = {font: TASK_FONT, stacked: false};
function estimatedTaskTextWidth(text, font = TASK_FONT) {
  let em = 0;
  for (const ch of text) {
    if (/\s/u.test(ch)) em += 0.34;
    else if (/[ilI1.,:;!|']/u.test(ch)) em += 0.32;
    else if (/[MW@%&]/u.test(ch)) em += 0.94;
    else if (/[A-ZÄÖÜ0-9]/u.test(ch)) em += 0.71;
    else if (/[a-zäöüß]/u.test(ch)) em += 0.58;
    else em += 1.05;
  }
  return Math.ceil(em * font * 1.08);
}
function planTasks(items, budget, rowLimit, format = formatTaskLine, style = DEFAULT_LIST_STYLE) {
  const rows = [];
  let row = null, usedHeight = 0, shown = 0;
  for (const item of items) {
    let label = format(item);
    const markWidth = Math.max(TASK_MARK, style.font);
    if (format === formatShoppingLine && estimatedTaskTextWidth(label, style.font) + TASK_INSET + markWidth > budget
        && label !== item.title) label = item.title;
    const ideal = Math.max(34, estimatedTaskTextWidth(label, style.font) + TASK_INSET + markWidth);
    const width = style.stacked ? budget : Math.min(budget, ideal);
    // Use the last available line even if a long title must be shortened.
    const lines = ideal > budget && rowLimit - usedHeight > 1 ? 2 : 1;
    const cost = width + (row && row.items.length ? TASK_GAP : 0);
    if (!row || row.used + cost > budget || lines !== row.lines) {
      if (usedHeight + lines > rowLimit) break;
      row = {items: [], used: 0, lines};
      rows.push(row); usedHeight += lines;
    }
    row.used += width + (row.items.length ? TASK_GAP : 0);
    row.items.push({label, width, lines, urgency: item.urgency, appearance: item.appearance}); shown++;
  }
  return {rows, shown};
}
function overflowText(hidden, truncated, compact = false) {
  const suffix = compact ? '' : ' weitere';
  return truncated ? `≥${hidden + 1}${suffix}` : hidden ? `+${hidden}${suffix}` : '';
}
const LIST_GAP = 8;
function listPlans(data, width, rows, style = DEFAULT_LIST_STYLE) {
  const shoppingPresent = data.shopping.length || data.shoppingTruncated;
  const tasksPresent = data.tasks.length || data.tasksTruncated;
  if (!shoppingPresent) return [{title:'Aufgaben', width, plan:planTasks(data.tasks,width,rows,formatTaskLine,style), items:data.tasks, truncated:data.tasksTruncated, mark:'•'}];
  if (!tasksPresent) return [{title:'Einkäufe', width, plan:planTasks(data.shopping,width,rows,formatShoppingLine,style), items:data.shopping, truncated:data.shoppingTruncated, mark:'–'}];
  // Two independently flowing regions. Select a bounded width split by the
  // number of actually visible titles, retaining a useful minimum for both.
  const available = width - LIST_GAP;
  let best = null;
  for (const fraction of [0.50, 0.40, 0.60, 0.33, 0.67]) {
    const tw = Math.floor(available * fraction), sw = available - tw;
    if (Math.min(tw, sw) < 118 && fraction !== 0.50) continue;
    const t = planTasks(data.tasks, tw, rows, formatTaskLine, style);
    const s = planTasks(data.shopping, sw, rows, formatShoppingLine, style);
    const score = t.shown + s.shown;
    if (!best || score > best.score) best = {score, tw, sw, t, s};
  }
  return [
    {title:'Aufgaben', width:best.tw, plan:best.t, items:data.tasks, truncated:data.tasksTruncated, mark:'•'},
    {title:'Einkäufe', width:best.sw, plan:best.s, items:data.shopping, truncated:data.shoppingTruncated, mark:'–'}
  ];
}
function addList(parent, spec, p, compact, stamp = '', home = null, style = DEFAULT_LIST_STYLE) {
  const box = parent.addStack();
  box.layoutVertically(); box.size = new Size(spec.width, 0); box.spacing = style.font > TASK_FONT ? 5 : 3;
  // Section URLs are same-origin, contain no credentials, and retain browser
  // session authentication and the normal household chooser.
  if (home) box.url = home + '?section=' + (spec.mark === '–' ? 'shopping' : 'tasks');
  const header = box.addStack(); header.layoutHorizontally(); header.centerAlignContent();
  txt(header, spec.title, compact ? 11 : Math.max(13, style.font - 2), p.accent, true);
  const metaFont = Math.max(10, style.font - 6);
  const more = overflowText(spec.items.length - spec.plan.shown, spec.truncated, spec.width < 180);
  if (spec.width >= 180 || !more) {
    const count = spec.truncated ? `≥${spec.items.length+1}` : String(spec.items.length);
    header.addSpacer(4); txt(header, count, metaFont, p.muted);
  }
  if (more) {
    header.addSpacer(4);
    txt(header, more, metaFont, p.muted);
  }
  header.addSpacer();
  if (stamp) txt(header, stamp, metaFont, p.muted);
  if (!spec.items.length && !spec.truncated) {
    txt(box, 'Keine offenen Aufgaben.', style.font, p.muted);
  }
  for (const packed of spec.plan.rows) {
    const row = box.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = TASK_GAP;
    for (const item of packed.items) {
      const chip = row.addStack(); chip.layoutHorizontally(); chip.centerAlignContent();
      chip.size = new Size(item.width, 0);
      const inset = style.font > TASK_FONT ? 4 : 2;
      chip.setPadding(inset, 6, inset, 6); chip.spacing = 4;
      const overdue = item.urgency === 'overdue', today = item.urgency === 'today';
      const a = item.appearance, look = tintedChip(a);
      const attention = a && (a.near || a.overdue);
      chip.backgroundColor = look ? look.bg : overdue ? p.overdueSoft : today ? p.accentSoft : spec.mark === '–' ? p.card2 : p.card;
      chip.cornerRadius = 8;
      if (attention) { chip.borderWidth = 2; chip.borderColor = p.overdue; }
      const mark = attention || overdue ? '!' : a && a.important ? '★' : spec.mark;
      txt(chip, mark, style.font, look ? look.fg : overdue ? p.overdue : p.accent, true);
      txt(chip, item.label, style.font, look ? look.fg : overdue ? p.overdue : p.fg, today || overdue || attention, item.lines);
      chip.addSpacer();
    }
    row.addSpacer();
  }
}
function listRowBudget(data, metrics, family) {
  const shopping = data.shopping.length || data.shoppingTruncated;
  return family === 'medium' && shopping ? 1 : Math.min(metrics.taskRows, family === 'medium' ? 2 : 7);
}
function adaptiveMetrics(data, family, screen) {
  const base = widgetMetrics(family, screen);
  if (!['large','extraLarge'].includes(family)) return base;
  // Keep the existing maximum calendar height and a conservative 28-point
  // allowance for every extra list row unit. Reclaim space only if the
  // visible calendar loses no entries and the lists gain visible content.
  const cells = planDays(data.days, base.width);
  const density = Math.max(0, ...cells.map(c => dayEntries(c.day).length));
  const baseline = {...base, taskRows: Math.min(base.taskRows,4)};
  const totalHeight = base.height + 28 * baseline.taskRows;
  const plans = m => listPlans(data, m.width, m.taskRows, m.listStyle);
  const counts = m => plans(m).map(s => s.plan.shown);
  const sum = xs => xs.reduce((a,b) => a+b, 0);
  // Retain V7's visibility floor on dense lists, including its sparse-calendar
  // fallback. Prefer larger typography only if neither list loses an entry.
  let fallback = baseline;
  if (density <= 1) {
    const height = density === 0 ? 70 : 118;
    const candidate = {...baseline, height, taskRows:Math.min(7, baseline.taskRows + Math.floor((base.height-height)/28))};
    if (sum(counts(candidate)) > sum(counts(baseline))) fallback = candidate;
  }
  if (!data.tasks.length && !data.shopping.length) return fallback;
  const minimum = counts(fallback);
  const baselineComplete = plans(baseline).every(s => !s.truncated && s.plan.shown === s.items.length);
  // Keep the normal day header and two-line calendar chips on enlarged
  // layouts. At most one entry per day may trade unused height for the lists.
  const compactHeight = density === 0 ? 105 : density === 1 ? 150 : base.height;
  // V9 restores the compact V7 flow; no full-width single-item bars.
  // Typography is a modest improvement, not the dominant layout goal.
  for (const font of [14, 13]) {
    // Includes line height, vertical padding, row gap and a conservative
    // extra header allowance. Never exceed V7's estimated combined budget.
    const rowHeight = Math.ceil(font * 1.5 + 10);
    for (const stacked of [false]) {
      for (const height of [...new Set([base.height, Math.min(base.height, compactHeight)])]) {
        // If every list entry already fits, keep the day strip substantial.
        // Do not collapse it simply to increase a font by one or two points.
        if (baselineComplete && height < base.height) continue;
        const taskRows = Math.min(7, Math.floor((totalHeight - height - 8) / rowHeight));
        if (taskRows < 1) continue;
        const candidate = {...baseline, height, taskRows, listStyle:{font, stacked}};
        const specs = plans(candidate);
        if (!specs.every((s,i) => s.plan.shown >= minimum[i])) continue;
        if (stacked && !specs.every(s => s.plan.shown === s.items.length)) continue;
        return candidate;
      }
    }
  }
  return fallback;
}
function addLists(parent, data, p, metrics, family, home) {
  const compact = family === 'medium';
  const both = (data.tasks.length || data.tasksTruncated) && (data.shopping.length || data.shoppingTruncated);
  const onlyShopping = !(data.tasks.length || data.tasksTruncated) && (data.shopping.length || data.shoppingTruncated);
  const rows = listRowBudget(data, metrics, family);
  const specs = listPlans(data, metrics.width, rows, metrics.listStyle);
  const stamp = `${STAMP.format(new Date(data.fetchedAt))}${data.incomplete ? ' · unvollständig' : ''}`;
  const box = parent.addStack(); box.layoutHorizontally(); box.topAlignContent(); box.spacing = LIST_GAP;
  for (const spec of specs) addList(box, spec, p, compact, both || onlyShopping ? '' : stamp, home, metrics.listStyle);
  if (both || onlyShopping) txt(parent, `${onlyShopping ? 'Keine offenen Aufgaben · ' : ''}${stamp}`, metrics.listStyle ? 11 : 10, p.muted);
}
function nextRefresh(data, now = Date.now()) {
  let next = now + 30 * 60000;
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
function makeWidget(c, data, message, family) {
  const w = new ListWidget();
  const p = palette();
  w.backgroundColor = p.bg;
  w.setPadding(8, 12, 8, 12);
  w.spacing = 4;
  w.refreshAfterDate = nextRefresh(data);
  if (c) w.url = c.home;
  if (!data) {
    w.addSpacer(); txt(w, message || 'Bitte in Scriptable verbinden.', 13, p.muted, false, 4); w.addSpacer();
    return w;
  }
  const metrics = adaptiveMetrics(data, family, Device.screenSize());
  const smallShopping = !metrics.taskRows && (data.shopping.length || data.shoppingTruncated);
  if (smallShopping) metrics.height = 70;
  const row = w.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = GAP;
  const cells = planDays(data.days, metrics.width);
  cells.forEach((cell, i) => addDayCell(row, cell, p, metrics, i === 0));
  if (metrics.taskRows) {
    // Restore the quiet V7 separation and keep the calendar dominant.
    w.addSpacer();
    addLists(w, data, p, metrics, family, c && c.home);
  } else {
    w.addSpacer();
    if (smallShopping) {
      const more = overflowText(Math.max(0, data.shopping.length - 1), data.shoppingTruncated, true);
      txt(w, `Einkäufe${more ? ' · ' + more : ''}`, 10, p.accent, true);
      if (data.shopping.length) txt(w, data.shopping[0].title, 11, p.fg, false, 1);
    }
    txt(w, `${STAMP.format(new Date(data.fetchedAt))}${data.incomplete ? ' · unvollständig' : ''}`, 9, p.muted);
  }
  return w;
}
async function main() {
  let c = null, data = null, message = null;
  try {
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
    else if (c && !data) data = await fetchSnapshot(c);
  } catch (e) {
    message = typeof e.message === 'string' && /^(Bitte die|Ungültig|Unbekannter|Kalender|Keine |Gerätezugang)/.test(e.message) ? e.message : 'Einrichtung oder Abruf fehlgeschlagen.';
    data = null;
  }
  const screen = Device.screenSize();
  const previewFamily = Math.min(screen.width,screen.height) >= 700 ? 'extraLarge' : 'large';
  const w = makeWidget(c, data, message, config.widgetFamily || previewFamily);
  if (config.runsInWidget) Script.setWidget(w);
  else if (config.runsInApp) {
    if (previewFamily === 'extraLarge') await w.presentExtraLarge();
    else await w.presentLarge();
  }
}
await main();
Script.complete();
