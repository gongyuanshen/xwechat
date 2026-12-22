const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { EventEmitter, once } = require('node:events');
const { parseDesktopSettingsText, validateCloseBehavior, validateDesktopSettings, notificationSettingsView, updateNotificationSettings } = require('../src/desktop-settings.cjs');
const { normalizeDirectoryPath } = require('../src/output-dir.cjs');
const { isBlockedPort, validateBackendPort } = require('../src/backend-startup.cjs');
const { buildPopoutUrl, validateSessionTarget } = require('../src/window-manager.cjs');

const source = fs.readFileSync(path.join(__dirname, '../src/main.cjs'), 'utf8');
function section(start, end) {
  const first = source.indexOf(start);
  const last = source.indexOf(end, first);
  assert.ok(first >= 0 && last > first);
  return source.slice(first, last);
}

function settingsContext(overrides = {}) {
  const context = {
    desktopSettings: null,
    DEFAULT_BACKEND_PORT: 10392,
    getDesktopSettingsPath: () => '/isolated/settings.json',
    fs: { existsSync: () => true, readFileSync: () => '{}' },
    parseDesktopSettingsText, validateCloseBehavior, validateDesktopSettings, notificationSettingsView, updateNotificationSettings, normalizeDirectoryPath,
    normalizePendingOutputDirValue: value => value == null ? null : normalizeDirectoryPath(value),
    logMain() {},
    writeDesktopSettingsFileAtomic() {},
    ...overrides,
  };
  vm.createContext(context);
  vm.runInContext(section('function loadDesktopSettings()', 'async function applyOutputDirChange('), context);
  return context;
}

test('invalid settings and read failures stay errors instead of being cached as defaults', () => {
  for (const readFileSync of [() => '{broken', () => { throw new Error('read denied'); }]) {
    const context = settingsContext({ fs: { existsSync: () => true, readFileSync } });
    assert.throws(() => context.loadDesktopSettings());
    assert.equal(context.desktopSettings, null);
    assert.throws(() => context.loadDesktopSettings());
  }
});

test('failed setting writes do not change the in-memory state', () => {
  const failure = new Error('disk full');
  const context = settingsContext({ writeDesktopSettingsFileAtomic() { throw failure; } });
  assert.equal(context.getCloseBehavior(), 'tray');
  assert.throws(() => context.setCloseBehavior('exit'), error => error === failure);
  assert.equal(context.getCloseBehavior(), 'tray');
  assert.throws(() => context.setPendingOutputDirSetting(path.resolve('pending-output')), error => error === failure);
  assert.equal(context.desktopSettings.pendingOutputDir, null);
});

test('directory picker owns its modal and separates cancellation from failure', async () => {
  const owner = {};
  const selected = path.resolve('isolated-selection');
  const failure = new Error('native picker unavailable');
  const log = [];
  let handle, next;
  const context = vm.createContext({ path, mainWindow: owner, screenLocked: false, isQuitting: false,
    ipcMain: { handle: (_channel, fn) => { handle = fn; } }, logMain: message => log.push(message),
    dialog: { showOpenDialog: async (parent, options) => {
      assert.equal(parent, owner);
      assert.equal(options.title, '选择导出目录');
      assert.deepEqual([...options.properties], ['openDirectory', 'createDirectory']);
      return next();
    } },
  });
  vm.runInContext(section('  ipcMain.handle("dialog:chooseDirectory"', '  ipcMain.handle("dialog:chooseImage"'), context);
  const choose = () => handle({}, { title: '选择导出目录' });
  context.screenLocked = true;
  await assert.rejects(choose(), /无法从桌面窗口选择目录/);
  context.screenLocked = false;
  next = () => ({ canceled: true, filePaths: [] });
  assert.equal((await choose()).canceled, true);
  next = () => ({ canceled: false, filePaths: [selected] });
  assert.equal((await choose()).filePaths[0], selected);
  next = () => ({ canceled: false, filePaths: ['relative'] });
  await assert.rejects(choose(), /未返回有效的目录选择结果/);
  next = () => { throw failure; };
  await assert.rejects(choose(), error => error === failure);
  assert.deepEqual(log, ['[main] dialog:chooseDirectory failed: native picker unavailable']);
});

