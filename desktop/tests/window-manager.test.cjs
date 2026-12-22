const test = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { createWindowManager, validateSessionTarget } = require('../src/window-manager.cjs');

function harness(closeBehavior) {
  let tray, choice = { response: 2, checkboxChecked: false }, writeFails = false;
  const effects = [], registered = new Map(), callbacks = [];
  const settings = { closeBehavior, globalShowHideHotkey: '' };
  const manager = createWindowManager({
    getSettings: () => settings,
    updateSettings: patch => {
      if (writeFails) throw new Error('disk full');
      Object.assign(settings, patch);
    },
    onSettingsChanged: patch => effects.push(patch),
    ensureTray: () => tray,
    requestQuit: () => effects.push('quit'),
    dialog: {
      showMessageBox: async () => { effects.push('ask'); return choice; },
      showErrorBox: (_title, message) => effects.push(message),
    },
    globalShortcut: {
      register: (key, callback) => {
        callbacks.push(callback);
        if (key === 'Alt+U' || registered.has(key)) return false;
        registered.set(key, callback);
        return true;
      },
      unregister: key => registered.delete(key),
    },
    toggleMainWindow: () => effects.push('toggle'),
  });
  const win = {
    isDestroyed: () => false,
    setSkipTaskbar: skip => effects.push(['skip', skip]),
    hide: () => effects.push('hide'),
  };
  const close = () => manager.handleMainWindowClose({ preventDefault: () => effects.push('prevent') }, win);
  return { effects, registered, callbacks, settings, manager, close, win,
    enableTray() { tray = {}; }, choose(value) { choice = value; }, failWrites() { writeFails = true; } };
}

test('a missing tray never hides the only window or persists the remembered choice', async () => {
  const rig = harness('ask');
  rig.choose({ response: 0, checkboxChecked: true });
  await rig.close();
  assert.deepEqual(rig.effects, ['prevent', 'ask', '系统托盘不可用，主窗口未隐藏']);
  assert.equal(rig.settings.closeBehavior, 'ask');
  assert.throws(() => rig.manager.hideMainToTray(rig.win), /托盘不可用/);
});

test('asked closing preserves cancel, remembers tray and delegates explicit quit', async () => {
  const rig = harness('ask');
  rig.enableTray();
  await rig.close();
  assert.deepEqual(rig.effects, ['prevent', 'ask']);
  rig.choose({ response: 0, checkboxChecked: true });
  await rig.close();
  assert.equal(rig.settings.closeBehavior, 'tray');
  assert.deepEqual(rig.effects.slice(-3), [{ closeBehavior: 'tray' }, ['skip', true], 'hide']);
  rig.settings.closeBehavior = 'quit';
  await rig.close();
  assert.deepEqual(rig.effects.slice(-2), ['prevent', 'quit']);
});

test('a working accelerator survives an OS conflict or a setting write failure', () => {
  const rig = harness('tray');
  rig.manager.applyGlobalHotkey('Alt+J');
  rig.registered.get('Alt+J')();
  assert.equal(rig.effects.at(-1), 'toggle');
  assert.throws(() => rig.manager.applyGlobalHotkey('Alt+U'), /占用/);
  assert.throws(() => rig.manager.applyGlobalHotkey('Shift+Ctrl+J', { reservedAccelerators: ['Control+Shift+J'] }), /与应用内置/);
  rig.failWrites();
  assert.throws(() => rig.manager.applyGlobalHotkey('Alt+M'), /disk full/);
  assert.throws(() => rig.manager.applyGlobalHotkey(''), /disk full/);
  assert.deepEqual([...rig.registered.keys()], ['Alt+J']);
  assert.deepEqual(rig.manager.getGlobalHotkeyStatus(), { hotkey: 'Alt+J', registered: true, error: '' });
  rig.manager.dispose();
  assert.equal(rig.registered.size, 0);
});

