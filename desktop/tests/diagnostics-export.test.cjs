const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const path = require('node:path');
const fs = require('node:fs');
const { crc32 } = require('node:zlib');
const { createAiDiagnostics } = require('../src/ai-diagnostics.cjs');
const { collectBackendDiagnostics, createDiagnosticEntries } = require('../src/diagnostics-export.cjs');
const { createPerfSampler } = require('../src/perf-sampler.cjs');

const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
const section = (start, end) => source.slice(source.indexOf(start), source.indexOf(end, source.indexOf(start)));
const secret = '合成昵称和正文-蓝湖会议';
const settings = { outputDir: `Z:/路径/${secret}`, notifications: { enabled: true, muted: false, whitelist: [secret] } };
const snapshot = (finishedAtMs = 3000) => ({ stage: 'source_read', durationMs: 50, finishedAtMs, ok: true });

test('incremental snapshot timings expose only fixed stages, success flags and numeric timings', async () => {
  const samples = ['copy', 'reuse', 'decrypt', 'retention'].map((stage, i) => ({
    stage, ok: i !== 2, durationMs: i + 0.5, finishedAtMs: 3000 + i,
  }));
  const collect = rows => collectBackendDiagnostics(async () => ({ schemaVersion: 1, snapshotSamples: rows }));
  const backend = await collect(samples.map(row => ({ ...row, account: secret, path: secret, error: secret })));
  assert.deepEqual(backend, { status: 'available', snapshotSamples: samples });
  const entry = createDiagnosticEntries({ appVersion: '1.0.0', settings, eventCounts: {}, backend }).entries
    .find(item => item.name === 'backend-diagnostics.json');
  assert.deepEqual(JSON.parse(entry.data), backend);
  for (const invalid of [{ stage: 'copy:' + secret }, { durationMs: '1' }, { durationMs: Infinity },
    { durationMs: -1 }, { finishedAtMs: 2.5 }, { ok: 1 }]) {
    assert.deepEqual(await collect([samples[0], { ...samples[1], ...invalid }]),
      { status: 'unavailable', snapshotSamples: [] });
  }
});

test('diagnostic ZIP contains only fixed structured entries and cannot include arbitrary keys or exception text', async () => {
  const diag = createAiDiagnostics({ send: async () => {}, log: () => {} });
  diag.record('request.failed', JSON.parse(`{"constructor":"${secret}","phase":"request","account":"${secret}"}`));
  diag.record(secret, {});
  const backend = await collectBackendDiagnostics(async () => ({ schemaVersion: 1, snapshotSamples: [{ ...snapshot(), [secret]: secret, account: secret }] }));
  const input = { appVersion: `1.7.0-${secret}`, versions: {}, settings, eventCounts: { ...diag.getEventCounts(), [secret]: 31 }, backend };
  diag.stop();
  const { entries, files } = createDiagnosticEntries(input);
  assert.deepEqual(files, ['manifest.json', 'desktop-events.json', 'backend-diagnostics.json']);
  const zipSource = section('function toDosDateTime(', 'function disposeWrappedBatch(');
  const zip = vm.runInNewContext(`${zipSource}; buildStoreZipBuffer(entries)`, { Buffer, crc32, entries });
  assert.equal(zip.readUInt32LE(0), 0x04034b50);
  assert.ok(!zip.includes(secret));
  assert.ok(!zip.includes('raw.log'));
  const desktop = JSON.parse(entries[1].data);
  assert.deepEqual(desktop.eventCounts, { 'request.failed': 1 });
  assert.deepEqual(JSON.parse(entries[2].data).snapshotSamples, [snapshot()]);
  const failure = await collectBackendDiagnostics(async () => { throw new Error(secret); });
  assert.deepEqual(failure, { status: 'unavailable', snapshotSamples: [] });
  const bad = await collectBackendDiagnostics(async () => ({ schemaVersion: 1, snapshotSamples: [{ ...snapshot(), stage: secret }] }));
  assert.deepEqual(bad, failure);
});

test('sampler is opt-in, retains stopped time and never exports filenames, process IDs or full routes', async t => {
  let now = 2000;
  const sampler = createPerfSampler({
    app: { getAppMetrics: () => [ { pid: 43104, name: secret, type: 'Tab', cpu: { percentCPUUsage: 4 }, memory: { workingSetSize: 1536 } },
      { type: secret, cpu: { percentCPUUsage: 0 }, memory: { workingSetSize: 200 } } ] },
    now: () => now,
    getBackendDiagnostics: async () => ({ schemaVersion: 1, snapshotSamples: [snapshot(1999), snapshot(3000), snapshot(4001)] }),
  });
  t.after(sampler.stop);
  assert.equal(sampler.recordLongFrame(90, `/chat/${secret}`), false);
  assert.throws(() => sampler.start(() => { throw new Error('write denied'); }), /write denied/);
  assert.deepEqual(sampler.getStatus(), { enabled: false, startedAt: null, sampleCount: 0, longFrameCount: 0, failed: false });
  sampler.start();
  assert.equal(sampler.recordLongFrame('90', '/chat'), false);
  assert.equal(sampler.recordLongFrame(49, '/chat'), false);
  assert.equal(sampler.recordLongFrame(90, `/chat/${secret}`), true);
  now = 4000;
  sampler.stop();
  now = 10000;
  const report = await sampler.buildReport();
  assert.equal(report.summary.durationMs, 2000);
  assert.equal(report.samples[0].rendererWorkingSetMb, 1.5);
  assert.equal(report.samples[0].mainCpuPercent, null);
  assert.deepEqual(report.longFrames.map(row => row.routeCategory), ['/chat']);
  assert.deepEqual(report.backendSnapshotTimings.snapshotSamples, [snapshot(3000)]);
  assert.ok(!JSON.stringify(report).includes(secret));
  assert.ok(!JSON.stringify(report).includes('43104'));
});