test('notification settings and click targets are available only to the trusted main frame', () => {
  const handlers = new Map();
  const sent = [];
  const mainFrame = { url: 'http://127.0.0.1:10392/chat/a' };
  const webContents = { mainFrame, send: (...args) => sent.push(args) };
  const popupFrame = { url: 'http://127.0.0.1:10392/chat/a?popout=1&account=injected' };
  const popup = {
    webContents: { mainFrame: popupFrame }, __sessionAccount: 'a', __sessionUsername: 'a',
  };
  let activeChat = { account: 'a', username: 'a-peer' };
  const context = settingsContext({
    URL, mainWindow: { webContents }, chatMinutesScopeEpoch: 0, backendChange: null,
    aiNotifications: { takeTarget: () => ({ account: 'b', matter_id: 'b'.repeat(32) }) },
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) },
    getDesktopUiUrl: () => 'http://127.0.0.1:10392/',
    chatNotifications: { invalidatePresentation() {}, getActiveAccount: () => 'a', takeTarget: () => ({ account: 'a', username: 'a-peer' }),
      getActiveChat: () => activeChat, setActiveChat: value => { activeChat = value; } },
    trayManager: { refresh() {} },
    windowManager: { getPopoutWindows: () => [popup], openSessionChatWindow: target => target },
    validateSessionTarget, appLock: null, screenLocked: false,
  });
  context.loadDesktopSettings();
  vm.runInContext(section('function isTrustedDesktopFrame(', 'function registerWindowIpc()'), context);
  context.registerChatNotificationIpc();
  const trusted = { sender: webContents, senderFrame: mainFrame };
  const lookUp = handlers.get('chat:takeNavigation');
  const takeReminder = handlers.get('ai:takeNavigation');
  for (const event of [
    { sender: {}, senderFrame: mainFrame },
    { sender: webContents, senderFrame: { ...mainFrame } },
    { sender: webContents, senderFrame: null },
  ]) {
    assert.throws(() => lookUp(event), /只允许桌面主窗口/);
    assert.throws(() => takeReminder(event), /只允许桌面主窗口/);
  }
  mainFrame.url = 'https://untrusted.example/';
  assert.throws(() => lookUp(trusted), /只允许桌面主窗口/);
  mainFrame.url = 'http://127.0.0.1:10392/';
  assert.equal(lookUp(trusted).account, 'a');
  assert.equal(takeReminder(trusted).account, 'b');
  for (const [flag, value] of [['screenLocked', true], ['backendChange', Promise.resolve()]]) {
    const previous = context[flag];
    context[flag] = value;
    assert.equal(lookUp(trusted), null);
    assert.equal(takeReminder(trusted), null);
    context[flag] = previous;
  }
  context.privacyModeEnabled = false
  const preview = handlers.get('notifications:previewKeywords')
  context.notificationSettingsForAccount = require('../src/desktop-settings.cjs').notificationSettingsForAccount
  context.previewKeywordNotification = require('../src/chat-notifications.cjs').previewKeywordNotification
  const trial = { account: 'a', username: 'a-peer', keywords: ['deadline'], sample: 'a deadline', mention: false }
  assert.equal(preview(trusted, trial), '[关键词：deadline] a deadline')
  assert.throws(() => preview(trusted, { ...trial, account: 'b' }), /账号/)
  assert.equal(Object.keys(context.desktopSettings.notificationFilters).length, 0)
  const set = handlers.get('notifications:setSettings');
  const get = handlers.get('notifications:getSettings');
  assert.throws(() => set(trusted, { account: 'a', patch: { mode: 'invalid' } }), /不支持的通知模式/);
  assert.throws(() => get(trusted, 'b'), /账号/);
  assert.throws(() => set(trusted, { account: 'b', patch: { mode: 'all' } }), /账号/);
  assert.throws(() => set(trusted, { patch: { mode: 'all' } }), /账号/);
  context.screenLocked = true;
  assert.throws(() => get(trusted, 'a'), /锁定/);
  context.screenLocked = false;
  assert.equal(context.desktopSettings.notifications.mode, 'all');
  assert.equal(sent.length, 0);
  assert.equal(set(trusted, { account: 'a', patch: { mode: 'whitelist', whitelist: ['a-peer'] } }).mode, 'whitelist');
  assert.equal(sent.length, 0, 'only the requesting settings view should receive the account lists');
  assert.equal(get(trusted, 'a').whitelist[0], 'a-peer');
  assert.equal(context.desktopSettings.notifications.mode, 'all');
  context.chatNotifications.getActiveAccount = () => 'b';
  assert.doesNotMatch(JSON.stringify(get(trusted, 'b')), /a-peer/);
  assert.throws(() => set(trusted, { account: 'a', patch: { whitelist: [] } }), /账号/);
  context.chatNotifications.getActiveAccount = () => 'a';
  context.writeDesktopSettingsFileAtomic = () => { throw new Error('disk full'); };
  assert.throws(() => set(trusted, { account: 'a', patch: { mode: 'all' } }), /disk full/);
  assert.equal(get(trusted, 'a').mode, 'whitelist');
  assert.equal(sent.length, 0);
  const popupEvent = { sender: popup.webContents, senderFrame: popupFrame };
  assert.throws(() => set(popupEvent, { mode: 'all' }), /只允许桌面主窗口/);
  const open = handlers.get('window:openSessionChatWindow');
  assert.throws(() => open(trusted, { account: 'b', username: 'a' }), /账号不一致/);
  assert.equal(open(trusted, { account: 'a', username: 'a' }).account, 'a');
  context.backendChange = Promise.resolve();
  assert.throws(() => open(trusted, { account: 'a', username: 'a' }), /后端正在切换/);
  context.backendChange = null;
  const setActiveChat = handlers.get('chat:setActiveChat');
  setActiveChat(trusted, { account: 'a', username: 'a-peer' });
  setActiveChat(trusted, { account: 'b', username: 'wrong-scope' });
  assert.equal(context.chatMinutesScopeEpoch, 0);
  setActiveChat(trusted, { account: 'a', username: 'next-chat' });
  setActiveChat(trusted, { account: 'a', username: 'next-chat' });
  assert.equal(context.chatMinutesScopeEpoch, 1);
  setActiveChat(trusted, { account: 'a', username: 'a-peer' });
  assert.equal(context.chatMinutesScopeEpoch, 2);
  const pinned = handlers.get('window:getSessionContext');
  assert.equal(pinned(popupEvent).account, 'a');
  assert.equal(context.requireChatToolWindow(popupEvent), popup);
  context.screenLocked = true;
  assert.throws(() => pinned(popupEvent), /锁定/);
  assert.throws(() => handlers.get('app:setSilentStart')(trusted, true), /锁定/);
  assert.throws(() => context.requireChatToolWindow(popupEvent), /已解锁/);
  context.screenLocked = false;
  popupFrame.url = 'http://127.0.0.1:10392/chat/another';
  assert.throws(() => pinned(popupEvent), /没有固定会话/);
  let cancellations = 0;
  context.windowManager.cancelPendingOpens = () => ++cancellations;
  context.chatNotifications.setActiveAccount = account => { context.chatNotifications.getActiveAccount = () => account; };
  for (const account of ['a', 'b', 'b', 'a']) handlers.get('chat:setActiveAccount')(trusted, account);
  assert.equal(cancellations, 2);
});

test('group popouts keep their pinned identity through Nuxt URL normalization, not a change of session', () => {
  const handlers = new Map();
  const base = 'http://127.0.0.1:3000/';
  const target = { account: 'one', username: 'group@chatroom' };
  const url = buildPopoutUrl(base, target);
  const frame = { url };
  const event = { sender: { mainFrame: frame }, senderFrame: frame };
  const overlays = [];
  const popup = {
    webContents: event.sender, __sessionAccount: target.account, __sessionUsername: target.username,
    setTitleBarOverlay: options => overlays.push(options),
  };
  const context = settingsContext({
    URL, mainWindow: null, appLock: null, screenLocked: false, desktopLockEpoch: 0, DESKTOP_TITLEBAR_HEIGHT: 32,
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler), on() {} },
    BrowserWindow: { fromWebContents: contents => contents === popup.webContents ? popup : null },
    getDesktopUiUrl: () => base, windowManager: { getPopoutWindows: () => [popup] },
  });
  vm.runInContext(section('function normalizeTitleBarTheme(', 'const gotSingleInstanceLock') +
    section('function isTrustedDesktopFrame(', 'async function ensureBackendReadyWithFallback('), context);
  context.registerWindowIpc();
  const pinned = handlers.get('window:getSessionContext');
  const theme = handlers.get('window:setTitleBarTheme');
  for (const current of [url, url.replace('%40', '@').replace('account=one', 'account=other')]) {
    frame.url = current;
    assert.deepEqual({ ...pinned(event) }, target);
    assert.equal(theme(event, 'dark'), true);
    assert.throws(() => handlers.get('perf:getStatus')(event), /只允许已解锁的桌面主窗口/);
  }
  const denied = candidate => {
    assert.throws(() => pinned(candidate), /没有固定会话/);
    assert.throws(() => theme(candidate, 'light'), /受信任/);
  };
  denied({ ...event, senderFrame: { ...frame } });
  denied({ ...event, sender: { mainFrame: frame } });
  for (const current of [
    url.replace(':3000', ':3001'), url.replace('/chat/', '/contacts/'), url.replace('group', 'other'),
    url.replace('%40', '%2540'), url.replace('%40', '%2F'), url.replace('%40', '%ZZ'),
    url.replace('chatroom?', 'chatroom/extra?'),
  ]) {
    frame.url = current;
    denied(event);
  }
  frame.url = url;
  context.screenLocked = true;
  assert.throws(() => pinned(event), /锁定/);
  assert.throws(() => theme(event, 'light'), /锁定/);
  assert.equal(overlays.length, 2);
});

