const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { EventEmitter, once } = require('node:events');
const { createAiNotifications, validTarget } = require('../src/ai-notifications.cjs');

const reminder = id => ({ id, kind: 'notification', account: 'fixture', unique_key: `matter:${'b'.repeat(32)}:${id}`,
  body: { target: { account: 'fixture', matter_id: 'b'.repeat(32) } } });

const scheduleEvents = '/api/chat/scheduled-sends/events';
const nextRequest = (server, url) => new Promise(resolve => {
  function receive(req, res) {
    if (req.url !== url) return;
    server.off('request', receive);
    resolve([req, res]);
  }
  server.on('request', receive);
});
const nextReminderStream = server => nextRequest(server, '/api/ai/events?notifications=true');

test('a rejection before the reminder route opens cannot be replayed at next startup', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-reminder-navigation-'));
  const shown = [], diagnostics = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); this.emit('show'); }
  }
  const service = createAiNotifications({
    Notification, getPort: () => 1, dataDir: root,
    navigate: async () => { throw new Error('PRIVATE_TITLE'); },
    diagnostics: { record: (event, meta) => diagnostics.push({ event, meta }) },
  });
  t.after(() => { service.stop(); fs.rmSync(root, { recursive: true }); });
  service.dispatch(reminder(1));
  shown[0].emit('click');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(service.takeTarget(), null);
  assert.equal(diagnostics.filter(row => row.event === 'navigation.failed').length, 1);
  assert.doesNotMatch(JSON.stringify(diagnostics), /PRIVATE_TITLE/);
});

test('reply notifications allow only pinned stages and opaque IDs, with fixed copy and no chat text', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-reply-navigation-'));
  const shown = [], opened = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    constructor(content) { super(); this.content = content; }
    show() { shown.push(this); this.emit('show'); }
    close() { this.emit('close'); }
  }
  const service = createAiNotifications({ Notification, platform: 'win32', getPort: () => 1, dataDir: root, navigate: d => opened.push(d) });
  t.after(() => { service.stop(); fs.rmSync(root, { recursive: true }); });
  const target = { account: 'fixture', reply_id: 'a'.repeat(32) };
  assert.equal(validTarget({ ...target, username: 'someone' }), false);
  assert.equal(validTarget({ ...target, task_id: 'b'.repeat(32) }), false);
  const push = (stage, id, key = `reply:${stage}:${target.reply_id}`) => service.dispatch({
    id, kind: 'notification', account: target.account, unique_key: key,
    body: { stage, target, title: 'PRIVATE_TITLE', body: 'PRIVATE_DRAFT' },
  });
  push('other', 1); push('approval', 2, 'incorrect');
  assert.equal(shown.length, 0);
  for (const stage of ['approval', 'needs_review', 'account_changed', 'paused']) {
    push(stage, shown.length + 3);
    const notification = shown.at(-1);
    const { id, toastXml, title, body } = notification.content;
    assert.match(id, /^[0-9a-f-]{36}$/);
    assert.ok(toastXml.includes(`launch="type=click&amp;tag=${id}"`));
    assert.ok(toastXml.includes(`<text>${title}</text><text>${body}</text>`));
    assert.doesNotMatch(JSON.stringify(notification.content), /PRIVATE|fixture|a{32}/);
    notification.emit('close');
    notification.emit('click');
    assert.deepEqual(service.takeTarget(), { ...target, reply_stage: stage });
    notification.emit('click');
    assert.equal(service.takeTarget(), null);
  }
  assert.equal(new Set(shown.map(note => note.content.id)).size, 4);
  assert.equal(opened.length, 4);
});

test('planned maintenance closes the reminder stream without a disconnect or an acknowledgement', { timeout: 5000 }, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-reminder-change-'));
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const records = [];
  const service = createAiNotifications({ getPort: () => server.address().port, dataDir: root,
    diagnostics: { record: event => records.push(event) } });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); fs.rmSync(root, { recursive: true }); });
  const first = nextReminderStream(server);
  const second = nextRequest(server, scheduleEvents);
  service.start();
  const [req, res] = await first;
  const [, scheduled] = await second;
  const closed = Promise.all([once(res, 'close'), once(scheduled, 'close')]);
  service.setBackendChanging(true);
  await closed;
  const next = nextReminderStream(server);
  const scheduledResume = nextRequest(server, scheduleEvents);
  service.setBackendChanging(false);
  const [resumed] = await next;
  assert.equal((await scheduledResume)[0].method, 'GET');
  assert.equal(resumed.method, 'GET');
  assert.equal(resumed.url, req.url);
  assert.equal(records.includes('sse.disconnected'), false);
});

