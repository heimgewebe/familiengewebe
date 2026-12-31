// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: teal; icon-glyph: comments;
// Familiengewebe: eigenständiges Familien-Gesprächs-Widget (iPad & iPhone).
// Teilt den vorhandenen Scriptable-Gerätezugang (keine Neuanmeldung nötig).
// Zeigt ausschließlich gemeinsame Haushaltsnachrichten; nie private Butler-Antworten.
const VERSION = 1;
const KEY = 'net.heimgewebe.familiengewebe.scriptable.widget.v2';
const LEGACY_KEYS = [
  'net.heimgewebe.familiengewebe.scriptable.widget.v1',
  'net.heimgewebe.familiengewebe.scriptable.widget.v2',
];
const PREFS_KEY = 'net.heimgewebe.familiengewebe.scriptable.chat.prefs.v1';
const CLOCK = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Europe/Berlin' });
const DAY_CLOCK = new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Europe/Berlin' });
const BERLIN = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'Europe/Berlin' });

function fail(message) { throw new Error(message); }

function berlinDate(d) {
  const p = Object.fromEntries(BERLIN.formatToParts(d).map(x => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}`;
}

function endpoint(s) {
  s = String(s || '').trim();
  const m = /^(https:\/\/[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?(?::[0-9]{1,5})?)\/api\/v1\/widget\/snapshot\/$/.exec(s);
  if (!m) fail('Bitte die vollständige HTTPS-Widget-URL aus Familiengewebe verwenden.');
  const origin = m[1];
  return {
    url: s,
    chatUrl: origin + '/api/v1/widget/chat/',
    home: origin + '/',
    chatPage: origin + '/?section=chat',
    butlerPage: origin + '/?section=chat&butler=1',
  };
}

function credentials(url, login, secret) {
  const address = endpoint(url);
  if (typeof login !== 'string' || !/^[\x21-\x39\x3b-\x7e]{1,100}$/.test(login) ||
      typeof secret !== 'string' || !/^[\x21-\x7e]{1,100}$/.test(secret)) {
    fail('Ungültige Gerätezugangsdaten');
  }
  return { ...address, login, secret };
}

function formatMessageTime(iso, now = new Date()) {
  if (typeof iso !== 'string') return '';
  const d = new Date(iso);
  if (!Number.isFinite(+d)) return '';
  return berlinDate(d) === berlinDate(now) ? CLOCK.format(d) : DAY_CLOCK.format(d);
}

function parseChatSnapshot(raw) {
  if (!raw || typeof raw !== 'object' || raw.schema_version !== 1 || raw.display_zone !== 'Europe/Berlin') {
    fail('Ungültige Gesprächsdaten');
  }
  if (!['count_only', 'sender', 'preview'].includes(raw.preview_mode)) {
    fail('Gesprächs-Widget nicht freigeschaltet');
  }
  if (!Number.isInteger(raw.unread_count) || raw.unread_count < 0) {
    fail('Ungültige Gesprächsdaten');
  }
  const mode = raw.preview_mode;
  const unread = raw.unread_count;
  const latestSender = (mode === 'sender' || mode === 'preview') && typeof raw.latest_sender === 'string'
    ? raw.latest_sender.trim().slice(0, 60) : '';
  const latestAt = typeof raw.latest_at === 'string' ? raw.latest_at : null;
  const list = Array.isArray(raw.messages) ? raw.messages : [];
  if (list.length > 10) fail('Ungültige Gesprächsdaten');
  const messages = [];
  if (mode === 'preview') {
    for (const row of list) {
      if (!row || typeof row !== 'object') continue;
      const sender = typeof row.sender === 'string' ? row.sender.trim().slice(0, 60) : 'Familienmitglied';
      const body = typeof row.body === 'string' ? row.body.replace(/\s+/g, ' ').trim().slice(0, 160) : '';
      const hasPhoto = row.has_photo === true;
      const createdAt = typeof row.created_at === 'string' ? row.created_at : '';
      if (!body && !hasPhoto) continue;
      messages.push({
        id: typeof row.id === 'string' ? row.id : '',
        sender,
        senderKind: row.sender_kind === 'butler' ? 'butler' : 'member',
        body: body || '[Foto]',
        hasPhoto,
        createdAt,
      });
    }
  }
  return {
    previewMode: mode,
    unreadCount: unread,
    latestSender,
    latestAt,
    messages,
    truncated: raw.truncated === true,
  };
}

function visibleRowLimit(family) {
  if (family === 'small') return 1;
  if (family === 'medium') return 2;
  if (family === 'large') return 5;
  return 6;
}

function effectiveMode(snapshot, prefs) {
  if (!snapshot) return 'off';
  if (snapshot.previewMode === 'off') return 'off';
  if (prefs && prefs.hidePreview === true) return 'count_only';
  return snapshot.previewMode;
}

function palette() {
  const pick = (light, dark) => Color.dynamic(new Color(light), new Color(dark));
  return {
    bg: pick('#f7f8f5', '#151917'),
    card: pick('#ffffff', '#1e2421'),
    butler: pick('#eef1fb', '#222738'),
    fg: pick('#18231d', '#eef2ef'),
    muted: pick('#5b6860', '#9aa7a0'),
    accent: pick('#28674e', '#6cc49b'),
    accentSoft: pick('#e4f2eb', '#1e382d'),
    badgeFg: pick('#ffffff', '#0f1713'),
  };
}

function txt(parent, value, size, color, bold = false, lines = 1) {
  const item = parent.addText(String(value));
  item.font = bold ? Font.boldSystemFont(size) : Font.systemFont(size);
  item.textColor = color;
  item.lineLimit = lines;
  return item;
}

function makeChatWidget(c, data, message, family, prefs = { hidePreview: false }, now = new Date(), widgetParam = '') {
  const w = new ListWidget();
  const p = palette();
  const smallButler = family === 'small' && String(widgetParam || '').trim().toLowerCase() === 'butler';
  w.backgroundColor = p.bg;
  w.setPadding(10, 12, 10, 12);
  w.spacing = 6;
  w.refreshAfterDate = new Date(now.getTime() + (Boolean(c) && !data ? 5 : 15) * 60000);
  if (c) w.url = smallButler ? c.butlerPage : c.chatPage;

  const head = w.addStack();
  head.layoutHorizontally();
  head.centerAlignContent();
  txt(head, 'Familiengespräch', family === 'small' ? 12 : 14, p.accent, true);
  head.addSpacer();
  if (data && data.unreadCount > 0 && effectiveMode(data, prefs) !== 'off') {
    const badge = head.addStack();
    badge.backgroundColor = p.accent;
    badge.cornerRadius = 8;
    badge.setPadding(2, 6, 2, 6);
    txt(badge, `${data.unreadCount} neu`, 10, p.badgeFg, true);
  } else if (data) {
    txt(head, CLOCK.format(now), 10, p.muted);
  }

  if (!data) {
    w.addSpacer();
    txt(w, message || 'Bitte zuerst in Scriptable verbinden.', 12, p.muted, false, 3);
    w.addSpacer();
  } else {
    const mode = effectiveMode(data, prefs);
    if (mode === 'off') {
      w.addSpacer();
      txt(w, 'Nachrichten auf dem Startbildschirm ausgeblendet.', 12, p.muted, false, 3);
      w.addSpacer();
    } else if (mode === 'count_only' || mode === 'sender') {
      w.addSpacer();
      const summary = data.unreadCount > 0
        ? `${data.unreadCount} ungelesene Nachricht${data.unreadCount === 1 ? '' : 'en'}`
        : 'Keine ungelesenen Nachrichten';
      txt(w, summary, 13, p.fg, true, 2);
      const when = formatMessageTime(data.latestAt, now);
      if (mode === 'sender' && data.latestSender) {
        txt(w, `Zuletzt: ${data.latestSender}${when ? ' · ' + when : ''}`, 11, p.muted, false, 2);
      } else if (when) {
        txt(w, `Letzte Nachricht: ${when}`, 11, p.muted, false, 2);
      }
      w.addSpacer();
    } else if (data.messages.length === 0) {
      w.addSpacer();
      txt(w, 'Noch keine Nachrichten im Haushalt.', 12, p.muted, false, 2);
      w.addSpacer();
    } else {
      const limit = visibleRowLimit(family);
      const shown = data.messages.slice(-limit);
      for (const item of shown) {
        const card = w.addStack();
        card.layoutVertically();
        card.backgroundColor = item.senderKind === 'butler' ? p.butler : p.card;
        card.cornerRadius = 8;
        card.setPadding(5, 7, 5, 7);
        card.spacing = 2;
        if (c && family !== 'small') card.url = c.chatPage;
        const meta = card.addStack();
        meta.layoutHorizontally();
        txt(meta, item.sender, 11, p.accent, true);
        meta.addSpacer();
        const when = formatMessageTime(item.createdAt, now);
        if (when) txt(meta, when, 10, p.muted);
        txt(card, item.body, 11, p.fg, false, 2);
      }
      w.addSpacer();
    }
  }

  if (c) {
    const actions = w.addStack();
    actions.layoutHorizontally();
    actions.spacing = 6;
    if (family === 'small') {
      // iOS systemSmall allows only one widget-level tap target (w.url); never draw a dead second button.
      const singleBtn = actions.addStack();
      singleBtn.backgroundColor = smallButler ? p.accent : p.accentSoft;
      singleBtn.cornerRadius = 8;
      singleBtn.setPadding(5, 8, 5, 8);
      txt(singleBtn, smallButler ? 'Butler öffnen' : 'Gespräch öffnen', 11, smallButler ? p.badgeFg : p.accent, true);
    } else {
      const chatBtn = actions.addStack();
      chatBtn.backgroundColor = p.accentSoft;
      chatBtn.cornerRadius = 8;
      chatBtn.setPadding(5, 8, 5, 8);
      chatBtn.url = c.chatPage;
      txt(chatBtn, 'Gespräch öffnen', 11, p.accent, true);

      actions.addSpacer();

      const butlerBtn = actions.addStack();
      butlerBtn.backgroundColor = p.accent;
      butlerBtn.cornerRadius = 8;
      butlerBtn.setPadding(5, 9, 5, 9);
      butlerBtn.url = c.butlerPage;
      txt(butlerBtn, 'Butler', 11, p.badgeFg, true);
    }
  }
  return w;
}

function loadConfig() {
  for (const key of LEGACY_KEYS) {
    if (!Keychain.contains(key)) continue;
    try {
      const stored = JSON.parse(Keychain.get(key));
      return credentials(stored.url, stored.login, stored.secret);
    } catch (_) {
      continue;
    }
  }
  return null;
}

function loadPrefs() {
  try {
    if (!Keychain.contains(PREFS_KEY)) return { hidePreview: false };
    const raw = JSON.parse(Keychain.get(PREFS_KEY));
    return { hidePreview: raw && raw.hidePreview === true };
  } catch (_) {
    return { hidePreview: false };
  }
}

function savePrefs(prefs) {
  Keychain.set(PREFS_KEY, JSON.stringify({ hidePreview: prefs.hidePreview === true }));
}

async function fetchChat(c) {
  const req = new Request(c.chatUrl);
  req.method = 'GET';
  req.timeoutInterval = 12;
  req.headers = {
    Accept: 'application/json',
    Authorization: 'Basic ' + Data.fromString(`${c.login}:${c.secret}`).toBase64String(),
  };
  const body = await req.loadString();
  const status = req.response && req.response.statusCode;
  if (status === 401) fail('Gerätezugang ungültig oder widerrufen.');
  if (status === 403) fail('Gesprächs-Widget unter Gerätezugänge freischalten.');
  if (status === 404) fail('Server unterstützt das Familiengespräch noch nicht.');
  if (status !== 200) fail('Familiengespräch derzeit nicht erreichbar.');
  return parseChatSnapshot(JSON.parse(body));
}

async function run() {
  const c = loadConfig();
  const prefs = loadPrefs();
  if (config.runsInWidget) {
    const family = config.widgetFamily || 'medium';
    const param = (typeof args !== 'undefined' && args && args.widgetParameter) || '';
    if (!c) {
      Script.setWidget(makeChatWidget(null, null, 'Bitte zuerst das Familiengewebe-Widget verbinden.', family, prefs, new Date(), param));
      return;
    }
    try {
      const data = await fetchChat(c);
      Script.setWidget(makeChatWidget(c, data, '', family, prefs, new Date(), param));
    } catch (err) {
      Script.setWidget(makeChatWidget(c, null, String(err && err.message || 'Nicht erreichbar.'), family, prefs, new Date(), param));
    }
    return;
  }
  const menu = new Alert();
  menu.title = `Familiengespräch-Widget (V${VERSION})`;
  menu.message = c
    ? `Verbunden über vorhandenen Gerätezugang.\nVorschau lokal: ${prefs.hidePreview ? 'ausgeblendet' : 'gemäß Servereinstellung'}.`
    : 'Kein Gerätezugang gefunden. Bitte zuerst im Script „familienkalender“ verbinden.';
  menu.addAction('Vorschau anzeigen');
  menu.addAction(prefs.hidePreview ? 'Nachrichtentext lokal wieder erlauben' : 'Nachrichtentext lokal ausblenden');
  menu.addCancelAction('Schließen');
  const choice = await menu.presentSheet();
  if (choice === 1) {
    savePrefs({ hidePreview: !prefs.hidePreview });
    return;
  }
  if (choice === 0) {
    const family = Device.isPad() ? 'large' : 'medium';
    let data = null;
    let msg = 'Nicht verbunden.';
    if (c) {
      try { data = await fetchChat(c); msg = ''; } catch (err) { msg = String(err && err.message || 'Fehler'); }
    }
    const widget = makeChatWidget(c, data, msg, family, loadPrefs());
    if (family === 'large') await widget.presentLarge();
    else await widget.presentMedium();
  }
}

if (typeof module !== 'undefined') {
  module.exports = {
    VERSION, KEY, LEGACY_KEYS, PREFS_KEY, endpoint, credentials,
    formatMessageTime, parseChatSnapshot, visibleRowLimit, effectiveMode, makeChatWidget,
  };
} else {
  run().finally(() => Script.complete());
}
