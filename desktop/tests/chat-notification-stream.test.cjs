const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { EventEmitter, once } = require('node:events');
const { createAiDiagnostics } = require('../src/ai-diagnostics.cjs');
const { createChatNotifications, shouldNotifyMessage, formatNotificationContent, AvatarLruCache } = require('../src/chat-notifications.cjs');

const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;

test('notification list, quiet hours and group mentions apply before private previews', () => {
  const message = { account: 'a', username: 'room@chatroom', preview: 'secret', mentions_all: true };
  const context = { activeAccount: 'a', now: new Date(2026, 0, 1, 2) };
  const settings = { enabled: true, mode: 'all', hideBodyInBlurMode: true };
  assert.equal(shouldNotifyMessage(message, settings, context).allow, true);
  assert.equal(shouldNotifyMessage(message, { ...settings, mode: 'whitelist', whitelist: [] }, context).allow, false);
  assert.equal(shouldNotifyMessage(message, { ...settings, mode: 'blacklist', blacklist: [message.username] }, context).allow, false);
  assert.equal(shouldNotifyMessage(message, { ...settings, groupOnlyAtMe: true }, context).allow, false);
  assert.equal(shouldNotifyMessage({ ...message, mentions_me: true }, { ...settings, groupOnlyAtMe: true }, context).allow, true);
  assert.equal(shouldNotifyMessage(message, {
    ...settings, quietHoursEnabled: true, quietHoursStart: '23:00', quietHoursEnd: '08:00',
  }, context).reason, 'quiet_hours');
  const masked = { title: 'xwechat', body: '有新消息', masked: true, showAvatar: false };
  assert.deepEqual(formatNotificationContent(message, settings, { isPrivacyMode: true }), masked);
  assert.deepEqual(formatNotificationContent(message, { hideBodyInBlurMode: false }, { isLocked: true }), masked);
});

