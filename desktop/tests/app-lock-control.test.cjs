const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const crypto = require('node:crypto');
const { AppLockError, assertUnsealedOutputDirectory, createAppLockManager } = require('../src/app-lock.cjs');

const CONTROL = '8'.repeat(64);
const HEADER = 'X-XWechat-App-Lock-Request';
const RECEIPT = 'X-XWechat-App-Lock-Receipt';
const response = body => ({ body });
const DISABLED = { enabled: false, locked: false, corrupt: false, key_id: '' };
const PASSWORD = 'test-only-password';
const RECOVERY = { recoveryQuestion: '测试密保问题？', recoveryAnswer: 'synthetic-recovery-answer' };

function useTestKey(role, secret = CONTROL) {
  return crypto.createHmac('sha256', Buffer.from(secret, 'hex')).update('xwechat-app-lock-transport:v1:' + role).digest();
}

function testReceipt(packet, body, secret = CONTROL) {
  const text = JSON.stringify(body);
  const signature = crypto.createHmac('sha256', useTestKey('receipt', secret)).update(packet + '\n200\n' + text).digest('hex');
  return new Response(text, { headers: { [RECEIPT]: signature, 'Content-Length': String(Buffer.byteLength(text)) } });
}

function fixture(t, overrides) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-synthetic-lock-'));
  const file = path.join(root, 'lock.json');
  const pending = `${file}.migration.json`;
  let manager;
  t.after(() => {
    manager?.dispose();
    fs.rmSync(file, { force: true });
    fs.rmSync(pending, { force: true });
    fs.rmdirSync(root);
  });
  const { fetchImpl, ...settings } = overrides;
  const externalSecret = settings.getBackendControl || (() => CONTROL);
  let generation = 0;
  let confirmingFixture = null;
  const getBackendControl = () => generation === 0 ? externalSecret() :
    crypto.createHash('sha256').update(`${externalSecret()}:${generation}`).digest('hex');
  return { file, pending, rotate: () => generation++, async enableAndResume(password, recovery = RECOVERY) {
    confirmingFixture = await manager.enable({ password, ...recovery });
    generation++;
    manager.reloadFromDisk();
    try {
      await manager.confirmBackendStartup();
      return await manager.unlock({ password });
    } finally {
      confirmingFixture = null;
    }
  }, start: () => (manager = createAppLockManager({ vaultFilePath: file, kdfIterations: 1000,
    minKdfIterations: 1000, getOutputDir: () => root, ...settings, getBackendControl,
    runOfflineMigration: async body => {
      try {
        await fetchImpl('http://127.0.0.1:10392/api/app-lock/vault/migrate', { headers: {}, method: 'POST', body: JSON.stringify(body) });
      } catch (error) {
        if (error instanceof assert.AssertionError) throw error;
        throw new AppLockError('APP_LOCK_MAINTENANCE_BAD_RECEIPT', 'fixture maintenance reply lost');
      }
    },
    ...(fetchImpl && { fetchImpl: async (url, options) => {
      const packet = options.headers[HEADER];
      assert.deepEqual(Object.keys(options.headers), [HEADER]);
      assert.equal(options.body, undefined);
      const [version, counter, sealed] = packet.split('.');
      assert.equal(version, 'v1');
      const data = Buffer.from(sealed, 'base64url');
      const secret = getBackendControl();
      const cipher = crypto.createDecipheriv('aes-256-gcm', useTestKey('request', secret), data.subarray(0, 12));
      cipher.setAAD(Buffer.from([options.method, new URL(url).pathname, counter].join('\n')));
      cipher.setAuthTag(data.subarray(-16));
      const plaintext = Buffer.concat([cipher.update(data.subarray(12, -16)), cipher.final()]).toString();
      assert.ok(!packet.includes(CONTROL));
      let result;
      if (confirmingFixture) {
        const locked = url.endsWith('/status');
        const status = { enabled: true, locked, corrupt: false, key_id: confirmingFixture.keyId };
        result = response(locked ? status : { ok: true, status });
      } else {
        result = await fetchImpl(url, { ...options, body: plaintext || undefined });
      }
      return result instanceof Response ? result : testReceipt(packet, result.body, secret);
    } })
  })) };
}

test('shutdown requires a signed, explicit acceptance rather than a session status', async t => {
  let receipt = { ok: true, accepted: false, status: DISABLED };
  const manager = fixture(t, { fetchImpl: async (url, options) => {
    assert.equal(new URL(url).pathname, '/api/app-lock/session/shutdown');
    assert.equal(options.method, 'POST');
    return response(receipt);
  } }).start();
  await assert.rejects(manager.requestBackendShutdown(), /未确认退出请求/);
  receipt = { ok: true, accepted: true };
  assert.deepEqual(await manager.requestBackendShutdown(), receipt);
});