test('runtime sample failure stops sampling and is observable', async t => {
  let reads = 0, failed;
  const observed = new Promise(resolve => { failed = resolve; });
  const sampler = createPerfSampler({ intervalMs: 5, onFailure: failed,
    app: { getAppMetrics() { if (reads++) throw new Error('sample failed'); return []; } } });
  t.after(sampler.stop);
  sampler.start();
  const keepAlive = setTimeout(() => failed(new Error('timeout')), 1000);
  t.after(() => clearTimeout(keepAlive));
  assert.equal((await observed).message, 'sample failed');
  assert.equal(sampler.getStatus().failed, true);
  assert.equal(sampler.getStatus().enabled, false);
});

test('stopped snapshot timings survive backend buffer rotation, failed restart and repeated exports', async t => {
  let now = 1000, reads = 0, rows = [snapshot(999), snapshot(1400), snapshot(2001)];
  const sampler = createPerfSampler({
    app: { getAppMetrics: () => [] }, now: () => now,
    getBackendDiagnostics: async () => { reads++; return { schemaVersion: 1, snapshotSamples: rows }; },
  });
  t.after(sampler.stop);
  sampler.start();
  now = 2000;
  sampler.stop();
  rows = Array.from({ length: 128 }, (_, i) => snapshot(3000 + i));
  const first = await sampler.buildReport();
  assert.deepEqual(first.backendSnapshotTimings, { status: 'available', snapshotSamples: [snapshot(1400)] });
  now = 3000;
  assert.throws(() => sampler.start(() => { throw new Error('settings write denied'); }), /write denied/);
  assert.deepEqual((await sampler.buildReport()).backendSnapshotTimings, first.backendSnapshotTimings);
  assert.equal(reads, 1);
  sampler.start();
  now = 3001;
  sampler.stop();
  assert.deepEqual((await sampler.buildReport()).backendSnapshotTimings.snapshotSamples, [snapshot(3000), snapshot(3001)]);
  assert.equal(reads, 2);
});

test('failed backend at stop stays explicit; quitting starts no diagnostic lookup', async () => {
  let reads = 0;
  const sampler = createPerfSampler({
    app: { getAppMetrics: () => [] },
    getBackendDiagnostics: async () => {
      if (++reads === 1) throw new Error(secret);
      return { schemaVersion: 1, snapshotSamples: [] };
    },
  });
  sampler.start();
  sampler.stop();
  for (let i = 0; i < 2; ++i) {
    const report = await sampler.buildReport();
    assert.deepEqual(report.backendSnapshotTimings, { status: 'unavailable', snapshotSamples: [] });
    assert.ok(!JSON.stringify(report).includes(secret));
  }
  sampler.start();
  sampler.stop({ quitting: true });
  assert.equal(reads, 1);
});

test('desktop IPC trusts only the unlocked main frame and checks again before writing', async () => {
  const handles = new Map(), events = new Map(), frames = [];
  const frame = { url: 'http://127.0.0.1:10392/chat/hidden?account=private' };
  const mainWindow = { webContents: { mainFrame: frame } };
  let finish;
  const choose = new Promise(resolve => { finish = resolve; });
  const context = {
    ipcMain: { handle: (name, fn) => handles.set(name, fn), on: (name, fn) => events.set(name, fn) },
    perfSampler: { recordLongFrame: (...args) => frames.push(args), getStatus: () => 'local state' },
    mainWindow, getDesktopUiUrl: () => 'http://127.0.0.1:10392/', appLock: null, screenLocked: false,
    dialog: { showSaveDialog: () => choose }, writeFileAtomic: () => assert.fail('must not write'), URL, path,
  };
  vm.createContext(context);
  vm.runInContext(section('function isTrustedDesktopFrame(', 'function registerChatNotificationIpc()'), context);
  context.registerDiagnosticsIpc();
  const trusted = { sender: mainWindow.webContents, senderFrame: frame };
  const sub = { sender: mainWindow.webContents, senderFrame: { ...frame } };
  assert.throws(() => handles.get('perf:getStatus')(sub), /已解锁/);
  assert.equal(handles.get('perf:getStatus')(trusted), 'local state');
  assert.throws(() => handles.get('perf:setEnabled')(trusted, 'false'), /布尔值/);
  events.get('perf:recordLongFrame')(sub, 100);
  events.get('perf:recordLongFrame')(trusted, 100);
  assert.deepEqual(frames, [[100, '/chat/hidden']]);
  const exported = handles.get('diagnostics:export')(trusted);
  context.screenLocked = true;
  finish({ filePath: path.resolve('synthetic.zip'), canceled: false });
  await assert.rejects(exported, /已解锁/);
  context.screenLocked = false;
  context.dialog.showSaveDialog = async () => ({ canceled: true });
  for (const channel of ['diagnostics:export', 'perf:exportReport']) {
    assert.deepEqual({ ...await handles.get(channel)(trusted) }, { canceled: true });
  }
});
