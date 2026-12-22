const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const {
  DESKTOP_BROWSER_CACHE_CATEGORY,
  createDesktopStorageCacheController,
} = require("../src/storage-cache.cjs");

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test("getDesktopCacheStats returns Chromium cache size, Cache directory location, and ISO timestamp", async () => {
  const storageRoot = path.resolve("fake-electron-storage");
  const mainFrame = { url: "http://127.0.0.1:10392/chat" };
  const mainEvent = { sender: {}, senderFrame: mainFrame };
  const fixedNow = new Date("2026-12-16T06:00:00.000Z");

  const controller = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getStoragePath: () => storageRoot,
        getCacheSize: async () => 1234567,
        clearCache: async () => {},
      },
    },
    app: { getPath: () => path.resolve("fallback-user-data") },
    isTrustedSender: (event) => event === mainEvent,
    now: () => fixedNow,
  });

  const stats = await controller.getDesktopCacheStats(mainEvent);
  assert.deepEqual(stats, {
    supported: true,
    category: DESKTOP_BROWSER_CACHE_CATEGORY,
    bytes: 1234567,
    locations: [{ path: path.join(storageRoot, "Cache"), kind: "directory" }],
    measuredAt: "2026-12-16T06:00:00.000Z",
  });
});

test("getDesktopCacheStats falls back to app userData when session.getStoragePath is empty and throws explicitly on failures", async () => {
  const userDataDir = path.resolve("fallback-user-data");
  const mainFrame = { url: "http://127.0.0.1:10392/chat" };
  const mainEvent = { sender: {}, senderFrame: mainFrame };

  const fallbackController = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getStoragePath: () => "",
        getCacheSize: async () => 4096,
      },
    },
    app: { getPath: () => userDataDir },
    isTrustedSender: () => true,
  });
  const stats = await fallbackController.getDesktopCacheStats(mainEvent);
  assert.deepEqual(stats.locations, [{ path: path.join(userDataDir, "Cache"), kind: "directory" }]);

  const missingSession = createDesktopStorageCacheController({
    session: { defaultSession: null },
    isTrustedSender: () => true,
  });
  await assert.rejects(() => missingSession.getDesktopCacheStats(mainEvent), /桌面会话不可用/);

  const failingSize = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => {
          throw new Error("disk busy");
        },
      },
    },
    isTrustedSender: () => true,
  });
  await assert.rejects(() => failingSize.getDesktopCacheStats(mainEvent), /disk busy/);

  for (const invalidSize of [-1, Number.NaN, 12.5, "100", null]) {
    const invalidController = createDesktopStorageCacheController({
      session: { defaultSession: { getCacheSize: async () => invalidSize } },
      isTrustedSender: () => true,
    });
    await assert.rejects(() => invalidController.getDesktopCacheStats(mainEvent), /无效字节数/);
  }
});