test('silent startup waits for load, honors a launch-time reveal, and stays reachable when tray setup fails', async () => {
  for (const scenario of ['hidden', 'reveal', 'failed-tray']) {
    const effects = [];
    const win = { isDestroyed: () => false };
    const context = {
      mainWindow: null, mainWindowLoaded: false, mainWindowLaunchPromise: null, userRequestedShowDuringStartup: false,
      appLock: null, appUnlockWindow: null, screenLocked: false,
      ensureBackendReadyWithFallback: async () => {},
      createMainWindow: () => win, getDesktopUiUrl: () => 'http://localhost:3000/',
      loadWithRetry: async () => {
        effects.push('loaded');
        if (scenario === 'reveal') context.userRequestedShowDuringStartup = true;
      },
      showMainWindow: () => { if (!context.mainWindow) return false; effects.push('show'); return true; },
      windowManager: { hideMainToTray() {
        if (scenario === 'failed-tray') throw new Error('tray unavailable');
        effects.push('hide');
      } },
      dialog: { showErrorBox: (_title, message) => effects.push(message) },
      debugEnabled: () => false, logMain() {},
    };
    vm.createContext(context);
    vm.runInContext(section('async function ensureMainWindowReady(', 'async function main()'), context);
    assert.equal(await context.ensureMainWindowReady({ silent: true }), win);
    assert.deepEqual(effects, {
      hidden: ['loaded', 'hide'],
      reveal: ['loaded', 'show'],
      'failed-tray': ['loaded', 'show', 'tray unavailable'],
    }[scenario]);
  }
});

test('only the unexpected loss of the current approved backend reports an outage', () => {
  const helpers = section('function getBackendFaultLogPath(', 'function startBackend(');
  const listen = section('  proc.on("exit", (code, signal) => {', '  return backendProc;');
  for (const situation of ['loading UI', 'active', 'before approval', 'planned stop', 'quitting', 'stale']) {
    const proc = new EventEmitter();
    const notices = [], disconnects = [];
    const current = situation !== 'stale';
    const context = {
      fs, path, Buffer, process,
      app: { isPackaged: true },
      backendFaultLogPath: '',
      backendStartedAtMs: Date.now(),
      proc, backendProc: current ? proc : {}, mainWindowLoaded: situation !== 'loading UI',
      isQuitting: situation === 'quitting',
      appLock: {
        getState: () => ({ backendSynced: !['before approval', 'planned stop'].includes(situation) }),
        backendDisconnected: () => disconnects.push(true),
      },
      dialog: {
        showErrorBox: () => assert.fail('must use non-blocking showMessageBox instead of showErrorBox'),
        showMessageBox: (...args) => {
          const opts = args.length === 2 ? args[1] : args[0];
          notices.push(opts.detail || opts.message);
          return Promise.resolve({ response: 0 });
        },
      },
      logMain() {}, console: { log() {} },
    };
    vm.runInNewContext(`${helpers}\n${listen}`, context);
    proc.emit('exit', 1, null);
    assert.equal(disconnects.length, Number(current), situation);
    assert.equal(context.backendProc === null, current, situation);
    assert.equal(notices.length, Number(['loading UI', 'active'].includes(situation)), situation);
    if (notices.length) assert.match(notices[0], /code=1[\s\S]*重新启动/);
  }
});

test('desktop vault refusal stops the exact backend without retrying another port or creating a renderer', async () => {
  const effects = [];
  const failure = new Error('vault mismatch');
  const context = {
    backendProc: { exitCode: null }, app: { isPackaged: true },
    getBackendStartupTimeoutMs: () => 12000,
    startBackend: () => effects.push('spawn'), waitForBackend: async () => effects.push('health'),
    appLock: { confirmBackendStartup: async () => { effects.push('vault'); throw failure; } },
    stopBackendAndWait: async () => { effects.push('stop'); return true; },
    isPortAvailable: () => assert.fail('not a bind failure'),
    mainWindow: null, mainWindowLaunchPromise: null, showMainWindow: () => false,
    createMainWindow: () => assert.fail('renderer must never be created'),
  };
  vm.createContext(context);
  vm.runInContext(section('async function confirmDesktopBackend(', 'function httpGet('), context);
  vm.runInContext(section('async function ensureBackendReadyWithFallback(', 'async function main()'), context);
  await assert.rejects(context.ensureMainWindowReady(), err => err === failure);
  assert.deepEqual(effects, ['spawn', 'health', 'vault', 'stop']);
});

test('maintenance does not spawn while the old backend handle is still live', async () => {
  const context = { backendProc: { exitCode: null }, appLockMaintenance: null, isQuitting: false,
    backendChange: null, outputDirChangeInProgress: false,
    fs: { realpathSync: { native: value => value } }, resolveOutputDir: () => '/isolated/out',
    resolveDataDir: () => '/isolated', stopBackendAndWait: async () => true,
    invokeAppLockMaintenance: () => assert.fail('worker must not start with a live backend'),
  };
  vm.createContext(context);
  vm.runInContext(section('function runOfflineAppLockMigration(', 'async function stopBackendAndWait('), context);
  await assert.rejects(context.runOfflineAppLockMigration({ mode: 'seal' }), /未能确认原后端进程已停止/);
  assert.equal(context.appLockMaintenance, null);
});

