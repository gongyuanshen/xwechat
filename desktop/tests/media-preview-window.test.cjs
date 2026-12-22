const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { EventEmitter } = require("node:events");
const {
  buildMediaPreviewUrl,
  validateMediaPreviewUrl,
  validateMediaPreviewPayload,
  createWindowManager,
} = require("../src/window-manager.cjs");
const mediaActions = require("../src/chat-media-actions.cjs");

function mediaHarness({ baseUrl = "http://127.0.0.1:10392/", logMain = () => {} } = {}) {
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
      this.webContents.setWindowOpenHandler = (handler) => { this.openHandler = handler; };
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
    restore() {}
    destroy() {
      this.visible = false;
      this.destroyed = true;
      this.emit("closed");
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
  account: "acc_main",
  username: "peer_a",
  conversationName: "张三",
  privacyMode: false,
  currentIndex: 0,
  items: [
    {
      id: "message_0:Msg_1:10",
      messageId: "message_0:Msg_1:10",
      kind: "image",
      url: "/api/chat/media/image?account=acc_main&username=peer_a&md5=aaa",
      label: "原图",
      createTime: 1700000001,
    },
    {
      id: "message_0:Msg_1:11",
      messageId: "message_0:Msg_1:11",
      kind: "image",
      url: "/api/chat/media/image?account=acc_main&username=peer_a&md5=bbb",
      label: "缩略图",
      createTime: 1700000002,
    },
    {
      id: "message_0:Msg_1:12",
      messageId: "message_0:Msg_1:12",
      kind: "video",
      url: "/api/chat/media/video?account=acc_main&username=peer_a&md5=ccc",
      posterUrl: "/api/chat/media/video_thumb?account=acc_main&username=peer_a&md5=ccc",
      label: "视频",
      createTime: 1700000003,
    },
  ],
  ...overrides,
});

test("buildMediaPreviewUrl and validateMediaPreviewUrl allow only loopback /api/ media paths for the pinned session", () => {
  assert.equal(buildMediaPreviewUrl("http://127.0.0.1:10392/chat"), "http://127.0.0.1:10392/media-preview?popout=1");
  assert.equal(buildMediaPreviewUrl("http://localhost:3000/"), "http://localhost:3000/media-preview?popout=1");
  assert.equal(buildMediaPreviewUrl("http://[::1]:10392/"), "http://[::1]:10392/media-preview?popout=1");

  for (const badBase of ["https://example.com/", "file:///C:/index.html", "javascript:alert(1)", "not-a-url"]) {
    assert.throws(() => buildMediaPreviewUrl(badBase), /本机应用地址/);
  }

  const validImg = validateMediaPreviewUrl(
    "http://127.0.0.1:10392/api/chat/media/image?account=acc_main&username=peer_a&md5=abc",
    { account: "acc_main", username: "peer_a", allowedLocalOrigins: new Set(["http://127.0.0.1:10392"]) }
  );
  assert.equal(validImg, "/api/chat/media/image?account=acc_main&username=peer_a&md5=abc");

  const validPreviewVideo = validateMediaPreviewUrl(
    `/api/chat/media/video/preview/${"a".repeat(64)}?account=acc_main`,
    { account: "acc_main", username: "peer_a", allowVideoPreview: true }
  );
  assert.equal(validPreviewVideo, `/api/chat/media/video/preview/${"a".repeat(64)}?account=acc_main`);

  // Reject external URLs, remote proxy endpoints, file://, data:, non-loopback, and cross-account/cross-session smuggling
  const forbiddenUrls = [
    "https://evil.invalid/photo.png",
    "http://192.168.1.5:10392/api/chat/media/image?account=acc_main&username=peer_a&md5=abc",
    "//evil.invalid/api/chat/media/image?account=acc_main&username=peer_a",
    "file:///C:/Windows/win.ini",
    "data:image/png;base64,AAAA",
    "javascript:alert(1)",
    "/api/chat/media/proxy_image?url=https://evil.invalid/a.png&account=acc_main&username=peer_a",
    "/api/chat/media/favicon?url=https://evil.invalid/&account=acc_main&username=peer_a",
    "/api/chat/media/image?account=other_acc&username=peer_a&md5=abc",
    "/api/chat/media/image?account=acc_main&username=other_peer&md5=abc",
    "/api/chat/media/image?account=acc_main&account=other_acc&username=peer_a&md5=abc",
    "/api/chat/media/image?account=acc_main&username=peer_a&username=other_peer&md5=abc",
    "/chat/other",
  ];
  for (const url of forbiddenUrls) {
    assert.throws(
      () => validateMediaPreviewUrl(url, {
        account: "acc_main",
        username: "peer_a",
        allowedLocalOrigins: new Set(["http://127.0.0.1:10392"]),
      }),
      /外部|不允许|不一致|协议|本机/
    );
  }

  // Payload rejects empty list, out-of-range index, external posterUrl
  assert.throws(() => validateMediaPreviewPayload(samplePayload({ items: [] })), /为空/);
  assert.throws(() => validateMediaPreviewPayload(samplePayload({ currentIndex: 99 })), /超出范围/);
  assert.throws(
    () => validateMediaPreviewPayload(samplePayload({
      items: [{
        id: "v1",
        kind: "video",
        url: "/api/chat/media/video?account=acc_main&username=peer_a&md5=ccc",
        posterUrl: "https://evil.invalid/poster.jpg",
      }],
    })),
    /外部/
  );
});

