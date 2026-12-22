const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { createAppLockSettingsWindow } = require('../src/app-lock-settings-window.cjs');

test('only the current bundled settings frame can submit an exact credential operation', async () => {
  const handles = new Map();
  let win, finish, calls = 0, changes = 0, closes = 0;
  const policy = { idleTimeoutMinutes: 15, lockOnMinimizeToTray: false, lockHotkey: '' };
  const partition = { setPermissionRequestHandler() {}, setPermissionCheckHandler() {},
    webRequest: { onBeforeRequest() {} } };
  class LockWindow extends EventEmitter {
    constructor(options) {
      super();
      win = this;
      this.webContents = new EventEmitter();
      this.webContents.session = options.webPreferences.session;
      this.webContents.setWindowOpenHandler = handler => { this.openHandler = handler; };
    }
    async loadURL(url) { this.webContents.mainFrame = { url }; }
    show() {}
    focus() {}
    close() {
      const event = { prevented: false, preventDefault() { this.prevented = true; } };
      this.emit('close', event);
      if (!event.prevented) this.emit('closed');
    }
  }
  const window = createAppLockSettingsWindow({
    BrowserWindow: LockWindow, ipcMain: { handle: (channel, fn) => handles.set(channel, fn) },
    session: { fromPartition: name => { assert.equal(name, 'xwechat-lock-settings'); return partition; } },
    getIcon: () => null, getState: () => ({ enabled: true, backendSynced: true, hasRecovery: true, recoveryQuestion: '问题？',
      policy: { ...policy, lockOnStartup: false }, hotkeyError: '', keyId: 'does-not-leave-main' }),
    authorize: epoch => assert.equal(epoch, 3),
    execute(action, fields, epoch, authorize) {
      authorize();
      assert.equal(epoch, 3);
      if (action === 'updatePolicy') {
        changes++;
        assert.deepEqual(fields, policy);
        return { hotkeyError: '' };
      }
      if (action === 'setRecovery') {
        return { hasRecovery: true, recoveryQuestion: fields.recoveryQuestion };
      }
      calls++;
      assert.equal(action, 'changePassword');
      assert.deepEqual(fields, {
        currentPassword: ' old ', newPassword: ' new ', recoveryQuestion: '新问题？', recoveryAnswer: '新答案',
      });
      return new Promise(resolve => { finish = resolve; });
    },
    onClose: () => { closes++; },
  });
  await window.open(3);
  assert.deepEqual(win.openHandler(), { action: 'deny' });
  const { webContents } = win;
  const legitimate = { sender: webContents, senderFrame: webContents.mainFrame };
  const submit = handles.get('appLockSettings:submit');
  const close = handles.get('appLockSettings:close');
  const args = { currentPassword: ' old ', newPassword: ' new ', recoveryQuestion: '新问题？', recoveryAnswer: '新答案' };
  assert.deepEqual(handles.get('appLockSettings:status')(legitimate), {
    enabled: true, hasRecovery: true, recoveryQuestion: '问题？', policy, hotkeyError: '',
  });
  for (const event of [{ ...legitimate, sender: {} }, { ...legitimate, senderFrame: {} }]) {
    await assert.rejects(submit(event, 'changePassword', args), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
    await assert.rejects(submit(event, 'resetPasswordWithRecovery', { recoveryAnswer: 'ans', newPassword: 'new' }), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
    await assert.rejects(submit(event, 'setRecovery', { currentPassword: 'old', recoveryQuestion: '问题？', recoveryAnswer: 'ans' }), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
    await assert.rejects(submit(event, 'updatePolicy', policy), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
  }
  assert.equal((await submit(legitimate, 'updatePolicy', { ...policy, lockOnStartup: false })).ok, false);
  assert.equal((await submit(legitimate, 'updatePolicy', { ...policy, idleTimeoutMinutes: '15' })).ok, false);
  assert.equal((await submit(legitimate, 'updatePolicy', { idleTimeoutMinutes: 5 })).ok, false);
  assert.equal(changes, 0);
  assert.deepEqual(await submit(legitimate, 'updatePolicy', policy), { ok: true, hotkeyError: '' });
  assert.equal(changes, 1);
  assert.equal((await submit(legitimate, 'enable', { password: 'new-password' })).ok, false);
  assert.equal((await submit(legitimate, 'changePassword', { currentPassword: 'old', newPassword: 'new' })).ok, false);
  assert.deepEqual(
    await submit(legitimate, 'setRecovery', { currentPassword: ' old ', recoveryQuestion: '更新问题？', recoveryAnswer: '更新答案' }),
    { ok: true, recoverySaved: true, hasRecovery: true, recoveryQuestion: '更新问题？' }
  );
  assert.equal((await submit(legitimate, 'changePassword', { ...args, unexpected: true })).ok, false);
  assert.equal((await submit(legitimate, 'unlock', { password: ' old ' })).ok, false);
  assert.equal(calls, 0);
  const pending = submit(legitimate, 'changePassword', args);
  assert.equal(calls, 1);
  assert.equal((await submit(legitimate, 'changePassword', args)).ok, false);
  assert.equal((await submit(legitimate, 'updatePolicy', policy)).ok, false);
  assert.equal(close(legitimate), false);
  win.close();
  assert.equal(closes, 0);
  finish({ locked: true });
  assert.deepEqual(await pending, { ok: true, needsUnlock: true });
  assert.equal((await submit(legitimate, 'updatePolicy', policy)).ok, false);
  assert.equal(close(legitimate), true);
  await new Promise(setImmediate);
  assert.equal(closes, 1);
  assert.equal(changes, 1);
  await assert.rejects(submit(legitimate, 'changePassword', args), { code: 'APP_LOCK_CONTROL_FORBIDDEN' });
});
