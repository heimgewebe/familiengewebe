// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: deep-green; icon-glyph: calendar-alt;
// Familiengewebe: read-only presentation of the existing shared widget API.
// Version 12: content-driven layout and explicit overflow.
// No remote script updates or additional credentials.
// Keep the existing credential namespace; do not re-enroll this device.
const VERSION = 12.6;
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
function entryAssignment(item) {
  const a = item && item.assignment;
  if (!a || !['assigned','unassigned','unavailable'].includes(a.state) || typeof a.label !== 'string') return undefined;
  const label = a.label.trim().replace(/\s+/g, ' ').slice(0, 60);
  if (!label) return undefined;
  return {label, color: a.state === 'assigned' && typeof a.color === 'string' && /^#[0-9a-f]{6}$/i.test(a.color) ? a.color : ''};
}
function assignmentTitle(item) {
  return item.assignment ? `${item.assignment.label} · ${item.title}` : item.title;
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
      return { title: readTitle(item, 'Aufgabe'), date, urgency, appearance: entryAppearance(item, now), ...(entryAssignment(item) ? {assignment: entryAssignment(item)} : {}) };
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
    .map(item => ({ title: readTitle(item, 'Einkauf'),
      quantity: typeof item.quantity === 'string' ? item.quantity.trim().replace(/\s+/g, ' ').slice(0, 100) : '', appearance: entryAppearance(item, now), ...(entryAssignment(item) ? {assignment: entryAssignment(item)} : {}) }));
  return { days, tasks, shopping, fetchedAt: +now, tasksTruncated: raw.tasks.truncated,
    shoppingTruncated: raw.shopping.truncated,
    incomplete: eventIncomplete || raw.tasks.truncated || raw.shopping.truncated };
}
async function fetchSnapshot(c) {
  // A legacy server explicitly rejects the additive selector. Only that
  // definite same-origin read response permits one neutral compatibility GET.
  for (const suffix of ['&appearance=1&assignment=1', '&appearance=1', '']) {
    const requestURL = c.url + "?days=31" + suffix;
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
// Count projected entries beyond the visible day strip; empty dates do not
// count. A multi-day event can have more than one projected day entry.
function hiddenCalendarEntries(data,cells) {
  return data.days.slice(cells.length).reduce((n,d)=>n+dayEntries(d).length,0);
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
// Conservative vertical estimates, including text leading, chip padding,
// inter-stack gaps and the date header. A hidden-entry line consumes space
// before an entry is counted as visible, not after layout is decided.
const DAY_HEADER = 64, DAY_COMPACT_HEADER = 24;
const DAY_COMPACT_THRESHOLD = 110;
const DAY_CHIP_ONE_LINE = 34, DAY_CHIP_TWO_LINES = 48, DAY_OVERFLOW = 16;
function dayCellPlan(height,entryCount) {
  if (!entryCount) return {limit:0,titleLines:1,requiredHeight:0};
  const header=height<DAY_COMPACT_THRESHOLD ? DAY_COMPACT_HEADER : DAY_HEADER;
  const titleLines=height>=DAY_COMPACT_THRESHOLD ? 2 : 1;
  const chip=titleLines===2 ? DAY_CHIP_TWO_LINES : DAY_CHIP_ONE_LINE;
  for(let limit=Math.min(4,entryCount);limit>=0;limit--) {
    const requiredHeight=header+limit*chip+(limit<entryCount?DAY_OVERFLOW:0);
    if(requiredHeight<=height) return {limit,titleLines,requiredHeight};
  }
  return {limit:0,titleLines,requiredHeight:header+DAY_OVERFLOW};
}
function dayHeightFor(visible,entryCount) {
  return Math.max(118,DAY_HEADER+visible*DAY_CHIP_TWO_LINES+(visible<entryCount?DAY_OVERFLOW:0));
}
function addDayCell(parent, cell, p, metrics, isFirst) {
  const d = cell.day, entries = dayEntries(d), occupied = entries.length > 0;
  const col = parent.addStack();
  col.layoutVertically();
  col.size = new Size(cell.width, metrics.height);
  const weekend = d.date.getUTCDay() === 0 || d.date.getUTCDay() === 6;
  col.backgroundColor = isFirst ? p.accentSoft : weekend ? p.weekend : p.card2;
  col.cornerRadius = 9;
  const compact = metrics.height < DAY_COMPACT_THRESHOLD;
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
  const plan=dayCellPlan(metrics.height,entries.length);
  const limit=plan.limit;
  // When both types occur, keep one appointment and one explicitly labelled
  // task deadline visible on larger families. No event records are created.
  const firstEvent=entries[0], firstDeadline=d.deadlines[0];
  const visible = limit >= 2 && d.events.length && d.deadlines.length
    ? [firstEvent, firstDeadline, ...entries.filter(e => e !== firstEvent && e !== firstDeadline)].slice(0,limit)
    : entries.slice(0, limit);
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
    txt(chip, e.title, 11, look ? look.fg : e.past ? p.muted : p.fg, !e.past, plan.titleLines);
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
        && label !== assignmentTitle(item)) label = assignmentTitle(item);
    // In the demand-based layout a chip has enough estimated width for its
    // whole label; reserve glyph spacing and a safety margin for Scriptable.
    const textWidth = estimatedTaskTextWidth(label, style.font);
    const overhead = TASK_INSET + markWidth + (style.strictTitles ? 12 : 0);
    const ideal = Math.max(34, textWidth + overhead);
    const width = style.stacked ? budget : Math.min(budget, ideal);
    const availableText = Math.max(1,budget-overhead);
    const needed = Math.ceil(textWidth/availableText);
    const lines = style.strictTitles ? Math.max(1,needed)
      : ideal > budget && rowLimit - usedHeight > 1 ? 2 : 1;
    // Do not pretend a deliberately shortened title is a fully visible entry.
    // Count an oversized entry as omitted; a later full label may still fit.
    if (style.strictTitles && lines > 3) continue;
    const cost = width + (row && row.items.length ? TASK_GAP : 0);
    if (!row || row.used + cost > budget || lines !== row.lines) {
      if (usedHeight + lines > rowLimit) {
        if (style.strictTitles) continue;
        break;
      }
      row = {items: [], used: 0, lines};
      rows.push(row); usedHeight += lines;
    }
    row.used += width + (row.items.length ? TASK_GAP : 0);
    row.items.push({label, width, lines, urgency: item.urgency, appearance: item.appearance, assignment: item.assignment}); shown++;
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
  const tasks = (w,r) => ({title:'Aufgaben', width:w, plan:planTasks(data.tasks,w,r,formatTaskLine,style), items:data.tasks, truncated:data.tasksTruncated, mark:'•'});
  const shopping = (w,r) => ({title:'Einkäufe', width:w, plan:planTasks(data.shopping,w,r,formatShoppingLine,style), items:data.shopping, truncated:data.shoppingTruncated, mark:'–'});
  if (!shoppingPresent) return [tasks(width,rows)];
  if (!tasksPresent) return [shopping(width,rows)];
  // Distribute either width (side-by-side) or row budget (stacked sections).
  // Prefer showing at least one entry from both sections, then the total.
  let best = null;
  const consider = (a,b) => {
    const coverage = Number(a.plan.shown>0) + Number(b.plan.shown>0);
    const score = (style.strictTitles ? coverage*1000 : 0) + a.plan.shown + b.plan.shown;
    if (!best || score > best.score) best = {score, specs:[a,b]};
  };
  if (style.layout === 'vertical') {
    for(let t=0;t<=rows;t++) consider(tasks(width,t),shopping(width,rows-t));
  } else {
    const available = width - LIST_GAP;
    const splits = style.strictTitles
      ? [...new Set([Math.floor(available/2),...Array.from({length:Math.max(0,Math.floor((available-200)/8)+1)},(_,i)=>100+i*8)])]
      : [0.50,0.40,0.60,0.33,0.67].map(f=>Math.floor(available*f));
    for (const tw of splits) {
      const sw=available-tw;
      if (Math.min(tw,sw)<(style.strictTitles?100:118) && tw!==Math.floor(available/2)) continue;
      consider(tasks(tw,rows),shopping(sw,rows));
    }
  }
  return best.specs;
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
  const separateOverflow = style.strictTitles && spec.width < 180;
  const more = overflowText(spec.items.length - spec.plan.shown, spec.truncated, !style.strictTitles && spec.width < 180);
  if (spec.width >= 180 || !more) {
    const count = spec.truncated ? `≥${spec.items.length+1}` : String(spec.items.length);
    header.addSpacer(4); txt(header, count, metaFont, p.muted);
  }
  if (more && !separateOverflow) {
    header.addSpacer(4);
    txt(header, more, metaFont, p.muted);
  }
  header.addSpacer();
  if (stamp) txt(header, stamp, metaFont, p.muted);
  if (!spec.items.length && !spec.truncated) {
    txt(box, spec.mark === '–' ? 'Keine offenen Einkäufe.' : 'Keine offenen Aufgaben.', style.font, p.muted);
  }
  for (const packed of spec.plan.rows) {
    const row = box.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = TASK_GAP;
    for (const item of packed.items) {
      const chip = row.addStack(); chip.layoutHorizontally(); chip.centerAlignContent();
      chip.size = new Size(item.width, 0);
      const inset = style.font > TASK_FONT ? 4 : 2;
      chip.setPadding(inset, 6, inset, 6); chip.spacing = 4;
      const overdue = item.urgency === 'overdue', today = item.urgency === 'today';
      const a = item.appearance, look = tintedChip(item.assignment?.color ? {...a,color:item.assignment.color} : a);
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
  if (separateOverflow && more) txt(box, more, metaFont, p.muted);
}
function listRowBudget(data, metrics, family) {
  const shopping = data.shopping.length || data.shoppingTruncated;
  return family === 'medium' && shopping ? 1 : Math.min(metrics.taskRows, family === 'medium' ? 2 : 12);
}
function adaptiveMetrics(data, family, screen) {
  const base=widgetMetrics(family,screen);
  if (!['large','extraLarge'].includes(family)) return base;
  const cells=planDays(data.days,base.width);
  const density=Math.max(0,...cells.map(c=>dayEntries(c.day).length));
  const calendarTotal=cells.reduce((n,c)=>n+dayEntries(c.day).length,0);
  const totalHeight=base.height+28*Math.min(base.taskRows,4)-(hiddenCalendarEntries(data,cells)>0?16:0);
  const tasksPresent=!!(data.tasks.length||data.tasksTruncated);
  const shoppingPresent=!!(data.shopping.length||data.shoppingTruncated);
  const both=tasksPresent&&shoppingPresent;
  const minCalendar=density===0 ? 70 : dayHeightFor(1,density);
  // Calendar grows only for real additional entries. Empty dates never
  // compete with readable task or shopping titles for vertical space.
  const heights=(density===0?[70]:Array.from({length:Math.min(4,density)},(_,i)=>dayHeightFor(i+1,density)))
    .filter(h=>h<=totalHeight-28);
  if (!heights.length) heights.push(Math.max(70,totalHeight-48));
  let best=null;
  for(const height of heights) {
    const calendarShown=cells.reduce((n,c)=>n+dayCellPlan(height,dayEntries(c.day).length).limit,0);
    for(const layout of (both?['horizontal','vertical']:['horizontal'])) {
      for(const font of [14,13,12]) {
        const listStyle={font,stacked:false,strictTitles:true,layout};
        const rowHeight=Math.ceil(font*1.5+10);
        // Existing combined height budget already reserves one heading and
        // timestamp. Reserve one extra heading for stacked lists, or a small
        // overflow footer for narrow side-by-side columns.
        const extra=layout==='vertical'?24:(both&&base.width<360?16:8);
        const taskRows=Math.max(1,Math.min(12,Math.floor((totalHeight-height-extra)/rowHeight)));
        if (height+taskRows*rowHeight+extra>totalHeight) continue;
        const specs=listPlans(data,base.width,taskRows,listStyle);
        const count=specs.reduce((n,z)=>n+z.plan.shown,0);
        const coverage=specs.filter(z=>z.items.length&&z.plan.shown>0).length+(calendarShown>0?1:0);
        // Avoid starving a section; then maximize full visible titles,
        // preferring larger type, a smaller calendar on equal coverage,
        // and a side-by-side layout when neither one has an advantage.
        const satisfied=specs.reduce((n,z)=>n+(z.items.length ? z.plan.shown/z.items.length : 0),0)
          +(calendarTotal ? calendarShown/calendarTotal : 0);
        const score=coverage*100000+satisfied*1000+(calendarShown+count)*10+font*2-height/100-(layout==='vertical'?0.1:0);
        if (!best||score>best.score) best={score,metrics:{...base,height,taskRows,listStyle}};
      }
    }
  }
  return best ? best.metrics : {...base,height:Math.min(minCalendar,Math.max(70,totalHeight-48)),taskRows:1,listStyle:{font:12,stacked:false,strictTitles:true,layout:'horizontal'}};
}
function addLists(parent, data, p, metrics, family, home, compactCalendarOverflow = 0) {
  const compact = family === 'medium';
  const both = (data.tasks.length || data.tasksTruncated) && (data.shopping.length || data.shoppingTruncated);
  const onlyShopping = !(data.tasks.length || data.tasksTruncated) && (data.shopping.length || data.shoppingTruncated);
  const rows = compactCalendarOverflow && !both && !onlyShopping ? Math.min(1,listRowBudget(data,metrics,family)) : listRowBudget(data, metrics, family);
  const specs = listPlans(data, metrics.width, rows, metrics.listStyle);
  const stamp = `${STAMP.format(new Date(data.fetchedAt))}${data.incomplete ? ' · unvollständig' : ''}`;
  const box = parent.addStack();
  if (metrics.listStyle?.layout === 'vertical') { box.layoutVertically(); box.spacing=6; }
  else { box.layoutHorizontally(); box.topAlignContent(); box.spacing=LIST_GAP; }
  for (const spec of specs) addList(box, spec, p, compact, both || onlyShopping || compactCalendarOverflow ? '' : stamp, home, metrics.listStyle);
  if (compactCalendarOverflow) txt(parent, `+${compactCalendarOverflow} weitere Termine · ${stamp}`,10,p.muted);
  else if (both || onlyShopping) txt(parent, `${onlyShopping ? 'Keine offenen Aufgaben · ' : ''}${stamp}`, metrics.listStyle ? 11 : 10, p.muted);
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
function makeWidget(c, data, message, family) {
  const w = new ListWidget();
  const p = palette();
  w.backgroundColor = p.bg;
  w.setPadding(8, 12, 8, 12);
  w.spacing = 4;
  w.refreshAfterDate = nextRefresh(data, Date.now(), Boolean(c) && !data);
  if (c) w.url = c.home;
  if (!data) {
    w.addSpacer(); txt(w, message || 'Bitte in Scriptable verbinden.', 13, p.muted, false, 4); w.addSpacer();
    return w;
  }
  const metrics = adaptiveMetrics(data, family, Device.screenSize());
  const smallShopping = !metrics.taskRows && (data.shopping.length || data.shoppingTruncated);
  if (smallShopping) metrics.height = 70;
  const cells = planDays(data.days, metrics.width);
  // The compact header + one chip + local overflow require 74pt.
  // Reclaim four points from the flexible calendar/list gap, not an entry.
  const compactMulti = metrics.height === 70 && cells.some(c => dayEntries(c.day).length > 1)
    && !['large','extraLarge'].includes(family);
  if (compactMulti) metrics.height=DAY_COMPACT_HEADER+DAY_CHIP_ONE_LINE+DAY_OVERFLOW;
  const hidden = hiddenCalendarEntries(data,cells);
  // On compact widgets use the existing metadata space for global overflow.
  // Removing 16pt from a 70pt day strip can erase every visible appointment.
  const compactOverflow = !['large','extraLarge'].includes(family) ? hidden : 0;
  const row = w.addStack(); row.layoutHorizontally(); row.topAlignContent(); row.spacing = GAP;
  cells.forEach((cell, i) => addDayCell(row, cell, p, metrics, i === 0));
  if (hidden && !compactOverflow) txt(w, `+${hidden} weitere Kalendereinträge`, 10, p.muted);
  if (metrics.taskRows) {
    // Keep actual content adjacent; leave any leftover flexible space at the bottom.
    w.addSpacer(compactMulti ? 2 : 6);
    addLists(w, data, p, metrics, family, c && c.home, compactOverflow);
    w.addSpacer();
  } else {
    w.addSpacer();
    if (smallShopping) {
      const more = overflowText(Math.max(0, data.shopping.length - 1), data.shoppingTruncated, true);
      txt(w, `Einkäufe${more ? ' · ' + more : ''}`, 10, p.accent, true);
      if (data.shopping.length) txt(w, data.shopping[0].title, 11, p.fg, false, 1);
    }
    txt(w, `${compactOverflow ? '+'+compactOverflow+' weitere · ' : ''}${STAMP.format(new Date(data.fetchedAt))}${data.incomplete ? ' · unvollständig' : ''}`, 9, p.muted);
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
