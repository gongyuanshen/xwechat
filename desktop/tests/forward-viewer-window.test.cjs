const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { EventEmitter } = require('node:events');
const {
  MAX_FORWARD_PAYLOAD_BYTES,
  MAX_FORWARD_RECORDS,
  buildForwardViewerUrl,
  validateForwardViewerPayload,
  createWindowManager,
} = require('../src/window-manager.cjs');

function forwardHarness({ baseUrl = 'http://127.0.0.1:10392/', logMain = () => {} } = {}) {
  const windows = [];
  const auxiliaryWindows = new Set();
  let locked = false;
  let desktopLockEpoch = 1;

  class BrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.id = windows.length + 1;
      this.options = options;
      this.sentEvents = [];
      this.devToolsClosed = false;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = handler => { this.openHandler = handler; };
      this.webContents.send = (channel, payload) => { this.sentEvents.push([channel, payload]); };
      this.webContents.closeDevTools = () => { this.devToolsClosed = true; };
      windows.push(this);
    }
    isDestroyed() { return !!this.destroyed; }
    isMinimized() { return false; }
    isVisible() { return this.visible === true; }
    loadURL(url) {
      this.url = new URL(url);
      this.webContents.mainFrame = { url };
      return new Promise((resolve, reject) => {
        this.resolveLoad = resolve;
        this.rejectLoad = reject;
      });
    }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() { this.focused = true; }
    destroy() {
      this.visible = false;
      this.destroyed = true;
      this.emit('closed');
    }
  }

  const manager = createWindowManager({
    BrowserWindow,
    getBaseUrl: () => baseUrl,
    isLocked: () => locked,
    auxiliaryWindows,
    getLockEpoch: () => desktopLockEpoch,
    logMain,
  });

  return {
    windows,
    auxiliaryWindows,
    manager,
    getEpoch: () => desktopLockEpoch,
    bumpEpoch: () => { desktopLockEpoch += 1; return desktopLockEpoch; },
    lock(value) {
      locked = value;
      if (value) desktopLockEpoch += 1;
      manager.setPopoutsLocked(value);
    },
  };
}

const samplePayload = (overrides = {}) => ({
  account: 'acc_main',
  title: '项目复盘合并转发',
  isChatRoom: true,
  privacyMode: false,
  records: [
    {
      id: 'r1',
      renderType: 'text',
      senderDisplayName: '张三',
      fullTime: '2026-04-01 10:00:00',
      content: '请核对报价单',
      fromnewmsgid: '9007199254740993001',
      anchor: 'message_0:Msg_1:1',
      imageUrl: 'https://evil.invalid/track.png',
    },
    {
      id: 'r2',
      renderType: 'chatHistory',
      senderDisplayName: '李四',
      title: '嵌套转发',
      children: [
        {
          id: 'r2-1',
          renderType: 'link',
          senderDisplayName: '法务小王',
          title: '条款文档',
          url: 'javascript:alert(1)',
          content: '附件已核对',
        },
      ],
    },
  ],
  ...overrides,
});

test('buildForwardViewerUrl enforces loopback local app origin and rejects external URLs', () => {
  assert.equal(buildForwardViewerUrl('http://127.0.0.1:10392/chat'), 'http://127.0.0.1:10392/forward-viewer?popout=1');
  assert.equal(buildForwardViewerUrl('http://localhost:3000/'), 'http://localhost:3000/forward-viewer?popout=1');
  assert.equal(buildForwardViewerUrl('http://[::1]:10392/'), 'http://[::1]:10392/forward-viewer?popout=1');

  for (const bad of ['https://example.com/', 'file:///C:/Windows/win.ini', 'javascript:alert(1)', 'not-a-url']) {
    assert.throws(() => buildForwardViewerUrl(bad), /本机应用地址/);
  }
});