test('a pending receipt only follows a matching replay across a backend change', { timeout: 5000 }, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-reminder-replay-'));
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const shown = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); }
  }
  const post = t.mock.method(http, 'request');
  let port = server.address().port;
  const service = createAiNotifications({ Notification, getPort: () => port, dataDir: root });
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); fs.rmSync(root, { recursive: true }); });
  service.dispatch(reminder(1));
  service.setBackendChanging(true);
  shown[0].emit('show');
  assert.equal(post.mock.callCount(), 0);
  const resumed = nextReminderStream(server);
  service.setBackendChanging(false);
  const [, stream] = await resumed;
  const replayed = nextRequest(server, '/api/ai/events/1/ack');
  stream.write('data: ' + JSON.stringify(reminder(1)) + '\n\n');
  const [req, res] = await replayed;
  assert.equal(req.url, '/api/ai/events/1/ack');
  res.end('{"status":"success"}');

  // A new listener may replay the event before the native callback arrives.
  port = 1;
  service.dispatch(reminder(2));
  service.dispatch(reminder(3));
  service.setBackendChanging(true);
  port = server.address().port;
  service.setBackendChanging(false);
  service.dispatch({ ...reminder(2), id: 22 });
  shown[1].emit('show');
  assert.equal(post.mock.callCount(), 1);
  service.dispatch(reminder(3));
  shown[2].emit('show');
  assert.equal(shown.length, 3);
  assert.equal(post.mock.callCount(), 2);
  const [options] = post.mock.calls[1].arguments;
  assert.equal(options.port, port);
  assert.equal(options.path, '/api/ai/events/3/ack');
});

test('only a native receipt for a matching scheduled event can ACK it and navigate to its chat', { timeout: 5000 }, async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-schedule-events-'));
  const server = http.createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const notices = [], diagnostics = [], navigation = [], posts = [];
  const presented = new EventEmitter();
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    constructor(options) { super(); this.options = options; }
    show() { notices.push(this); presented.emit('notice', this); }
  }
  server.on('request', req => { if (req.method === 'POST') posts.push(req.url); });
  const options = { Notification, platform: 'win32', getPort: () => server.address().port, dataDir: root,
    navigate: target => navigation.push(target), diagnostics: { record: (...meta) => diagnostics.push(meta) } };
  let service = createAiNotifications(options);
  t.after(() => { service.stop(); server.closeAllConnections(); server.close(); fs.rmSync(root, { recursive: true }); });
  const target = { account: 'wxid_private', username: 'private@chatroom', scheduled_job_id: 'sched-abcdef1234567890' };
  const event = { id: 11, kind: 'notification', account: target.account,
    unique_key: `schedule:${target.scheduled_job_id}:11`,
    body: { target, stage: 'blocked', title: 'SECRET', body: 'SECRET' } };
  const start = async () => {
    const pending = nextRequest(server, scheduleEvents);
    service.start();
    const [, response] = await pending;
    return response;
  };
  const stream = await start();
  const write = (response, value) => response.write('data: ' + JSON.stringify(value) + '\n\n');
  assert.equal(validTarget({ ...target, matter_id: 'a'.repeat(32) }), false);
  assert.equal(validTarget({ ...target, username: 'https://example.com' }), false);
  service.dispatch(event); // Wrong feed must not create a schedule receipt.
  write(stream, reminder(11));
  write(stream, { ...event, unique_key: 'other' });
  write(stream, { ...event, body: { target, stage: 'completed' } });
  const rejected = once(presented, 'notice');
  write(stream, event);
  const [first] = await rejected;
  first.emit('failed');
  assert.equal(notices.length, 1);
  assert.deepEqual(posts, []);
  const resubmission = once(presented, 'notice');
  write(stream, event);
  const [second] = await resubmission;
  assert.deepEqual(second.options, { title: '定时发送已阻塞', body: '打开排程队列查看并处理' });
  assert.deepEqual(posts, []);
  const ackPath = scheduleEvents + '/11/ack';
  const ack = nextRequest(server, ackPath);
  second.emit('show');
  const [req, res] = await ack;
  const bytes = [];
  for await (const chunk of req) bytes.push(chunk);
  assert.deepEqual(JSON.parse(Buffer.concat(bytes)), { account: target.account, unique_key: event.unique_key });
  res.writeHead(503).end();
  second.emit('click');
  assert.deepEqual(navigation, [target]);
  assert.deepEqual(service.takeTarget(), target);
  service.stop();
  service = createAiNotifications(options);
  const replay = await start();
  const repeatedAck = nextRequest(server, ackPath);
  write(replay, event);
  const [, accepted] = await repeatedAck;
  accepted.writeHead(200).end();
  assert.equal(notices.length, 2);
  assert.deepEqual(posts, [ackPath, ackPath]);
  assert.doesNotMatch(JSON.stringify([diagnostics, second.options]), /private|SECRET|abcdef1234567890/);
});