test("singleton media preview window registers in auxiliaryWindows, reuses same window, enforces navigation guards, and clears immediately on lock/account/privacy", async () => {
  const rig = mediaHarness();

  const opening1 = rig.manager.openMediaPreviewWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  assert.equal(rig.windows.length, 1);
  const win = rig.windows[0];
  assert.equal(rig.auxiliaryWindows.has(win), true);
  assert.deepEqual(win.options.webPreferences.additionalArguments, ["--xwechat-media-preview-window"]);
  assert.equal(win.options.webPreferences.contextIsolation, true);
  assert.equal(win.options.webPreferences.nodeIntegration, false);
  assert.equal(win.url.pathname, "/media-preview");
  assert.equal(win.url.searchParams.get("popout"), "1");

  // Navigation & popup guards
  let navPrevented = false;
  win.webContents.emit("will-navigate", { url: "https://evil.invalid/", preventDefault() { navPrevented = true; } });
  assert.equal(navPrevented, true);
  let redirectPrevented = false;
  win.webContents.emit("will-redirect", { url: "http://127.0.0.1:10392/chat", preventDefault() { redirectPrevented = true; } });
  assert.equal(redirectPrevented, true);
  assert.deepEqual(win.openHandler(), { action: "deny" });

  win.resolveLoad();
  const res1 = await opening1;
  assert.equal(res1.ok, true);
  assert.equal(res1.created, true);
  assert.equal(win.isVisible(), true);

  // Opening a second media item reuses the singleton window and updates context via IPC
  const res2 = await rig.manager.openMediaPreviewWindow(
    samplePayload({ username: "peer_b", items: [{ id: "m2", messageId: "message_0:Msg_2:5", kind: "image", url: "/api/chat/media/image?account=acc_main&username=peer_b&md5=zzz" }] }),
    { expectedLockEpoch: rig.getEpoch() }
  );
  assert.equal(res2.ok, true);
  assert.equal(res2.created, false);
  assert.equal(rig.windows.length, 1);
  assert.equal(win.__mediaPreviewUsername, "peer_b");
  assert.equal(win.sentEvents.at(-1)[0], "media-preview:context");
  assert.equal(rig.manager.getMediaPreviewContext(win).username, "peer_b");

  // Lock immediately clears, notifies renderer, closes devtools, hides/destroys, and removes from auxiliaryWindows
  rig.lock(true);
  assert.equal(win.isVisible(), false);
  assert.equal(win.isDestroyed(), true);
  assert.equal(win.devToolsClosed, true);
  assert.equal(rig.auxiliaryWindows.has(win), false);
  assert.equal(rig.manager.getMediaPreviewWindow(), null);
  assert.equal(win.sentEvents.some(([ch, p]) => ch === "media-preview:clear" && p.reason === "lock"), true);
  assert.throws(() => rig.manager.getMediaPreviewContext(win), /锁定|失效/);
  await assert.rejects(() => rig.manager.openMediaPreviewWindow(samplePayload()), /锁定/);

  // Unlock -> open -> lock during loadURL destroys window without showing it
  rig.lock(false);
  const inflight = rig.manager.openMediaPreviewWindow(samplePayload(), { expectedLockEpoch: rig.getEpoch() });
  const win2 = rig.windows[1];
  assert.equal(rig.auxiliaryWindows.has(win2), true);
  rig.lock(true);
  win2.resolveLoad();
  await assert.rejects(inflight, /已关闭或应用已锁定/);
  assert.equal(win2.isVisible(), false);
  assert.equal(win2.isDestroyed(), true);
  assert.equal(rig.auxiliaryWindows.has(win2), false);
});