test('validateForwardViewerPayload strips anchors/unsafe URLs and enforces size and count limits', () => {
  const sanitized = validateForwardViewerPayload(samplePayload());
  assert.equal(sanitized.account, 'acc_main');
  assert.equal(sanitized.records[0].imageUrl, '');
  assert.equal('fromnewmsgid' in sanitized.records[0], false);
  assert.equal('anchor' in sanitized.records[0], false);
  // javascript: URL is stripped cleanly.
  assert.equal(sanitized.records[1].children[0].url, '');

  assert.throws(() => validateForwardViewerPayload(null), /无效的合并转发内容/);
  assert.throws(() => validateForwardViewerPayload(samplePayload({ account: '../escape' })), /账号标识/);
  assert.throws(() => validateForwardViewerPayload(samplePayload({ records: [] })), /子记录为空/);

  const tooMany = Array.from({ length: MAX_FORWARD_RECORDS + 1 }, (_, i) => ({
    id: String(i),
    renderType: 'text',
    content: 'x',
  }));
  assert.throws(() => validateForwardViewerPayload(samplePayload({ records: tooMany })), /数量超过上限/);

  // Oversized UTF-8 payload is rejected before storing in memory.
  const hugeChunk = 'A'.repeat(65000);
  const hugeRecords = Array.from({ length: Math.ceil(MAX_FORWARD_PAYLOAD_BYTES / 65000) + 5 }, (_, i) => ({
    id: String(i),
    renderType: 'text',
    content: hugeChunk,
  }));
  assert.throws(() => validateForwardViewerPayload(samplePayload({ records: hugeRecords })), /超过独立窗口传输上限/);
});

test('forward viewer window registers in auxiliaryWindows, enforces URL guards, binds desktopLockEpoch, and clears immediately on lock or account switch', async () => {
  const rig = forwardHarness();

  const opening = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  assert.equal(rig.windows.length, 1);
  const win = rig.windows[0];

  // Immediately tracked in auxiliaryWindows and hidden until loaded.
  assert.equal(rig.auxiliaryWindows.has(win), true);
  assert.equal(win.visible, undefined);
  assert.deepEqual(win.options.webPreferences.additionalArguments, ['--xwechat-forward-window']);
  assert.equal(win.options.webPreferences.contextIsolation, true);
  assert.equal(win.options.webPreferences.nodeIntegration, false);
  assert.equal(win.url.pathname, '/forward-viewer');
  assert.equal(win.url.searchParams.get('popout'), '1');

  // Navigation and popup origin guards.
  let navPrevented = false;
  win.webContents.emit('will-navigate', { url: 'https://evil.example/phish', preventDefault() { navPrevented = true; } });
  assert.equal(navPrevented, true);
  let redirectPrevented = false;
  win.webContents.emit('will-redirect', { url: 'http://127.0.0.1:10392/chat', preventDefault() { redirectPrevented = true; } });
  assert.equal(redirectPrevented, true);
  assert.deepEqual(win.openHandler(), { action: 'deny' });

  win.resolveLoad();
  const opened = await opening;
  assert.equal(opened.ok, true);
  assert.equal(win.isVisible(), true);
  assert.equal(rig.auxiliaryWindows.has(win), true);

  // Main-process in-memory context read succeeds for current epoch.
  const ctx = rig.manager.getForwardViewerContext(win);
  assert.equal(ctx.title, '项目复盘合并转发');
  assert.equal(ctx.records[1].children[0].senderDisplayName, '法务小王');

  // Privacy mode sync updates active window and stored payload.
  rig.manager.setForwardViewerPrivacyMode(true);
  assert.deepEqual(win.sentEvents.at(-1), ['forward-viewer:privacy-changed', true]);
  assert.equal(rig.manager.getForwardViewerContext(win).privacyMode, true);

  // Lock immediately clears payload, notifies renderer, closes devtools, hides/destroys, and removes from auxiliaryWindows.
  rig.lock(true);
  assert.equal(win.isVisible(), false);
  assert.equal(win.isDestroyed(), true);
  assert.equal(win.devToolsClosed, true);
  assert.equal(rig.auxiliaryWindows.has(win), false);
  assert.deepEqual(rig.manager.getForwardViewerWindows(), []);
  assert.equal(win.sentEvents.some(([ch]) => ch === 'forward-viewer:clear'), true);
  assert.throws(() => rig.manager.getForwardViewerContext(win), /锁定|失效/);
  await assert.rejects(() => rig.manager.openForwardViewerWindow(samplePayload()), /锁定/);

  // Unlock and verify account-switch cleanup + stale-epoch protection.
  rig.lock(false);
  const opening2 = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  const win2 = rig.windows[1];
  win2.resolveLoad();
  await opening2;
  assert.equal(rig.auxiliaryWindows.has(win2), true);

  // If desktopLockEpoch advances without explicit destroy, context read STILL rejects stale epoch!
  rig.bumpEpoch();
  assert.throws(() => rig.manager.getForwardViewerContext(win2), /已失效/);
  assert.equal(rig.auxiliaryWindows.has(win2), false);

  // Open another window and clear on account switch.
  const opening3 = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  const win3 = rig.windows[2];
  win3.resolveLoad();
  await opening3;
  assert.equal(rig.auxiliaryWindows.has(win3), true);
  rig.manager.clearForwardViewerWindows('account-changed');
  assert.equal(win3.isVisible(), false);
  assert.equal(win3.isDestroyed(), true);
  assert.equal(rig.auxiliaryWindows.has(win3), false);
  assert.throws(() => rig.manager.getForwardViewerContext(win3), /已失效/);
});

