'use strict';

const { AppLockError } = require('./app-lock.cjs');
const { createAppLockLocalSurface } = require('./app-lock-local-surface.cjs');

const operationFields = {
  enable: { password: 128, recoveryQuestion: 120, recoveryAnswer: 128 },
  disable: { password: 128 },
  changePassword: { currentPassword: 128, newPassword: 128, recoveryQuestion: 120, recoveryAnswer: 128 },
  resetPasswordWithRecovery: { recoveryAnswer: 128, newPassword: 128 },
  setRecovery: { currentPassword: 128, recoveryQuestion: 120, recoveryAnswer: 128 },
};

const policyFields = { idleTimeoutMinutes: 'number', lockOnMinimizeToTray: 'boolean', lockHotkey: 'string' };

function createAppLockSettingsWindow({ BrowserWindow, ipcMain, session, getIcon, applyTaskbarIdentity, getState, authorize, execute, onClose }) {
  const surface = createAppLockLocalSurface({ BrowserWindow, session, getIcon, applyTaskbarIdentity,
    name: 'xwechat-lock-settings', page: 'settings.html', script: 'settings.js', preload: 'settings-preload.cjs' });
  let active = null;

  function assertTrusted(event) {
    if (!surface.isTrusted(event, active?.win)) {
      throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '只允许应用内置设置窗口操作');
    }
    return active;
  }

  ipcMain.handle('appLockSettings:status', event => {
    const view = assertTrusted(event);
    authorize(view.epoch);
    const { enabled, policy, hotkeyError, hasRecovery, recoveryQuestion } = getState();
    return enabled ? {
      enabled,
      hasRecovery: Boolean(hasRecovery),
      recoveryQuestion: String(recoveryQuestion || ''),
      policy: {
        idleTimeoutMinutes: policy.idleTimeoutMinutes, lockOnMinimizeToTray: policy.lockOnMinimizeToTray,
        lockHotkey: policy.lockHotkey,
      },
      hotkeyError,
    } : { enabled };
  });
  ipcMain.handle('appLockSettings:submit', async (event, action, payload) => {
    const view = assertTrusted(event);
    if (view.busy || view.finished) return { ok: false, message: '这次操作已经开始或结束。' };
    const fields = typeof action === 'string' && Object.hasOwn(operationFields, action) ? operationFields[action] : null;
    const isPolicy = action === 'updatePolicy';
    const isSetRecovery = action === 'setRecovery';
    const fieldEntries = fields ? Object.entries(fields) : [];
    if (!payload || typeof payload !== 'object' || Array.isArray(payload) || (isPolicy
      ? Object.keys(payload).length !== Object.keys(policyFields).length ||
          Object.entries(policyFields).some(([name, type]) => !Object.hasOwn(payload, name) || typeof payload[name] !== type)
      : !fields || Object.keys(payload).length !== fieldEntries.length ||
          fieldEntries.some(([name, maxLen]) => !Object.hasOwn(payload, name) || typeof payload[name] !== 'string' ||
            !payload[name].length || payload[name].length > maxLen))) {
      return { ok: false, message: isPolicy ? '自动锁定策略字段无效。' : '密码或密保字段无效。' };
    }
    view.busy = true;
    try {
      const state = await execute(action, payload, view.epoch, () => {
        if (assertTrusted(event) !== view) throw new AppLockError('APP_LOCK_CONTROL_FORBIDDEN', '应用锁设置窗口已更换');
      });
      if (isPolicy) return { ok: true, hotkeyError: state.hotkeyError };
      if (isSetRecovery) {
        return {
          ok: true,
          recoverySaved: true,
          hasRecovery: Boolean(state.hasRecovery),
          recoveryQuestion: String(state.recoveryQuestion || ''),
        };
      }
      view.finished = true;
      return { ok: true, needsUnlock: state.locked };
    } catch (error) {
      const state = getState();
      const restartRequired = state.migrationPending || !state.backendSynced;
      const reopenRequired = state.locked || error.code === 'APP_LOCK_OPERATION_SUPERSEDED';
      view.restartRequired = restartRequired;
      view.finished = restartRequired || reopenRequired;
      return { ok: false, message: error.message, restartRequired, reopenRequired };
    } finally {
      view.busy = false;
    }
  });
  ipcMain.handle('appLockSettings:close', event => {
    const view = assertTrusted(event);
    if (view.busy) return false;
    setImmediate(() => { if (active === view && !view.busy) view.win.close(); });
    return true;
  });

  function focus() {
    if (!active) return false;
    if (active.loaded) {
      active.win.show();
      active.win.focus();
    }
    return true;
  }

  async function open(epoch) {
    authorize(epoch);
    if (focus()) return;
    const win = surface.create({ title: 'xwechat 应用锁设置', width: 480, height: 640, minWidth: 420, minHeight: 520 });
    const view = { win, epoch, busy: false, finished: false, loaded: false };
    active = view;
    win.on('close', event => { if (view.busy) event.preventDefault(); });
    win.once('closed', () => {
      if (active !== view) return;
      active = null;
      onClose({ restartRequired: view.restartRequired === true });
    });
    try {
      await surface.load(win);
      if (active !== view) return;
      authorize(epoch);
      view.loaded = true;
      focus();
    } catch (error) {
      if (active === view) closeIdle();
      throw error;
    }
  }

  function closeIdle() {
    if (!active || active.busy) return;
    const { win } = active;
    active = null;
    win.destroy();
  }

  return { open, focus, closeIdle, hide: () => active?.win.hide() };
}

module.exports = { createAppLockSettingsWindow };
