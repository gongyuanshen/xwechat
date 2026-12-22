const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { EventEmitter } = require("node:events");

const {
  parseDesktopSettingsText,
  validateCloseBehavior,
  validateDesktopSettings,
  validateWindowBaseSurface,
  writeDesktopSettingsFileAtomic,
} = require("../src/desktop-settings.cjs");
const {
  createWindowManager,
  isWin11MicaSupported: wmIsWin11MicaSupported,
  applyWindowMaterial: wmApplyWindowMaterial,
} = require("../src/window-manager.cjs");

const mainSource = fs.readFileSync(path.join(__dirname, "../src/main.cjs"), "utf8");
const preloadSource = fs.readFileSync(path.join(__dirname, "../src/preload.cjs"), "utf8");

function mainSection(startMarker, endMarker) {
  const start = mainSource.indexOf(startMarker);
  const end = mainSource.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, `missing main.cjs section: ${startMarker} -> ${endMarker}`);
  return mainSource.slice(start, end);
}

function loadPreload(argv = []) {
  let exposedApi = null;
  const invokeCalls = [];
  const ipc = new EventEmitter();
  vm.runInNewContext(preloadSource, {
    process: { platform: "win32", argv },
    console,
    require(mod) {
      if (mod === "electron") {
        return {
          contextBridge: {
            exposeInMainWorld(name, api) {
              assert.equal(name, "wechatDesktop");
              exposedApi = api;
            },
          },
          ipcRenderer: {
            invoke: async (channel, ...args) => {
              invokeCalls.push({ channel, args });
              return { ok: true };
            },
            send: () => {},
            on: ipc.on.bind(ipc),
            removeListener: ipc.removeListener.bind(ipc),
          },
          webUtils: { getPathForFile: () => "" },
        };
      }
      return require(mod);
    },
  });
  return { api: exposedApi, invokeCalls, ipc };
}

