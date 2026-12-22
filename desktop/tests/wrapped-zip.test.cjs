const test = require('node:test');
const assert = require('node:assert/strict');
const { once } = require('node:events');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { crc32 } = require('node:zlib');

const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
const section = (start, end) => {
  const from = source.indexOf(start);
  const to = source.indexOf(end, from);
  assert.ok(from >= 0 && to > from, `missing section ${start} -> ${end}`);
  return source.slice(from, to);
};
const zipSource = source.slice(source.indexOf('// --- 零依赖 ZIP'), source.indexOf('// --- 批次登记簿'));
const { buildStoreZipBuffer } = vm.runInNewContext(`${zipSource}; ({ buildStoreZipBuffer })`, { Buffer, crc32 });

test('年报 ZIP 保留中文文件名、原始内容及本地和中央目录的标准 CRC32', () => {
  const entries = [
    { name: '年度总结.txt', data: Buffer.from('123456789'), crc: 0xcbf43926 },
    { name: 'empty.png', data: Buffer.alloc(0), crc: 0 },
  ];
  const zip = buildStoreZipBuffer(entries, new Date(2026, 9, 2, 12, 34, 56));
  let offset = 0;
  for (const entry of entries) {
    assert.equal(zip.readUInt32LE(offset), 0x04034b50);
    assert.equal(zip.readUInt16LE(offset + 6), 0x0800);
    assert.equal(zip.readUInt16LE(offset + 8), 0);
    assert.equal(zip.readUInt32LE(offset + 14), entry.crc);
    const nameLength = zip.readUInt16LE(offset + 26);
    assert.equal(zip.subarray(offset + 30, offset + 30 + nameLength).toString('utf8'), entry.name);
    const dataOffset = offset + 30 + nameLength;
    assert.deepEqual(zip.subarray(dataOffset, dataOffset + entry.data.length), entry.data);
    offset = dataOffset + entry.data.length;
  }
  const directoryOffset = offset;
  for (const entry of entries) {
    assert.equal(zip.readUInt32LE(offset), 0x02014b50);
    assert.equal(zip.readUInt32LE(offset + 16), entry.crc);
    offset += 46 + zip.readUInt16LE(offset + 28);
  }
  assert.equal(zip.readUInt32LE(offset), 0x06054b50);
  assert.equal(zip.readUInt16LE(offset + 10), entries.length);
  assert.equal(zip.readUInt32LE(offset + 16), directoryOffset);
});