test("preload exposes strictly restricted surface to --xwechat-media-preview-window", () => {
  const preloadPath = path.join(__dirname, "..", "src", "preload.cjs");
  const source = fs.readFileSync(preloadPath, "utf8");

  const runPreload = (argv) => {
    let exposedApi = null;
    const sandbox = {
      require(mod) {
        if (mod === "electron") {
          return {
            contextBridge: { exposeInMainWorld(_name, api) { exposedApi = api; } },
            ipcRenderer: {
              invoke: () => Promise.resolve(null),
              send: () => {},
              on: () => {},
              removeListener: () => {},
            },
            webUtils: { getPathForFile: () => "" },
          };
        }
        return require(mod);
      },
      process: { platform: "win32", argv },
      console,
    };
    vm.runInNewContext(source, sandbox, { filename: preloadPath });
    return exposedApi;
  };

  const mainApi = runPreload(["electron"]);
  assert.equal(typeof mainApi.openMediaPreviewWindow, "function");
  assert.equal(typeof mainApi.onMediaPreviewLocateMessage, "function");
  assert.equal(typeof mainApi.takeMediaPreviewLocateMessage, "function");

  const sessionApi = runPreload(["electron", "--xwechat-session-window"]);
  assert.equal(typeof sessionApi.openMediaPreviewWindow, "function");
  assert.equal(sessionApi.onMediaPreviewLocateMessage, undefined);

  const mediaApi = runPreload(["electron", "--xwechat-media-preview-window"]);
  assert.equal(mediaApi.isMediaPreviewWindow, true);
  assert.equal(typeof mediaApi.getMediaPreviewContext, "function");
  assert.equal(typeof mediaApi.locateMediaPreviewMessage, "function");
  assert.equal(typeof mediaApi.onMediaPreviewContext, "function");
  assert.equal(typeof mediaApi.onMediaPreviewClear, "function");
  assert.equal(typeof mediaApi.copyImageToClipboard, "function");
  assert.equal(typeof mediaApi.saveMediaAs, "function");
  assert.equal(typeof mediaApi.onAppLockChanged, "function");
  assert.equal(typeof mediaApi.onBackendChanging, "function");

  // Privileged desktop/admin/external APIs must NOT exist in media preview window
  for (const forbidden of [
    "openExternalUrl",
    "openMediaPreviewWindow",
    "openForwardViewerWindow",
    "openSessionChatWindow",
    "getWindowMaterialStatus",
    "setWindowBaseSurface",
    "onSettingsChanged",
    "chooseFile",
    "chooseImage",
    "importChatAttachments",
    "setBackendPort",
    "getDesktopCacheStats",
    "clearDesktopCache",
    "getPowerSaveStatus",
    "exportDiagnostics",
    "exportReportPdf",
    "openAppLockSettings",
  ]) {
    assert.equal(mediaApi[forbidden], undefined, `media preview window must not expose ${forbidden}`);
  }
});