test("clearDesktopCache only calls session.clearCache, rejects path params, prevents re-entrancy, and clamps freedBytes", async () => {
  const mainFrame = { url: "http://127.0.0.1:10392/chat" };
  const mainEvent = { sender: {}, senderFrame: mainFrame };
  const calls = [];
  const clearGate = createDeferred();
  let sizeReads = 0;

  const controller = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => {
          sizeReads += 1;
          calls.push(`getCacheSize:${sizeReads}`);
          return sizeReads === 1 ? 50000 : 2000;
        },
        clearCache: async () => {
          calls.push("clearCache");
          await clearGate.promise;
        },
        clearStorageData: async () => {
          calls.push("clearStorageData");
          throw new Error("must never clear user storage data");
        },
      },
    },
    isTrustedSender: () => true,
  });

  await assert.rejects(
    () => controller.clearDesktopCache(mainEvent, { requestId: "req-1", path: "C:\\Windows" }),
    /不接受参数/
  );

  const pending = controller.clearDesktopCache(mainEvent, { requestId: "req-1" });
  await new Promise((resolve) => setImmediate(resolve));

  // Re-entrant cleanup is explicitly rejected while one is active.
  await assert.rejects(
    () => controller.clearDesktopCache(mainEvent, { requestId: "req-2" }),
    /正在进行中/
  );

  // Once clearCache() has started, cancel returns false and cleanup completes honestly as success.
  assert.deepEqual(controller.cancelDesktopCacheCleanup(mainEvent, { requestId: "req-1" }), {
    cancelled: false,
  });

  clearGate.resolve();
  const result = await pending;
  assert.equal(result.status, "success");
  assert.equal(result.category, DESKTOP_BROWSER_CACHE_CATEGORY);
  assert.equal(result.beforeBytes, 50000);
  assert.equal(result.afterBytes, 2000);
  assert.equal(result.freedBytes, 48000);
  assert.equal(result.cancelled, false);
  assert.equal(typeof result.note, "string");
  assert.ok(result.note.length > 0);
  assert.deepEqual(calls, ["getCacheSize:1", "clearCache", "getCacheSize:2"]);
  assert.equal(controller.isCleanupInProgress(), false);

  // If afterBytes grows slightly due to concurrent Chromium activity, freedBytes clamps at 0.
  let secondReads = 0;
  const growController = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => {
          secondReads += 1;
          return secondReads === 1 ? 1000 : 1500;
        },
        clearCache: async () => {},
      },
    },
    isTrustedSender: () => true,
  });
  const growRes = await growController.clearDesktopCache(mainEvent, { requestId: "req-grow" });
  assert.equal(growRes.freedBytes, 0);
});

test("cooperative cancellation before clearCache stops cleanup cleanly and enforces same senderFrame + requestId", async () => {
  const mainFrame = { url: "http://127.0.0.1:10392/chat" };
  const otherFrame = { url: "http://127.0.0.1:10392/chat" };
  const mainEvent = { sender: {}, senderFrame: mainFrame };
  const otherFrameEvent = { sender: {}, senderFrame: otherFrame };
  const measureGate = createDeferred();
  let clearCalled = false;

  const controller = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => {
          await measureGate.promise;
          return 98765;
        },
        clearCache: async () => {
          clearCalled = true;
        },
      },
    },
    isTrustedSender: () => true,
  });

  const pending = controller.clearDesktopCache(mainEvent, { requestId: "req-cancel" });

  // Wrong requestId, empty requestId, or different senderFrame must NOT cancel the job.
  assert.deepEqual(controller.cancelDesktopCacheCleanup(mainEvent, { requestId: "" }), { cancelled: false });
  assert.deepEqual(controller.cancelDesktopCacheCleanup(mainEvent, { requestId: "other-id" }), { cancelled: false });
  assert.deepEqual(controller.cancelDesktopCacheCleanup(otherFrameEvent, { requestId: "req-cancel" }), {
    cancelled: false,
  });

  // Matching senderFrame and requestId cancels before clearCache commits.
  assert.deepEqual(controller.cancelDesktopCacheCleanup(mainEvent, { requestId: "req-cancel" }), {
    cancelled: true,
  });

  measureGate.resolve();
  const result = await pending;
  assert.equal(clearCalled, false);
  assert.deepEqual(result, {
    status: "cancelled",
    category: DESKTOP_BROWSER_CACHE_CATEGORY,
    beforeBytes: 98765,
    afterBytes: 98765,
    freedBytes: 0,
    cancelled: true,
    note: "已取消清理桌面界面缓存。",
  });
  assert.equal(controller.isCleanupInProgress(), false);
});