class MockBrowserWindow extends EventEmitter {
  constructor(options = {}) {
    super();
    this.options = options;
    this.bgColorCalls = [];
    this.materialCalls = [];
    this.overlayCalls = [];
    this.sentEvents = [];
    this.webContents = new EventEmitter();
    this.webContents.setWindowOpenHandler = (handler) => { this.openHandler = handler; };
    this.webContents.send = (channel, payload) => { this.sentEvents.push([channel, payload]); };
    this.webContents.closeDevTools = () => {};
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
  destroy() {
    this.visible = false;
    this.destroyed = true;
    this.emit("closed");
  }
}

function createMainMaterialHarness({
  platform = "win32",
  release = "10.0.22621",
  initialSettingsJson = "{}",
} = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-material-main-"));
  const settingsPath = path.join(root, "desktop-settings.json");
  fs.writeFileSync(settingsPath, initialSettingsJson, "utf8");

  const uiOrigin = "http://127.0.0.1:10392";
  const handlers = new Map();
  const createdWindows = [];
  const auxiliaryWindows = new Set();
  const nativeTheme = { themeSource: "system" };
  let appLocked = false;
  let desktopLockEpoch = 1;
  let winIdSeq = 0;

  class TrackedBrowserWindow extends MockBrowserWindow {
    constructor(options = {}) {
      super(options);
      this.id = ++winIdSeq;
      createdWindows.push(this);
    }
    static fromWebContents(wc) {
      return createdWindows.find((w) => w.webContents === wc) || null;
    }
  }

  const context = {
    URL,
    Buffer,
    fs,
    path,
    __dirname: path.join(__dirname, "../src"),
    process: { platform },
    os: { release: () => release },
    nativeTheme,
    BrowserWindow: TrackedBrowserWindow,
    ipcMain: { handle: (ch, fn) => handlers.set(ch, fn), on() {} },
    desktopSettings: null,
    DEFAULT_BACKEND_PORT: 10392,
    getDesktopSettingsPath: () => settingsPath,
    parseDesktopSettingsText,
    validateCloseBehavior,
    validateWindowBaseSurface,
    validateDesktopSettings,
    writeDesktopSettingsFileAtomic,
    normalizeDirectoryPath: (v) => String(v || ""),
    normalizePendingOutputDirValue: (v) => v,
    logMain() {},
    getDesktopUiUrl: () => `${uiOrigin}/`,
    appLock: { isLocked: () => appLocked },
    screenLocked: false,
    backendChange: false,
    isQuitting: false,
    auxiliaryWindows,
    mainWindow: null,
    windowManager: null,
    trayManager: { refresh() {}, displayBalloon() {} },
    chatNotifications: {
      getActiveAccount: () => "acc_main",
      setActiveAccount() {},
      getActiveChat: () => ({ account: "acc_main", username: "peer_1" }),
      setActiveChat() {},
      invalidatePresentation() {},
    },
    dialog: {},
    setupRendererConsoleLogging() {},
    setupRendererLifecycleLogging() {},
    registerChatNotificationIpc() {},
    registerDiagnosticsIpc() {},
    renderPendingChatMinutesPdf() {},
    cancelPendingChatMinutesPdf() {},
    exportPendingReportPdf() {},
    get desktopLockEpoch() { return desktopLockEpoch; },
    set desktopLockEpoch(v) { desktopLockEpoch = v; },
    setOsEnv(nextPlatform, nextRelease) {
      context.process.platform = nextPlatform;
      context.os.release = () => nextRelease;
    },
    setLocked(next) {
      appLocked = Boolean(next);
    },
  };

  vm.createContext(context);
  vm.runInContext(
    mainSection("const DESKTOP_TITLEBAR_HEIGHT =", "const RESERVED_WINDOW_HOTKEYS =") +
      mainSection("function normalizeTitleBarTheme(", "const gotSingleInstanceLock") +
      mainSection("function loadDesktopSettings()", "async function applyOutputDirChange(") +
      mainSection("function setupChildWindowBranding(", "async function loadWithRetry(") +
      mainSection("function isTrustedDesktopFrame(", "async function getBackendDiagnostics(") +
      mainSection("function registerWindowIpc()", "function chatMinutesAccess(") +
      mainSection("function registerOrdinaryWindowIpc(", "async function ensureBackendReadyWithFallback("),
    context
  );

  context.loadDesktopSettings();
  context.windowManager = createWindowManager({
    BrowserWindow: TrackedBrowserWindow,
    getMainWindow: () => context.mainWindow,
    getBaseUrl: () => `${uiOrigin}/`,
    getTitleBarOverlayOptions: context.getTitleBarOverlayOptions,
    initialBaseSurface: context.desktopSettings.windowBaseSurface,
    isMicaSupported: () => context.isWin11MicaSupported(),
    applyWindowMaterial: context.applyWindowMaterial,
    auxiliaryWindows,
    getLockEpoch: () => desktopLockEpoch,
    isLocked: () => appLocked,
  });

  const mainWin = context.createMainWindow();
  mainWin.webContents.mainFrame = { url: `${uiOrigin}/chat` };
  context.mainWindow = mainWin;
  context.registerWindowIpc();

  return {
    root,
    settingsPath,
    uiOrigin,
    context,
    handlers,
    nativeTheme,
    mainWin,
    createdWindows,
    auxiliaryWindows,
    cleanup() {
      context.windowManager.dispose();
      fs.rmSync(root, { recursive: true, force: true });
    },
  };
}

test("DESKTOP_TITLEBAR_HEIGHT is 36 and titleBarOverlay height matches 36px", () => {
  const heightMatch = mainSource.match(/const DESKTOP_TITLEBAR_HEIGHT\s*=\s*(\d+);/);
  assert.ok(heightMatch, "DESKTOP_TITLEBAR_HEIGHT declaration must exist in main.cjs");
  assert.equal(Number(heightMatch[1]), 36);

  const rig = createMainMaterialHarness();
  try {
    assert.equal(vm.runInContext("DESKTOP_TITLEBAR_HEIGHT", rig.context), 36);
    assert.equal(rig.context.getTitleBarOverlayOptions("light").height, 36);
    assert.equal(rig.context.getTitleBarOverlayOptions("dark").height, 36);
    assert.equal(rig.mainWin.options.titleBarOverlay.height, 36);
  } finally {
    rig.cleanup();
  }
});

test("isWin11MicaSupported accurately gates Win11 build >= 22621 and rejects Win10 and non-Windows", () => {
  const rig = createMainMaterialHarness();
  try {
    for (const fn of [rig.context.isWin11MicaSupported, wmIsWin11MicaSupported]) {
      assert.equal(fn("win32", "10.0.22621"), true);
      assert.equal(fn("win32", "10.0.22631"), true);
      assert.equal(fn("win32", "10.0.26100"), true);
      assert.equal(fn("win32", "11.0.1000"), true);
      assert.equal(fn("win32", "10.0.22620"), false);
      assert.equal(fn("win32", "10.0.22000"), false);
      assert.equal(fn("win32", "10.0.19045"), false);
      assert.equal(fn("win32", "6.3.9600"), false);
      assert.equal(fn("darwin", "23.5.0"), false);
      assert.equal(fn("linux", "6.8.0-45-generic"), false);
      assert.equal(fn("win32", ""), false);
      assert.equal(fn("win32", "invalid"), false);
    }
  } finally {
    rig.cleanup();
  }
});

test("applyWindowMaterial applies Mica on Win11 clear, none+solid on Win11 solid, never calls setBackgroundMaterial on Win10, and exempts media-preview", () => {
  const rig = createMainMaterialHarness({ platform: "win32", release: "10.0.22621" });
  try {
    for (const applyFn of [rig.context.applyWindowMaterial, wmApplyWindowMaterial]) {
      const win11 = new MockBrowserWindow();
      assert.deepEqual(
        { ...applyFn(win11, { baseSurface: "clear", theme: "light", supported: true }) },
        { appliedMaterial: "mica", supported: true }
      );
      assert.deepEqual(win11.bgColorCalls, ["#00000000"]);
      assert.deepEqual(win11.materialCalls, ["mica"]);

      assert.deepEqual(
        { ...applyFn(win11, { baseSurface: "solid", theme: "light", supported: true }) },
        { appliedMaterial: "none", supported: true }
      );
      assert.equal(win11.materialCalls.at(-1), "none");
      assert.equal(win11.bgColorCalls.at(-1), "#ebf3f0");

      assert.deepEqual(
        { ...applyFn(win11, { baseSurface: "solid", theme: "dark", supported: true }) },
        { appliedMaterial: "none", supported: true }
      );
      assert.equal(win11.materialCalls.at(-1), "none");
      assert.equal(win11.bgColorCalls.at(-1), "#121e1a");

      // Win10 / unsupported platform NEVER calls setBackgroundMaterial
      const win10 = new MockBrowserWindow();
      win10.setBackgroundMaterial = () => {
        assert.fail("Win10/non-Windows must never call setBackgroundMaterial");
      };
      assert.deepEqual(
        { ...applyFn(win10, { baseSurface: "clear", theme: "light", supported: false }) },
        { appliedMaterial: "none", supported: false }
      );
      assert.deepEqual(win10.bgColorCalls, ["#ebf3f0"]);

      // Media preview window is strictly exempt from Mica and light backgrounds
      const mediaWin = new MockBrowserWindow({ backgroundColor: "#111111" });
      mediaWin.setBackgroundMaterial = () => {
        assert.fail("media-preview must never call setBackgroundMaterial");
      };
      mediaWin.setBackgroundColor = () => {
        assert.fail("media-preview must never be switched to light background");
      };
      assert.deepEqual(
        { ...applyFn(mediaWin, { baseSurface: "clear", theme: "light", isMediaPreview: true, supported: true }) },
        { appliedMaterial: "none", supported: true }
      );
    }
  } finally {
    rig.cleanup();
  }
});

test("preload.cjs enforces strict per-window role isolation for material IPC", async () => {
  const mainPreload = loadPreload(["electron"]);
  assert.equal(typeof mainPreload.api.getWindowMaterialStatus, "function");
  assert.equal(typeof mainPreload.api.setWindowBaseSurface, "function");
  assert.equal(typeof mainPreload.api.onSettingsChanged, "function");
  await mainPreload.api.getWindowMaterialStatus();
  await mainPreload.api.setWindowBaseSurface("solid");
  await mainPreload.api.setWindowBaseSurface(123);
  assert.deepEqual(mainPreload.invokeCalls, [
    { channel: "window:getMaterialStatus", args: [] },
    { channel: "window:setBaseSurface", args: ["solid"] },
    { channel: "window:setBaseSurface", args: [123] },
  ]);

  const sessionPreload = loadPreload(["electron", "--xwechat-session-window"]);
  assert.equal(typeof sessionPreload.api.getWindowMaterialStatus, "function");
  assert.equal(typeof sessionPreload.api.onSettingsChanged, "function");
  assert.equal(sessionPreload.api.setWindowBaseSurface, undefined);
  await sessionPreload.api.getWindowMaterialStatus();
  assert.deepEqual(sessionPreload.invokeCalls, [{ channel: "window:getMaterialStatus", args: [] }]);
  const receivedInSession = [];
  const offSession = sessionPreload.api.onSettingsChanged((patch) => receivedInSession.push(patch));
  sessionPreload.ipc.emit("desktop:settingsChanged", {}, { windowBaseSurface: "solid" });
  offSession();
  assert.deepEqual(receivedInSession, [{ windowBaseSurface: "solid" }]);

  const forwardPreload = loadPreload(["electron", "--xwechat-forward-window"]);
  assert.equal(typeof forwardPreload.api.getWindowMaterialStatus, "function");
  assert.equal(typeof forwardPreload.api.onSettingsChanged, "function");
  assert.equal(forwardPreload.api.setWindowBaseSurface, undefined);

  const mediaPreload = loadPreload(["electron", "--xwechat-media-preview-window"]);
  assert.equal(mediaPreload.api.getWindowMaterialStatus, undefined);
  assert.equal(mediaPreload.api.setWindowBaseSurface, undefined);
  assert.equal(mediaPreload.api.onSettingsChanged, undefined);
});

test("main.cjs IPC enforces role boundaries, atomic persistence, Win11 Mica / Win10 fallback, broadcast, and setTitleBarTheme sync", async () => {
  const rig = createMainMaterialHarness({ platform: "win32", release: "10.0.22621" });
  try {
    // Initial mainWindow creation applied Win11 Mica for default 'clear'
    assert.equal(rig.mainWin.options.backgroundColor, "#00000000");
    assert.deepEqual(rig.mainWin.materialCalls, ["mica"]);

    // Open popout, forward-viewer, media-preview, and an article auxiliary window
    await rig.context.windowManager.openSessionChatWindow({ account: "acc_main", username: "peer_1" });
    await rig.context.windowManager.openForwardViewerWindow({
      account: "acc_main",
      title: "转发",
      records: [{ id: "1", renderType: "text", content: "hello" }],
    });
    await rig.context.windowManager.openMediaPreviewWindow({
      account: "acc_main",
      username: "peer_1",
      items: [{ id: "i1", kind: "image", url: "/api/chat/media/image?account=acc_main&username=peer_1&md5=abc" }],
    });
    const popoutWin = rig.context.windowManager.getPopoutWindows()[0];
    const forwardWin = rig.context.windowManager.getForwardViewerWindows()[0];
    const mediaWin = rig.context.windowManager.getMediaPreviewWindow();
    const articleWin = new MockBrowserWindow({ title: "" });
    rig.auxiliaryWindows.add(articleWin);

    assert.equal(popoutWin.options.backgroundColor, "#00000000");
    assert.deepEqual(popoutWin.materialCalls, ["mica"]);
    assert.equal(forwardWin.options.backgroundColor, "#00000000");
    assert.deepEqual(forwardWin.materialCalls, ["mica"]);
    assert.equal(mediaWin.options.backgroundColor, "#181818");
    assert.deepEqual(mediaWin.materialCalls, []);

    const mainEvent = { sender: rig.mainWin.webContents, senderFrame: rig.mainWin.webContents.mainFrame };
    const popoutEvent = { sender: popoutWin.webContents, senderFrame: popoutWin.webContents.mainFrame };
    const forwardEvent = { sender: forwardWin.webContents, senderFrame: forwardWin.webContents.mainFrame };
    const mediaEvent = { sender: mediaWin.webContents, senderFrame: mediaWin.webContents.mainFrame };
    const spoofedEvent = {
      sender: rig.mainWin.webContents,
      senderFrame: { url: "https://evil.invalid/chat" },
    };

    const getStatus = rig.handlers.get("window:getMaterialStatus");
    const setSurface = rig.handlers.get("window:setBaseSurface");
    const setTheme = rig.handlers.get("window:setTitleBarTheme");

    // 1. Read-only window:getMaterialStatus allowed for main, popout, forward; denied for media-preview & spoofed
    const expectedClear = { supported: true, platform: "win32", mode: "mica", baseSurface: "clear" };
    assert.deepEqual({ ...getStatus(mainEvent) }, expectedClear);
    assert.deepEqual({ ...getStatus(popoutEvent) }, expectedClear);
    assert.deepEqual({ ...getStatus(forwardEvent) }, expectedClear);
    assert.throws(() => getStatus(mediaEvent), /受信任的桌面窗口/);
    assert.throws(() => getStatus(spoofedEvent), /受信任的桌面窗口/);

    // 2. Write window:setBaseSurface STRICTLY denied for child windows & spoofed frames
    for (const deniedEvent of [popoutEvent, forwardEvent, mediaEvent, spoofedEvent]) {
      assert.throws(() => setSurface(deniedEvent, "solid"), /受信任的桌面窗口/);
    }
    assert.equal(JSON.parse(fs.readFileSync(rig.settingsPath, "utf8")).windowBaseSurface, undefined);

    // 3. Invalid inputs rejected strictly without persisting
    assert.throws(() => setSurface(mainEvent, undefined), { name: "TypeError", message: /窗口底层材质必须为字符串/ });
    assert.throws(() => setSurface(mainEvent, null), { name: "TypeError", message: /窗口底层材质必须为字符串/ });
    assert.throws(() => setSurface(mainEvent, 42), { name: "TypeError", message: /窗口底层材质必须为字符串/ });
    assert.throws(() => setSurface(mainEvent, "frosted"), { name: "RangeError", message: /不支持的窗口底层材质/ });
    assert.throws(() => setSurface(mainEvent, "CLEAR"), { name: "RangeError", message: /不支持的窗口底层材质/ });
    assert.equal(rig.context.desktopSettings.windowBaseSurface, "clear");

    // 3b. Atomic persistence failure propagates explicitly without mutating state or windows
    const originalWriter = rig.context.writeDesktopSettingsFileAtomic;
    rig.context.writeDesktopSettingsFileAtomic = () => {
      throw new Error("disk full");
    };
    const beforeFailMaterials = rig.mainWin.materialCalls.length;
    assert.throws(() => setSurface(mainEvent, "solid"), /disk full/);
    assert.equal(rig.context.desktopSettings.windowBaseSurface, "clear");
    assert.equal(rig.mainWin.materialCalls.length, beforeFailMaterials);
    rig.context.writeDesktopSettingsFileAtomic = originalWriter;

    // 4. Main window toggles to 'solid': persists atomically, updates main/popout/forward, broadcasts, never touches media/article
    const solidRes = setSurface(mainEvent, "solid");
    assert.deepEqual({ ...solidRes }, { ok: true, appliedMaterial: "none", supported: true });
    assert.equal(JSON.parse(fs.readFileSync(rig.settingsPath, "utf8")).windowBaseSurface, "solid");
    assert.equal(rig.mainWin.materialCalls.at(-1), "none");
    assert.equal(rig.mainWin.bgColorCalls.at(-1), "#ebf3f0");
    assert.equal(popoutWin.materialCalls.at(-1), "none");
    assert.equal(popoutWin.bgColorCalls.at(-1), "#ebf3f0");
    assert.equal(forwardWin.materialCalls.at(-1), "none");
    assert.equal(forwardWin.bgColorCalls.at(-1), "#ebf3f0");
    assert.deepEqual(mediaWin.materialCalls, []);
    assert.deepEqual(mediaWin.bgColorCalls, []);
    assert.deepEqual(articleWin.materialCalls, []);
    assert.deepEqual(articleWin.bgColorCalls, []);
    assert.deepEqual(JSON.parse(JSON.stringify(rig.mainWin.sentEvents.at(-1))), ["desktop:settingsChanged", { windowBaseSurface: "solid" }]);
    assert.deepEqual(JSON.parse(JSON.stringify(popoutWin.sentEvents.at(-1))), ["desktop:settingsChanged", { windowBaseSurface: "solid" }]);
    assert.deepEqual(JSON.parse(JSON.stringify(forwardWin.sentEvents.at(-1))), ["desktop:settingsChanged", { windowBaseSurface: "solid" }]);
    assert.deepEqual(
      { ...getStatus(popoutEvent) },
      { supported: true, platform: "win32", mode: "none", baseSurface: "solid" }
    );

    // 5. window:setTitleBarTheme from main syncs nativeTheme.themeSource, windowManager.setTheme, overlay & solid dark bg
    assert.equal(setTheme(mainEvent, "dark"), true);
    assert.equal(rig.nativeTheme.themeSource, "dark");
    assert.equal(rig.context.windowManager.getTheme(), "dark");
    assert.equal(rig.mainWin.overlayCalls.at(-1).height, 36);
    assert.equal(rig.mainWin.overlayCalls.at(-1).symbolColor, "#d0d0d0");
    assert.equal(rig.mainWin.bgColorCalls.at(-1), "#121e1a");
    assert.equal(popoutWin.overlayCalls.at(-1).symbolColor, "#d0d0d0");
    assert.equal(popoutWin.bgColorCalls.at(-1), "#121e1a");
    assert.equal(forwardWin.overlayCalls.at(-1).symbolColor, "#d0d0d0");
    assert.equal(forwardWin.bgColorCalls.at(-1), "#121e1a");
    assert.deepEqual(mediaWin.materialCalls, []);
    assert.deepEqual(mediaWin.bgColorCalls, []);

    // media-preview calling setTitleBarTheme must NOT overwrite nativeTheme, windowManager theme, or apply Mica
    assert.equal(setTheme(mediaEvent, "light"), true);
    assert.equal(rig.nativeTheme.themeSource, "dark");
    assert.equal(rig.context.windowManager.getTheme(), "dark");
    assert.deepEqual(mediaWin.materialCalls, []);
    assert.deepEqual(mediaWin.bgColorCalls, []);

    // Switching back to 'clear' on Win11 re-applies Mica cleanly
    const clearRes = setSurface(mainEvent, "clear");
    assert.deepEqual({ ...clearRes }, { ok: true, appliedMaterial: "mica", supported: true });
    assert.equal(rig.mainWin.bgColorCalls.at(-1), "#00000000");
    assert.equal(rig.mainWin.materialCalls.at(-1), "mica");
    assert.equal(popoutWin.materialCalls.at(-1), "mica");
    assert.equal(forwardWin.materialCalls.at(-1), "mica");
    assert.deepEqual(mediaWin.materialCalls, []);

    // 6. Win10 (build < 22621) returns supported: false, mode: 'none' and NEVER calls setBackgroundMaterial
    rig.context.setOsEnv("win32", "10.0.19045");
    assert.deepEqual(
      { ...getStatus(mainEvent) },
      { supported: false, platform: "win32", mode: "none", baseSurface: "clear" }
    );
    const prevMainMaterials = rig.mainWin.materialCalls.length;
    const prevPopoutMaterials = popoutWin.materialCalls.length;
    const win10Res = setSurface(mainEvent, "solid");
    assert.deepEqual({ ...win10Res }, { ok: true, appliedMaterial: "none", supported: false });
    assert.equal(rig.mainWin.materialCalls.length, prevMainMaterials);
    assert.equal(popoutWin.materialCalls.length, prevPopoutMaterials);
    assert.equal(rig.mainWin.bgColorCalls.at(-1), "#121e1a");

    // 7. Locked app blocks both read and write material IPC
    rig.context.setLocked(true);
    assert.throws(() => getStatus(mainEvent), /锁定/);
    assert.throws(() => setSurface(mainEvent, "clear"), /锁定/);
  } finally {
    rig.cleanup();
  }
});

test("createMainWindow honors persisted solid surface and Win10 fallback without calling setBackgroundMaterial", () => {
  const solidWin11 = createMainMaterialHarness({
    platform: "win32",
    release: "10.0.22621",
    initialSettingsJson: JSON.stringify({ windowBaseSurface: "solid" }),
  });
  try {
    assert.equal(solidWin11.mainWin.options.backgroundColor, "#ebf3f0");
    assert.deepEqual(solidWin11.mainWin.materialCalls, ["none"]);
  } finally {
    solidWin11.cleanup();
  }

  const clearWin10 = createMainMaterialHarness({
    platform: "win32",
    release: "10.0.19045",
    initialSettingsJson: JSON.stringify({ windowBaseSurface: "clear" }),
  });
  try {
    assert.equal(clearWin10.mainWin.options.backgroundColor, "#ebf3f0");
    assert.deepEqual(clearWin10.mainWin.materialCalls, []);
  } finally {
    clearWin10.cleanup();
  }
});