test('a shortcut cleanup failure cannot hide the write failure or activate the rejected shortcut', () => {
  const rig = harness('tray');
  rig.manager.applyGlobalHotkey('Alt+J');
  rig.failWrites();
  rig.registered.delete = () => { throw new Error('OS release failed'); };
  assert.throws(() => rig.manager.applyGlobalHotkey('Alt+M'), /disk full.*OS release failed/);
  rig.registered.get('Alt+M')();
  assert.equal(rig.effects.includes('toggle'), false);
  delete rig.registered.delete;
  rig.manager.dispose();
});

test('retired and rolled-back shortcut callbacks cannot toggle windows, even after A to B to A', () => {
  const rig = harness('tray');
  for (const key of ['Alt+J', 'Alt+K', 'Alt+J']) rig.manager.applyGlobalHotkey(key);
  rig.failWrites();
  assert.throws(() => rig.manager.applyGlobalHotkey('Alt+M'), /disk full/);
  const invokeAll = () => rig.callbacks.forEach(callback => callback());
  invokeAll();
  assert.equal(rig.effects.filter(action => action === 'toggle').length, 1);
  rig.manager.dispose();
  invokeAll();
  assert.equal(rig.effects.filter(action => action === 'toggle').length, 1);
});

test('an answer to a pre-lock close prompt cannot quit or modify preferences after unlock', async () => {
  const rig = harness('ask');
  let finish;
  rig.choose(new Promise(resolve => { finish = resolve; }));
  const pending = rig.close();
  await Promise.resolve();
  rig.manager.setPopoutsLocked(true);
  rig.manager.setPopoutsLocked(false);
  finish({ response: 1, checkboxChecked: true });
  await pending;
  assert.deepEqual(rig.effects, ['prevent', 'ask']);
  assert.equal(rig.settings.closeBehavior, 'ask');
});

test('popout identity rejects URL dot segments before creating a window', () => {
  for (const username of ['.', '..', ' .. ']) {
    assert.throws(() => validateSessionTarget({ account: 'one', username }), /会话标识/);
  }
});

function popoutHarness(logMain) {
  const windows = [];
  let locked = false;
  class BrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.id = windows.length + 1;
      this.options = options;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = handler => { this.openHandler = handler; };
      windows.push(this);
    }
    isDestroyed() { return !!this.destroyed; }
    isMinimized() { return false; }
    isVisible() { return this.visible === true; }
    loadURL(url) {
      this.url = new URL(url);
      return new Promise((resolve, reject) => { this.resolve = resolve; this.reject = reject; });
    }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() { this.focused = true; }
    destroy() { this.destroyed = true; this.emit('closed'); }
  }
  const manager = createWindowManager({ BrowserWindow, getBaseUrl: () => 'http://127.0.0.1:10392/', isLocked: () => locked, logMain });
  return { windows, manager, lock(value) { locked = value; manager.setPopoutsLocked(value); } };
}