test("lock state, epoch changes, quitting, and clearCache errors abort explicitly without false success", async () => {
  const mainFrame = { url: "http://127.0.0.1:10392/chat" };
  const mainEvent = { sender: {}, senderFrame: mainFrame };
  let blocked = false;
  let epoch = 3;
  let clearCalled = false;
  const measureGate = createDeferred();

  const controller = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => {
          await measureGate.promise;
          return 4096;
        },
        clearCache: async () => {
          clearCalled = true;
        },
      },
    },
    isTrustedSender: () => true,
    isBlocked: () => blocked,
    getLockEpoch: () => epoch,
  });

  blocked = true;
  await assert.rejects(() => controller.getDesktopCacheStats(mainEvent), /锁定|退出/);
  await assert.rejects(() => controller.clearDesktopCache(mainEvent, { requestId: "r1" }), /锁定|退出/);
  assert.throws(() => controller.cancelDesktopCacheCleanup(mainEvent, { requestId: "r1" }), /锁定|退出/);
  blocked = false;

  // Epoch change mid-measurement aborts BEFORE clearCache() runs.
  const pending = controller.clearDesktopCache(mainEvent, { requestId: "r2" });
  epoch = 4;
  measureGate.resolve();
  await assert.rejects(pending, /应用锁状态已变更/);
  assert.equal(clearCalled, false);
  assert.equal(controller.isCleanupInProgress(), false);

  // Underlying clearCache failure throws explicitly and clears active lock.
  const failingClear = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getCacheSize: async () => 1024,
        clearCache: async () => {
          throw new Error("cache file locked");
        },
      },
    },
    isTrustedSender: () => true,
  });
  await assert.rejects(() => failingClear.clearDesktopCache(mainEvent, { requestId: "r3" }), /cache file locked/);
  assert.equal(failingClear.isCleanupInProgress(), false);
});