test("main.cjs IPC enforces session scope for media preview copy/save/locate, rejects external/cross-session URLs, and clears on privacy/account switch", async () => {
  const mainSource = fs.readFileSync(path.join(__dirname, "..", "src", "main.cjs"), "utf8");
  const mainSection = (startMarker, endMarker) => {
    const start = mainSource.indexOf(startMarker);
    const end = mainSource.indexOf(endMarker, start);
    assert.ok(start >= 0 && end > start, `missing ${startMarker} -> ${endMarker}`);
    return mainSource.slice(start, end);
  };

  const uiOrigin = "http://127.0.0.1:10392";
  const mainSent = [];
  const mainFrame = { url: `${uiOrigin}/chat` };
  const mainWindow = {
    id: 1,
    isDestroyed: () => false,
    webContents: { mainFrame, send: (ch, p) => mainSent.push([ch, p]) },
  };
  const mediaFrame = { url: `${uiOrigin}/media-preview?popout=1` };
  const mediaWindow = {
    id: 4,
    __mediaPreviewAccount: "acc_main",
    __mediaPreviewUsername: "peer_a",
    __mediaPreviewLockEpoch: 2,
    isDestroyed: () => false,
    webContents: { mainFrame: mediaFrame },
  };
  const spoofedMediaFrame = { url: `${uiOrigin}/chat` };

  const handlers = new Map();
  let activeAccount = "acc_main";
  let privacyModeEnabled = false;
  let desktopLockEpoch = 2;
  let chatMinutesScopeEpoch = 1;
  let appLocked = false;
  const clearReasons = [];
  const openedCalls = [];
  const clipboardWrites = [];
  let mediaWinLive = mediaWindow;

  const context = {
    URL,
    Buffer,
    ipcMain: { handle: (ch, fn) => handlers.set(ch, fn), on() {} },
    mainWindow,
    activateMainWindow: async () => mainWindow,
    windowManager: {
      getPopoutWindows: () => [],
      getForwardViewerWindows: () => [],
      getMediaPreviewWindow: () => mediaWinLive,
      openMediaPreviewWindow: (sanitized, opts) => {
        openedCalls.push({ sanitized, opts });
        return { ok: true, created: true, windowId: 4 };
      },
      getMediaPreviewContext: () => samplePayload(),
      clearMediaPreviewWindow: (reason) => { clearReasons.push(reason); },
      cancelPendingOpens() {},
      clearForwardViewerWindows() {},
      setForwardViewerPrivacyMode() {},
      getGlobalHotkeyStatus: () => ({}),
      applyGlobalHotkey: () => ({}),
      openSessionChatWindow: () => ({}),
    },
    logMain() {},
    getDesktopUiUrl: () => `${uiOrigin}/`,
    formatHostForUrl: (h) => h,
    getBackendAccessHost: () => "127.0.0.1",
    getBackendPort: () => 10392,
    resolveOutputDir: () => path.resolve("out"),
    resolveDataDir: () => path.resolve("data"),
    validateMediaPreviewPayload,
    validateForwardViewerPayload: (p) => p,
    validateSessionTarget: (p) => p,
    chatNotifications: {
      getActiveAccount: () => activeAccount,
      setActiveAccount: (next) => { activeAccount = next; },
      getActiveChat: () => ({ account: activeAccount, username: "peer_a" }),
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
    pendingMediaPreviewLocate: null,
    loadDesktopSettings: () => ({ pendingOutputDir: null }),
    get desktopLockEpoch() { return desktopLockEpoch; },
    set desktopLockEpoch(v) { desktopLockEpoch = v; },
    get chatMinutesScopeEpoch() { return chatMinutesScopeEpoch; },
    set chatMinutesScopeEpoch(v) { chatMinutesScopeEpoch = v; },
    get privacyModeEnabled() { return privacyModeEnabled; },
    set privacyModeEnabled(v) { privacyModeEnabled = v; },
    BrowserWindow: Object.assign(function () {}, { fromWebContents: () => mediaWindow }),
    nativeImage: {
      createFromBuffer: (buf) => ({ isEmpty: () => buf.length === 0, getSize: () => ({ width: 100, height: 100 }) }),
    },
    clipboard: { writeImage: (img) => clipboardWrites.push(img) },
    dialog: {
      showSaveDialog: async () => ({ canceled: true }),
    },
    copyImageToClipboard: (args) =>
      mediaActions.copyImageToClipboard({
        ...args,
        fetchImpl: async (url) => ({
          ok: true,
          status: 200,
          url,
          headers: new Map([["X-Image-Variant", "original"]]),
          async arrayBuffer() { return Uint8Array.from(Buffer.from("png-bytes")).buffer; },
        }),
      }),
    saveMediaAs: (args) => mediaActions.saveMediaAs(args),
    renderPendingChatMinutesPdf() {},
    cancelPendingChatMinutesPdf() {},
    exportPendingReportPdf() {},
    getCloseBehavior: () => "tray",
    setCloseBehavior: (v) => v,
    registerDiagnosticsIpc() {},
  };

  vm.createContext(context);
  vm.runInContext(
    mainSection("function isTrustedDesktopFrame(", "async function getBackendDiagnostics(") +
      mainSection("function registerChatNotificationIpc()", "function chatMinutesAccess(") +
      mainSection("function registerOrdinaryWindowIpc(", "async function ensureBackendReadyWithFallback("),
    context
  );
  context.registerWindowIpc();

  const mainEvent = { sender: mainWindow.webContents, senderFrame: mainFrame };
  const mediaEvent = { sender: mediaWindow.webContents, senderFrame: mediaFrame };
  const wrongPathEvent = { sender: mediaWindow.webContents, senderFrame: spoofedMediaFrame };

  // 1. Open from main window succeeds; cross-account or privacy mode rejected
  assert.deepEqual(await handlers.get("window:openMediaPreviewWindow")(mainEvent, samplePayload()), {
    ok: true,
    created: true,
    windowId: 4,
  });
  assert.throws(
    () => handlers.get("window:openMediaPreviewWindow")(mainEvent, samplePayload({ account: "other_acc" })),
    /账号与当前账号不一致|不一致/
  );
  assert.throws(
    () => handlers.get("window:openMediaPreviewWindow")(mediaEvent, samplePayload()),
    /受信任的桌面聊天窗口/
  );

  // 2. Context read only allowed for trusted /media-preview frame
  assert.equal(handlers.get("window:getMediaPreviewContext")(mediaEvent).username, "peer_a");
  assert.throws(() => handlers.get("window:getMediaPreviewContext")(mainEvent), /无权读取/);
  assert.throws(() => handlers.get("window:getMediaPreviewContext")(wrongPathEvent), /无权读取/);

  // 3. media:copyImage allows same-session loopback /api/ with expectedImageVariant, rejects external & cross-session URLs
  const copied = await handlers.get("media:copyImage")(mediaEvent, {
    sourceUrl: "/api/chat/media/image?account=acc_main&username=peer_a&md5=aaa",
    expectedImageVariant: "original",
    imageScope: { account: "acc_main", username: "peer_a" },
  });
  assert.equal(copied.ok, true);
  assert.equal(clipboardWrites.length, 1);

  await assert.rejects(
    () => handlers.get("media:copyImage")(mediaEvent, { sourceUrl: "https://evil.invalid/pic.png" }),
    /禁止访问外部媒体 URL/
  );
  await assert.rejects(
    () => handlers.get("media:copyImage")(mediaEvent, {
      sourceUrl: "/api/chat/media/image?account=acc_main&username=other_peer&md5=aaa",
    }),
    /已取消/
  );
  await assert.rejects(
    () => handlers.get("media:copyImage")(mediaEvent, { sourcePath: "C:\\Windows\\win.ini" }),
    /不支持按本地路径/
  );

  // 4. media-preview:locateMessage forwards to mainWindow for matching pinned session, rejects cross-session & spoofed callers
  const locateRes = await handlers.get("media-preview:locateMessage")(mediaEvent, {
    account: "acc_main",
    username: "peer_a",
    messageId: "message_0:Msg_1:10",
  });
  assert.deepEqual({ ...locateRes }, { ok: true });
  const [locateCh, locatePayload] = mainSent.at(-1);
  assert.equal(locateCh, "media-preview:locate-message");
  assert.deepEqual({ ...locatePayload }, {
    account: "acc_main",
    username: "peer_a",
    messageId: "message_0:Msg_1:10",
  });
  assert.deepEqual({ ...handlers.get("media-preview:takeLocateMessage")(mainEvent) }, {
    account: "acc_main",
    username: "peer_a",
    messageId: "message_0:Msg_1:10",
  });

  await assert.rejects(
    () => handlers.get("media-preview:locateMessage")(mediaEvent, {
      account: "acc_main",
      username: "peer_b",
      messageId: "message_0:Msg_1:10",
    }),
    /无法定位原消息/
  );
  await assert.rejects(
    () => handlers.get("media-preview:locateMessage")(mainEvent, {
      account: "acc_main",
      username: "peer_a",
      messageId: "message_0:Msg_1:10",
    }),
    /仅允许独立媒体预览窗口/
  );

  // 5. Privacy mode toggle & account switch immediately clear media preview window
  handlers.get("app:setPrivacyMode")(mainEvent, true);
  assert.equal(clearReasons.includes("privacy-changed"), true);
  assert.throws(
    () => handlers.get("window:openMediaPreviewWindow")(mainEvent, samplePayload()),
    /隐私模式/
  );
  handlers.get("app:setPrivacyMode")(mainEvent, false);

  handlers.get("chat:setActiveAccount")(mainEvent, "acc_other");
  assert.equal(clearReasons.includes("account-changed"), true);

  // 6. Media preview window cannot call privileged channels like storage:getDesktopCacheStats, dialog:chooseFile, or material IPC
  assert.throws(() => handlers.get("dialog:chooseFile")(mediaEvent), /受信任的桌面窗口/);
  assert.throws(() => handlers.get("storage:getDesktopCacheStats")(mediaEvent), /受信任的桌面窗口/);
  assert.throws(() => handlers.get("window:getMaterialStatus")(mediaEvent), /受信任的桌面窗口/);
  assert.throws(() => handlers.get("window:setBaseSurface")(mediaEvent, "clear"), /受信任的桌面窗口/);
});