test('unconfirmed or failed reminder is not written or acknowledged before an actual native receipt', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-matter-confirm-'));
  const state = path.join(root, 'ai-notifications.json');
  const receipts = [], notices = [];
  let resolveAck;
  const ack = new Promise(resolve => { resolveAck = resolve; });
  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    receipts.push({ path: req.url, body: Buffer.concat(chunks).toString(),
      saved: fs.existsSync(state) ? fs.readFileSync(state, 'utf8') : null });
    res.writeHead(200).end();
    resolveAck();
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let supported = false;
  class Notification extends EventEmitter {
    static isSupported() { return supported; }
    show() { notices.push(this); }
  }
  const service = createAiNotifications({ Notification, getPort: () => server.address().port, dataDir: root, navigate() {} });
  t.after(async () => { service.stop(); await new Promise(resolve => server.close(resolve)); fs.rmSync(root, { recursive: true, force: true }); });
  const event = reminder(1);
  // A native environment can say unsupported, or can reject asynchronously after show() returns.
  service.dispatch(event);
  assert.equal(notices.length, 0);
  supported = true;
  service.dispatch(event);
  service.dispatch(event);
  assert.equal(notices.length, 1);
  assert.equal(fs.existsSync(state), false);
  notices[0].emit('failed', 'system refused test reminder');
  assert.equal(fs.existsSync(state), false);
  service.dispatch(event);
  assert.equal(notices.length, 2);
  notices[0].emit('show');
  assert.equal(fs.existsSync(state), false);
  notices[1].emit('show');
  assert.equal(fs.existsSync(state), true);
  await Promise.race([ack, new Promise((_, reject) => setTimeout(() => reject(new Error('missing accepted ACK')), 2500).unref())]);
  assert.equal(receipts.length, 1);
  assert.deepEqual(receipts[0], { path: '/api/ai/events/1/ack', body: JSON.stringify({ account: event.account, unique_key: event.unique_key }),
    saved: JSON.stringify({ version: 2, accepted: [event.unique_key] }) });
});

for (const [platform, presentation] of [
  ['win32', { title: 'AI 提醒', body: '打开 xwechat 查看提醒' }],
  ['darwin', { title: '项目群', body: '讨论延期' }],
]) {
  test(`${platform} AI reminder uses the expected OS payload, deduplicates and retains the private click target`, t => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wda-ai-notification-'));
    t.after(() => {
      fs.unlinkSync(path.join(root, 'ai-notifications.json'));
      fs.rmdirSync(root);
    });
    const shown = [], navigated = [];
    class Notification extends EventEmitter {
      constructor(options) { super(); this.options = options; }
      static isSupported() { return true; }
      show() { shown.push(this); }
    }
    const options = { Notification, platform, getPort: () => 1, dataDir: root, navigate: target => navigated.push(target) };
    const service = createAiNotifications(options);
    t.after(() => service.stop());
    const target = { account: 'account', task_id: 'a'.repeat(32), username: 'group', anchor: 'db:table:1' };
    const event = { id: 1, kind: 'notification', account: target.account, unique_key: 'unique', body: { title: '项目群', body: '讨论延期', target } };
    service.dispatch(event); service.dispatch(event);
    assert.equal(shown.length, 1);
    assert.deepEqual(shown[0].options, presentation);
    shown[0].emit('show');
    shown[0].emit('click');
    assert.deepEqual(navigated, [target]);
    assert.deepEqual(service.takeTarget(), target);
    assert.equal(service.takeTarget(), null);
    const restarted = createAiNotifications(options);
    t.after(() => restarted.stop());
    restarted.dispatch(event);
    assert.equal(shown.length, 1);
  });
}

