'use strict';

const { AppLockError } = require('./app-lock.cjs');
const { createAppLockLocalSurface } = require('./app-lock-local-surface.cjs');

function createAppUnlockWindow({ BrowserWindow, ipcMain, session, manager, executeRecovery = null, getIcon, applyTaskbarIdentity, canUnlock = () => true, onClose }) {
  const surface = createAppLockLocalSurface({ BrowserWindow, session, getIcon, applyTaskbarIdentity,
    name: 'xwechat-unlock', page: 'index.html', script: 'unlock.js', preload: 'preload.cjs' });

  let active = null;
  const assertTrusted = event => {
    if (!surface.isTrusted(event, active?.win)) {
      throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '只允许应用内置解锁窗口操作');
    }
    return active;
  };

  ipcMain.handle('appUnlock:status', event => {
    assertTrusted(event);
    const state = manager.getState();
    return {
      locked: state.locked,
      ready: state.backendSynced,
      message: state.backendError,
      hasRecovery: Boolean(state.hasRecovery),
      recoveryQuestion: String(state.recoveryQuestion || ''),
    };
  });
  ipcMain.handle('appUnlock:submit', async (event, password) => {
    const current = assertTrusted(event);
    if (current.busy || current.restartRequired) return { ok: false, message: current.restartRequired ? '请关闭窗口并重新打开应用以恢复。' : '正在验证，请稍等。' };
    if (!manager.getState().backendSynced) {
      return { ok: false, message: '后端未就绪；如果连接已中断，请退出后重新打开应用。' };
    }
    if (typeof password !== 'string' || !password.length || password.length > 128) {
      return { ok: false, message: '请输入有效的应用锁密码。' };
    }
    current.busy = true;
    try {
      const authorize = () => {
        if (assertTrusted(event) !== current || !canUnlock()) {
          throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '解锁窗口或系统锁定状态已变更。');
        }
      };
      authorize();
      const state = await manager.unlock({ password }, authorize);
      if (assertTrusted(event) !== current || state.locked || !state.backendSynced || manager.isLocked()) {
        throw new AppLockError('APP_LOCK_OPERATION_SUPERSEDED', '锁定状态已变更，请重新尝试。');
      }
      current.resolve();
      return { ok: true };
    } catch (error) {
      return { ok: false, message: error.message };
    } finally {
      current.busy = false;
    }
  });
  ipcMain.handle('appUnlock:recover', async (event, payload) => {
    const current = assertTrusted(event);
    if (current.busy || current.restartRequired) {
      return { ok: false, message: current.restartRequired ? '本次操作尚未确认，请关闭窗口并重新打开应用以恢复。' : '正在处理，请稍等。', restartRequired: current.restartRequired === true };
    }
    if (typeof executeRecovery !== 'function') {
      return { ok: false, message: '当前环境不支持通过密保问题修改密码。' };
    }
    const preState = manager.getState();
    if (!preState.backendSynced) {
      return { ok: false, message: '后端未就绪；如果连接已中断，请退出后重新打开应用。' };
    }
    if (!preState.hasRecovery) {
      return { ok: false, message: '当前尚未设置密保问题，无法通过密保修改密码。' };
    }
    const requiredFields = ['recoveryAnswer', 'newPassword'];
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) ||
        Object.keys(payload).length !== requiredFields.length ||
        requiredFields.some(name => !Object.hasOwn(payload, name) || typeof payload[name] !== 'string' ||
          !payload[name].length || payload[name].length > 128)) {
      return { ok: false, message: '密保答案或新密码字段无效。' };
    }
    current.busy = true;
    try {
      const state = await executeRecovery(payload, () => {
        if (assertTrusted(event) !== current) {
          throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '解锁窗口已更换');
        }
      });
      if (assertTrusted(event) !== current) {
        throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '解锁窗口已更换');
      }
      return {
        ok: true,
        hasRecovery: Boolean(state?.hasRecovery ?? manager.getState().hasRecovery),
        recoveryQuestion: String(state?.recoveryQuestion ?? manager.getState().recoveryQuestion ?? ''),
      };
    } catch (error) {
      const state = manager.getState();
      const restartRequired = Boolean(state.migrationPending || !state.backendSynced);
      current.restartRequired = restartRequired;
      return { ok: false, message: error.message, restartRequired };
    } finally {
      current.busy = false;
    }
  });

  function focus() {
    if (!active) return false;
    if (active.loaded) {
      active.win.show();
      active.win.focus();
    }
    return true;
  }

  function waitForUnlock() {
    if (active) {
      focus();
      return active.unlocked;
    }
    const win = surface.create({
      title: '解锁 xwechat', width: 440, height: 470, minWidth: 380, minHeight: 390,
    });
    const current = { win, loaded: false, busy: false, restartRequired: false };
    current.unlocked = new Promise((resolve, reject) => Object.assign(current, { resolve, reject }));
    active = current;

    const contents = win.webContents;
    const fail = error => {
      if (active !== current) return;
      current.reject(error);
      dismiss();
    };
    contents.once('render-process-gone', () => fail(new Error('解锁窗口进程已退出')));
    win.on('close', event => { if (current.busy) event.preventDefault(); });
    win.once('closed', () => {
      if (active !== current) return;
      active = null;
      onClose();
    });
    void surface.load(win).then(() => {
      if (active !== current || win.isDestroyed()) return;
      current.loaded = true;
      focus();
    }).catch(fail);
    return current.unlocked;
  }

  function dismiss() {
    const current = active;
    active = null;
    if (current && !current.win.isDestroyed()) current.win.destroy();
  }

  return { focus, waitForUnlock, dismiss };
}

module.exports = { createAppUnlockWindow };