test('vault control only sends credentials to loopback and requires a confirmed response', async t => {
  const blocked = fixture(t, { getBackendOrigin: () => 'http://example.invalid', fetchImpl: () => assert.fail('network request') });
  await assert.rejects(blocked.start().confirmBackendStartup(), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
  assert.equal(fs.existsSync(blocked.file), false);

  const wrongReceipt = fixture(t, { fetchImpl: async () => response({ enabled: true, locked: true, corrupt: false, key_id: 'wrong-key-id' }) });
  await assert.rejects(wrongReceipt.start().confirmBackendStartup(), { code: 'APP_LOCK_VAULT_MISMATCH' });
  assert.equal(fs.existsSync(wrongReceipt.file), false);
});

test('authenticated backend confirmation distinguishes lock and unlock without putting credentials in URLs', async t => {
  const called = [];
  let keyId;
  const f = fixture(t, { fetchImpl: async (url, options) => {
    assert.equal(new URL(url).hostname, '127.0.0.1');
    assert.equal(new URL(url).search, '');
    if (!url.endsWith('/migrate')) assert.equal(options.redirect, 'error');
    assert.equal(options.headers['X-XWechat-App-Lock-Control'], undefined);
    called.push(new URL(url).pathname);
    const body = JSON.parse(options.body);
    if (body.new_key_id) keyId = body.new_key_id;
    if (body.key_b64) assert.ok(!options.headers[HEADER].includes(body.key_b64));
    return response({ ok: true, status: { enabled: true, corrupt: false, locked: url.endsWith('/session/lock'), key_id: keyId } });
  } });
  const manager = f.start();
  assert.equal((await f.enableAndResume('test-only-password')).locked, false);
  assert.equal((await manager.lock()).locked, true);
  await assert.rejects(manager.unlock({ password: 'bad-guess' }), { code: 'APP_LOCK_INVALID_PASSWORD' });
  assert.equal((await manager.unlock({ password: 'test-only-password' })).backendSynced, true);
  assert.deepEqual(called, ['/api/app-lock/vault/migrate', '/api/app-lock/session/lock', '/api/app-lock/session/unlock']);
  assert.ok(!fs.readFileSync(f.file, 'utf8').includes('test-only-password'));
  assert.ok(!fs.readFileSync(f.file, 'utf8').includes(CONTROL));
});

test('a lock policy keeps the previous file and global shortcut on validation, conflict or write failure', async t => {
  const active = new Map();
  const seenCallbacks = new Map();
  const registrations = [];
  let failure = false;
  let keyId;
  let requests = 0;
  const f = fixture(t, {
    powerMonitor: { getSystemIdleTime: () => 0 },
    getReservedAccelerators: () => ['Control+K', 'Meta+K', 'Control+Shift+J'],
    globalShortcut: {
      register(key, callback) {
        registrations.push(key);
        if (key === 'Ctrl+Shift+X') return false;
        active.set(key, callback);
        seenCallbacks.set(key, callback);
        return true;
      },
      unregister(key) { assert.equal(active.delete(key), true); },
    },
    writeFileImpl(file, payload) {
      if (failure) throw new Error('fixture disk error');
      fs.writeFileSync(file, payload);
    },
    fetchImpl: async (url, options) => {
      requests++;
      keyId = JSON.parse(options.body).new_key_id || keyId;
      return response({ ok: true, status: { enabled: true, locked: true, corrupt: false, key_id: keyId } });
    },
  });
  const manager = f.start();
  await assert.rejects(manager.updatePolicy({ lockHotkey: 'Ctrl+Shift+L' }), { code: 'APP_LOCK_NOT_ENABLED' });
  await f.enableAndResume(PASSWORD);
  await manager.updatePolicy({ lockHotkey: 'Ctrl+Shift+L', idleTimeoutMinutes: 5, lockOnMinimizeToTray: true });
  const initial = fs.readFileSync(f.file, 'utf8');
  assert.deepEqual([...active.keys()], ['Ctrl+Shift+L']);
  for (const lockHotkey of ['Ctrl++L', 'Ctrl+Control+L', 'F4', null, undefined, 'Ctrl+unknown', 'Ctrl+L+']) {
    await assert.rejects(manager.updatePolicy({ lockHotkey }), { code: 'APP_LOCK_INVALID_POLICY' });
  }
  for (const lockHotkey of ['Ctrl+K', 'Super+K', 'Shift+Ctrl+J', 'Ctrl+Shift+X']) {
    await assert.rejects(manager.updatePolicy({ lockHotkey }), { code: 'APP_LOCK_HOTKEY_CONFLICT' });
  }
  await assert.rejects(manager.updatePolicy({ lockOnStartup: false }), { code: 'APP_LOCK_INVALID_POLICY' });
  await assert.rejects(manager.updatePolicy({ idleTimeoutMinutes: 4 }), { code: 'APP_LOCK_INVALID_POLICY' });
  failure = true;
  await assert.rejects(manager.updatePolicy({ lockHotkey: 'Ctrl+Shift+M' }), /fixture disk error/);
  await assert.rejects(manager.updatePolicy({ lockHotkey: '' }), /fixture disk error/);
  assert.equal(fs.readFileSync(f.file, 'utf8'), initial);
  assert.equal(manager.getState().policy.lockHotkey, 'Ctrl+Shift+L');
  seenCallbacks.get('Ctrl+Shift+M')();
  assert.equal(manager.isLocked(), false, 'rejected candidate callback is inert');
  assert.deepEqual([...active.keys()], ['Ctrl+Shift+L']);
  assert.deepEqual(registrations, ['Ctrl+Shift+L', 'Ctrl+Shift+X', 'Ctrl+Shift+M']);
  assert.equal(requests, 1, 'saving policy never calls credential maintenance or regular HTTP control');
  failure = false;
  await manager.updatePolicy({ lockHotkey: 'Shift+Control+L' });
  assert.equal(registrations.length, 3, 'same physical shortcut is not registered again');
  await manager.updatePolicy({ lockHotkey: 'Ctrl+Shift+M' });
  assert.deepEqual([...active.keys()], ['Ctrl+Shift+M']);
  seenCallbacks.get('Ctrl+Shift+L')();
  assert.equal(manager.isLocked(), false, 'a queued callback from the retired key is inert');
  await manager.updatePolicy({ lockHotkey: '' });
  assert.deepEqual([...active.keys()], []);
  assert.equal(requests, 1);
});

test('failed popout title masking is reported without disclosing it or skipping capture protection', async t => {
  const diagnostics = [];
  const win = {
    title: 'private chat', getTitle() { return this.title; },
    setTitle(title) { this.title = title; },
    setContentProtection(value) { this.protected = value; },
  };
  const broken = { ...win, setTitle() { throw new Error(this.title); } };
  let keyId;
  const f = fixture(t, {
    getPopoutWindows: () => [broken, win], log: line => diagnostics.push(line),
    fetchImpl: async (url, options) => {
      if (url.endsWith('/migrate')) keyId = JSON.parse(options.body).new_key_id;
      return response({ ok: true, status: { enabled: true, locked: !url.endsWith('/session/unlock'), corrupt: false, key_id: keyId } });
    },
  });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  diagnostics.length = 0;
  await manager.lock();
  assert.equal(broken.protected, true);
  assert.equal(win.protected, true);
  assert.match(win.title, /已锁定/);
  assert.match(diagnostics.join(' '), /title/);
  assert.doesNotMatch(diagnostics.join(' '), /private chat/);
  await manager.unlock({ password: PASSWORD });
  assert.equal(win.title, 'private chat');
  assert.equal(win.protected, false);
  assert.equal(broken.protected, false);
});

test('system idle and successful tray concealment lock independently; legacy startup false cannot skip unlock', async t => {
  let seconds = 0;
  let keyId;
  let lockRequests = 0;
  const diagnostics = [];
  const f = fixture(t, {
    powerMonitor: { getSystemIdleTime: () => seconds },
    log: line => diagnostics.push(line),
    fetchImpl: async (url, options) => {
      if (url.endsWith('/migrate')) keyId = JSON.parse(options.body).new_key_id;
      if (url.endsWith('/session/lock')) lockRequests++;
      const status = { enabled: true, locked: !url.endsWith('/session/unlock'), corrupt: false, key_id: keyId };
      return response(url.endsWith('/status') ? status : { ok: true, status });
    },
  });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  for (const idleTimeoutMinutes of [5, 15, 30]) {
    const before = lockRequests;
    await manager.updatePolicy({ idleTimeoutMinutes, lockOnMinimizeToTray: false });
    assert.equal(await manager.handleMinimizeToTray(), false);
    seconds = idleTimeoutMinutes * 60 - 1;
    manager.checkIdleTick();
    assert.equal(manager.isLocked(), false);
    seconds++;
    manager.checkIdleTick();
    manager.checkIdleTick();
    assert.equal(manager.getState().lockReason, 'idle');
    await assert.rejects(manager.updatePolicy({ idleTimeoutMinutes: 0 }), { code: 'APP_LOCK_LOCKED' });
    await manager.unlock({ password: PASSWORD });
    assert.equal(lockRequests, before + 1);
  }
  await manager.updatePolicy({ idleTimeoutMinutes: 0, lockOnMinimizeToTray: true });
  manager.checkIdleTick();
  assert.equal(manager.isLocked(), false);
  assert.equal(await manager.handleMinimizeToTray(), true);
  assert.equal(manager.getState().lockReason, 'minimize_to_tray');
  assert.equal(lockRequests, 4);
  const legacy = JSON.parse(fs.readFileSync(f.file));
  legacy.policy.lockOnStartup = false;
  for (const [hotkey, error] of [['unknown+L', /修饰键无效/], ['Control++L', /格式无效/]]) {
    legacy.policy.lockHotkey = hotkey;
    fs.writeFileSync(f.file, JSON.stringify(legacy));
    f.rotate();
    manager.reloadFromDisk();
    assert.equal((await manager.confirmBackendStartup()).locked, true);
    const unlocked = await manager.unlock({ password: PASSWORD });
    assert.equal(unlocked.locked, false, 'legacy malformed shortcut must not strand the encrypted vault');
    assert.match(unlocked.hotkeyError, error);
  }
  assert.equal((await manager.updatePolicy({ lockHotkey: '' })).hotkeyError, '');
  seconds = NaN;
  await manager.updatePolicy({ idleTimeoutMinutes: 5 });
  manager.checkIdleTick();
  assert.equal(manager.getState().lockReason, 'idle_monitor_error');
  assert.ok(diagnostics.some(line => line.includes('cannot read system idle time')));
  await manager.unlock({ password: PASSWORD });
  assert.equal(lockRequests, 5);
});

for (const attack of ['unsigned', 'wrong child', 'body changed', 'replay']) {
  test(`startup refuses ${attack} successful-looking status without approving`, async t => {
    let previous;
    let approved = 0;
    const f = fixture(t, { fetchImpl: async (url, options) => {
      const packet = options.headers[HEADER];
      if (url.endsWith('/startup/approve')) {
        approved++;
        return response({ ok: true, status: DISABLED });
      }
      if (attack === 'wrong child') return testReceipt(packet, DISABLED, '5'.repeat(64));
      if (attack === 'unsigned') return Response.json(DISABLED);
      if (attack === 'body changed') {
        const genuine = testReceipt(packet, DISABLED);
        return new Response(JSON.stringify(DISABLED).replace('enabled', 'unknown'), { headers: genuine.headers });
      }
      if (previous) return previous;
      previous = testReceipt(packet, DISABLED);
      return previous.clone();
    } });
    const manager = f.start();
    if (attack === 'replay') assert.equal((await manager.confirmBackendStartup()).backendSynced, true);
    await assert.rejects(manager.confirmBackendStartup(), { code: 'APP_LOCK_BACKEND_UNVERIFIED' });
    assert.equal(approved, attack === 'replay' ? 1 : 0);
  });
}

test('a damaged existing desktop vault is locked rather than treated as absent', t => {
  const f = fixture(t, {});
  fs.writeFileSync(f.file, '{broken');
  const manager = f.start();
  assert.equal(manager.isLocked(), true);
  assert.equal(manager.isCorrupt(), true);
  assert.equal(manager.getState().backendSynced, false);
});

test('an output move is refused before reading or moving vault state or rollback artifacts', t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-synthetic-move-'));
  t.after(() => {
    fs.unlinkSync(path.join(dir, '.app_lock_migration.journal.json'));
    fs.rmdirSync(dir);
  });
  assert.doesNotThrow(() => assertUnsealedOutputDirectory(dir));
  fs.writeFileSync(path.join(dir, '.app_lock_migration.journal.json'), '{partial');
  assert.throws(() => assertUnsealedOutputDirectory(dir), { code: 'APP_LOCK_OUTPUT_MOVE_BLOCKED' });
});