test('in-flight forward viewer window is destroyed and never shown if lock happens during loadURL', async () => {
  const rig = forwardHarness();
  const pending = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  const win = rig.windows[0];
  assert.equal(rig.auxiliaryWindows.has(win), true);

  rig.lock(true);
  win.resolveLoad();
  await assert.rejects(pending, /已关闭或应用已锁定/);
  assert.equal(win.isVisible(), false);
  assert.equal(win.isDestroyed(), true);
  assert.equal(rig.auxiliaryWindows.has(win), false);
  assert.deepEqual(rig.manager.getForwardViewerWindows(), []);
});

test('preload exposes minimal restricted surface to --xwechat-forward-window and keeps exportReportPdf main-window only', () => {
  const preloadPath = path.join(__dirname, '..', 'src', 'preload.cjs');
  const source = fs.readFileSync(preloadPath, 'utf8');

  const runPreloadWithArgv = (argv) => {
    let exposedName = '';
    let exposedApi = null;
    const sandbox = {
      require(mod) {
        if (mod === 'electron') {
          return {
            contextBridge: {
              exposeInMainWorld(name, api) {
                exposedName = name;
                exposedApi = api;
              },
            },
            ipcRenderer: {
              invoke: () => Promise.resolve(null),
              send: () => {},
              on: () => {},
              removeListener: () => {},
            },
            webUtils: { getPathForFile: () => '' },
          };
        }
        return require(mod);
      },
      process: { platform: 'win32', argv },
      console,
    };
    vm.runInNewContext(source, sandbox, { filename: preloadPath });
    assert.equal(exposedName, 'wechatDesktop');
    return exposedApi;
  };

  const mainApi = runPreloadWithArgv(['electron']);
  assert.equal(typeof mainApi.openForwardViewerWindow, 'function');
  assert.equal(typeof mainApi.exportReportPdf, 'function');
  assert.equal(typeof mainApi.getWindowMaterialStatus, 'function');
  assert.equal(typeof mainApi.setWindowBaseSurface, 'function');
  assert.equal(mainApi.isForwardWindow, undefined);

  const sessionApi = runPreloadWithArgv(['electron', '--xwechat-session-window']);
  assert.equal(sessionApi.isSessionWindow, true);
  assert.equal(typeof sessionApi.openForwardViewerWindow, 'function');
  assert.equal(typeof sessionApi.getWindowMaterialStatus, 'function');
  assert.equal(typeof sessionApi.onSettingsChanged, 'function');
  assert.equal(sessionApi.setWindowBaseSurface, undefined);
  assert.equal(sessionApi.exportReportPdf, undefined);
  assert.equal(sessionApi.setBackendPort, undefined);

  const forwardApi = runPreloadWithArgv(['electron', '--xwechat-forward-window']);
  assert.equal(forwardApi.isForwardWindow, true);
  assert.equal(typeof forwardApi.getForwardViewerContext, 'function');
  assert.equal(typeof forwardApi.getWindowMaterialStatus, 'function');
  assert.equal(typeof forwardApi.onSettingsChanged, 'function');
  assert.equal(typeof forwardApi.onForwardViewerClear, 'function');
  assert.equal(typeof forwardApi.onForwardViewerPrivacyChanged, 'function');
  assert.equal(typeof forwardApi.onAppLockChanged, 'function');
  // Restricted forward window must NOT expose privileged desktop or account controls.
  assert.equal(forwardApi.setWindowBaseSurface, undefined);
  assert.equal(forwardApi.openForwardViewerWindow, undefined);
  assert.equal(forwardApi.exportReportPdf, undefined);
  assert.equal(forwardApi.setBackendPort, undefined);
  assert.equal(forwardApi.openAppLockSettings, undefined);
  assert.equal(forwardApi.exportDiagnostics, undefined);
  assert.equal(forwardApi.chooseFile, undefined);
});