test("preload.cjs exposes storage cache methods ONLY to main window and strips non-requestId fields", async () => {
  const preloadPath = path.join(__dirname, "..", "src", "preload.cjs");
  const source = fs.readFileSync(preloadPath, "utf8");

  const runPreload = (argv) => {
    let exposedApi = null;
    const invokes = [];
    const sandbox = {
      require(mod) {
        if (mod === "electron") {
          return {
            contextBridge: {
              exposeInMainWorld(_name, api) {
                exposedApi = api;
              },
            },
            ipcRenderer: {
              invoke: (channel, payload) => {
                invokes.push([channel, payload]);
                return Promise.resolve({ ok: true });
              },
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
    return { api: exposedApi, invokes };
  };

  const main = runPreload(["electron"]);
  assert.equal(typeof main.api.getDesktopCacheStats, "function");
  assert.equal(typeof main.api.clearDesktopCache, "function");
  assert.equal(typeof main.api.cancelDesktopCacheCleanup, "function");

  await main.api.getDesktopCacheStats();
  await main.api.clearDesktopCache({ requestId: "r-10", path: "C:\\Users\\secret" });
  await main.api.cancelDesktopCacheCleanup({ requestId: "r-10", extra: true });
  assert.deepEqual(
    main.invokes.map(([channel, payload]) => [channel, payload ? { ...payload } : undefined]),
    [
      ["storage:getDesktopCacheStats", undefined],
      ["storage:clearDesktopCache", { requestId: "r-10" }],
      ["storage:cancelDesktopCacheCleanup", { requestId: "r-10" }],
    ]
  );

  for (const flag of ["--xwechat-session-window", "--xwechat-forward-window"]) {
    const restricted = runPreload(["electron", flag]);
    assert.equal(restricted.api.getDesktopCacheStats, undefined);
    assert.equal(restricted.api.clearDesktopCache, undefined);
    assert.equal(restricted.api.cancelDesktopCacheCleanup, undefined);
  }
});

test("main.cjs restricts storage:* IPC channels strictly to unlocked mainWindow", async () => {
  const mainSource = fs.readFileSync(path.join(__dirname, "..", "src", "main.cjs"), "utf8");
  const mainSection = (startMarker, endMarker) => {
    const start = mainSource.indexOf(startMarker);
    const end = mainSource.indexOf(endMarker, start);
    assert.ok(start >= 0 && end > start, `missing section ${startMarker} -> ${endMarker}`);
    return mainSource.slice(start, end);
  };

  const uiOrigin = "http://127.0.0.1:10392";
  const mainFrame = { url: `${uiOrigin}/chat` };
  const mainWindow = { id: 1, isDestroyed: () => false, webContents: { mainFrame } };
  const sessionFrame = { url: `${uiOrigin}/chat/peer1?popout=1&account=acc1` };
  const sessionWindow = {
    id: 2,
    __sessionAccount: "acc1",
    __sessionUsername: "peer1",
    isDestroyed: () => false,
    webContents: { mainFrame: sessionFrame },
  };
  const forwardFrame = { url: `${uiOrigin}/forward-viewer?popout=1` };
  const forwardWindow = { id: 3, isDestroyed: () => false, webContents: { mainFrame: forwardFrame } };

  const handlers = new Map();
  let appLocked = false;
  let screenLocked = false;
  let isQuitting = false;
  let desktopLockEpoch = 1;
  let cacheBytes = 8192;

  const context = {
    URL,
    Buffer,
    ipcMain: { handle: (ch, fn) => handlers.set(ch, fn), on() {} },
    mainWindow,
    windowManager: {
      getPopoutWindows: () => [sessionWindow],
      getForwardViewerWindows: () => [forwardWindow],
    },
    getDesktopUiUrl: () => `${uiOrigin}/`,
    appLock: { isLocked: () => appLocked },
    get screenLocked() { return screenLocked; },
    set screenLocked(v) { screenLocked = v; },
    get isQuitting() { return isQuitting; },
    set isQuitting(v) { isQuitting = v; },
    get desktopLockEpoch() { return desktopLockEpoch; },
    set desktopLockEpoch(v) { desktopLockEpoch = v; },
    registerChatNotificationIpc() {},
    registerDiagnosticsIpc() {},
    renderPendingChatMinutesPdf() {},
    cancelPendingChatMinutesPdf() {},
    exportPendingReportPdf() {},
  };

  vm.createContext(context);
  vm.runInContext(
    mainSection("function isTrustedDesktopFrame(", "async function getBackendDiagnostics(") +
      mainSection("function registerWindowIpc()", "function chatMinutesAccess(") +
      mainSection("function registerOrdinaryWindowIpc(", "async function ensureBackendReadyWithFallback("),
    context
  );
  context.desktopStorageCache = createDesktopStorageCacheController({
    session: {
      defaultSession: {
        getStoragePath: () => path.resolve("desktop-profile"),
        getCacheSize: async () => cacheBytes,
        clearCache: async () => { cacheBytes = 0; },
      },
    },
    app: { getPath: () => path.resolve("desktop-profile") },
    isTrustedSender: (event) => context.isTrustedDesktopFrame(event, mainWindow),
    isBlocked: () => screenLocked || appLocked || isQuitting,
    getLockEpoch: () => desktopLockEpoch,
  });
  context.registerWindowIpc();

  const mainEvent = { sender: mainWindow.webContents, senderFrame: mainFrame };
  const sessionEvent = { sender: sessionWindow.webContents, senderFrame: sessionFrame };
  const forwardEvent = { sender: forwardWindow.webContents, senderFrame: forwardFrame };

  for (const ch of [
    "storage:getDesktopCacheStats",
    "storage:clearDesktopCache",
    "storage:cancelDesktopCacheCleanup",
  ]) {
    assert.ok(handlers.has(ch), `expected handler ${ch}`);
    assert.throws(() => handlers.get(ch)(sessionEvent, { requestId: "x" }), /受信任的桌面窗口/);
    assert.throws(() => handlers.get(ch)(forwardEvent, { requestId: "x" }), /受信任的桌面窗口/);
  }

  const stats = await handlers.get("storage:getDesktopCacheStats")(mainEvent);
  assert.equal(stats.supported, true);
  assert.equal(stats.bytes, 8192);

  const cleared = await handlers.get("storage:clearDesktopCache")(mainEvent, { requestId: "m1" });
  assert.equal(cleared.status, "success");
  assert.equal(cleared.beforeBytes, 8192);
  assert.equal(cleared.afterBytes, 0);
  assert.equal(cleared.freedBytes, 8192);

  appLocked = true;
  assert.throws(() => handlers.get("storage:getDesktopCacheStats")(mainEvent), /锁定/);
  appLocked = false;
  isQuitting = true;
  await assert.rejects(() => handlers.get("storage:getDesktopCacheStats")(mainEvent), /锁定|退出/);
});