test('startup only approves a matched unsealed backend; a fresh sealed backend needs a new password', async t => {
  const called = [];
  let status = DISABLED;
  const f = fixture(t, { fetchImpl: async (url, options) => {
    const endpoint = new URL(url).pathname;
    called.push([endpoint, options.method]);
    if (endpoint.endsWith('/status')) return response(status);
    if (endpoint.endsWith('/startup/approve')) return response({ ok: true, status });
    if (endpoint.endsWith('/vault/migrate')) status = { ...DISABLED, enabled: true, key_id: JSON.parse(options.body).new_key_id };
    if (endpoint.endsWith('/session/lock')) {
      assert.deepEqual(JSON.parse(options.body), {});
      status = { ...status, locked: true };
    }
    if (endpoint.endsWith('/session/unlock')) {
      assert.equal(JSON.parse(options.body).key_id, status.key_id);
      status = { ...status, locked: false };
    }
    return response({ ok: true, status });
  } });
  const manager = f.start();
  assert.equal((await manager.confirmBackendStartup()).backendSynced, true);
  assert.deepEqual(called.splice(0), [['/api/app-lock/status', 'GET'], ['/api/app-lock/startup/approve', 'POST']]);
  await f.enableAndResume(PASSWORD);
  manager.backendDisconnected();
  assert.equal((await manager.confirmBackendStartup()).backendSynced, true);
  assert.equal(manager.isLocked(), true);
  assert.deepEqual(called.splice(0), [
    ['/api/app-lock/vault/migrate', 'POST'], ['/api/app-lock/status', 'GET'], ['/api/app-lock/session/lock', 'POST'],
  ]);
  await assert.rejects(manager.unlock({ password: 'not-the-password' }), { code: 'APP_LOCK_INVALID_PASSWORD' });
  assert.deepEqual(called, []);
  assert.equal((await manager.unlock({ password: PASSWORD })).locked, false);
  assert.deepEqual(called.splice(0), [['/api/app-lock/session/unlock', 'POST']]);
  await manager.lock();
  called.length = 0;
  for (const mismatch of [DISABLED, { ...status, key_id: 'different' }, { ...status, corrupt: true }]) {
    const previous = status;
    status = mismatch;
    await assert.rejects(manager.confirmBackendStartup(), { code: 'APP_LOCK_VAULT_MISMATCH' });
    assert.equal(manager.isLocked(), true);
    assert.deepEqual(called.splice(0), [['/api/app-lock/status', 'GET']]);
    status = previous;
  }
});