test('matched sealed startup waits for password success before creating or loading an ordinary renderer', async () => {
  const effects = [];
  let locked = true;
  let authorize;
  let entered;
  const pendingUnlock = new Promise(resolve => { entered = resolve; });
  const gate = new Promise(resolve => { authorize = resolve; });
  const win = { isDestroyed: () => false };
  const context = {
    mainWindow: null, mainWindowLoaded: false, mainWindowLaunchPromise: null, screenLocked: false,
    appLock: { isLocked: () => locked },
    appUnlockWindow: {
      waitForUnlock: () => { effects.push('unlock-window'); entered(); return gate; },
      dismiss: () => { assert.equal(context.mainWindow, win); effects.push('dismiss'); },
    },
    ensureBackendReadyWithFallback: async () => effects.push('backend verified'),
    showMainWindow: () => { if (!context.mainWindowLoaded) return false; assert.equal(locked, false); effects.push('show'); return true; },
    createMainWindow: () => { effects.push('create'); return win; },
    getDesktopUiUrl: () => 'http://127.0.0.1:10392/',
    loadWithRetry: async () => effects.push('load'), debugEnabled: () => false, logMain() {},
  };
  vm.createContext(context);
  vm.runInContext(section('async function ensureMainWindowReady(', 'async function main()'), context);
  const loading = context.ensureMainWindowReady({ silent: true });
  await pendingUnlock;
  assert.deepEqual(effects, ['backend verified', 'unlock-window']);
  locked = false;
  authorize();
  assert.equal(await loading, win);
  assert.deepEqual(effects, ['backend verified', 'unlock-window', 'create', 'dismiss', 'load', 'show']);
});

test('ordinary IPC denies another window and discards results across a lock generation', async () => {
  const handlers = new Map();
  let locked = false;
  let finish;
  const effects = [];
  const context = {
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) }, mainWindow: {},
    registerChatNotificationIpc() {}, registerDiagnosticsIpc() {}, desktopLockEpoch: 0, screenLocked: false,
    appLock: { isLocked: () => locked }, isTrustedDesktopFrame: event => event.type === 'main',
    trustedSessionWindow: event => event.type === 'chat',
    registerOrdinaryWindowIpc(ipc) {
      ipc.handle('app:openOutputDir', () => { effects.push('start'); return new Promise(resolve => { finish = resolve; }); });
      ipc.handle('dialog:chooseFile', () => { effects.push('allowed chat'); });
    },
  };
  vm.createContext(context);
  vm.runInContext(section('function registerWindowIpc()', 'function registerOrdinaryWindowIpc('), context);
  context.registerWindowIpc();
  const output = handlers.get('app:openOutputDir');
  assert.throws(() => output({ type: 'unlock' }), /受信任/);
  assert.throws(() => output({ type: 'chat' }), /受信任/);
  context.screenLocked = true;
  assert.throws(() => output({ type: 'main' }), /已锁定/);
  assert.throws(() => handlers.get('dialog:chooseFile')({ type: 'chat' }), /已锁定/);
  context.screenLocked = false;
  handlers.get('dialog:chooseFile')({ type: 'chat' });
  const inFlight = output({ type: 'main' });
  locked = true;
  ++context.desktopLockEpoch;
  assert.throws(() => output({ type: 'main' }), /已锁定/);
  locked = false;
  finish('path receipt');
  await assert.rejects(inFlight, /先前的桌面操作已失效/);
  assert.deepEqual(effects, ['allowed chat', 'start']);
});

test('tray settings wait for the live renderer, expire on lock and report native reveal errors', async () => {
  const effects = [];
  const win = {
    isDestroyed: () => false, isMinimized: () => false, setSkipTaskbar() {}, focus() {},
    show() { throw new Error('native show failed'); },
    webContents: { send: channel => effects.push(channel) },
  };
  let finish;
  const context = { mainWindow: win, mainWindowLoaded: false, screenLocked: false, isQuitting: false,
    mainWindowLaunchPromise: new Promise(resolve => { finish = resolve; }), appLockSettingsWindow: null,
    appLock: { isLocked: () => false }, desktopLockEpoch: 0, appLockMaintenance: null, appUnlockWindow: null,
    logMain() {}, dialog: { showErrorBox: (_title, message) => effects.push(message) } };
  vm.createContext(context);
  vm.runInContext(section('function showMainWindow(', 'function requestQuit('), context);
  const pending = context.requestMainWindow('tray-settings');
  assert.deepEqual(effects, []);
  context.desktopLockEpoch++;
  finish(win);
  await pending;
  assert.deepEqual(effects, []);
  await context.requestMainWindow('tray-settings');
  assert.deepEqual(effects, ['app:openSettings']);
  context.mainWindowLoaded = true;
  context.mainWindowLaunchPromise = null;
  await context.requestMainWindow('tray-settings');
  assert.deepEqual(effects, ['app:openSettings', '无法打开主窗口：native show failed']);
});

test('hidden renderer cannot reveal during loading or application lock and keeps the same draft window', () => {
  let locked = false;
  const lifecycle = [];
  const win = { isDestroyed: () => false, isMinimized: () => false, setSkipTaskbar() {},
    show() { lifecycle.push('show'); }, focus() {}, hide() { lifecycle.push('hide'); }, setContentProtection() {},
    webContents: { closeDevTools() {}, send(channel) { lifecycle.push(channel); } } };
  const context = { mainWindow: win, mainWindowLoaded: false, screenLocked: false, isQuitting: false,
    appLockSettingsWindow: null, appLock: { isLocked: () => locked },
    auxiliaryWindows: new Set(), desktopLockEpoch: 0, appLockRendererLocked: false,
    trayManager: null, aiNotifications: null, chatNotifications: null,
    windowManager: {
      broadcastToAllWindows(channel, value) { lifecycle.push([channel, value]); },
      setPopoutsLocked(value) { lifecycle.push(value ? 'popouts hide' : 'popouts restore'); }, getPopoutWindows: () => [],
    } };
  vm.createContext(context);
  vm.runInContext(section('function showMainWindow(', 'function isMainWindowVisible('), context);
  assert.equal(context.showMainWindow(), false);
  context.mainWindowLoaded = true;
  locked = true;
  context.concealAppWindows({ locked });
  assert.equal(context.showMainWindow(), false);
  locked = false;
  context.screenLocked = true;
  context.concealAppWindows({ locked });
  assert.equal(context.showMainWindow(), false);
  assert.equal(lifecycle.at(-1), 'popouts hide', 'session lock still blocks renderer access');
  context.screenLocked = false;
  context.concealAppWindows({ locked });
  assert.equal(context.showMainWindow(), true);
  assert.equal(context.mainWindow, win);
  assert.deepEqual(lifecycle, [
    ['app:lock-changed', true], 'chat:minutes-access-revoked', 'hide', 'popouts hide',
    ['app:lock-changed', false], 'popouts restore', 'show',
  ]);
  const failures = [];
  context.logMain = line => failures.push(line);
  const reports = [];
  context.setImmediate = fn => reports.push(fn);
  context.dialog = { showErrorBox(title, message) { assert.doesNotMatch(message, /private/); } };
  context.chatNotifications = { onLockStateChange() { lifecycle.push('notifications withdrawn'); } };
  win.webContents.send = () => { throw new Error('private minutes'); };
  win.setContentProtection = () => { throw new Error('private title'); };
  locked = true;
  context.concealAppWindows({ locked });
  assert.deepEqual(lifecycle.slice(-3), ['hide', 'popouts hide', 'notifications withdrawn']);
  assert.equal(reports.length, 2);
  for (const report of reports) report();
  assert.equal(failures.length, 2);
  assert.doesNotMatch(failures.join(' '), /private/);
});