test('不接受任意跳转 URL 或无效任务标识', () => {
  assert.equal(Boolean(validTarget({ account: 'a', task_id: 'https://example.com' })), false);
  assert.equal(Boolean(validTarget({ account: 'a', matter_id: 'b'.repeat(32) })), true);
  assert.equal(Boolean(validTarget({ account: 'a', matter_id: 'b'.repeat(32), task_id: 'a'.repeat(32) })), false);
  assert.equal(Boolean(validTarget({ account: 'a', matter_id: 'https://example.com' })), false);
});

test('re-lock closes sensitive notifications and invalidates their later clicks', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-ai-lock-'));
  t.after(() => {
    fs.unlinkSync(path.join(root, 'ai-notifications.json'));
    fs.rmdirSync(root);
  });
  let shown;
  let navigationCount = 0;
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown = this; }
    close() { this.closed = true; this.emit('close'); }
  }
  const service = createAiNotifications({ Notification, getPort: () => 1, dataDir: root, navigate: () => navigationCount++ });
  service.dispatch({ id: 10, kind: 'notification', account: 'fixture', unique_key: 'private-reminder',
    body: { title: 'private', target: { account: 'fixture', task_id: 'a'.repeat(32) } } });
  shown.emit('show');
  if (process.platform === 'win32') shown.emit('close');
  service.invalidatePresentation();
  assert.equal(shown.closed, true);
  shown.emit('click');
  assert.equal(service.takeTarget(), null);
  assert.equal(navigationCount, 0);
  service.stop();
});

test('matter reminder stages use distinct durable keys and never show private source text', (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'wda-matter-notification-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const shown = [], navigated = [];
  class Notification extends EventEmitter {
    constructor(options) { super(); this.options = options; }
    static isSupported() { return true; }
    show() { shown.push(this); }
  }
  let locked = false;
  const options = { Notification, getPort: () => 1, dataDir: root, isLocked: () => locked, navigate: target => navigated.push(target) };
  const service = createAiNotifications(options);
  t.after(() => service.stop());
  const target = { account: 'a', matter_id: 'b'.repeat(32) };
  const key = `matter:${target.matter_id}:1`;
  const body = { title: 'private title', body: 'private source', target };
  const due = { id: 9, kind: 'notification', account: target.account, unique_key: key, body };
  const advance = { id: 8, kind: 'notification', account: target.account, unique_key: `${key}:advance`,
    body: { ...body, stage: 'advance', expires_at: Math.floor(Date.now() / 1000) + 900 } };
  service.dispatch(advance); service.dispatch(advance);
  service.dispatch(due); service.dispatch(due);
  assert.deepEqual(shown.map(item => item.options), [
    { title: '事项即将到期', body: '打开事项面板查看并更新状态' },
    { title: '事项已到期', body: '打开事项面板查看并更新状态' },
  ]);
  shown[0].emit('show');
  shown[1].emit('show');
  shown[0].emit('click');
  assert.deepEqual(navigated, [target]);
  assert.deepEqual(service.takeTarget(), target);
  service.stop();
  const restarted = createAiNotifications(options);
  t.after(() => restarted.stop());
  restarted.dispatch(advance); restarted.dispatch(due);
  restarted.dispatch({ ...advance, id: 10, unique_key: `matter:${target.matter_id}:2:advance`, body: { ...advance.body, expires_at: 100 } });
  assert.equal(shown.length, 2);
  locked = true;
  restarted.dispatch({ ...due, id: 11, unique_key: `matter:${target.matter_id}:2` });
  assert.deepEqual(shown[2].options, { title: 'xwechat', body: '有新提醒' });
  shown[2].emit('show');
  locked = false;
  shown[2].emit('click');
  assert.deepEqual(navigated, [target]);
});