test('cold startup with only a backend vault never sends credentials or approval', async t => {
  const f = fixture(t, { fetchImpl: async (url, options) => {
    assert.ok(url.endsWith('/status'));
    assert.equal(options.body, undefined);
    return response({ enabled: true, locked: true, corrupt: false, key_id: 'backend-only' });
  } });
  await assert.rejects(f.start().confirmBackendStartup(), { code: 'APP_LOCK_VAULT_MISMATCH' });
});

test('a fresh backend resolves its authenticated journal before ordinary startup approval', async t => {
  const calls = [];
  const f = fixture(t, { fetchImpl: async (url, options) => {
    const endpoint = new URL(url).pathname;
    calls.push(endpoint);
    assert.equal(options.body, undefined);
    if (endpoint.endsWith('/status')) {
      return response({ enabled: true, locked: true, corrupt: true, key_id: '', migration_incomplete: true });
    }
    if (endpoint.endsWith('/vault/recover')) return response({ ok: true, recovery: 'rolled_back', status: DISABLED });
    assert.ok(endpoint.endsWith('/startup/approve'));
    return response({ ok: true, status: DISABLED });
  } });
  assert.equal((await f.start().confirmBackendStartup()).backendSynced, true);
  assert.deepEqual(calls, ['/api/app-lock/status', '/api/app-lock/vault/recover', '/api/app-lock/startup/approve']);
});

