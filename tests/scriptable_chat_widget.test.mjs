import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const chatWidget = require('../mobile/scriptable/familiengespraech.js');

test('endpoint derives chat API and both deep links without credentials', () => {
  const res = chatWidget.endpoint('https://familie.example.ts.net/api/v1/widget/snapshot/');
  assert.equal(res.chatUrl, 'https://familie.example.ts.net/api/v1/widget/chat/');
  assert.equal(res.chatPage, 'https://familie.example.ts.net/?section=chat');
  assert.equal(res.butlerPage, 'https://familie.example.ts.net/?section=chat&butler=1');
  assert.throws(() => chatWidget.endpoint('http://familie.example.ts.net/api/v1/widget/snapshot/'));
  assert.throws(() => chatWidget.endpoint('https://familie.example.ts.net/other/'));
});

test('shares existing Scriptable calendar Keychain namespace for zero re-enrollment', () => {
  assert.equal(chatWidget.KEY, 'net.heimgewebe.familiengewebe.scriptable.widget.v2');
  assert.ok(chatWidget.LEGACY_KEYS.includes('net.heimgewebe.familiengewebe.scriptable.widget.v1'));
  assert.notEqual(chatWidget.PREFS_KEY, chatWidget.KEY);
});

test('parseChatSnapshot enforces explicit opt-in modes and never turns errors into 0 unread', () => {
  assert.throws(() => chatWidget.parseChatSnapshot({}));
  assert.throws(() => chatWidget.parseChatSnapshot({
    schema_version: 1, display_zone: 'Europe/Berlin', preview_mode: 'preview',
  }));
  assert.equal(chatWidget.effectiveMode(null, { hidePreview: false }), 'off');
  // off or missing unread_count must throw instead of silently rendering 0 unread!
  assert.throws(() => chatWidget.parseChatSnapshot({
    schema_version: 1, display_zone: 'Europe/Berlin', preview_mode: 'off', unread_count: 0,
  }));
  assert.throws(() => chatWidget.parseChatSnapshot({
    schema_version: 1, display_zone: 'Europe/Berlin', preview_mode: 'count_only',
  }));
  assert.throws(() => chatWidget.parseChatSnapshot({
    schema_version: 1, display_zone: 'Europe/Berlin', preview_mode: 'count_only', unread_count: -1,
  }));

  // count_only strips both sender and messages!
  const countOnly = chatWidget.parseChatSnapshot({
    schema_version: 1,
    display_zone: 'Europe/Berlin',
    preview_mode: 'count_only',
    unread_count: 3,
    latest_sender: 'Nicole',
    latest_at: '2026-12-31T16:30:00+00:00',
    messages: [{ id: '1', sender: 'Nicole', body: 'Vertraulich?', created_at: '2026-12-31T16:30:00+00:00' }],
    truncated: false,
  });
  assert.equal(countOnly.previewMode, 'count_only');
  assert.equal(countOnly.unreadCount, 3);
  assert.equal(countOnly.latestSender, '');
  assert.deepEqual(countOnly.messages, []);

  // sender keeps latestSender, strips messages.
  const senderOnly = chatWidget.parseChatSnapshot({
    schema_version: 1,
    display_zone: 'Europe/Berlin',
    preview_mode: 'sender',
    unread_count: 2,
    latest_sender: 'Nicole',
    latest_at: '2026-12-31T16:30:00+00:00',
    messages: [{ id: '1', sender: 'Nicole', body: 'Vertraulich?', created_at: '2026-12-31T16:30:00+00:00' }],
    truncated: false,
  });
  assert.equal(senderOnly.latestSender, 'Nicole');
  assert.deepEqual(senderOnly.messages, []);

  // preview shows compact shared messages and respects local hide toggle.
  const preview = chatWidget.parseChatSnapshot({
    schema_version: 1,
    display_zone: 'Europe/Berlin',
    preview_mode: 'preview',
    unread_count: 1,
    latest_sender: 'Alex',
    latest_at: '2026-12-31T16:45:00+00:00',
    messages: [
      { id: '1', sender: 'Alex', sender_kind: 'member', body: 'Bin um 18 Uhr da', has_photo: false, created_at: '2026-12-31T16:45:00+00:00' },
      { id: '2', sender: 'Butler', sender_kind: 'butler', body: '', has_photo: true, created_at: '2026-12-31T16:46:00+00:00' },
    ],
    truncated: false,
  });
  assert.equal(preview.messages.length, 2);
  assert.equal(preview.messages[1].body, '[Foto]');
  assert.equal(chatWidget.effectiveMode(preview, { hidePreview: true }), 'count_only');
  assert.equal(chatWidget.effectiveMode(preview, { hidePreview: false }), 'preview');
});