test('invalidating a pending native reminder waits for acceptance before closing and rejects its late click', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-matter-revoke-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  let notice;
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { notice = this; }
    close() { this.closed = true; }
  }
  const navigated = [];
  const service = createAiNotifications({ Notification, platform: 'win32', getPort: () => 1, dataDir: root,
    navigate: target => navigated.push(target) });
  t.after(() => service.stop());
  service.dispatch(reminder(1));
  service.invalidatePresentation();
  assert.notEqual(notice.closed, true);
  notice.emit('show');
  assert.equal(notice.closed, true);
  notice.emit('click');
  assert.deepEqual(navigated, []);
  assert.equal(service.takeTarget(), null);
});

test('a backend handover revokes active, pending and previously clicked reminder targets', t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-reminder-handover-'));
  const shown = [], navigated = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); }
    close() { this.closed = true; }
  }
  const service = createAiNotifications({ Notification, platform: 'win32', dataDir: root, getPort: () => 1,
    navigate: target => navigated.push(target) });
  t.after(() => { service.stop(); fs.rmSync(root, { recursive: true }); });
  for (const id of [1, 2, 3]) service.dispatch(reminder(id));
  shown[0].emit('show');
  shown[0].emit('click');
  shown[1].emit('show');
  service.setBackendChanging(true);
  assert.equal(service.takeTarget(), null);
  assert.equal(shown[1].closed, true);
  assert.equal(shown[2].closed, undefined);
  shown[2].emit('show');
  assert.equal(shown[2].closed, true);
  shown[1].emit('click');
  shown[2].emit('click');
  assert.equal(navigated.length, 1);
});

test('an advance receipt or history click at the deadline is stale; the due reminder is independent', t => {
  t.mock.timers.enable({ apis: ['Date'], now: 1000 });
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-matter-deadline-'));
  const state = path.join(root, 'ai-notifications.json');
  const shown = [], navigated = [], events = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); }
    close() { this.closed = true; }
  }
  const service = createAiNotifications({ Notification, platform: 'win32', getPort: () => 1, dataDir: root,
    navigate: target => navigated.push(target), diagnostics: { record: name => events.push(name) } });
  t.after(() => { service.stop(); fs.rmSync(root, { recursive: true }); });
  const advance = id => {
    const event = reminder(id);
    event.unique_key += ':advance';
    Object.assign(event.body, { stage: 'advance', expires_at: 2 });
    return event;
  };
  const early = advance(1), late = advance(2), due = { ...reminder(2), id: 3 };
  service.dispatch(early);
  service.dispatch(late);
  shown[0].emit('show');
  t.mock.timers.tick(1000);
  shown[1].emit('show');
  assert.equal(shown[1].closed, true);
  assert.ok(events.includes('response.stale'));
  shown[0].emit('click');
  shown[1].emit('click');
  assert.deepEqual(navigated, []);
  assert.equal(service.takeTarget(), null);
  service.dispatch(due);
  shown[2].emit('show');
  shown[2].emit('click');
  assert.deepEqual(navigated, [due.body.target]);
  assert.deepEqual(JSON.parse(fs.readFileSync(state)).accepted, [early.unique_key, due.unique_key]);
});

test('missing native callback remains unconfirmed without resubmission and still accepts a late receipt', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-matter-unknown-'));
  const state = path.join(root, 'ai-notifications.json');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const shown = [], diagnostics = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); }
  }
  const service = createAiNotifications({ Notification, getPort: () => 1, dataDir: root, navigate() {},
    diagnostics: { record: (name, detail) => diagnostics.push([name, detail.reason_code]) } });
  t.after(() => service.stop());
  const event = reminder(2);
  service.dispatch(event);
  t.mock.timers.tick(5000);
  assert.deepEqual(diagnostics, [['notification.requested', undefined], ['notification.failed', 'timeout']]);
  assert.equal(fs.existsSync(state), false);
  service.dispatch(event);
  assert.equal(shown.length, 1);
  shown[0].emit('show');
  assert.deepEqual(JSON.parse(fs.readFileSync(state)), { version: 2, accepted: [event.unique_key] });
});