test('retained or unconfirmed memory blocks disable before shutdown and keeps the same unlocked session', async t => {
  let keyId, memory;
  const f = fixture(t, { fetchImpl: async (url, options) => {
    if (url.endsWith('/migrate')) {
      const input = JSON.parse(options.body);
      assert.equal(input.mode, 'seal');
      keyId = input.new_key_id;
      return response({ ok: true });
    }
    assert.ok(url.endsWith('/status'));
    return response({ ...DISABLED, enabled: true, key_id: keyId, memory_retained: memory });
  } });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  for (const value of [true, undefined, 0]) {
    memory = value;
    await assert.rejects(manager.disable({ password: PASSWORD }), {
      code: value === true ? 'APP_LOCK_MEMORY_RETAINED' : 'APP_LOCK_BACKEND_ERROR',
    });
    assert.equal(manager.isLocked(), false);
    assert.equal(fs.existsSync(f.pending), false);
  }
});

for (const mode of ['seal', 'rekey', 'unseal']) {
  for (const committed of [false, true]) {
    test(`a lost ${mode} reply selects only the ${committed ? 'committed' : 'previous'} state on a new process`, async t => {
      let secret = CONTROL;
      let backendId = '';
      let drop = false;
      let fresh = false;
      const quarantined = [];
      let marker;
      const f = fixture(t, {
        getBackendControl: () => secret,
        onBackendSessionUnknown: err => quarantined.push(err.code),
        fetchImpl: async (url, options) => {
          const action = url.split('/').at(-1);
          if (action === 'migrate') {
            const body = JSON.parse(options.body);
            const disk = fs.readFileSync(f.pending, 'utf8');
            if (body.current_key_b64) assert.ok(!disk.includes(body.current_key_b64));
            if (body.new_key_b64) assert.ok(!disk.includes(body.new_key_b64));
            if (drop) marker = JSON.parse(disk);
            if (!drop || committed) backendId = body.new_key_id ?? '';
            if (drop) throw new Error('fixture reply lost');
          }
          const status = { ...DISABLED, enabled: Boolean(backendId), key_id: backendId, memory_retained: false,
            locked: Boolean(backendId) && action === 'status' && fresh };
          if (action === 'status') return response(status);
          if (action === 'unlock') assert.equal(JSON.parse(options.body).key_id, backendId);
          return response({ ok: true, status });
        },
      });
      let manager = f.start();
      if (mode !== 'seal') await f.enableAndResume(PASSWORD);
      const legacy = { enabled: true, wrappedDek: { backend: 'dpapi', ciphertextB64: 'b3BhcXVlIGZpeHR1cmU=' } };
      if (mode === 'rekey') {
        const original = JSON.parse(fs.readFileSync(f.file, 'utf8'));
        assert.equal(Object.hasOwn(original, 'hello'), false);
        fs.writeFileSync(f.file, JSON.stringify({ ...original, hello: legacy }));
        f.rotate();
        fresh = true;
        manager.reloadFromDisk();
        assert.equal((await manager.confirmBackendStartup()).locked, true);
        assert.equal((await manager.unlock({ password: PASSWORD })).locked, false);
        assert.deepEqual(JSON.parse(fs.readFileSync(f.file, 'utf8')).hello, legacy);
      }
      drop = true;
      const operation = mode === 'seal' ? manager.enable({ password: PASSWORD, ...RECOVERY }) :
        mode === 'rekey' ? manager.changePassword({ currentPassword: PASSWORD, newPassword: 'replacement-test-password', ...RECOVERY }) :
          manager.disable({ password: PASSWORD });
      await assert.rejects(operation, { code: 'APP_LOCK_MAINTENANCE_BAD_RECEIPT' });
      assert.deepEqual(quarantined, []);
      assert.equal(manager.isLocked(), true);
      assert.ok(fs.existsSync(f.pending));
      if (mode === 'rekey') {
        assert.notEqual(marker.previous.keyId, marker.next.keyId);
        assert.deepEqual(marker.previous.hello, legacy);
        assert.equal(Object.hasOwn(marker.next, 'hello'), false);
        assert.deepEqual(marker.next.policy, marker.previous.policy);
      }
      await assert.rejects(manager.confirmBackendStartup(), { code: 'APP_LOCK_MIGRATION_NEEDS_RESTART' });
      manager.dispose();

      secret = '9'.repeat(64);
      fresh = true;
      manager = f.start();
      assert.equal(manager.isLocked(), true);
      const result = await manager.confirmBackendStartup();
      assert.equal(result.keyId, backendId);
      assert.equal(result.locked, Boolean(backendId));
      assert.equal(fs.existsSync(f.pending), false);
      assert.equal(fs.existsSync(f.file), Boolean(backendId));
      assert.equal((committed ? marker.next : marker.previous)?.keyId ?? '', backendId);
      if (backendId) {
        if (mode === 'rekey') {
          assert.deepEqual(JSON.parse(fs.readFileSync(f.file, 'utf8')).hello,
            committed ? undefined : legacy);
          await assert.rejects(manager.unlock({ password: committed ? PASSWORD : 'replacement-test-password' }),
            { code: 'APP_LOCK_INVALID_PASSWORD' });
        }
        const password = committed && mode === 'rekey' ? 'replacement-test-password' : PASSWORD;
        assert.equal((await manager.unlock({ password })).locked, false);
      }
    });
  }
}