test('visibleRowLimit adapts to widget size and formatMessageTime uses Europe/Berlin', () => {
  assert.equal(chatWidget.visibleRowLimit('small'), 1);
  assert.equal(chatWidget.visibleRowLimit('medium'), 2);
  assert.equal(chatWidget.visibleRowLimit('large'), 5);
  assert.equal(chatWidget.visibleRowLimit('extraLarge'), 6);
  const now = new Date('2026-12-31T18:00:00+01:00');
  assert.equal(chatWidget.formatMessageTime('2026-12-31T17:15:00+01:00', now), '17:15');
  assert.match(chatWidget.formatMessageTime('2026-12-30T17:15:00+01:00', now), /^30\.12\..*17:15$/);
});

test('small widget retains a single truthful iOS tap target while medium exposes both Chat and Butler', () => {
  class FakeStack {
    constructor() { this.children = []; this.texts = []; this.url = null; }
    layoutHorizontally() {}
    layoutVertically() {}
    centerAlignContent() {}
    setPadding() {}
    addSpacer() {}
    addStack() { const s = new FakeStack(); this.children.push(s); return s; }
    addText(v) { const t = { text: v }; this.texts.push(v); return t; }
  }
  class FakeWidget extends FakeStack {}
  const collectUrls = (node, out = []) => {
    if (node.url) out.push(node.url);
    for (const ch of node.children) collectUrls(ch, out);
    return out;
  };
  const collectTexts = (node, out = []) => {
    out.push(...node.texts);
    for (const ch of node.children) collectTexts(ch, out);
    return out;
  };
  globalThis.ListWidget = FakeWidget;
  globalThis.Color = class { constructor(hex) { this.hex = hex; } static dynamic(l) { return l; } };
  globalThis.Font = { boldSystemFont: (s) => s, systemFont: (s) => s };

  const creds = chatWidget.credentials(
    'https://familie.example.ts.net/api/v1/widget/snapshot/',
    'device-' + 'a'.repeat(32),
    'b'.repeat(43),
  );
  const snap = chatWidget.parseChatSnapshot({
    schema_version: 1, display_zone: 'Europe/Berlin', preview_mode: 'preview',
    unread_count: 1, latest_sender: 'Alex', latest_at: '2026-12-31T16:45:00+00:00',
    messages: [{ id: '1', sender: 'Alex', sender_kind: 'member', body: 'Hallo', has_photo: false, created_at: '2026-12-31T16:45:00+00:00' }],
    truncated: false,
  });

  // Small default -> single widget-wide URL to chatPage, zero inner child URLs, no dead Butler button!
  const wSmall = chatWidget.makeChatWidget(creds, snap, '', 'small', { hidePreview: false }, new Date());
  assert.equal(wSmall.url, 'https://familie.example.ts.net/?section=chat');
  assert.deepEqual(collectUrls(wSmall), ['https://familie.example.ts.net/?section=chat']);
  assert.ok(!collectTexts(wSmall).includes('Butler'));

  // Small with widgetParameter='butler' -> single widget-wide URL directly to butlerPage!
  const wSmallButler = chatWidget.makeChatWidget(creds, snap, '', 'small', { hidePreview: false }, new Date(), 'butler');
  assert.equal(wSmallButler.url, 'https://familie.example.ts.net/?section=chat&butler=1');
  assert.ok(collectTexts(wSmallButler).includes('Butler öffnen'));

  // Medium -> exposes both distinct URLs (chatPage and butlerPage)!
  const wMed = chatWidget.makeChatWidget(creds, snap, '', 'medium', { hidePreview: false }, new Date());
  const medUrls = collectUrls(wMed);
  assert.ok(medUrls.includes('https://familie.example.ts.net/?section=chat'));
  assert.ok(medUrls.includes('https://familie.example.ts.net/?section=chat&butler=1'));
});