test('legacy attempts do not suppress pending reminders and a failed receipt write never triggers another display', async t => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-matter-receipt-'));
  const state = path.join(root, 'ai-notifications.json');
  const event = reminder(5);
  fs.writeFileSync(state, JSON.stringify([event.unique_key]));
  const blocker = `${state}.tmp`;
  fs.mkdirSync(blocker);
  let ackCount = 0, resolveAck;
  const ack = new Promise(resolve => { resolveAck = resolve; });
  const server = http.createServer((req, res) => { req.resume(); ackCount++; res.writeHead(200).end(); resolveAck(); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const shown = [], diagnostics = [];
  class Notification extends EventEmitter {
    static isSupported() { return true; }
    show() { shown.push(this); }
  }
  const service = createAiNotifications({ Notification, getPort: () => server.address().port, dataDir: root, navigate() {},
    diagnostics: { record: name => diagnostics.push(name) } });
  t.after(async () => { service.stop(); await new Promise(resolve => server.close(resolve)); fs.rmSync(root, { recursive: true, force: true }); });
  service.dispatch(event);
  assert.equal(shown.length, 1);
  shown[0].emit('show');
  service.dispatch(event);
  assert.deepEqual(JSON.parse(fs.readFileSync(state)), [event.unique_key]);
  assert.ok(diagnostics.includes('notification.failed'));
  assert.equal(shown.length, 1);

  fs.rmdirSync(blocker);
  service.dispatch(event);
  await Promise.race([ack, new Promise((_, reject) => setTimeout(() => reject(new Error('missing retried ACK')), 2500).unref())]);
  assert.deepEqual(JSON.parse(fs.readFileSync(state)), { version: 2, accepted: [event.unique_key] });
  assert.equal(shown.length, 1);
  assert.equal(ackCount, 1);
});

test('pending auto-reply approval plays configured local sound, respects mute/DND/lock with 0 plays, and warns on deleted file fallback', async t => {
  const { buildPresetWavBuffer, createNotificationSoundPlayer } = require('../src/notification-sounds.cjs');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xda-approval-sounds-'));
  const approvalWav = path.join(root, 'approval.wav');
  fs.writeFileSync(approvalWav, buildPresetWavBuffer('urgent'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));

  const shown = [];
  const played = [];
  const warnings = [];
  const diagnostics = [];
  const signals = new EventEmitter();
  let locked = false;
  let now = new Date(2026, 0, 1, 15, 0);
  const settings = {
    enabled: true,
    muted: false,
    quietHoursEnabled: false,
    quietHoursStart: '23:00',
    quietHoursEnd: '08:00',
    sounds: {
      groupMention: { preset: 'chime', filePath: '' },
      keywordMatch: { preset: 'ping', filePath: '' },
      pendingApproval: { preset: 'custom', filePath: approvalWav },
    },
  };
  const soundPlayer = createNotificationSoundPlayer({
    isLocked: () => locked,
    playAudioDataUrl: async (dataUrl, meta) => {
      played.push({ dataUrl, meta });
      signals.emit('played', meta);
      return true;
    },
    playSystemDefault: () => true,
  });
  t.after(() => soundPlayer.stop());

  class Notification extends EventEmitter {
    static isSupported() { return true; }
    constructor(content) { super(); this.content = content; }
    show() { shown.push(this); }
    close() { this.closed = true; this.emit('close'); }
  }

  const service = createAiNotifications({
    Notification,
    platform: 'win32',
    getPort: () => 1,
    dataDir: root,
    isLocked: () => locked,
    getSettings: () => settings,
    soundPlayer,
    nowFn: () => now.getTime(),
    onSoundWarning: payload => {
      warnings.push(payload);
      signals.emit('warning', payload);
    },
    diagnostics: { record: (name, meta) => diagnostics.push({ name, meta }) },
    navigate() {},
  });
  t.after(() => service.stop());

  const flushIo = () => new Promise(resolve => setTimeout(resolve, 25));
  const makeReply = (id, stage = 'approval') => {
    const replyId = String(id).padStart(32, 'a');
    return {
      id,
      kind: 'notification',
      account: 'fixture',
      unique_key: `reply:${stage}:${replyId}`,
      body: { stage, target: { account: 'fixture', reply_id: replyId } },
    };
  };

  // 1. Approval notification plays custom .wav on show() and silences OS toastXml audio
  service.dispatch(makeReply(1, 'approval'));
  assert.equal(shown.length, 1);
  assert.equal(shown[0].content.silent, true);
  assert.ok(shown[0].content.toastXml.includes('<audio silent="true"/>'));
  assert.equal(played.length, 0); // Must wait for native show receipt
  const firstPlayed = once(signals, 'played');
  shown[0].emit('show');
  await firstPlayed;
  assert.equal(played.length, 1);
  assert.equal(played[0].meta.rule, 'pendingApproval');
  assert.equal(played[0].meta.filePath, approvalWav);

  // 2. Non-approval stage ('paused') does NOT trigger pendingApproval custom sound
  service.dispatch(makeReply(2, 'paused'));
  assert.equal(shown[1].content.silent, undefined);
  assert.ok(!shown[1].content.toastXml.includes('<audio silent="true"/>'));
  shown[1].emit('show');
  await flushIo();
  assert.equal(played.length, 1);

  // 3. Failed approval notification plays 0 times
  service.dispatch(makeReply(3, 'approval'));
  shown[2].emit('failed');
  await flushIo();
  assert.equal(played.length, 1);

  // 4. Muted => 0 plays + OS toast silenced (including mute toggled before show receipt)
  settings.muted = true;
  service.dispatch(makeReply(4, 'approval'));
  assert.equal(shown[3].content.silent, true);
  assert.ok(shown[3].content.toastXml.includes('<audio silent="true"/>'));
  shown[3].emit('show');
  await flushIo();
  assert.equal(played.length, 1);
  settings.muted = false;

  service.dispatch(makeReply(40, 'approval'));
  settings.muted = true;
  shown.at(-1).emit('show');
  await flushIo();
  assert.equal(played.length, 1);
  settings.muted = false;

  // 5. Quiet hours (DND) => 0 plays + OS toast silenced
  settings.quietHoursEnabled = true;
  now = new Date(2026, 0, 1, 1, 0);
  service.dispatch(makeReply(5, 'approval'));
  assert.equal(shown.at(-1).content.silent, true);
  assert.ok(shown.at(-1).content.toastXml.includes('<audio silent="true"/>'));
  shown.at(-1).emit('show');
  await flushIo();
  assert.equal(played.length, 1);
  settings.quietHoursEnabled = false;
  now = new Date(2026, 0, 1, 15, 0);

  // 6. Locked => 0 plays + masked toast silenced
  locked = true;
  service.dispatch(makeReply(6, 'approval'));
  assert.equal(shown.at(-1).content.title, 'xwechat');
  assert.equal(shown.at(-1).content.silent, true);
  shown.at(-1).emit('show');
  await flushIo();
  assert.equal(played.length, 1);
  locked = false;

  // 7. Deleted custom file falls back cleanly to system default (toast NOT silenced) and emits explicit warning
  fs.unlinkSync(approvalWav);
  service.dispatch(makeReply(7, 'approval'));
  assert.equal(shown.at(-1).content.silent, undefined);
  assert.ok(!shown.at(-1).content.toastXml.includes('<audio silent="true"/>'));
  const warned = once(signals, 'warning');
  shown.at(-1).emit('show');
  await warned;
  assert.equal(played.length, 1);
  assert.equal(warnings.length, 1);
  assert.equal(warnings[0].rule, 'pendingApproval');
  assert.equal(warnings[0].fallbackToSystem, true);
  assert.match(warnings[0].warning, /approval\.wav.*回退为系统默认/);
  assert.ok(diagnostics.some(item => item.name === 'notification.failed' && item.meta.reason_code === 'missing'));
});