test('a durable vault promotion followed by marker cleanup failure is safe to retry', async t => {
  let secret = CONTROL;
  let keyId;
  let allowCleanup = false;
  const f = fixture(t, {
    getBackendControl: () => secret,
    unlinkFileImpl(file) {
      if (!allowCleanup && file.endsWith('.migration.json')) throw new Error('fixture cleanup stopped');
      fs.rmSync(file, { force: true });
    },
    fetchImpl: async (url, options) => {
      if (options.body) keyId = JSON.parse(options.body).new_key_id;
      const status = { ...DISABLED, enabled: true, key_id: keyId, locked: url.endsWith('/status') };
      return response(url.endsWith('/status') ? status : { ok: true, status });
    },
  });
  const old = f.start();
  await old.enable({ password: PASSWORD, ...RECOVERY });
  secret = '9'.repeat(64);
  old.reloadFromDisk();
  await assert.rejects(old.confirmBackendStartup(), /cleanup stopped/);
  assert.ok(fs.existsSync(f.file) && fs.existsSync(f.pending));
  assert.equal(old.isLocked(), true);
  old.dispose();
  secret = '6'.repeat(64);
  allowCleanup = true;
  const recovered = await f.start().confirmBackendStartup();
  assert.equal(recovered.keyId, keyId);
  assert.equal(recovered.locked, true);
  assert.equal(fs.existsSync(f.pending), false);
});

test('an authenticated but unrelated key ID leaves the pending wrapper unchanged', async t => {
  let secret = CONTROL;
  const f = fixture(t, {
    getBackendControl: () => secret,
    fetchImpl: async (url) => {
      if (url.endsWith('/migrate')) throw Error('fixture lost receipt');
      assert.ok(url.endsWith('/status'));
      return response({ enabled: true, locked: true, corrupt: false, key_id: 'unrelated-id' });
    },
  });
  const old = f.start();
  await assert.rejects(old.enable({ password: PASSWORD, ...RECOVERY }), { code: 'APP_LOCK_MAINTENANCE_BAD_RECEIPT' });
  old.dispose();
  const staged = fs.readFileSync(f.pending);
  secret = '6'.repeat(64);
  await assert.rejects(f.start().confirmBackendStartup(), { code: 'APP_LOCK_VAULT_MISMATCH' });
  assert.deepEqual(fs.readFileSync(f.pending), staged);
  assert.equal(fs.existsSync(f.file), false);
});

test('a worker receipt does not approve or promote a mismatching fresh backend', async t => {
  const calls = [];
  const f = fixture(t, { fetchImpl: async url => {
    calls.push(new URL(url).pathname);
    return response(DISABLED);
  } });
  const manager = f.start();
  const expected = await manager.enable({ password: PASSWORD, ...RECOVERY });
  assert.equal(manager.isLocked(), true);
  assert.equal(fs.existsSync(f.file), false);
  f.rotate();
  manager.reloadFromDisk();
  await assert.rejects(manager.confirmBackendStartup({ expected }), { code: 'APP_LOCK_MIGRATION_OUTCOME_MISMATCH' });
  assert.equal(fs.existsSync(f.pending), true);
  assert.deepEqual(calls, ['/api/app-lock/vault/migrate', '/api/app-lock/status']);
});

test('expired settings authorization after password derivation cannot write the migration marker', async t => {
  const f = fixture(t, { fetchImpl: () => assert.fail('no worker or HTTP call after authorization expires') });
  let open = true;
  const manager = f.start();
  const enabling = manager.enable({ password: PASSWORD, ...RECOVERY }, () => { if (!open) throw Error('window authority expired'); });
  open = false;
  await assert.rejects(enabling, /window authority expired/);
  assert.equal(fs.existsSync(f.pending), false);
  assert.equal(manager.isLocked(), false);
});

test('system lock during an already-locked password response cannot reopen the session', async t => {
  const calls = [];
  const states = [];
  let keyId;
  let finishUnlock;
  let unlockSent;
  const unlockStarted = new Promise(resolve => { unlockSent = resolve; });
  const f = fixture(t, { onLockStateChange: state => states.push(state.locked), fetchImpl: async (url, options) => {
    const action = url.split('/').at(-1);
    calls.push(action);
    const body = JSON.parse(options.body);
    if (action === 'migrate') keyId = body.new_key_id;
    if (action === 'unlock') {
      await new Promise(resolve => { finishUnlock = resolve; unlockSent(); });
    }
    return response({ ok: true, status: { enabled: true, corrupt: false, locked: action === 'lock', key_id: keyId } });
  } });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  await manager.lock();
  const unlocking = manager.unlock({ password: PASSWORD });
  const rejected = assert.rejects(unlocking, { code: 'APP_LOCK_OPERATION_SUPERSEDED' });
  await unlockStarted;
  const locking = manager.lockForSystemSession();
  assert.equal(states.at(-1), true);
  assert.equal(manager.getState().backendSynced, false);
  assert.deepEqual(calls, ['migrate', 'lock', 'unlock']);
  finishUnlock();
  await rejected;
  assert.equal((await locking).backendSynced, true);
  assert.deepEqual(calls, ['migrate', 'lock', 'unlock', 'lock']);
  assert.ok(states.slice(states.lastIndexOf(false) + 1).every(Boolean));
});

