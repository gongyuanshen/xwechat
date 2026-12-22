// Real loopback backend and desktop consumer. Only the operating system presenter is replaced.
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { createAiNotifications } = require('../desktop/src/ai-notifications.cjs');

async function main([directory, portValue, matterId, output]) {
  const root = fs.realpathSync(directory);
  const account = 'wxid_c1bench';
  const port = Number(portValue);
  assert.ok(path.basename(root).startsWith('xwechat-b4-restart-') && path.isAbsolute(output) &&
    Number.isSafeInteger(port) && port > 0 && port <= 65535 && /^[a-f0-9]{32}$/.test(matterId));
  const storedAccount = JSON.parse(fs.readFileSync(path.join(root, 'output', 'databases', account, 'account.json'), 'utf8'));
  assert.equal(storedAccount.username, account);
  const dataDir = path.join(root, 'desktop-receipts');
  const ledger = path.join(dataDir, 'ai-notifications.json');
  assert.equal(fs.existsSync(dataDir), false);

  const shown = [], navigation = [];
  class FixtureNotification extends EventEmitter {
    static isSupported() { return true; }
    constructor(options) { super(); this.options = options; }
    show() { shown.push(this); }
    close() { this.emit('close'); }
  }
  const launchConsumer = () => {
    const value = createAiNotifications({ Notification: FixtureNotification, platform: 'win32', getPort: () => port,
      dataDir, navigate: target => navigation.push(target) });
    value.start();
    return value;
  };
  const wait = async (label, ready, timeout = 6000) => {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const value = await ready();
      if (value) return value;
      await delay(100);
    }
    throw new Error(`Timed out waiting for ${label}`);
  };
  async function pending() {
    const response = await fetch(`http://127.0.0.1:${port}/api/ai/events?notifications=true`, {
      redirect: 'error', signal: AbortSignal.timeout(4000),
    });
    assert.equal(response.status, 200);
    assert.match(response.headers.get('content-type'), /^text\/event-stream/);
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let buffer = '';
    try {
      while (!buffer.includes(': heartbeat\n')) {
        const { value, done } = await reader.read();
        assert.ok(!done, 'Notification event stream ended before the heartbeat');
        buffer += decoder.decode(value, { stream: true });
        assert.ok(buffer.length <= 64000, 'Fixture unexpectedly contains a large backlog');
      }
      return buffer.split(': heartbeat\n', 1)[0].split('\n').filter(row => row.startsWith('data: '))
        .map(row => JSON.parse(row.slice(6)));
    } finally { await reader.cancel(); }
  }

  const key = `matter:${matterId}:1`;
  const target = { account, matter_id: matterId };
  const body = '打开事项面板查看并更新状态';
  let consumer = launchConsumer();
  try {
    const first = await wait('first advance presentation', () => shown[0]);
    assert.deepEqual(first.options, { title: '事项即将到期', body });
    const [advance] = await pending();
    assert.equal(advance.unique_key, `${key}:advance`);
    assert.equal(fs.existsSync(ledger), false);
    first.emit('failed', 'deliberately refused by the fixture presenter');
    assert.deepEqual((await pending()).map(event => event.id), [advance.id]);
    assert.equal(fs.existsSync(ledger), false);

    consumer.stop();
    consumer = launchConsumer();
    const retry = await wait('advance replay on a new subscription', () => shown[1]);
    assert.deepEqual(retry.options, first.options);
    assert.deepEqual((await pending()).map(event => event.id), [advance.id]);
    retry.emit('show');
    await wait('acknowledged advance', async () => !(await pending()).some(event => event.id === advance.id));
    retry.emit('click');
    assert.deepEqual(navigation, [target]);
    assert.deepEqual(consumer.takeTarget(), target);

    const due = await wait('due presentation from the live scheduler', () => shown[2], 28000);
    assert.deepEqual(due.options, { title: '事项已到期', body });
    const [dueEvent] = await pending();
    assert.equal(dueEvent.unique_key, key);
    due.emit('show');
    await wait('acknowledged due reminder', async () => (await pending()).length === 0);
    assert.deepEqual(JSON.parse(fs.readFileSync(ledger, 'utf8')), { version: 2, accepted: [advance.unique_key, key] });
    assert.equal(shown.length, 3);
    fs.writeFileSync(path.join(output, 'native-receipts.json'), JSON.stringify({
      presenter: 'fixture', accepted: [advance.id, dueEvent.id], knownFailureRemainedPending: true, clickedTarget: target,
    }, null, 2) + '\n', { flag: 'wx' });
  } finally { consumer.stop(); }
}

main(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode = 1; });
