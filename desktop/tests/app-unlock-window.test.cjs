const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { createAppUnlockWindow } = require('../src/app-unlock-window.cjs');

test('the bundled unlock IPC requires the current window, its partition, and its exact top-level URL', async () => {
  const handlers = new Map();
  let win;
  let locked = true;
  let attempts = 0;
  let recoveryCalls = 0;
  let currentPassword = 'fixture-password';
  let finishRecovery = null;
  const partition = {
    setPermissionRequestHandler() {},
    setPermissionCheckHandler() {},
    webRequest: { onBeforeRequest(handler) { this.handle = handler; } },
  };
  class Window extends EventEmitter {
    constructor(settings) {
      super();
      this.settings = settings;
      this.webContents = new EventEmitter();
      this.webContents.session = settings.webPreferences.session;
      this.webContents.setWindowOpenHandler = handler => { this.allowWindow = handler; };
      win = this;
    }
    async loadURL(url) { this.webContents.mainFrame = { url }; }
    show() { this.visible = true; }
    focus() {}
    isDestroyed() { return this.destroyed === true; }
    destroy() { this.destroyed = true; this.emit('closed'); }
  }
  const controller = createAppUnlockWindow({
    BrowserWindow: Window,
    ipcMain: { handle: (name, handler) => handlers.set(name, handler) },
    session: { fromPartition: name => { assert.ok(!name.startsWith('persist:')); return partition; } },
    manager: {
      getState: () => ({ locked, backendSynced: true, hasRecovery: true, recoveryQuestion: '你的出生地？' }),
      isLocked: () => locked,
      async unlock({ password }) {
        attempts++;
        if (password !== currentPassword) throw Error('bad password');
        locked = false;
        return this.getState();
      },
    },
    async executeRecovery(payload, authorize) {
      authorize();
      recoveryCalls++;
      if (payload.recoveryAnswer !== 'beijing') throw Error('密保答案错误');
      await new Promise(resolve => { finishRecovery = resolve; });
      currentPassword = payload.newPassword;
      return { locked: true, backendSynced: true, hasRecovery: true, recoveryQuestion: '你的出生地？' };
    },
    getIcon: () => null,
    onClose: () => assert.fail('dismissal must not request quit'),
  });
  const unlocked = controller.waitForUnlock();
  const { webContents } = win;
  const legitimate = { sender: webContents, senderFrame: webContents.mainFrame };
  const status = handlers.get('appUnlock:status');
  const submit = handlers.get('appUnlock:submit');
  const recover = handlers.get('appUnlock:recover');
  assert.deepEqual([...handlers.keys()], ['appUnlock:status', 'appUnlock:submit', 'appUnlock:recover']);
  assert.equal(win.settings.webPreferences.sandbox, true);
  assert.equal(win.settings.webPreferences.devTools, false);
  assert.deepEqual(win.allowWindow(), { action: 'deny' });
  for (const event of [
    { ...legitimate, sender: new EventEmitter() },
    { ...legitimate, senderFrame: { ...webContents.mainFrame } },
    { ...legitimate, senderFrame: null },
  ]) {
    await assert.rejects(submit(event, 'fixture-password'), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
    await assert.rejects(recover(event, { recoveryAnswer: 'beijing', newPassword: 'new-password' }), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
  }
  const frameUrl = legitimate.senderFrame.url;
  legitimate.senderFrame.url += '#spoof';
  assert.throws(() => status(legitimate), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
  legitimate.senderFrame.url = frameUrl;
  webContents.session = {};
  assert.throws(() => status(legitimate), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
  webContents.session = partition;
  assert.equal(status(legitimate).locked, true);
  assert.equal(status(legitimate).hasRecovery, true);
  assert.equal(status(legitimate).recoveryQuestion, '你的出生地？');
  assert.equal(attempts, 0);
  assert.deepEqual(await submit(legitimate, 'incorrect-password'), { ok: false, message: 'bad password' });
  assert.equal(locked, true);

  // Recovery validation, wrong answer, busy close guard, and successful password replacement
  assert.equal((await recover(legitimate, { recoveryAnswer: 'beijing' })).ok, false);
  assert.equal((await recover(legitimate, { recoveryAnswer: 'beijing', newPassword: 'new', extra: 'x' })).ok, false);
  assert.deepEqual(
    await recover(legitimate, { recoveryAnswer: 'wrong', newPassword: 'new-password' }),
    { ok: false, message: '密保答案错误', restartRequired: false }
  );
  const recovering = recover(legitimate, { recoveryAnswer: 'beijing', newPassword: 'replaced-password' });
  assert.equal((await submit(legitimate, 'fixture-password')).ok, false);
  const closeEvent = { prevented: false, preventDefault() { this.prevented = true; } };
  win.emit('close', closeEvent);
  assert.equal(closeEvent.prevented, true);
  finishRecovery();
  assert.deepEqual(await recovering, { ok: true, hasRecovery: true, recoveryQuestion: '你的出生地？' });
  assert.equal(recoveryCalls, 2);
  assert.equal(locked, true);

  assert.deepEqual(await submit(legitimate, 'fixture-password'), { ok: false, message: 'bad password' });
  assert.deepEqual(await submit(legitimate, 'replaced-password'), { ok: true });
  await unlocked;
  controller.dismiss();
  assert.equal(win.isDestroyed(), true);
  assert.throws(() => status(legitimate), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
});