test('a lock or restart during password derivation suppresses the unlock request', async t => {
  let keyId;
  const f = fixture(t, { fetchImpl: async (url, options) => {
    assert.ok(!url.endsWith('/session/unlock'));
    const body = JSON.parse(options.body);
    if (body.new_key_id) keyId = body.new_key_id;
    return response({ ok: true, status: { enabled: true, corrupt: false, locked: url.endsWith('/session/lock'), key_id: keyId } });
  } });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  const passwordInProgress = manager.unlock({ password: PASSWORD });
  await manager.lock();
  await assert.rejects(passwordInProgress, { code: 'APP_LOCK_OPERATION_SUPERSEDED' });
  const oldConnection = manager.unlock({ password: PASSWORD });
  manager.backendDisconnected();
  await assert.rejects(oldConnection, { code: 'APP_LOCK_OPERATION_SUPERSEDED' });
  await assert.rejects(manager.unlock({ password: PASSWORD }), { code: 'APP_LOCK_BACKEND_UNREACHABLE' });
  assert.equal(manager.isLocked(), true);
});

test('a false lock receipt triggers quarantine, not success', async t => {
  const quarantined = [];
  const f = fixture(t, { onBackendSessionUnknown: err => quarantined.push(err.code), fetchImpl: async (url, options) => {
    if (url.endsWith('/session/lock')) return response({ ok: true, status: DISABLED });
    return response({ ok: true, status: { ...DISABLED, enabled: true, key_id: JSON.parse(options.body).new_key_id } });
  } });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);
  await assert.rejects(manager.lock(), { code: 'APP_LOCK_BACKEND_ERROR' });
  assert.deepEqual(quarantined, ['APP_LOCK_BACKEND_ERROR']);
  assert.equal(manager.isLocked(), true);
  assert.equal(manager.getState().backendSynced, false);
  assert.match(manager.getState().backendError, /未确认/);
});

test('enable requires a security question and answer, stores no plaintext answer, and supports locked recovery password reset', async t => {
  let backendId = '';
  let backendKey = '';
  const migrations = [];
  let now = 1_000_000;
  const f = fixture(t, {
    nowFn: () => now,
    fetchImpl: async (url, options) => {
      const action = url.split('/').at(-1);
      if (action === 'migrate') {
        const body = JSON.parse(options.body);
        migrations.push(body);
        if (body.mode === 'rekey') {
          assert.equal(body.current_key_id, backendId);
          assert.equal(body.current_key_b64, backendKey);
          assert.notEqual(body.new_key_id, backendId);
          assert.notEqual(body.new_key_b64, backendKey);
        }
        backendId = body.new_key_id;
        backendKey = body.new_key_b64;
        return response({ ok: true, status: { enabled: true, locked: true, corrupt: false, key_id: backendId } });
      }
      if (action === 'status') {
        return response({ enabled: true, locked: true, corrupt: false, key_id: backendId });
      }
      if (action === 'unlock') {
        const body = JSON.parse(options.body);
        assert.equal(body.key_id, backendId);
        assert.equal(body.key_b64, backendKey);
      }
      return response({ ok: true, status: { enabled: true, locked: action === 'lock', corrupt: false, key_id: backendId } });
    },
  });
  const manager = f.start();
  await assert.rejects(manager.enable({ password: PASSWORD }), { code: 'APP_LOCK_INVALID_RECOVERY' });
  await assert.rejects(manager.enable({ password: PASSWORD, recoveryQuestion: '?', recoveryAnswer: 'ok' }), { code: 'APP_LOCK_INVALID_RECOVERY' });
  await assert.rejects(manager.enable({ password: PASSWORD, recoveryQuestion: '有效问题？', recoveryAnswer: '   ' }), { code: 'APP_LOCK_INVALID_RECOVERY' });

  await f.enableAndResume(PASSWORD, { recoveryQuestion: '我最喜欢的城市？', recoveryAnswer: '  Hangzhou  ' });
  const vaultText = fs.readFileSync(f.file, 'utf8');
  assert.ok(vaultText.includes('我最喜欢的城市？'));
  assert.ok(!vaultText.includes('Hangzhou'));
  assert.equal(manager.getState().hasRecovery, true);
  assert.equal(manager.getState().recoveryQuestion, '我最喜欢的城市？');

  // Lock and trigger shared rate limit across wrong passwords + wrong recovery answers
  await manager.lock();
  for (let i = 0; i < 4; i++) {
    await assert.rejects(manager.unlock({ password: 'wrong-pass' }), { code: 'APP_LOCK_INVALID_PASSWORD' });
  }
  await assert.rejects(
    manager.resetPasswordWithRecovery({ recoveryAnswer: 'wrong-answer', newPassword: 'new-strong-password' }),
    { code: 'APP_LOCK_RATE_LIMITED' }
  );
  await assert.rejects(
    manager.resetPasswordWithRecovery({ recoveryAnswer: 'Hangzhou', newPassword: 'new-strong-password' }),
    { code: 'APP_LOCK_RATE_LIMITED' }
  );

  // Advance past 30s cooldown, reset password using recovery answer while locked
  now += 31_000;
  const oldSalt = JSON.parse(fs.readFileSync(f.file, 'utf8')).recovery.kdf.salt;
  const expected = await manager.resetPasswordWithRecovery({
    recoveryAnswer: 'Hangzhou',
    newPassword: 'brand-new-password',
  });
  assert.equal(expected.enabled, true);
  assert.equal(expected.keyId, backendId);
  f.rotate();
  manager.reloadFromDisk();
  const confirmed = await manager.confirmBackendStartup({ expected });
  assert.equal(confirmed.locked, true);
  assert.equal(confirmed.hasRecovery, true);
  assert.equal(confirmed.recoveryQuestion, '我最喜欢的城市？');
  assert.equal(confirmed.rateLimit.failedAttempts, 0);
  const newSalt = JSON.parse(fs.readFileSync(f.file, 'utf8')).recovery.kdf.salt;
  assert.notEqual(newSalt, oldSalt);

  // Old password no longer works; new password unlocks the rotated DEK
  await assert.rejects(manager.unlock({ password: PASSWORD }), { code: 'APP_LOCK_INVALID_PASSWORD' });
  const unlocked = await manager.unlock({ password: 'brand-new-password' });
  assert.equal(unlocked.locked, false);

  // Recovery question still works a second time after password rotation
  await manager.lock();
  const expected2 = await manager.resetPasswordWithRecovery({
    recoveryAnswer: 'Hangzhou',
    newPassword: 'third-password-ok',
  });
  f.rotate();
  manager.reloadFromDisk();
  await manager.confirmBackendStartup({ expected: expected2 });
  assert.equal((await manager.unlock({ password: 'third-password-ok' })).locked, false);
  assert.equal(migrations.filter(m => m.mode === 'rekey').length, 2);
});