test('a planned backend change releases the live notification stream and preserves its cursor', { timeout: 5000 }, async t => {
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const account = 'fixture', stream_id = 'd'.repeat(32);
  const seen = new EventEmitter();
  const service = createChatNotifications({
    getPort: () => server.address().port, onStreamError: () => seen.emit('cursor'),
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  const first = once(server, 'request');
  service.setActiveAccount(account);
  const [, res] = await first;
  const consumed = once(seen, 'cursor');
  res.writeHead(200, { 'Content-Type': 'text/event-stream' });
  res.write(event('message_cursor', { account, stream_id, sequence: 4, reason: 'subscribed' }) +
    event('new_messages_error', { account, sequence: 5, code: 'FIXTURE_ERROR' }));
  await consumed;
  const closed = once(res, 'close');
  service.setBackendChanging(true);
  await closed;
  const next = once(server, 'request');
  service.setBackendChanging(false);
  const [req] = await next;
  const query = new URL(req.url, 'http://localhost').searchParams;
  assert.deepEqual([query.get('account'), query.get('since_stream_id'), query.get('since_message_seq')], [account, stream_id, '5']);
});

test('desktop opts in, resumes from zero, and consumes only its own cursor and errors', { timeout: 16000 }, async t => {
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const errors = [];
  const service = createChatNotifications({
    getPort: () => server.address().port, onStreamError: error => errors.push(error.code),
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  const nextRequest = () => once(server, 'request');
  const account = 'test-account';
  const firstId = '1'.repeat(32);
  const secondId = '2'.repeat(32);
  const steps = [
    [null, null, event('message_cursor', { account, sequence: 0, stream_id: firstId, reason: 'subscribed' })],
    ['0', firstId, event('new_messages_error', { account, sequence: 5, code: 'TEST_ERROR' })
      + event('new_messages_error', { account: 'different', sequence: 99, code: 'OTHER' })],
    ['5', firstId, event('message_cursor', { account, sequence: 1, stream_id: secondId, reason: 'reset' })],
    ['1', secondId, null],
  ];
  let pending = nextRequest();
  service.setActiveAccount(account);
  for (const [expectedCursor, expectedStream, response] of steps) {
    const [req, res] = await pending;
    const url = new URL(req.url, 'http://localhost');
    assert.equal(url.pathname, '/api/decrypt/snapshot-refresh/events');
    assert.equal(url.searchParams.get('account'), account);
    assert.equal(url.searchParams.get('include_messages'), 'true');
    assert.equal(url.searchParams.get('since_message_seq'), expectedCursor);
    assert.equal(url.searchParams.get('since_stream_id'), expectedStream);
    if (response === null) break;
    pending = nextRequest();
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(response);
  }
  assert.deepEqual(errors, ['TEST_ERROR']);
});

test('unassigned server IDs do not collapse distinct messages or collide with real server IDs', async t => {
  const shown = [];
  class Notification extends EventEmitter {
    constructor(options) { super(); this.body = options.body; }
    show() { shown.push(this.body); this.emit('show'); }
    close() { this.emit('close'); }
  }
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const service = createChatNotifications({
    Notification, platform: 'darwin', getPort: () => server.address().port, getSettings: () => ({ enabled: true, style: 'native' }),
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  service.setActiveAccount('test-account');
  const item = { account: 'test-account', username: 'peer', server_id: '0', create_time: 100 };
  const messages = [
    { ...item, local_id: 7, preview: 'first' },
    { ...item, local_id: 8, preview: 'second' },
    { ...item, server_id: '7', local_id: 9, preview: 'third' },
  ];
  for (const sequence of [1, 2]) {
    await service.handleIncomingPayload({ account: item.account, sequence, messages });
  }
  assert.deepEqual(shown, ['first', 'second', 'third']);
});

test('native notification failures are counted once without exposing OS text or retrying', async t => {
  const attempted = [], diagnosticsEvents = [], logs = [];
  let showBehavior = '';
  class Notification extends EventEmitter {
    show() {
      attempted.push(this);
      if (showBehavior === 'emit') this.emit('failed', {}, 'PRIVATE_OS_TEXT');
      else if (showBehavior === 'throw') throw new Error('PRIVATE_OS_TEXT');
      else this.emit('show');
    }
    close() {
      this.closed = true;
      this.emit('failed', {}, 'PRIVATE_OS_TEXT');
      this.emit('close');
    }
  }
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const diagnostics = createAiDiagnostics({ send: async entries => { diagnosticsEvents.push(...entries); } });
  const service = createChatNotifications({
    Notification, diagnostics, log: line => logs.push(line),
    getPort: () => server.address().port, getSettings: () => ({ enabled: true, style: 'native' }),
  });
  t.after(() => { service.stop(); diagnostics.stop(); server.closeAllConnections(); server.close(); });
  service.setActiveAccount('fixture-account');
  const message = { account: 'fixture-account', username: 'fixture-peer', local_id: 1, preview: 'PRIVATE_MESSAGE_TEXT' };
  const payload = { account: message.account, messages: [message] };
  assert.equal((await service.handleIncomingPayload(payload)).notified, 1);
  attempted[0].emit('failed', {}, 'PRIVATE_OS_TEXT');
  attempted[0].emit('failed', {}, 'PRIVATE_OS_TEXT');
  assert.deepEqual(diagnostics.getEventCounts(), { 'notification.failed': 1 });
  assert.equal((await service.handleIncomingPayload(payload)).notified, 0);
  assert.equal(service.getUnreadCount(), 1);

  await service.handleIncomingPayload({ ...payload, messages: [{ ...message, local_id: 2 }] });
  service.setActiveAccount('new-account');
  attempted[1].emit('failed', {}, 'PRIVATE_OS_TEXT');
  assert.deepEqual(diagnostics.getEventCounts(), { 'notification.failed': 1 });
  assert.equal(attempted[1].closed, true);

  for (const behavior of ['emit', 'throw']) {
    showBehavior = behavior;
    await assert.rejects(service.sendTestNotification(), { message: '系统未接受原生测试通知' });
  }
  assert.equal(attempted.length, 4);
  await diagnostics.flush();
  assert.deepEqual(diagnosticsEvents, Array.from({ length: 3 }, () => ({
    event: 'notification.failed', metadata: { origin: 'desktop', component: 'notification' },
  })));
  assert.ok(logs.every(line => !line.includes('PRIVATE_')));
  service.invalidatePresentation();
  assert.deepEqual(attempted.map(item => item.closed === true), [false, true, false, false]);
});

async function windowsNativeFixture(t, options = {}) {
  const attempted = [], navigation = [], diagnostics = [];
  class Notification extends EventEmitter {
    constructor(options) { super(); this.options = options; }
    show() { this.phase = 'pending'; this.closes = []; attempted.push(this); }
    accept() {
      this.phase = 'visible';
      if (!this.closes.length) this.emit('show');
    }
    dismiss(reason) {
      this.emit('close', { reason });
      this.phase = 'dismissed';
    }
    close() {
      this.closes.push(this.phase);
      this.dismiss('applicationHidden');
    }
  }
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const service = createChatNotifications({
    Notification, platform: 'win32', getPort: () => server.address().port,
    getSettings: () => ({ enabled: true, style: 'native' }),
    diagnostics: { record: (event, metadata) => diagnostics.push({ event, metadata }) },
    onNavigate: target => navigation.push(target),
    ...options,
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  service.setActiveAccount('fixture-account');
  const message = local_id => ({ account: 'fixture-account', username: 'peer', local_id, preview: 'Synthetic private text' });
  const deliver = local_id => service.handleIncomingPayload({ account: 'fixture-account', messages: [message(local_id)] });
  return { attempted, navigation, diagnostics, service, deliver };
}

test('unread badges follow the visible focused chat, not selection in a hidden or locked window', async t => {
  const changes = [];
  let locked = false, focused = null, visible = false;
  const main = { isVisible: () => visible, isFocused: () => focused === main };
  const popout = {
    isVisible: () => true, isFocused: () => focused === popout,
    __sessionAccount: 'other-account', __sessionUsername: 'second',
  };
  const { service, deliver } = await windowsNativeFixture(t, {
    getMainWindow: () => main, getPopoutWindows: () => [popout],
    isLocked: () => locked, onUnreadChange: n => changes.push(n),
  });
  const result = await service.handleIncomingPayload({
    account: 'fixture-account',
    messages: ['peer', 'second', 'peer', 'second', 'second'].map((username, i) => ({
      username, local_id: i + 1, preview: 'message',
    })),
  });
  assert.equal(result.coalescedCount, 5);
  focused = main;
  service.setActiveChat({ username: 'peer' });
  assert.equal(service.getUnreadCount(), 5);
  visible = true;
  service.setActiveChat({ username: 'unrelated' });
  assert.equal(service.getUnreadCount(), 5);
  focused = null;
  service.setActiveChat({ username: 'peer' });
  focused = main;
  locked = true;
  service.markFocusedChatRead();
  assert.equal(service.getUnreadCount(), 5);
  locked = false;
  service.markFocusedChatRead();
  assert.equal(service.getUnreadCount(), 3);
  assert.equal((await deliver(6)).skipped, 1);
  focused = popout;
  service.markFocusedChatRead();
  assert.equal(service.getUnreadCount(), 3);
  popout.__sessionAccount = 'fixture-account';
  service.markFocusedChatRead();
  await deliver(7);
  service.setActiveAccount('other-account');
  assert.deepEqual(changes, [5, 3, 0, 1, 0]);
});

test('failed chat navigation clears only its own queued target and never logs private error text', async t => {
  const logs = [];
  let rejectOld, calls = 0;
  const { service, attempted, diagnostics, deliver } = await windowsNativeFixture(t, {
    log: message => logs.push(message),
    onNavigate() {
      ++calls;
      if (calls === 1) throw new Error('PRIVATE_SYNC');
      if (calls === 2) return new Promise((_, reject) => { rejectOld = reject; });
    },
  });
  for (let i = 1; i <= 3; i++) {
    await deliver(i);
    attempted[i - 1].accept();
    attempted[i - 1].emit('click');
    if (i === 1) assert.equal(service.takeTarget(), null);
  }
  rejectOld(new Error('PRIVATE_LATE'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(service.takeTarget().username, 'peer');
  assert.equal(diagnostics.filter(row => row.event === 'navigation.failed').length, 2);
  assert.doesNotMatch(JSON.stringify({ logs, diagnostics }), /PRIVATE/);
});

test('an item from a different account cannot suppress a later legitimate notification', async t => {
  const { service, attempted, diagnostics } = await windowsNativeFixture(t);
  const item = { account: 'second', username: 'peer', local_id: 7, preview: 'private' };
  const result = await service.handleIncomingPayload({ account: 'fixture-account', messages: [item] });
  assert.equal(result.notified, 0);
  assert.equal(result.skipped, 1);
  service.setActiveAccount('second');
  const current = await service.handleIncomingPayload({ account: 'second', messages: [item] });
  assert.equal(current.notified, 1);
  assert.equal(attempted.length, 1);
  assert.deepEqual(diagnostics, [{ event: 'sse.invalid', metadata: { component: 'notification', reason_code: 'rejected' } }]);
});

test('backend maintenance invalidates active, queued and in-flight chat notifications', async t => {
  const { service, attempted, deliver, navigation } = await windowsNativeFixture(t);
  await deliver(1);
  await deliver(2);
  await deliver(3);
  attempted[0].accept();
  attempted[0].emit('click');
  attempted[1].accept();
  const testReceipt = assert.rejects(service.sendTestNotification(), /测试期间通知状态已变化/);
  service.setBackendChanging(true);
  assert.equal(service.takeTarget(), null);
  assert.deepEqual(attempted[1].closes, ['visible']);
  assert.deepEqual(attempted[2].closes, []);
  await assert.rejects(service.sendTestNotification(), /后端.*切换/);
  assert.equal((await deliver(4)).notified, 0);
  service.setBackendChanging(false);
  attempted[2].accept();
  attempted[3].accept();
  await testReceipt;
  for (const notice of attempted) notice.emit('click');
  assert.deepEqual(attempted[2].closes, ['visible']);
  assert.equal(navigation.length, 1);
  assert.equal((await deliver(4)).notified, 1);
});

test('Windows both mode keeps the private preview in the app popup, not in the OS toast', async t => {
  const pages = [];
  const presentation = [];
  class BrowserWindow extends EventEmitter {
    constructor(options) { super(); this.webContents = new EventEmitter(); this.options = options; }
    async loadURL(url) { pages.push(decodeURIComponent(url)); }
    setAlwaysOnTop(enabled, level) { presentation.push([enabled, level]); }
    showInactive() { presentation.push(['showInactive', this.options.focusable]); }
    close() { this.emit('closed'); }
  }
  const { attempted, navigation, service } = await windowsNativeFixture(t, {
    BrowserWindow, screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 800, height: 600 } }) },
    getSettings: () => ({ enabled: true, style: 'both', hideBodyInBlurMode: false }),
    isPrivacyMode: () => true,
  });
  const account = 'fixture-account', username = 'private-room@chatroom';
  const payload = { account, messages: [{ account, username, local_id: 1, session_name: 'Private group name',
    sender_name: 'Private sender name', is_group: true, mentions_me: true, preview: 'Private message text',
    avatar_url: 'https://example.invalid/private-avatar.png' }] };
  assert.equal((await service.handleIncomingPayload(payload)).notified, 1);
  assert.deepEqual(attempted.map(item => item.options), [{ title: 'xwechat', body: '有新消息' }]);
  assert.deepEqual(presentation, [[true, 'pop-up-menu'], ['showInactive', false]]);
  assert.equal(pages.length, 1);
  for (const text of ['Private group name', 'Private sender name', 'Private message text']) assert.ok(pages[0].includes(text));
  attempted[0].accept();
  attempted[0].dismiss('timedOut');
  attempted[0].emit('click');
  assert.deepEqual(navigation, [{ account, username, source: 'notification' }]);
});

test('Settings test waits for the Windows receipt instead of reporting submission as success', async t => {
  const { attempted, diagnostics, service } = await windowsNativeFixture(t);
  let settled = false;
  const accepted = service.sendTestNotification().finally(() => { settled = true; });
  await new Promise(resolve => setImmediate(resolve));
  try {
    assert.equal(settled, false);
  } finally {
    attempted[0].accept();
  }
  assert.equal((await accepted).delivered, true);
  assert.deepEqual(attempted[0].options, { title: 'xwechat', body: '这是一条原生测试通知，点击可返回主窗口。' });

  const rejected = service.sendTestNotification();
  attempted[1].emit('failed', {}, 'PRIVATE_OS_TEXT');
  await assert.rejects(rejected, { message: '系统未接受原生测试通知' });
  assert.deepEqual(diagnostics, [{ event: 'notification.failed', metadata: { component: 'notification' } }]);
  assert.equal(service.getUnreadCount(), 0);
});

test('a missing Settings receipt is unknown and a late toast still obeys revocation', async t => {
  const { attempted, diagnostics, service } = await windowsNativeFixture(t);
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const timedOut = assert.rejects(service.sendTestNotification(), /等待系统通知回执超时/);
  t.mock.timers.tick(5000);
  await timedOut;
  assert.deepEqual(attempted[0].closes, []);
  assert.deepEqual(diagnostics, []);

  const stale = assert.rejects(service.sendTestNotification(), /测试期间通知状态已变化/);
  service.onLockStateChange({ locked: true });
  for (const toast of attempted) toast.accept();
  await stale;
  assert.deepEqual(attempted.map(toast => toast.closes), [['visible'], ['visible']]);
});

test('Settings both mode does not use either channel as a success fallback', async t => {
  const popup = [];
  let finishLoad;
  class BrowserWindow extends EventEmitter {
    constructor() { super(); this.webContents = new EventEmitter(); }
    loadURL() { return new Promise(resolve => { finishLoad = resolve; }); }
    setAlwaysOnTop(enabled, level) { assert.deepEqual([enabled, level], [true, 'pop-up-menu']); }
    showInactive() { popup.push(this); }
    close() { this.emit('closed'); }
  }
  const { attempted, service } = await windowsNativeFixture(t, {
    BrowserWindow, screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 800, height: 600 } }) },
    getSettings: () => ({ enabled: true, style: 'both' }),
  });
  let failed = false;
  const rejected = assert.rejects(service.sendTestNotification(), /系统未接受原生测试通知/).then(() => { failed = true; });
  await new Promise(resolve => setImmediate(resolve));
  attempted[0].emit('failed');
  await new Promise(resolve => setImmediate(resolve));
  try {
    assert.equal(failed, false);
    assert.equal(popup.length, 0);
  } finally {
    finishLoad();
  }
  await rejected;
  assert.equal(popup.length, 1);

  const accepted = service.sendTestNotification();
  attempted[1].accept();
  await new Promise(resolve => setImmediate(resolve));
  finishLoad();
  assert.deepEqual(await accepted, { delivered: true, nativeAccepted: true, popupShown: true });
  assert.equal(popup.length, 2);

  const missingPopup = await windowsNativeFixture(t, { getSettings: () => ({ enabled: true, style: 'both' }) });
  const failedPopup = assert.rejects(missingPopup.service.sendTestNotification(), /测试浮窗未显示/);
  missingPopup.attempted[0].accept();
  await failedPopup;
});

test('Windows history clicks still work after timeout and old history is closed on revocation', async t => {
  const { attempted, diagnostics, navigation, service, deliver } = await windowsNativeFixture(t);
  for (let id = 1; id <= 5; id++) {
    assert.equal((await deliver(id)).notified, 1);
    attempted.at(-1).accept();
  }
  const [clicked, canceled, failed, faded, visible] = attempted;
  clicked.dismiss('timedOut');
  clicked.emit('click');
  clicked.emit('click');
  canceled.dismiss('userCanceled');
  failed.emit('failed', {}, 'PRIVATE_OS_TEXT');
  failed.emit('click');
  assert.deepEqual(navigation, [{ account: 'fixture-account', username: 'peer', source: 'notification' }]);
  assert.deepEqual(diagnostics, [{ event: 'notification.failed', metadata: { component: 'notification' } }]);
  faded.dismiss('timedOut');
  assert.deepEqual(faded.closes, []);

  service.onLockStateChange({ locked: true });
  faded.emit('click');
  canceled.emit('click');
  service.invalidatePresentation();
  assert.equal(navigation.length, 1);
  assert.equal(service.takeTarget(), null);
  assert.deepEqual(attempted.map(item => item.closes), [[], ['dismissed'], [], ['dismissed'], ['visible']]);
});

test('Windows pending toast keeps its late receipt across account changes and only its own toast is recalled', async t => {
  const { attempted, diagnostics, navigation, service, deliver } = await windowsNativeFixture(t);
  for (const id of [1, 2]) assert.equal((await deliver(id)).notified, 1);
  const [old, failed] = attempted;
  service.setActiveAccount('new-account');
  service.invalidatePresentation();
  assert.deepEqual(old.closes, []);
  assert.deepEqual(failed.closes, []);
  const testReceipt = service.sendTestNotification();
  const current = attempted.at(-1);
  current.accept();
  assert.equal((await testReceipt).delivered, true);
  failed.emit('failed', {}, 'PRIVATE_OS_TEXT');
  old.accept();
  old.emit('show');
  old.emit('click');
  assert.deepEqual(old.closes, ['visible']);
  assert.deepEqual(failed.closes, []);
  assert.deepEqual(current.closes, []);
  assert.deepEqual(navigation, []);
  assert.deepEqual(diagnostics, []);
  current.emit('click');
  assert.equal(service.takeTarget().account, 'new-account');
});

test('Windows notification tracking is bounded without discarding pending receipts', async t => {
  const { attempted, diagnostics, service, deliver } = await windowsNativeFixture(t);
  for (let i = 1; i <= 20; i++) assert.equal((await deliver(i)).notified, 1);
  await assert.rejects(service.sendTestNotification(), /待处理的原生通知过多/);
  assert.equal(attempted.length, 20);
  assert.deepEqual(diagnostics, [{ event: 'notification.failed', metadata: { component: 'notification', reason_code: 'overflow' } }]);
  assert.ok(attempted.every(item => !item.closes.length));
  attempted[0].accept();
  attempted[0].dismiss('timedOut');
  assert.equal((await deliver(21)).notified, 1);
  for (const item of attempted.slice(1)) item.accept();
  assert.deepEqual(attempted[0].closes, ['dismissed']);
  assert.ok(attempted.slice(1).every(item => !item.closes.length));
  service.invalidatePresentation();
  assert.ok(attempted.every(item => item.closes.length === 1));
});

test('switching accounts retracts private notification assets and invalidates their clicks', { timeout: 5000 }, async t => {
  const native = [], navigation = [], popup = [];
  const presentation = new EventEmitter();
  class Notification extends EventEmitter {
    show() { native.push(this); this.emit('show'); }
    close() { this.closed = true; this.emit('close'); }
  }
  class BrowserWindow extends EventEmitter {
    constructor() { super(); popup.push(this); this.webContents = new EventEmitter(); }
    loadURL() {
      return new Promise(resolve => {
        this.completeLoad = resolve;
        presentation.emit('started');
      });
    }
    close() { this.destroyed = true; }
    isDestroyed() { return this.destroyed; }
    showInactive() { this.shown = true; }
  }
  const server = http.createServer((req, res) => {
    if (req.headers.accept === 'text/event-stream') {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.flushHeaders();
      return;
    }
    res.writeHead(404).end();
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const service = createChatNotifications({
    Notification, BrowserWindow, screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1280, height: 720 } }) },
    getPort: () => server.address().port, getSettings: () => ({ enabled: true, style: 'both' }),
    onNavigate: target => navigation.push(target),
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  service.setActiveAccount('a');
  const first = { account: 'a', username: 'peer', local_id: 1, preview: 'private a' };
  const started = once(presentation, 'started');
  const result = service.handleIncomingPayload({ account: 'a', messages: [first, { ...first, local_id: 2 }] });
  await started;
  service.setActiveAccount('b');
  popup[0].completeLoad();
  native[0].emit('click');
  await result;
  assert.equal(native.length, 1);
  assert.equal(native[0].closed, true);
  assert.equal(popup[0].destroyed, true);
  assert.equal(popup[0].shown, undefined);
  assert.deepEqual(navigation, []);
  assert.equal(service.getUnreadCount(), 0);
});

test('locking while an avatar is in flight closes native notifications and does not create a stale popup', { timeout: 5000 }, async t => {
  const shown = [];
  let locked = false;
  class Notification extends EventEmitter {
    constructor(options) { super(); this.body = options.body; }
    show() { shown.push(this); this.emit('show'); }
    close() { this.closed = true; this.emit('close'); }
  }
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  let popupCount = 0;
  const service = createChatNotifications({
    Notification, platform: 'win32', BrowserWindow: class { constructor() { popupCount++; } }, screen: {},
    getPort: () => server.address().port, getSettings: () => ({ enabled: true, style: 'both' }),
    isLocked: () => locked,
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  const stream = once(server, 'request');
  service.setActiveAccount('a');
  const [, streamResponse] = await stream;
  streamResponse.writeHead(200, { 'Content-Type': 'text/event-stream' }).flushHeaders();
  const avatar = once(server, 'request');
  const result = service.handleIncomingPayload({ account: 'a', messages: [
    { account: 'a', username: 'peer', local_id: 1, preview: 'private a' },
  ] });
  const [, avatarResponse] = await avatar;
  locked = true;
  service.onLockStateChange({ locked: true });
  avatarResponse.writeHead(200, { 'Content-Type': 'image/png' }).end('private image');
  await result;
  assert.equal(service.getAvatarCache().size(), 0);
  assert.equal(shown[0].body, '有新消息');
  assert.equal(shown[0].closed, true);
  assert.equal(popupCount, 0);
});

test('a popup may only load its own account and peer avatar, never a different local resource', async t => {
  const paths = [], popups = [];
  const server = http.createServer((req, res) => {
    if (req.headers.accept === 'text/event-stream') {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' }).flushHeaders();
      return;
    }
    paths.push(req.url);
    res.writeHead(200, { 'Content-Type': 'image/png' }).end('owned image');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  class BrowserWindow extends EventEmitter {
    constructor() { super(); this.webContents = new EventEmitter(); }
    async loadURL(url) { popups.push(decodeURIComponent(url)); }
    setAlwaysOnTop(enabled, level) { assert.deepEqual([enabled, level], [true, 'pop-up-menu']); }
    showInactive() {}
    close() { this.emit('closed'); }
  }
  const service = createChatNotifications({
    BrowserWindow, screen: {}, getPort: () => server.address().port,
    getSettings: () => ({ enabled: true, style: 'popup' }),
  });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); });
  service.setActiveAccount('a');
  const expected = '/api/chat/avatar?account=a&username=peer';
  const submit = (local_id, avatar_path) => service.handleIncomingPayload({ account: 'a',
    messages: [{ account: 'a', username: 'peer', local_id, avatar_path }] });
  for (const path of ['/api/chat/avatar?account=b&username=peer', '/api/chat/avatar?account=a&username=other',
    expected + '&account=b', '/api/other?account=a&username=peer']) {
    await submit(popups.length + 1, path);
    assert.equal(service.getAvatarCache().size(), 0);
    assert.ok(!popups.at(-1).includes('data:image/png'));
  }
  assert.deepEqual(paths, []);
  await submit(5, expected);
  assert.equal(service.getAvatarCache().size(), 1);
  assert.deepEqual(paths, [expected]);
  assert.ok(popups.at(-1).includes('data:image/png'));
  await submit(6, expected);
  assert.deepEqual(paths, [expected]);
  service.onLockStateChange({ locked: true });
  assert.equal(service.getAvatarCache().size(), 0);
  await submit(7, expected);
  assert.deepEqual(paths, [expected, expected]);
  service.setActiveAccount('b');
  assert.equal(service.getAvatarCache().size(), 0);
});

test('the avatar LRU evicts the least recently accessed entry and rejects oversized data', () => {
  const cache = new AvatarLruCache({ maxEntries: 2 });
  const avatar = 'data:image/png;base64,bG9jYWw=';
  cache.set('a', avatar);
  cache.set('b', avatar);
  assert.equal(cache.get('a'), avatar);
  cache.set('c', avatar);
  assert.equal(cache.get('b'), null);
  assert.equal(cache.set('d', 'data:image/png;base64,' + 'a'.repeat(600000)), false);
  assert.equal(cache.size(), 2);
});

test('one native close failure cannot keep other notices or a stale click active across a lock', async t => {
  const logs = [];
  const { service, attempted, deliver, diagnostics, navigation } = await windowsNativeFixture(t, { log: value => logs.push(value) });
  for (const id of [1, 2, 3]) await deliver(id);
  attempted[0].accept();
  attempted[1].accept();
  for (const index of [0, 2]) attempted[index].close = () => { throw new Error('private native details'); };
  service.onLockStateChange({ locked: true });
  attempted[2].accept();
  assert.deepEqual(attempted[1].closes, ['visible']);
  for (const notice of attempted) notice.emit('click');
  assert.deepEqual(navigation, []);
  assert.equal(diagnostics.filter(entry => entry.event === 'notification.failed').length, 2);
  assert.doesNotMatch(JSON.stringify([logs, diagnostics]), /private native details|Synthetic private text/);
});

test('keyword alerts combine reasons, honor account filters, hide content, and retain the exact anchor on unlock', async t => {
  const { previewKeywordNotification } = require('../src/chat-notifications.cjs');
  const account = 'fixture-account', username = 'private@chatroom';
  const origin = { anchor: 'message_0:Msg_42:42', createTime: 100, serverId: '9007199254740993', generation: 'gen' };
  const settings = { enabled: true, style: 'native', groupOnlyAtMe: true, mode: 'all',
    keywordRules: [{ username, keywords: ['交付', '清单'] }] };
  const item = { account, username, preview: '请交付这份清单', mentions_me: true, mentions_direct: true,
    create_time: 100, anchorId: origin.anchor, server_id: origin.serverId, snapshotGeneration: 'gen' };
  let locked = false;
  const { service, attempted, navigation } = await windowsNativeFixture(t, {
    getSettings: () => settings, isLocked: () => locked, nowFn: () => new Date(2026, 0, 1, 2),
  });
  const send = (...messages) => service.handleIncomingPayload({ account, messages });
  const sample = { username, account, sample: item.preview, mention: true };
  assert.equal(previewKeywordNotification(settings, sample, {}), '[有人@我] [关键词：交付、清单] 请交付这份清单');
  assert.equal(previewKeywordNotification(settings, sample, { isPrivacyMode: true }), '有新消息');
  const normal = { ...item, preview: '日常', mentions_direct: false, mentions_all: true };
  assert.equal(shouldNotifyMessage(normal, settings).reason, 'keyword_miss');
  assert.equal(shouldNotifyMessage({ ...normal, mentions_direct: true }, settings).allow, true);
  assert.equal(shouldNotifyMessage({ ...normal, mentions_me: false, preview: '清单' }, settings).allow, true);
  assert.equal(shouldNotifyMessage({ ...normal, username: 'other' }, settings).allow, true);
  assert.equal(shouldNotifyMessage(item, { ...settings, muted: true }).reason, 'muted');
  assert.equal(shouldNotifyMessage(item, { ...settings, mode: 'blacklist', blacklist: [username] }).reason, 'in_blacklist');
  assert.equal((await send(item, item)).notified, 1);
  assert.equal((await send(item)).notified, 0);
  assert.deepEqual(attempted[0].options, { title: 'xwechat', body: '有人@我 · 命中 2 个关键词' });
  Object.assign(settings, { quietHoursEnabled: true, quietHoursStart: '23:00', quietHoursEnd: '08:00' });
  assert.equal((await send({ ...item, server_id: '2' })).notified, 0);
  settings.quietHoursEnabled = false;
  locked = true;
  service.onLockStateChange({ locked });
  const serverId = '9007199254740994';
  assert.equal((await send({ ...item, server_id: serverId })).notified, 1);
  assert.equal(attempted.length, 2);
  assert.deepEqual(attempted[1].options, { title: 'xwechat', body: '有新消息' });
  attempted[1].accept();
  locked = false;
  attempted[1].emit('click');
  assert.deepEqual(navigation, [{ account, username, source: 'notification', origin: { ...origin, serverId } }]);
});

test('chat notifications play distinct sounds for group mentions vs keyword matches, stay silent under mute/DND/lock, and warn on deleted custom audio', async t => {
  const fs = require('node:fs');
  const os = require('node:os');
  const path = require('node:path');
  const { buildPresetWavBuffer, createNotificationSoundPlayer } = require('../src/notification-sounds.cjs');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wda-chat-sounds-'));
  const mentionWav = path.join(root, 'mention.wav');
  const keywordOgg = path.join(root, 'keyword.ogg');
  fs.writeFileSync(mentionWav, buildPresetWavBuffer('chime'));
  fs.writeFileSync(keywordOgg, Buffer.from('OggS\x00\x02synthetic-keyword-ogg', 'binary'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));

  const played = [];
  const warnings = [];
  let systemBeeps = 0;
  let locked = false;
  let now = new Date(2026, 0, 1, 14, 0);

  const settings = {
    enabled: true,
    muted: false,
    mode: 'all',
    whitelist: [],
    blacklist: [],
    groupOnlyAtMe: false,
    quietHoursEnabled: false,
    quietHoursStart: '23:00',
    quietHoursEnd: '08:00',
    style: 'native',
    keywordRules: [{ username: 'vip@chatroom', keywords: ['紧急', '交付'] }],
    sounds: {
      groupMention: { preset: 'custom', filePath: mentionWav },
      keywordMatch: { preset: 'custom', filePath: keywordOgg },
      pendingApproval: { preset: 'urgent', filePath: '' },
    },
  };

  const soundPlayer = createNotificationSoundPlayer({
    isLocked: () => locked,
    playAudioDataUrl: async (dataUrl, meta) => {
      played.push({ dataUrl, meta });
      return true;
    },
    playSystemDefault: () => {
      systemBeeps += 1;
      return true;
    },
  });
  t.after(() => soundPlayer.stop());

  const { service, attempted, diagnostics } = await windowsNativeFixture(t, {
    getSettings: () => settings,
    isLocked: () => locked,
    nowFn: () => now.getTime(),
    soundPlayer,
    onSoundWarning: payload => warnings.push(payload),
  });
  const send = (...messages) => service.handleIncomingPayload({ account: 'fixture-account', messages });

  // 1. Ordinary group message with @all only (not @me) uses system default (0 custom audio plays, native not silent)
  await send({ username: 'normal@chatroom', is_group: true, mentions_all: true, mentions_me: false, local_id: 1, preview: '公告' });
  assert.equal(played.length, 0);
  assert.equal(attempted.at(-1).options.silent, undefined);

  // 2. Group mention (@me) plays groupMention custom .wav and silences native toast to prevent double chime
  await send({ username: 'normal@chatroom', is_group: true, mentions_me: true, local_id: 2, preview: '@我 请看群消息' });
  assert.equal(played.length, 1);
  assert.equal(played[0].meta.rule, 'groupMention');
  assert.equal(played[0].meta.filePath, mentionWav);
  assert.equal(attempted.at(-1).options.silent, true);

  // 3. Keyword match plays keywordMatch custom .ogg (taking priority over direct @me)
  await send({ username: 'vip@chatroom', is_group: true, mentions_direct: true, local_id: 3, preview: '紧急交付通知' });
  assert.equal(played.length, 2);
  assert.equal(played[1].meta.rule, 'keywordMatch');
  assert.equal(played[1].meta.filePath, keywordOgg);
  assert.equal(attempted.at(-1).options.silent, true);

  // 4. Coalesced burst (>3 messages) prioritizes keywordMatch over groupMention and plays once
  await send(
    { username: 'peer-1', local_id: 4, preview: 'hi 1' },
    { username: 'normal@chatroom', is_group: true, mentions_me: true, local_id: 5, preview: '@我 hi 2' },
    { username: 'vip@chatroom', is_group: true, local_id: 6, preview: '交付截止' },
    { username: 'peer-2', local_id: 7, preview: 'hi 4' },
  );
  assert.equal(played.length, 3);
  assert.equal(played[2].meta.rule, 'keywordMatch');

  // 5. Muted => 0 plays
  settings.muted = true;
  assert.equal((await send({ username: 'normal@chatroom', is_group: true, mentions_me: true, local_id: 8, preview: '静音期间' })).notified, 0);
  assert.equal(played.length, 3);
  settings.muted = false;

  // 6. Quiet hours (DND) => 0 plays
  settings.quietHoursEnabled = true;
  now = new Date(2026, 0, 1, 2, 30);
  assert.equal((await send({ username: 'vip@chatroom', is_group: true, local_id: 9, preview: '紧急免打扰' })).notified, 0);
  assert.equal(played.length, 3);
  settings.quietHoursEnabled = false;
  now = new Date(2026, 0, 1, 14, 0);

  // 7. App locked => 0 plays AND native masked toast is marked silent
  locked = true;
  service.onLockStateChange({ locked: true });
  const lockedResult = await send({ username: 'normal@chatroom', is_group: true, mentions_me: true, local_id: 10, preview: '锁屏提醒' });
  assert.equal(lockedResult.notified, 1);
  assert.equal(played.length, 3);
  assert.equal(systemBeeps, 0);
  assert.equal(attempted.at(-1).options.silent, true);
  locked = false;

  // 8. Deleted custom file falls back cleanly to system default (native toast NOT silent) and emits explicit warning
  fs.unlinkSync(mentionWav);
  const fallbackResult = await send({ username: 'normal@chatroom', is_group: true, mentions_me: true, local_id: 11, preview: '文件被删后@我' });
  assert.equal(fallbackResult.notified, 1);
  assert.equal(played.length, 3);
  assert.equal(attempted.at(-1).options.silent, undefined);
  assert.equal(warnings.length, 1);
  assert.equal(warnings[0].rule, 'groupMention');
  assert.equal(warnings[0].fallbackToSystem, true);
  assert.match(warnings[0].warning, /mention\.wav.*回退为系统默认/);
  assert.ok(diagnostics.some(item => item.event === 'notification.failed' && item.metadata.reason_code === 'missing'));
});