test('wrapped capture & batch export IPC handlers use async fs.promises only, handle zip name collisions, and roll back on lock', async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-wrapped-async-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));

  const version = 'a'.repeat(64);
  const scope = { account: 'wxid_async_test', exclusionVersion: version };
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname !== '/api/wrapped/annual/exclusions' || url.searchParams.get('account') !== scope.account) {
      res.writeHead(404).end();
      return;
    }
    res.end(JSON.stringify({ account: scope.account, exclusionVersion: version, excludedCount: 0 }));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());

  let onWriteFileHook = null;
  let onMkdtempHook = null;
  let onReadFileHook = null;
  let onRmHook = null;
  const asyncOps = [];
  const resolveOutputDirCalls = [];
  const asyncOnlyFs = {
    mkdirSync() { throw new Error('sync fs.mkdirSync must not be called in async wrapped IPC handlers'); },
    mkdtempSync() { throw new Error('sync fs.mkdtempSync must not be called in async wrapped IPC handlers'); },
    writeFileSync() { throw new Error('sync fs.writeFileSync must not be called in async wrapped IPC handlers'); },
    readFileSync() { throw new Error('sync fs.readFileSync must not be called in async wrapped IPC handlers'); },
    readdirSync() { throw new Error('sync fs.readdirSync must not be called in async wrapped IPC handlers'); },
    existsSync() { throw new Error('sync fs.existsSync must not be called in async wrapped IPC handlers'); },
    rmSync() { throw new Error('sync fs.rmSync must not be called in async wrapped IPC handlers'); },
    promises: {
      mkdir: (...args) => { asyncOps.push('mkdir'); return fs.promises.mkdir(...args); },
      mkdtemp: async (...args) => {
        asyncOps.push('mkdtemp');
        const created = await fs.promises.mkdtemp(...args);
        await onMkdtempHook?.(created);
        return created;
      },
      writeFile: async (...args) => {
        asyncOps.push('writeFile');
        const result = await fs.promises.writeFile(...args);
        await onWriteFileHook?.(args[0]);
        return result;
      },
      readFile: async (...args) => {
        asyncOps.push('readFile');
        const data = await fs.promises.readFile(...args);
        await onReadFileHook?.(args[0]);
        return data;
      },
      readdir: (...args) => { asyncOps.push('readdir'); return fs.promises.readdir(...args); },
      rm: async (...args) => {
        asyncOps.push('rm');
        if (onRmHook) {
          const override = await onRmHook(...args);
          if (override === 'skip') return;
        }
        return fs.promises.rm(...args);
      },
      unlink: (...args) => { asyncOps.push('unlink'); return fs.promises.unlink(...args); },
    },
  };

  const actions = new Map();
  const revealed = [];
  const ctx = {
    fs: asyncOnlyFs,
    path,
    Buffer,
    URL,
    fetch,
    AbortSignal,
    crypto: require('node:crypto'),
    crc32,
    ipcMain: { handle: (name, handler) => actions.set(name, handler) },
    app: { getPath: () => dir },
    shell: { showItemInFolder: (file) => revealed.push(file) },
    desktopLockEpoch: 0,
    appLock: null,
    screenLocked: false,
    logMain: () => {},
    getBackendPort: () => server.address().port,
    resolveOutputDir: (opts) => {
      resolveOutputDirCalls.push(opts);
      if (opts?.ensureExists) {
        asyncOnlyFs.mkdirSync(dir, { recursive: true });
      }
      return dir;
    },
  };
  vm.runInNewContext(
    section('function sanitizeCaptureName(', 'function isTrustedDesktopFrame(')
    + section('function requireCurrentDesktopAccess(', 'function chatMinutesAccess(')
    + section('  ipcMain.handle("app:captureRegion"', '  ipcMain.handle("app:openExternalUrl"'),
    ctx,
  );

  const sender = {
    isDestroyed: () => false,
    debugger: {
      isAttached: () => true,
      sendCommand: async () => ({ data: Buffer.from('PNG_BYTES').toString('base64') }),
    },
  };
  const invoke = (name, options) => actions.get(`app:${name}`)({ sender }, { width: 16, height: 16, ...options });

  // 1. Single-page capture writes asynchronously & reveals file; same-second repeat increments suffix instead of EEXIST
  const [singleA, singleB] = await Promise.all([
    invoke('captureRegion', { ...scope, name: 'cover' }),
    invoke('captureRegion', { ...scope, name: 'cover' }),
  ]);
  assert.equal(singleA.ok, true);
  assert.equal(singleB.ok, true);
  assert.notEqual(singleA.path, singleB.path);
  assert.ok(fs.existsSync(singleA.path) && fs.existsSync(singleB.path));
  assert.deepEqual(fs.readFileSync(singleA.path), Buffer.from('PNG_BYTES'));
  assert.ok(revealed.includes(singleA.path) && revealed.includes(singleB.path));

  // 2. Full batch begin -> capture x2 -> finish builds valid ZIP asynchronously and cleans temp dir
  const begin1 = await invoke('wrappedBatchBegin', { ...scope, label: '2026' });
  assert.equal(begin1.ok, true);
  assert.equal((await invoke('wrappedBatchCapture', { batchId: begin1.batchId, index: 1, name: '第二页' })).ok, true);
  assert.equal((await invoke('wrappedBatchCapture', { batchId: begin1.batchId, index: 0, name: '封面' })).ok, true);
  const finish1 = await invoke('wrappedBatchFinish', { batchId: begin1.batchId, zipName: '年度报告' });
  assert.equal(finish1.ok, true);
  assert.equal(finish1.count, 2);
  assert.ok(finish1.path.endsWith('年度报告.zip'));
  assert.ok(fs.existsSync(finish1.path));

  // 3. Second batch with identical zipName atomically increments to 年度报告_2.zip without overwriting
  const begin2 = await invoke('wrappedBatchBegin', { ...scope, label: '2026-2' });
  assert.equal((await invoke('wrappedBatchCapture', { batchId: begin2.batchId, index: 0, name: '封面' })).ok, true);
  const finish2 = await invoke('wrappedBatchFinish', { batchId: begin2.batchId, zipName: '年度报告' });
  assert.equal(finish2.ok, true);
  assert.ok(finish2.path.endsWith('年度报告_2.zip'));
  assert.ok(fs.existsSync(finish1.path) && fs.existsSync(finish2.path));

  // 4. wrappedBatchAbort removes temp dir asynchronously
  const beginAbort = await invoke('wrappedBatchBegin', { ...scope, label: 'abort-me' });
  assert.equal((await invoke('wrappedBatchCapture', { batchId: beginAbort.batchId, index: 0, name: '页' })).ok, true);
  assert.equal((await invoke('wrappedBatchAbort', { batchId: beginAbort.batchId })).ok, true);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.startsWith('xwechat-wrapped-')), []);

  // 5. Lock occurring mid-async-write in captureRegion rolls back written PNG and skips reveal
  const revealedBeforeLock = revealed.length;
  let writtenBeforeRollback = null;
  onWriteFileHook = (targetPath) => {
    writtenBeforeRollback = targetPath;
    ctx.desktopLockEpoch += 1;
  };
  const lockedCapture = await invoke('captureRegion', { ...scope, name: 'locked' });
  onWriteFileHook = null;
  assert.equal(lockedCapture.ok, false);
  assert.match(lockedCapture.error, /应用已锁定/);
  assert.ok(writtenBeforeRollback);
  assert.equal(fs.existsSync(writtenBeforeRollback), false);
  assert.equal(revealed.length, revealedBeforeLock);

  // 6. Lock occurring mid-async-mkdtemp in wrappedBatchBegin cleans up created temp directory
  let createdTempDir = null;
  onMkdtempHook = (tempDir) => {
    createdTempDir = tempDir;
    ctx.desktopLockEpoch += 1;
  };
  const lockedBegin = await invoke('wrappedBatchBegin', { ...scope, label: 'locked-begin' });
  onMkdtempHook = null;
  assert.equal(lockedBegin.ok, false);
  assert.match(lockedBegin.error, /应用已锁定/);
  assert.ok(createdTempDir);
  assert.equal(fs.existsSync(createdTempDir), false);

  // 7. Concurrent duplicate wrappedBatchFinish + mid-finish wrappedBatchCapture are rejected without corrupting or duplicating the ZIP
  const beginDup = await invoke('wrappedBatchBegin', { ...scope, label: 'dup-finish' });
  assert.equal(beginDup.ok, true);
  assert.equal((await invoke('wrappedBatchCapture', { batchId: beginDup.batchId, index: 0, name: '页1' })).ok, true);
  const revealedBeforeDup = revealed.length;
  let dupFinish2Promise = null;
  let midFinishCapturePromise = null;
  onReadFileHook = async () => {
    if (!dupFinish2Promise) {
      dupFinish2Promise = invoke('wrappedBatchFinish', { batchId: beginDup.batchId, zipName: '防重包' });
      midFinishCapturePromise = invoke('wrappedBatchCapture', { batchId: beginDup.batchId, index: 1, name: '迟到页' });
    }
  };
  const dupFinish1 = await invoke('wrappedBatchFinish', { batchId: beginDup.batchId, zipName: '防重包' });
  onReadFileHook = null;
  const dupFinish2 = await dupFinish2Promise;
  const midFinishCapture = await midFinishCapturePromise;
  assert.equal(dupFinish1.ok, true);
  assert.ok(dupFinish1.path.endsWith('防重包.zip'));
  assert.equal(dupFinish2.ok, false);
  assert.match(dupFinish2.error, /不存在或已结束/);
  assert.equal(midFinishCapture.ok, false);
  assert.equal(revealed.length, revealedBeforeDup + 1);
  assert.equal(fs.existsSync(path.join(dir, '年度总结', '防重包_2.zip')), false);

  // 8. Abort arriving mid-readFile (even when abort's rm hits Windows EBUSY) aborts finish cleanly and retries temp dir cleanup in finally
  const beginRaceAbort = await invoke('wrappedBatchBegin', { ...scope, label: 'race-abort' });
  assert.equal(beginRaceAbort.ok, true);
  assert.equal((await invoke('wrappedBatchCapture', { batchId: beginRaceAbort.batchId, index: 0, name: '页1' })).ok, true);
  const revealedBeforeAbort = revealed.length;
  let simulatedBusyOnce = false;
  onRmHook = async () => {
    if (!simulatedBusyOnce) {
      simulatedBusyOnce = true;
      const err = new Error('EBUSY: resource busy');
      err.code = 'EBUSY';
      throw err;
    }
  };
  onReadFileHook = async () => {
    onReadFileHook = null;
    await invoke('wrappedBatchAbort', { batchId: beginRaceAbort.batchId });
  };
  const abortedFinish = await invoke('wrappedBatchFinish', { batchId: beginRaceAbort.batchId, zipName: '不应落盘' });
  onRmHook = null;
  onReadFileHook = null;
  assert.equal(abortedFinish.ok, false);
  assert.match(abortedFinish.error, /已取消/);
  assert.equal(fs.existsSync(path.join(dir, '年度总结', '不应落盘.zip')), false);
  assert.equal(revealed.length, revealedBeforeAbort);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.startsWith('xwechat-wrapped-')), []);

  // 9. Abort arriving mid-writeFile in wrappedBatchCapture (with EBUSY on abort's rm) still cleans up batch.dir
  const beginCapAbort = await invoke('wrappedBatchBegin', { ...scope, label: 'cap-abort' });
  assert.equal(beginCapAbort.ok, true);
  let busyCapOnce = false;
  onRmHook = async () => {
    if (!busyCapOnce) {
      busyCapOnce = true;
      const err = new Error('EBUSY: resource busy');
      err.code = 'EBUSY';
      throw err;
    }
  };
  onWriteFileHook = async () => {
    onWriteFileHook = null;
    await invoke('wrappedBatchAbort', { batchId: beginCapAbort.batchId });
  };
  const abortedCapture = await invoke('wrappedBatchCapture', { batchId: beginCapAbort.batchId, index: 0, name: '竞态页' });
  onRmHook = null;
  onWriteFileHook = null;
  assert.equal(abortedCapture.ok, false);
  assert.match(abortedCapture.error, /已取消/);
  assert.deepEqual(fs.readdirSync(dir).filter((name) => name.startsWith('xwechat-wrapped-')), []);

  // Every resolveOutputDir call in async wrapped handlers must pass ensureExists: false (zero fs.mkdirSync!)
  assert.ok(resolveOutputDirCalls.length >= 2);
  assert.ok(resolveOutputDirCalls.every((opts) => opts && opts.ensureExists === false));

  assert.ok(asyncOps.includes('mkdir'));
  assert.ok(asyncOps.includes('mkdtemp'));
  assert.ok(asyncOps.includes('writeFile'));
  assert.ok(asyncOps.includes('readdir'));
  assert.ok(asyncOps.includes('readFile'));
  assert.ok(asyncOps.includes('rm'));
  assert.ok(asyncOps.includes('unlink'));
});