test('legacy vaults without recovery load cleanly, can configure recovery via setRecovery, and reject tampered recovery blocks', async t => {
  let backendId = '';
  let backendKey = '';
  const f = fixture(t, {
    fetchImpl: async (url, options) => {
      const action = url.split('/').at(-1);
      if (action === 'migrate') {
        const body = JSON.parse(options.body);
        backendId = body.new_key_id;
        backendKey = body.new_key_b64;
        return response({ ok: true, status: { enabled: true, locked: true, corrupt: false, key_id: backendId } });
      }
      if (action === 'status') {
        return response({ enabled: true, locked: true, corrupt: false, key_id: backendId });
      }
      return response({ ok: true, status: { enabled: true, locked: action === 'lock', corrupt: false, key_id: backendId } });
    },
  });
  const manager = f.start();
  await f.enableAndResume(PASSWORD);

  // Strip recovery field to simulate a pre-existing v1 vault
  const raw = JSON.parse(fs.readFileSync(f.file, 'utf8'));
  delete raw.recovery;
  fs.writeFileSync(f.file, JSON.stringify(raw, null, 2));
  f.rotate();
  manager.reloadFromDisk();
  const loaded = await manager.confirmBackendStartup();
  assert.equal(loaded.corrupt, false);
  assert.equal(loaded.hasRecovery, false);
  assert.equal(loaded.recoveryQuestion, '');
  await assert.rejects(
    manager.resetPasswordWithRecovery({ recoveryAnswer: 'any', newPassword: 'new-password-123' }),
    { code: 'APP_LOCK_RECOVERY_NOT_CONFIGURED' }
  );
  await assert.rejects(
    manager.setRecovery({ currentPassword: PASSWORD, recoveryQuestion: '我的宠物叫什么？', recoveryAnswer: 'Mochi' }),
    { code: 'APP_LOCK_LOCKED' }
  );

  // Unlock and add recovery without rotating keyId
  await manager.unlock({ password: PASSWORD });
  const keyBefore = manager.getState().keyId;
  await assert.rejects(
    manager.setRecovery({ currentPassword: 'wrong-password', recoveryQuestion: '我的宠物叫什么？', recoveryAnswer: 'Mochi' }),
    { code: 'APP_LOCK_INVALID_PASSWORD' }
  );
  const updated = await manager.setRecovery({
    currentPassword: PASSWORD,
    recoveryQuestion: '我的宠物叫什么？',
    recoveryAnswer: 'Mochi',
  });
  assert.equal(updated.locked, false);
  assert.equal(updated.keyId, keyBefore);
  assert.equal(updated.hasRecovery, true);
  assert.equal(updated.recoveryQuestion, '我的宠物叫什么？');

  // Now locked recovery works with the newly configured question/answer
  await manager.lock();
  const expected = await manager.resetPasswordWithRecovery({
    recoveryAnswer: 'Mochi',
    newPassword: 'after-legacy-upgrade',
  });
  f.rotate();
  manager.reloadFromDisk();
  await manager.confirmBackendStartup({ expected });
  assert.equal((await manager.unlock({ password: 'after-legacy-upgrade' })).locked, false);

  // Tamper: substituting password wrappedDek into recovery.wrappedDek fails AAD check
  const withRecovery = JSON.parse(fs.readFileSync(f.file, 'utf8'));
  withRecovery.recovery.wrappedDek = withRecovery.wrappedDek;
  fs.writeFileSync(f.file, JSON.stringify(withRecovery, null, 2));
  f.rotate();
  manager.reloadFromDisk();
  await manager.confirmBackendStartup();
  await assert.rejects(
    manager.resetPasswordWithRecovery({ recoveryAnswer: 'after-legacy-upgrade', newPassword: 'should-fail-aad' }),
    { code: 'APP_LOCK_INVALID_RECOVERY_ANSWER' }
  );

  // Tamper: corrupt recovery KDF iterations marks vault corrupt on load (fail-closed)
  withRecovery.recovery.kdf.iterations = 10;
  fs.writeFileSync(f.file, JSON.stringify(withRecovery, null, 2));
  manager.reloadFromDisk();
  assert.equal(manager.isCorrupt(), true);
});