function captureContext(debuggerApi) {
  const context = { Buffer, nativeImage: {}, logMain() {} };
  vm.createContext(context);
  vm.runInContext(section('async function captureRegionToPngBuffer(', '// --- 零依赖 ZIP'), context);
  return () => context.captureRegionToPngBuffer({
    debugger: debuggerApi,
    capturePage() { assert.fail('Screenshot failure must not switch capture methods'); },
  }, { width: 100, height: 200, scale: 2 });
}

test('screenshot errors propagate and release the debugger session', async () => {
  let detached = 0;
  const failure = new Error('capture failed');
  const capture = captureContext({
    isAttached: () => false, attach() {}, detach() { detached++; },
    async sendCommand() { throw failure; },
  });
  await assert.rejects(capture(), error => error === failure);
  assert.equal(detached, 1);
});

test('successful capture preserves requested scale and an existing debugger session', async () => {
  const capture = captureContext({
    isAttached: () => true, detach() { assert.fail('Must not detach another session'); },
    async sendCommand(method, params) {
      assert.equal(method, 'Page.captureScreenshot');
      assert.equal(params.clip.scale, 2);
      return { data: Buffer.from('controlled image payload').toString('base64') };
    },
  });
  const result = await capture();
  assert.equal(result.buffer.toString(), 'controlled image payload');
  assert.equal(result.width, 200);
  assert.equal(result.height, 400);
});

function quitFixture({ request = async () => {}, choose = () => assert.fail('unexpected quit dialog') } = {}) {
  const app = new EventEmitter();
  const proc = new EventEmitter();
  const effects = [];
  let timer;
  const context = {
    app, backendProc: proc, appLockMaintenance: null, isQuitting: false, setImmediate,
    backendChange: null, outputDirChangeInProgress: false,
    appLock: { dispose() {}, backendDisconnected() {}, async requestBackendShutdown() {
      effects.push('shutdown');
      await request();
    } },
    chatNotifications: null, aiNotifications: null, aiDiagnostics: null, perfSampler: null,
    trayManager: null, windowManager: null, globalShortcut: { unregisterAll() {} },
    disposeAllWrappedBatches: () => effects.push('batches'), chatAttachmentTempDirectories: [],
    disposeChatAttachmentTemps: () => effects.push('attachments'),
    stopProcessTree: child => { assert.equal(child, proc); effects.push('force'); },
    setTimeout: callback => (timer = callback), clearTimeout: () => { timer = null; },
    dialog: {
      showMessageBox: async options => ({ response: await choose(options) }),
      showErrorBox: () => effects.push('error'),
    },
    logMain() {}, console,
  };
  app.exit = code => app.emit('exit', code);
  proc.once('exit', code => { proc.exitCode = code; context.backendProc = null; });
  vm.createContext(context);
  vm.runInContext(section('async function stopBackendAndWait(', 'async function confirmDesktopBackend('), context);
  vm.runInContext(section('let quitDrainPending', 'function handleStartupFailure('), context);
  return { effects, proc, context, timeout: () => timer(), exited: once(app, 'exit'),
    fire(name) {
      let prevented = false;
      app.emit(name, { preventDefault() { prevented = true; } });
      return prevented;
    },
  };
}

const nextTurn = () => new Promise(resolve => setImmediate(resolve));

function backendSettingFixture(options) {
  const f = quitFixture(options);
  const ipc = {};
  let port = 10392;
  Object.assign(f.context, {
    ipcMain: { handle: (key, fn) => { ipc[key] = fn; } }, appLockSettingsOperation: false,
    validateBackendPort, isPortAvailable: async () => true, getBackendPort: () => port,
    getBackendStartupTimeoutMs: () => 1000,
    getBackendBindHost: () => '127.0.0.1', getDesktopUiUrl: () => 'http://127.0.0.1:' + port,
    setBackendPortSetting: next => { f.effects.push('port:' + next); port = next; },
    getMcpLanAccessEnabled: () => false, getMcpAccessInfo: () => ({}),
    setMcpLanAccessSetting: next => f.effects.push('lan:' + next),
    stopBackend: () => { f.effects.push('force'); f.proc.emit('exit', 1); },
    startBackend: () => f.effects.push('start:' + port),
    waitForDesktopBackend: async () => f.effects.push('ready'),
  });
  f.context.app.isPackaged = true;
  f.context.appLock.isEnabled = () => false;
  vm.runInContext(section('ipcMain.handle("backend:setPort"', 'ipcMain.handle("app:getVersion"'), f.context);
  return { ...f, port: (value = 10393) => ipc['backend:setPort'](null, value), lan: () => ipc['backend:setMcpLanAccess'](null, true) };
}