test('main.cjs IPC handlers enforce trusted origin, account isolation, forward-viewer channel boundary, and report PDF guards', async () => {
  const mainSource = fs.readFileSync(path.join(__dirname, '..', 'src', 'main.cjs'), 'utf8');
  const mainSection = (startMarker, endMarker) => {
    const start = mainSource.indexOf(startMarker);
    const end = mainSource.indexOf(endMarker, start);
    assert.notEqual(start, -1, `missing marker: ${startMarker}`);
    assert.notEqual(end, -1, `missing end marker: ${endMarker}`);
    return mainSource.slice(start, end);
  };

  const uiOrigin = 'http://127.0.0.1:10392';
  const mainFrame = { url: `${uiOrigin}/chat` };
  const mainWindow = { id: 1, isDestroyed: () => false, webContents: { mainFrame } };
  const popoutFrame = { url: `${uiOrigin}/chat/peer1?popout=1&account=acc_pop` };
  const popoutWindow = {
    id: 2,
    __sessionAccount: 'acc_pop',
    __sessionUsername: 'peer1',
    isDestroyed: () => false,
    webContents: { mainFrame: popoutFrame },
  };
  const forwardFrame = { url: `${uiOrigin}/forward-viewer?popout=1` };
  const forwardWindow = { id: 3, isDestroyed: () => false, webContents: { mainFrame: forwardFrame } };
  const wrongPathForwardFrame = { url: `${uiOrigin}/chat` };
  const spoofedFrame = { url: 'https://evil.invalid/forward-viewer?popout=1' };

  const handlers = new Map();
  let activeAccount = 'acc_main';
  let privacyModeEnabled = false;
  let desktopLockEpoch = 2;
  let chatMinutesScopeEpoch = 1;
  let appLocked = false;
  const openedCalls = [];
  const pdfCalls = [];
  const logs = [];
  let clearForwardError = null;

  const context = {
    URL,
    Buffer,
    ipcMain: { handle: (ch, fn) => handlers.set(ch, fn), on() {} },
    mainWindow,
    windowManager: {
      getPopoutWindows: () => [popoutWindow],
      getForwardViewerWindows: () => [forwardWindow],
      openForwardViewerWindow: (sanitized, opts) => {
        openedCalls.push({ sanitized, opts });
        return { ok: true, windowId: 3 };
      },
      getForwardViewerContext: (win) => ({ title: '已校验子窗', windowId: win.id, records: [] }),
      cancelPendingOpens() {},
      clearForwardViewerWindows() {
        if (clearForwardError) throw clearForwardError;
      },
      setForwardViewerPrivacyMode() {},
      getGlobalHotkeyStatus: () => ({}),
      applyGlobalHotkey: () => ({}),
      openSessionChatWindow: () => ({}),
    },
    logMain: (msg) => logs.push(msg),
    getDesktopUiUrl: () => `${uiOrigin}/`,
    validateForwardViewerPayload,
    validateSessionTarget: (p) => p,
    chatNotifications: {
      getActiveAccount: () => activeAccount,
      setActiveAccount: (next) => { activeAccount = next; },
      getActiveChat: () => ({ account: activeAccount, username: '' }),
      setActiveChat() {},
      invalidatePresentation() {},
    },
    trayManager: { refresh() {} },
    appLock: { isLocked: () => appLocked },
    screenLocked: false,
    backendChange: false,
    isQuitting: false,
    outputDirChangeInProgress: false,
    reportPdfExportInProgress: false,
    loadDesktopSettings: () => ({ pendingOutputDir: null }),
    get desktopLockEpoch() { return desktopLockEpoch; },
    set desktopLockEpoch(v) { desktopLockEpoch = v; },
    get chatMinutesScopeEpoch() { return chatMinutesScopeEpoch; },
    set chatMinutesScopeEpoch(v) { chatMinutesScopeEpoch = v; },
    get privacyModeEnabled() { return privacyModeEnabled; },
    set privacyModeEnabled(v) { privacyModeEnabled = v; },
    BrowserWindow: Object.assign(function () {}, { fromWebContents: () => forwardWindow }),
    dialog: {},
    renderPendingChatMinutesPdf() {},
    cancelPendingChatMinutesPdf() {},
    getCloseBehavior: () => 'ask',
    setCloseBehavior: (v) => v,
    exportReportPdf: async (opts) => {
      opts.authorizeCommit();
      pdfCalls.push(opts);
      return { ok: true, canceled: false, filename: opts.filename, bytes: 123 };
    },
    registerDiagnosticsIpc() {},
  };

  vm.createContext(context);
  vm.runInContext(
    mainSection('function isTrustedDesktopFrame(', 'async function getBackendDiagnostics(')
      + mainSection('function registerChatNotificationIpc()', 'function chatMinutesAccess(')
      + mainSection('async function exportPendingReportPdf(', 'async function ensureBackendReadyWithFallback('),
    context
  );
  context.registerWindowIpc();

  const mainEvent = { sender: mainWindow.webContents, senderFrame: mainFrame };
  const popoutEvent = { sender: popoutWindow.webContents, senderFrame: popoutFrame };
  const forwardEvent = { sender: forwardWindow.webContents, senderFrame: forwardFrame };
  const wrongPathEvent = { sender: forwardWindow.webContents, senderFrame: wrongPathForwardFrame };
  const spoofedEvent = { sender: forwardWindow.webContents, senderFrame: spoofedFrame };

  // 1. window:openForwardViewerWindow enforces trusted caller, account scope, and authoritative privacyMode.
  const openHandler = handlers.get('window:openForwardViewerWindow');
  assert.deepEqual(await openHandler(mainEvent, samplePayload({ account: 'acc_main', privacyMode: false })), { ok: true, windowId: 3 });
  assert.equal(openedCalls.at(-1).opts.expectedLockEpoch, 2);
  assert.equal(openedCalls.at(-1).sanitized.privacyMode, false);
  privacyModeEnabled = true;
  assert.deepEqual(await openHandler(mainEvent, samplePayload({ account: 'acc_main', privacyMode: false })), { ok: true, windowId: 3 });
  assert.equal(openedCalls.at(-1).sanitized.privacyMode, true);
  privacyModeEnabled = false;
  assert.deepEqual(await openHandler(popoutEvent, samplePayload({ account: 'acc_pop' })), { ok: true, windowId: 3 });
  assert.throws(() => openHandler(mainEvent, samplePayload({ account: 'other_acc' })), /账号与当前账号不一致/);
  assert.throws(() => openHandler(popoutEvent, samplePayload({ account: 'acc_main' })), /与当前会话窗口不一致/);
  assert.throws(() => openHandler(forwardEvent, samplePayload({ account: 'acc_main' })), /受信任的桌面聊天窗口/);
  assert.throws(() => openHandler(spoofedEvent, samplePayload({ account: 'acc_main' })), /受信任的桌面聊天窗口/);

  // 1b. chat:setActiveAccount logs and propagates forward-window cleanup failures instead of swallowing them.
  const setAccountHandler = handlers.get('chat:setActiveAccount');
  clearForwardError = new AggregateError([new Error('destroy blocked')], '有独立合并转发窗口未能清理');
  assert.throws(() => setAccountHandler(mainEvent, 'acc_next'), /有独立合并转发窗口未能清理/);
  assert.equal(activeAccount, 'acc_next');
  assert.equal(logs.some(line => line.includes('failed to clear forward viewer windows on account switch')), true);
  clearForwardError = null;
  setAccountHandler(mainEvent, 'acc_main');

  // 2. window:getForwardViewerContext allows ONLY trusted /forward-viewer frame.
  const ctxHandler = handlers.get('window:getForwardViewerContext');
  assert.deepEqual(ctxHandler(forwardEvent), { title: '已校验子窗', windowId: 3, records: [] });
  assert.throws(() => ctxHandler(mainEvent), /无权读取合并转发内容/);
  assert.throws(() => ctxHandler(wrongPathEvent), /无权读取合并转发内容/);
  assert.throws(() => ctxHandler(spoofedEvent), /无权读取合并转发内容/);

  // 3. Forward window can call window:isMaximized, but CANNOT call library:exportReportPdf or media:saveAs.
  forwardWindow.isMaximized = () => false;
  assert.equal(handlers.get('window:isMaximized')(forwardEvent), false);
  assert.throws(() => handlers.get('library:exportReportPdf')(forwardEvent, { account: 'acc_main', filename: 'a.pdf', document: {} }), /受信任的桌面窗口/);
  assert.throws(() => handlers.get('media:saveAs')(forwardEvent, {}), /受信任的桌面窗口/);
  assert.throws(() => handlers.get('window:setBaseSurface')(forwardEvent, 'solid'), /受信任的桌面窗口/);
  assert.throws(() => handlers.get('window:setBaseSurface')(popoutEvent, 'solid'), /受信任的桌面窗口/);

  // 4. library:exportReportPdf works for mainWindow and enforces account, privacy, and lock guards.
  const pdfHandler = handlers.get('library:exportReportPdf');
  await assert.rejects(() => pdfHandler(mainEvent, null), /参数无效/);
  await assert.rejects(() => pdfHandler(mainEvent, { account: ' ', filename: 'r.pdf', document: {} }), /账号标识/);
  const okPdf = await pdfHandler(mainEvent, { account: 'restored_only_acc', filename: 'r.pdf', document: { title: 'T' } });
  assert.equal(okPdf.ok, true);
  assert.equal(pdfCalls.length, 1);

  privacyModeEnabled = true;
  await assert.rejects(() => pdfHandler(mainEvent, { account: 'restored_only_acc', filename: 'r.pdf', document: {} }), /隐私模式/);
  privacyModeEnabled = false;

  appLocked = true;
  assert.throws(() => openHandler(mainEvent, samplePayload({ account: 'acc_main' })), /锁定/);
  assert.throws(() => ctxHandler(forwardEvent), /锁定/);
});

test('clearForwardViewerWindows logs webContents failures and clears remaining windows when one destroy fails', async () => {
  const logs = [];
  const rig = forwardHarness({ logMain: line => logs.push(line) });
  const open1 = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  const open2 = rig.manager.openForwardViewerWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  rig.windows[0].resolveLoad();
  rig.windows[1].resolveLoad();
  await Promise.all([open1, open2]);

  rig.windows[0].webContents.send = () => { throw new Error('renderer gone'); };
  rig.windows[0].webContents.closeDevTools = () => { throw new Error('devtools gone'); };
  rig.windows[0].destroy = () => { throw new Error('stuck window'); };

  assert.throws(() => rig.manager.clearForwardViewerWindows('lock'), /有独立合并转发窗口未能清理/);
  assert.equal(rig.windows[1].isDestroyed(), true);
  assert.equal(rig.auxiliaryWindows.size, 0);
  assert.equal(logs.some(line => line.includes('failed to notify clear')), true);
  assert.equal(logs.some(line => line.includes('failed to close DevTools')), true);
});