test('independent window loads once per account/session and exposes no success for a failed load', async () => {
  const { windows, manager, lock } = popoutHarness();
  const first = manager.openSessionChatWindow({ account: 'one', username: 'same-peer' });
  const duplicate = manager.openSessionChatWindow({ account: 'one', username: 'same-peer' });
  const other = manager.openSessionChatWindow({ account: 'two', username: 'same-peer' });
  assert.equal(windows.length, 2);
  assert.equal(windows[0].options.show, false);
  assert.equal(windows[0].visible, undefined);
  assert.equal(windows[0].url.searchParams.get('account'), 'one');
  assert.equal(windows[1].url.searchParams.get('account'), 'two');
  assert.deepEqual(windows[0].options.webPreferences.additionalArguments, ['--xwechat-session-window']);
  let prevented = false;
  windows[0].webContents.emit('will-redirect', { url: 'https://not-xwechat.invalid', preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.deepEqual(windows[0].openHandler(), { action: 'deny' });
  windows[0].resolve();
  assert.equal((await first).created, true);
  assert.equal((await duplicate).created, false);
  assert.equal(windows[0].focused, true);
  let hiddenInsteadOfClosed = false;
  windows[0].emit('close', { preventDefault() { hiddenInsteadOfClosed = true; } });
  assert.equal(hiddenInsteadOfClosed, true);
  assert.equal(windows[0].visible, false);
  assert.equal((await manager.openSessionChatWindow({ account: 'one', username: 'same-peer' })).windowId, windows[0].id);
  windows[1].reject(new Error('load failed'));
  await assert.rejects(other, error => error.cause.message === 'load failed');
  assert.deepEqual(manager.getPopoutWindows(), [windows[0]]);
  lock(true);
  assert.equal(windows[0].visible, false);
  assert.equal(windows[0].isDestroyed(), false);
  await assert.rejects(manager.openSessionChatWindow({ account: 'two', username: 'same-peer' }), /锁定/);
  lock(false);
  assert.equal(windows[0].visible, true);
  manager.dispose();
});

test('a failed renderer or window operation cannot skip another chat during lock', async () => {
  const failures = [];
  const { manager, windows, lock } = popoutHarness(line => failures.push(line));
  for (const username of ['first', 'second']) {
    const open = manager.openSessionChatWindow({ account: 'one', username });
    windows.at(-1).resolve();
    await open;
  }
  const broken = () => { throw new Error('private session'); };
  windows[0].webContents.send = broken;
  const events = [];
  windows[1].webContents.send = (...args) => events.push(args);
  manager.broadcastToAllWindows('app:lock-changed', true);
  assert.deepEqual(events, [['app:lock-changed', true]]);
  assert.equal(failures.length, 1);
  assert.doesNotMatch(failures[0], /private/);
  windows[0].hide = broken;
  assert.throws(() => lock(true), /独立会话/);
  assert.equal(windows[1].visible, false);
  lock(false);
  assert.equal(windows[1].visible, true);
  manager.dispose();
});

test('revoking pending opens and locking preserve prior drafts but never reveal a stale or closed popout', async () => {
  const { windows, manager, lock } = popoutHarness();
  const target = { account: 'one', username: 'chat' };
  const open = manager.openSessionChatWindow(target);
  windows[0].resolve();
  await open;
  for (const revoke of [() => { lock(true); lock(false); }, () => manager.cancelPendingOpens()]) {
    const pending = { account: 'one', username: 'next' };
    const first = manager.openSessionChatWindow(pending);
    const duplicate = manager.openSessionChatWindow(pending);
    const win = windows.at(-1);
    revoke();
    win.resolve();
    await Promise.all([assert.rejects(first), assert.rejects(duplicate)]);
    assert.equal(win.isVisible(), false);
    assert.deepEqual(manager.getPopoutWindows(), [windows[0]]);
    assert.equal(windows[0].isVisible(), true);
  }
  lock(true);
  windows[0].emit('close', { preventDefault() {} });
  lock(false);
  assert.equal(windows[0].isVisible(), false);
  assert.equal((await manager.openSessionChatWindow(target)).created, false);
  manager.dispose();
});

test('window manager syncs Win11 Mica/solid material, 36px titlebar, and theme across popout and forward windows while exempting media-preview', async () => {
  const windows = [];
  const mainSent = [];
  const mainWindow = {
    id: 0,
    isDestroyed: () => false,
    webContents: { send: (ch, payload) => mainSent.push([ch, payload]) },
  };
  let micaSupported = true;
  class MaterialBrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.id = windows.length + 1;
      this.options = options;
      this.bgColorCalls = [];
      this.materialCalls = [];
      this.overlayCalls = [];
      this.sentEvents = [];
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = handler => { this.openHandler = handler; };
      this.webContents.send = (ch, payload) => { this.sentEvents.push([ch, payload]); };
      this.webContents.closeDevTools = () => {};
      windows.push(this);
    }
    setBackgroundColor(color) { this.bgColorCalls.push(color); }
    setBackgroundMaterial(material) { this.materialCalls.push(material); }
    setTitleBarOverlay(overlay) { this.overlayCalls.push(overlay); }
    isDestroyed() { return !!this.destroyed; }
    isMinimized() { return false; }
    isVisible() { return this.visible === true; }
    loadURL(url) {
      this.url = new URL(url);
      this.webContents.mainFrame = { url };
      return Promise.resolve();
    }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() { this.focused = true; }
    destroy() { this.destroyed = true; this.emit('closed'); }
  }

  const manager = createWindowManager({
    BrowserWindow: MaterialBrowserWindow,
    getMainWindow: () => mainWindow,
    getBaseUrl: () => 'http://127.0.0.1:10392/',
    isMicaSupported: () => micaSupported,
    getSettings: () => ({ windowBaseSurface: 'clear' }),
  });

  assert.equal(manager.getBaseSurface(), 'clear');
  assert.throws(() => manager.setBaseSurface(undefined), TypeError);
  assert.throws(() => manager.setBaseSurface(123), TypeError);
  assert.throws(() => manager.setBaseSurface('frosted'), RangeError);

  await manager.openSessionChatWindow({ account: 'acc', username: 'peer' });
  await manager.openForwardViewerWindow({
    account: 'acc',
    title: '转发',
    records: [{ id: '1', renderType: 'text', content: 'hi' }],
  });
  await manager.openMediaPreviewWindow({
    account: 'acc',
    username: 'peer',
    items: [{ id: 'm1', kind: 'image', url: '/api/chat/media/image?account=acc&username=peer&md5=1' }],
  });

  const [popoutWin, forwardWin, mediaWin] = windows;
  assert.equal(popoutWin.options.backgroundColor, '#00000000');
  assert.equal(popoutWin.options.titleBarOverlay.height, 36);
  assert.deepEqual(popoutWin.materialCalls, ['mica']);
  assert.equal(forwardWin.options.backgroundColor, '#00000000');
  assert.equal(forwardWin.options.titleBarOverlay.height, 36);
  assert.deepEqual(forwardWin.materialCalls, ['mica']);
  assert.equal(mediaWin.options.backgroundColor, '#181818');
  assert.deepEqual(mediaWin.materialCalls, []);
  assert.deepEqual(mediaWin.bgColorCalls, []);

  // Switching to solid + dark updates popout & forward, NEVER touches media-preview
  manager.setBaseSurface('solid');
  assert.equal(manager.getBaseSurface(), 'solid');
  assert.equal(popoutWin.materialCalls.at(-1), 'none');
  assert.equal(popoutWin.bgColorCalls.at(-1), '#ebf3f0');
  assert.equal(forwardWin.materialCalls.at(-1), 'none');
  assert.equal(forwardWin.bgColorCalls.at(-1), '#ebf3f0');
  assert.deepEqual(mediaWin.materialCalls, []);
  assert.deepEqual(mediaWin.bgColorCalls, []);

  manager.setTheme('dark');
  assert.equal(manager.getTheme(), 'dark');
  assert.equal(popoutWin.bgColorCalls.at(-1), '#121e1a');
  assert.equal(popoutWin.overlayCalls.at(-1).height, 36);
  assert.equal(popoutWin.overlayCalls.at(-1).symbolColor, '#d0d0d0');
  assert.equal(forwardWin.bgColorCalls.at(-1), '#121e1a');
  assert.equal(forwardWin.overlayCalls.at(-1).height, 36);
  assert.deepEqual(mediaWin.materialCalls, []);
  assert.deepEqual(mediaWin.bgColorCalls, []);

  manager.broadcastToAllWindows('desktop:settingsChanged', { windowBaseSurface: 'solid' });
  assert.deepEqual(mainSent.at(-1), ['desktop:settingsChanged', { windowBaseSurface: 'solid' }]);
  assert.deepEqual(popoutWin.sentEvents.at(-1), ['desktop:settingsChanged', { windowBaseSurface: 'solid' }]);
  assert.deepEqual(forwardWin.sentEvents.at(-1), ['desktop:settingsChanged', { windowBaseSurface: 'solid' }]);

  // Win10 fallback never calls setBackgroundMaterial
  micaSupported = false;
  manager.setBaseSurface('clear');
  await manager.openSessionChatWindow({ account: 'acc', username: 'peer2' });
  const win10Popout = windows.at(-1);
  assert.equal(win10Popout.options.backgroundColor, '#121e1a');
  assert.deepEqual(win10Popout.materialCalls, []);

  manager.dispose();
});