test('Fetch-blocked ports never reach startup, persistence or a backend restart', async () => {
  const f = backendSettingFixture();
  await assert.rejects(f.port(6679), /6679.*浏览器/);
  assert.deepEqual(f.effects, []);
  assert.throws(() => validateDesktopSettings({ backendPort: 6679 }), /6679/);
  const ctx = vm.createContext({
    app: { isPackaged: false }, process: { env: { WECHAT_TOOL_PORT: '6679' } },
    DEFAULT_BACKEND_PORT: 10392, isBlockedPort, validateBackendPort,
    isPortAvailable: async port => port >= 6679, getEphemeralPort: async () => 10080,
  });
  vm.runInContext(section('function getBackendPort()', 'function setBackendPortSetting('), ctx);
  vm.runInContext(section('async function chooseAvailablePort(', 'async function ensureBackendPortAvailableOnStartup('), ctx);
  assert.throws(() => ctx.getBackendPort(), /6679/);
  ctx.process.env.WECHAT_TOOL_PORT = '10392';
  assert.equal(ctx.getBackendPort(), 10392);
  assert.equal(await ctx.chooseAvailablePort(6678, '127.0.0.1'), 6680);
  assert.equal(await ctx.chooseAvailablePort(65536, '127.0.0.1'), null);
});

test('a port change drains the old address before persisting or starting the replacement', async () => {
  const f = backendSettingFixture();
  const result = f.port();
  await nextTurn();
  assert.deepEqual(f.effects, ['shutdown']);
  f.proc.emit('exit', 0);
  assert.equal((await result).port, 10393);
  assert.deepEqual(f.effects, ['shutdown', 'port:10393', 'start:10393', 'ready']);
});

test('an unconfirmed or failed drain never changes settings or launches another writer', async () => {
  for (const failure of ['rejected', 'timeout', 'abnormal']) {
    const f = backendSettingFixture({ request: async () => {
      if (failure === 'rejected') throw new Error('invalid receipt');
    } });
    const rejected = assert.rejects(f.lan(), /invalid receipt|未确认.*正常退出/);
    await nextTurn();
    if (failure === 'timeout') f.timeout();
    if (failure === 'abnormal') f.proc.emit('exit', 1);
    await rejected;
    assert.deepEqual(f.effects, ['shutdown']);
    assert.equal(f.context.backendChange, null);
  }
});

test('same-port maintenance resumes readers only after startup confirmation', async () => {
  const f = backendSettingFixture();
  f.context.windowManager = { cancelPendingOpens() { f.effects.push('cancel-pending'); }, broadcastToAllWindows(channel, value) {
    assert.equal(channel, 'app:backend-changing');
    f.effects.push(value ? 'suspend' : 'resume');
  } };
  const result = f.lan();
  await nextTurn();
  assert.deepEqual(f.effects, ['cancel-pending', 'suspend', 'shutdown']);
  f.proc.emit('exit', 0);
  await result;
  assert.deepEqual(f.effects, ['cancel-pending', 'suspend', 'shutdown', 'lan:true', 'start:10392', 'ready', 'resume']);
});

test('quitting during maintenance waits for the same drain and leaves settings unchanged', async () => {
  const f = backendSettingFixture();
  const quit = once(f.context.app, 'resume-quit');
  f.context.app.quit = () => f.context.app.emit('resume-quit');
  const cancelled = assert.rejects(f.port(), /正在退出/);
  await nextTurn();
  assert.equal(f.fire('before-quit'), true);
  f.proc.emit('exit', 0);
  await cancelled;
  await quit;
  assert.deepEqual(f.effects, ['shutdown']);
});

test('a popout stays on its original trusted origin until the user closes it', async () => {
  const f = backendSettingFixture();
  f.context.windowManager = { getPopoutWindows: () => [{}] };
  await assert.rejects(f.port(), /关闭.*独立会话窗口/);
  assert.deepEqual(f.effects, []);
});

test('backend change exposes restoration failures alongside the original startup error', async () => {
  const f = backendSettingFixture();
  let attempts = 0;
  f.context.waitForDesktopBackend = async () => { throw new Error(++attempts === 1 ? 'start failed' : 'restore failed'); };
  const failed = assert.rejects(f.port(), /start failed.*restore failed/);
  await nextTurn();
  f.proc.emit('exit', 0);
  await failed;
  assert.deepEqual(f.effects, ['shutdown', 'port:10393', 'start:10393', 'port:10392', 'start:10392']);
});

test('a failed atomic port write reopens the original backend without another write', async () => {
  const f = backendSettingFixture();
  f.context.setBackendPortSetting = () => { f.effects.push('write'); throw new Error('disk full'); };
  const failed = assert.rejects(f.port(), /disk full/);
  await nextTurn();
  f.proc.emit('exit', 0);
  await failed;
  assert.deepEqual(f.effects, ['shutdown', 'write', 'start:10392', 'ready']);
});

test('quit waits for the actual backend exit before cleaning attachments, even on repeated quit', async () => {
  const f = quitFixture();
  assert.equal(f.fire('before-quit'), false);
  assert.deepEqual(f.effects, []);
  assert.equal(f.fire('will-quit'), true);
  assert.equal(f.fire('before-quit'), true);
  assert.equal(f.fire('will-quit'), true);
  await nextTurn();
  assert.deepEqual(f.effects, ['shutdown']);
  f.proc.emit('exit', 0);
  assert.deepEqual(await f.exited, [0]);
  assert.deepEqual(f.effects, ['shutdown', 'batches', 'attachments']);
});

test('a rejected shutdown only retries by explicit choice and never reports an abnormal exit as clean', async () => {
  let requests = 0;
  const f = quitFixture({
    request: async () => { if (++requests === 1) throw new Error('invalid receipt'); },
    choose: options => { assert.match(options.detail, /invalid receipt/); return 0; },
  });
  f.fire('will-quit');
  await nextTurn();
  assert.equal(requests, 2);
  f.proc.emit('exit', 1);
  assert.deepEqual(await f.exited, [1]);
  assert.deepEqual(f.effects, ['shutdown', 'shutdown', 'error', 'batches', 'attachments']);
});

test('waiting after an accepted shutdown does not resubmit; force requires explicit confirmation', async () => {
  let prompts = 0;
  const f = quitFixture({ choose: options => {
    assert.equal(options.defaultId, 0);
    assert.equal(options.cancelId, 0);
    return prompts++;
  } });
  f.fire('will-quit');
  await nextTurn();
  f.timeout();
  await nextTurn();
  assert.deepEqual(f.effects, ['shutdown']);
  f.timeout();
  assert.deepEqual(await f.exited, [1]);
  assert.deepEqual(f.effects, ['shutdown', 'force', 'batches', 'attachments']);
});

test('packaged renderer logging requires debug opt-in and never appends the chat URL', () => {
  const lines = [];
  const ipcMain = new EventEmitter();
  const process = { env: {}, argv: [] };
  const app = { isPackaged: true };
  const context = vm.createContext({ app, ipcMain, process, nowIso: () => 'now',
    appendRendererDebugLog: line => lines.push(line) });
  vm.runInContext(section('function debugEnabled()', 'function registerDebugShortcuts()'), context);
  vm.runInContext(section('function stringifyDebugDetails(', 'function setupRendererConsoleLogging('), context);
  vm.runInContext(section('ipcMain.on("debug:log"', 'ipcMain.handle("backend:getPort"'), context);
  const url = 'http://127.0.0.1/chat/private-room?account=private-account';
  const emit = () => ipcMain.emit('debug:log', { sender: { getURL: () => url } },
    { scope: 'chat-search', message: 'search-senders:end', url, details: { optionCount: 4 } });
  emit();
  assert.equal(lines.length, 0);
  process.env.WECHAT_DESKTOP_DEBUG = '1';
  emit();
  assert.equal(lines.length, 1);
  assert.match(lines[0], /chat-search.*search-senders:end.*"optionCount":4/);
  assert.doesNotMatch(lines[0], /private-|127\.0\.0\.1/);
});

test('startup failures remain visible when settings or the log directory cannot be read', () => {
  for (const cause of [new SyntaxError('settings JSON is corrupt'), new Error('userData access denied')]) {
    const reported = [];
    const errors = [];
    let quit = 0;
    const context = {
      console: { error: (...args) => errors.push(args) },
      getMainLogPath() { throw new Error('log directory access denied'); },
      getUserDataDir() { assert.fail('Error reporting must not retry failed directory setup'); },
      resolveOutputDir() { assert.fail('Error reporting must not reload failed settings'); },
      dialog: { showErrorBox: (...args) => reported.push(args) },
      app: { quit() { quit++; } },
    };
    vm.createContext(context);
    vm.runInContext(section('function logMain(', 'function getDesktopSettingsPath('), context);
    vm.runInContext(section('function handleStartupFailure(', 'if (gotSingleInstanceLock)'), context);
    context.handleStartupFailure(cause);
    assert.equal(reported.length, 1);
    assert.ok(reported[0][1].includes(cause.message));
    assert.equal(errors[0][0], cause);
    assert.equal(errors[1][1].message, 'log directory access denied');
    assert.equal(quit, 1);
  }
});

test('failure to display the startup error still initiates application shutdown', () => {
  let quit = 0;
  const context = {
    console: { error() {} }, logMain() {},
    dialog: { showErrorBox() { throw new Error('dialog unavailable'); } },
    app: { quit() { quit++; } },
  };
  vm.createContext(context);
  vm.runInContext(section('function handleStartupFailure(', 'if (gotSingleInstanceLock)'), context);
  assert.throws(() => context.handleStartupFailure(new Error('startup failed')), /dialog unavailable/);
  assert.equal(quit, 1);
});

test('annual captures pin the local selection until commit; a changed version or lock discards output', async t => {
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'wrapped-capture-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const actions = new Map(), logs = [], revealed = [];
  const scope = { account: 'test+owner', exclusionVersion: 'a'.repeat(64) };
  let version = scope.exclusionVersion;
  const server = require('node:http').createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (url.pathname !== '/api/wrapped/annual/exclusions' || url.searchParams.get('account') !== scope.account) {
      res.writeHead(404).end();
      return;
    }
    res.end(JSON.stringify({ account: scope.account, exclusionVersion: version, excludedCount: 1 }));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const ctx = {
    fs, path, Buffer, URL, fetch, AbortSignal, crypto: require('node:crypto'), crc32: require('node:zlib').crc32,
    ipcMain: { handle: (name, handler) => actions.set(name, handler) },
    app: { getPath: () => dir }, shell: { showItemInFolder: file => revealed.push(file) },
    desktopLockEpoch: 0, appLock: null, screenLocked: false,
    logMain: message => logs.push(message), getBackendPort: () => server.address().port, resolveOutputDir: () => dir,
  };
  vm.runInNewContext(
    section('function sanitizeCaptureName(', 'function isTrustedDesktopFrame(')
    + section('function requireCurrentDesktopAccess(', 'function chatMinutesAccess(')
    + section('  ipcMain.handle("app:captureRegion"', '  ipcMain.handle("app:openExternalUrl"'), ctx);
  let duringCapture;
  const sender = {
    isDestroyed: () => false,
    debugger: {
      isAttached: () => true,
      sendCommand: async () => {
        duringCapture?.();
        return { data: Buffer.from('fixture screenshot').toString('base64') };
      },
    },
  };
  const invoke = (name, options) => actions.get('app:' + name)({ sender }, { width: 8, height: 8, ...options });
  assert.match((await invoke('wrappedBatchBegin', {})).error, /缺少有效账号/);
  const { batchId } = await invoke('wrappedBatchBegin', scope);
  assert.ok(batchId);
  assert.equal((await invoke('wrappedBatchCapture', { batchId, index: 0 })).ok, true);
  duringCapture = () => { version = 'b'.repeat(64); };
  assert.match((await invoke('captureRegion', scope)).error, /名单已变更/);
  assert.match((await invoke('wrappedBatchFinish', { batchId })).error, /名单已变更/);
  duringCapture = () => { ctx.desktopLockEpoch++; };
  assert.match((await invoke('captureRegion', { ...scope, exclusionVersion: version })).error, /应用已锁定/);
  assert.deepEqual(fs.readdirSync(dir), ['年度总结']);
  assert.deepEqual(fs.readdirSync(path.join(dir, '年度总结')), []);
  assert.deepEqual(revealed, []);
  assert.equal(logs.join('').includes(scope.account), false);
});

test('attachBackendStdio writes both stdout and stderr to backend-stdio.log and mirrors in dev mode', async t => {
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'backend-stdio-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const logPath = path.join(dir, 'backend-stdio.log');
  const mirroredOut = [];
  const mirroredErr = [];
  const ctx = {
    fs, path, Buffer,
    nowIso: () => '2026-12-17T08:00:00.000Z',
    logMain() {},
    process: {
      stdout: { write: chunk => mirroredOut.push(Buffer.from(chunk).toString('utf8')) },
      stderr: { write: chunk => mirroredErr.push(Buffer.from(chunk).toString('utf8')) },
    },
  };
  vm.createContext(ctx);
  vm.runInContext(section('function attachBackendStdio(', 'function repoRoot('), ctx);

  const proc = Object.assign(new EventEmitter(), {
    pid: 4321,
    killed: false,
    stdout: new EventEmitter(),
    stderr: new EventEmitter(),
  });
  ctx.attachBackendStdio(proc, logPath, { mirrorToConsole: true });
  proc.stdout.emit('data', Buffer.from('hello stdout\n'));
  proc.stderr.emit('data', Buffer.from('fatal stderr\n'));
  proc.emit('exit', 1, null);
  proc.emit('close', 1, null);
  await new Promise(resolve => setTimeout(resolve, 40));

  assert.deepEqual(mirroredOut, ['hello stdout\n']);
  assert.deepEqual(mirroredErr, ['fatal stderr\n']);
  const written = fs.readFileSync(logPath, 'utf8');
  assert.match(written, /\[backend:stdout\] hello stdout/);
  assert.match(written, /\[backend:stderr\] fatal stderr/);
  assert.match(written, /\[backend:exit\] code=1 signal=null pid=4321 killed=false/);
  assert.match(written, /\[backend:close\] code=1 signal=null/);
  assert.ok(written.indexOf('[backend:exit]') < written.indexOf('[backend:close]'));
});

test('unexpected dev-mode code=1 with silent backend_fault.log shows non-blocking external-kill hint', async t => {
  const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'backend-fault-hint-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const faultLogPath = path.join(dir, 'logs', 'backend_fault.log');
  fs.mkdirSync(path.dirname(faultLogPath), { recursive: true });

  const helpers = section('function getBackendFaultLogPath(', 'function startBackend(');
  const listen = section('  proc.on("exit", (code, signal) => {', '  return backendProc;');
  const startedAtMs = Date.parse('2026-12-17T09:28:52.000Z');
  fs.writeFileSync(
    faultLogPath,
    '[2026-12-17T08:16:03.000Z] [diagnostics.installed] pid=100 ppid=99 python=3.11.16\n' +
    '[2026-12-17T08:16:10.000Z] [atexit] pid=100 uptime_s=7.0 in_flight=[] recent=[]\n' +
    '[2026-12-17T09:28:52.520Z] [diagnostics.installed] pid=21000 ppid=24128 python=3.11.16\n',
    'utf8'
  );

  const logs = [];
  const calls = [];
  const visibleWin = { isDestroyed: () => false, isVisible: () => true };
  const proc = Object.assign(new EventEmitter(), { pid: 24088, killed: false });
  const ctx = {
    fs, path, Buffer,
    process: { platform: 'win32' },
    app: { isPackaged: false },
    mainWindow: visibleWin,
    backendFaultLogPath: faultLogPath,
    backendStartedAtMs: startedAtMs,
    proc, backendProc: proc, isQuitting: false,
    appLock: { getState: () => ({ backendSynced: true }), backendDisconnected() {} },
    dialog: {
      showErrorBox: () => assert.fail('must not block main loop with showErrorBox'),
      showMessageBox: (...args) => {
        calls.push(args);
        return Promise.resolve({ response: 0 });
      },
    },
    logMain: msg => logs.push(msg),
    console: { log() {} },
  };
  vm.createContext(ctx);
  vm.runInContext(`${helpers}\n${listen}`, ctx);

  // 1. Silent code=1 with only current-run [diagnostics.installed] -> triggers external-kill hint
  proc.emit('exit', 1, null);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].length, 2);
  assert.equal(calls[0][0], visibleWin);
  assert.equal(calls[0][1].type, 'error');
  assert.match(calls[0][1].detail, /外部软件强制结束/);
  assert.match(calls[0][1].detail, /python\.exe/);
  assert.ok(calls[0][1].detail.includes(faultLogPath));
  assert.ok(logs.some(line => line.includes('suspected external TerminateProcess')));

  // 2. Trailing exit/crash hook line -> NOT an external silent kill
  fs.appendFileSync(faultLogPath, '[2026-12-17T09:29:00.000Z] [os._exit] pid=21000 status=1\n', 'utf8');
  assert.deepEqual(
    { ...ctx.inspectSilentExternalPythonKill({
      code: 1, signal: null, isPackaged: false, platform: 'win32', faultLogPath, startedAtMs,
    }) },
    { suspected: false, reason: 'hook_recorded' }
  );

  // 3. Stale [diagnostics.installed] from an earlier run -> NOT attributed to current launch
  const stalePath = path.join(dir, 'logs', 'stale_fault.log');
  fs.writeFileSync(stalePath, '[2026-12-17T08:00:00.000Z] [diagnostics.installed] pid=1 ppid=0 python=3.11.16\n', 'utf8');
  assert.deepEqual(
    { ...ctx.inspectSilentExternalPythonKill({
      code: 1, signal: null, isPackaged: false, platform: 'win32', faultLogPath: stalePath, startedAtMs,
    }) },
    { suspected: false, reason: 'stale_installed_marker' }
  );

  // 4. Packaged mode or non-1 exit code or missing log -> not suspected
  assert.deepEqual(
    { ...ctx.inspectSilentExternalPythonKill({
      code: 1, signal: null, isPackaged: true, platform: 'win32', faultLogPath, startedAtMs,
    }) },
    { suspected: false, reason: 'not_applicable' }
  );
  assert.deepEqual(
    { ...ctx.inspectSilentExternalPythonKill({
      code: 3, signal: null, isPackaged: false, platform: 'win32', faultLogPath, startedAtMs,
    }) },
    { suspected: false, reason: 'not_applicable' }
  );
  assert.deepEqual(
    { ...ctx.inspectSilentExternalPythonKill({
      code: 1, signal: null, isPackaged: false, platform: 'win32', faultLogPath: path.join(dir, 'nope.log'), startedAtMs,
    }) },
    { suspected: false, reason: 'missing_fault_log' }
  );

  // 5. Hidden mainWindow does not bind dialog to invisible owner; rejected dialog logs error explicitly
  ctx.mainWindow = { isDestroyed: () => false, isVisible: () => false };
  const hiddenCalls = [];
  ctx.dialog.showMessageBox = (...args) => {
    hiddenCalls.push(args);
    return Promise.reject(new Error('dialog failed'));
  };
  await ctx.showUnexpectedBackendExitDialog({ detail: 'test detail' });
  assert.equal(hiddenCalls.length, 1);
  assert.equal(hiddenCalls[0].length, 1);
  assert.ok(logs.some(line => line.includes('backend exit dialog failed: dialog failed')));
});
