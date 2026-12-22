const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const {
  createPowerSaveGuard,
  createBackendActiveTaskProber,
  isAutoReplyActiveStatus,
  isScheduledSendJobActive,
  isExportJobActive,
} = require("../src/power-save-guard.cjs");

function createFakePowerSaveBlocker() {
  let nextId = 1;
  const active = new Map();
  const startCalls = [];
  const stopCalls = [];
  return {
    start(type) {
      const id = nextId++;
      active.set(id, type);
      startCalls.push({ id, type });
      return id;
    },
    stop(id) {
      stopCalls.push(id);
      active.delete(id);
    },
    isStarted(id) {
      return active.has(id);
    },
    get activeCount() {
      return active.size;
    },
    startCalls,
    stopCalls,
  };
}

function createDeferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test("default disabled setting keeps powerSaveBlocker leases strictly at 0 even when active tasks exist", async () => {
  const blocker = createFakePowerSaveBlocker();
  let probeCalls = 0;

  const guard = createPowerSaveGuard({
    powerSaveBlocker: blocker,
    isEnabled: () => false,
    isLocked: () => false,
    isBackendRunning: () => true,
    isQuitting: () => false,
    getLockEpoch: () => 1,
    pollIntervalMs: 0,
    probeActiveTasks: async () => {
      probeCalls += 1;
      return { locked: false, aborted: false, tasks: [{ kind: "auto_reply", count: 1 }] };
    },
  });

  const status = await guard.refreshNow();
  assert.equal(status.enabled, false);
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "disabled");
  assert.equal(guard.getLeaseCount(), 0);
  assert.equal(blocker.activeCount, 0);
  assert.equal(blocker.startCalls.length, 0);
  assert.equal(probeCalls, 0);
  guard.dispose();
});

test("enabled setting acquires 0 leases when idle, strictly 1 lease with any active task, and releases immediately on lock/toggle/empty/backend-exit/quit", async () => {
  const blocker = createFakePowerSaveBlocker();
  let enabled = true;
  let locked = false;
  let backendRunning = true;
  let quitting = false;
  let lockEpoch = 1;
  let tasks = [];
  const emitted = [];

  const guard = createPowerSaveGuard({
    powerSaveBlocker: blocker,
    isEnabled: () => enabled,
    isLocked: () => locked,
    isBackendRunning: () => backendRunning,
    isQuitting: () => quitting,
    getLockEpoch: () => lockEpoch,
    pollIntervalMs: 0,
    probeActiveTasks: async () => ({ locked: false, aborted: false, tasks }),
    onStatusChanged: (status) => emitted.push(status),
  });

  // 1. Enabled with no active tasks -> 0 leases
  let status = await guard.refreshNow();
  assert.equal(status.enabled, true);
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "idle");
  assert.equal(blocker.activeCount, 0);

  // 2. Auto-reply running -> holds 1 prevent-app-suspension lease
  tasks = [{ kind: "auto_reply", label: "自动回复运行中", count: 1 }];
  status = await guard.refreshNow();
  assert.equal(status.holding, true);
  assert.equal(status.blockerCount, 1);
  assert.equal(status.state, "active");
  assert.deepEqual(status.reasons, ["自动回复运行中"]);
  assert.equal(blocker.activeCount, 1);
  assert.equal(blocker.startCalls.length, 1);
  assert.equal(blocker.startCalls[0].type, "prevent-app-suspension");

  // 3. Adding scheduled sends + background exports still keeps strictly 1 lease (no duplicate start)
  tasks = [
    { kind: "auto_reply", label: "自动回复运行中", count: 1 },
    { kind: "scheduled_send", label: "存在未到期定时发送", count: 2 },
    { kind: "background_export", label: "后台导出队列运行中", count: 1 },
  ];
  status = await guard.refreshNow();
  assert.equal(status.blockerCount, 1);
  assert.equal(blocker.activeCount, 1);
  assert.equal(blocker.startCalls.length, 1);
  assert.deepEqual(status.reasons, [
    "自动回复运行中",
    "存在未到期定时发送（2 项）",
    "后台导出队列运行中",
  ]);

  // 4. Lock screen immediately releases lease to 0 synchronously
  locked = true;
  lockEpoch += 1;
  status = guard.onLockStateChange(true);
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "locked");
  assert.equal(blocker.activeCount, 0);
  assert.equal(blocker.stopCalls.length, 1);

  // 5. Unlock re-acquires 1 lease when tasks remain active
  locked = false;
  status = await guard.refreshNow();
  assert.equal(status.holding, true);
  assert.equal(status.blockerCount, 1);
  assert.equal(blocker.activeCount, 1);

  // 6. Turning setting OFF immediately releases lease to 0
  enabled = false;
  status = await guard.onEnabledChanged(false);
  assert.equal(status.enabled, false);
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "disabled");
  assert.equal(blocker.activeCount, 0);

  // 7. Re-enable with active task -> acquires 1 lease, then clearing queue releases to 0
  enabled = true;
  status = await guard.onEnabledChanged(true);
  assert.equal(status.blockerCount, 1);
  assert.equal(blocker.activeCount, 1);

  tasks = [];
  status = await guard.refreshNow();
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "idle");
  assert.equal(blocker.activeCount, 0);

  // 8. Re-acquire then backend exit immediately releases to 0
  tasks = [{ kind: "background_export", label: "后台导出队列运行中", count: 1 }];
  await guard.refreshNow();
  assert.equal(blocker.activeCount, 1);

  backendRunning = false;
  status = guard.onBackendStateChange(false);
  assert.equal(status.holding, false);
  assert.equal(status.blockerCount, 0);
  assert.equal(status.state, "backend_stopped");
  assert.equal(blocker.activeCount, 0);

  // 9. Re-acquire then app quit / dispose releases to 0
  backendRunning = true;
  await guard.refreshNow();
  assert.equal(blocker.activeCount, 1);

  quitting = true;
  guard.dispose();
  assert.equal(blocker.activeCount, 0);
  assert.equal(guard.getLeaseCount(), 0);
  assert.ok(emitted.length > 0);
});

test("stale probe arriving after lock epoch change or error releases lease and never acquires a zombie blocker", async () => {
  const blocker = createFakePowerSaveBlocker();
  let lockEpoch = 1;
  let gate = createDeferred();
  let shouldThrow = false;

  const guard = createPowerSaveGuard({
    powerSaveBlocker: blocker,
    isEnabled: () => true,
    isLocked: () => false,
    isBackendRunning: () => true,
    isQuitting: () => false,
    getLockEpoch: () => lockEpoch,
    pollIntervalMs: 0,
    probeActiveTasks: async ({ signal }) => {
      if (shouldThrow) throw new Error("backend unreachable");
      const result = await gate.promise;
      if (signal.aborted) return { aborted: true, tasks: [] };
      return result;
    },
  });

  // Start a probe, then bump lockEpoch before it resolves
  const pending = guard.refreshNow();
  lockEpoch = 2;
  gate.resolve({ locked: false, aborted: false, tasks: [{ kind: "auto_reply", count: 1 }] });
  const staleStatus = await pending;
  assert.equal(staleStatus.blockerCount, 0);
  assert.equal(blocker.activeCount, 0);

  // Acquire cleanly, then probe returns HTTP 423 locked -> immediate release
  gate = createDeferred();
  const acquirePending = guard.refreshNow();
  gate.resolve({ locked: false, aborted: false, tasks: [{ kind: "scheduled_send", count: 1 }] });
  await acquirePending;
  assert.equal(blocker.activeCount, 1);

  gate = createDeferred();
  const lockedPending = guard.refreshNow();
  gate.resolve({ locked: true, aborted: false, tasks: [] });
  const lockedStatus = await lockedPending;
  assert.equal(lockedStatus.state, "locked");
  assert.equal(lockedStatus.blockerCount, 0);
  assert.equal(blocker.activeCount, 0);

  // Acquire again, then probe fails -> fail-closed release and explicit error state
  gate = createDeferred();
  const acquireAgain = guard.refreshNow();
  gate.resolve({ locked: false, aborted: false, tasks: [{ kind: "background_export", count: 1 }] });
  await acquireAgain;
  assert.equal(blocker.activeCount, 1);

  shouldThrow = true;
  const errStatus = await guard.refreshNow();
  assert.equal(errStatus.state, "error");
  assert.equal(errStatus.blockerCount, 0);
  assert.equal(blocker.activeCount, 0);
  assert.match(errStatus.lastError, /backend unreachable/);
  guard.dispose();
});

test("createBackendActiveTaskProber classifies auto-reply, unexpired scheduled sends, and export queue across endpoints and honors HTTP 423", async () => {
  const fixedNow = Date.UTC(2026, 11, 31, 10, 0, 0); // 2026-12-31 -> checks 2026-12 and 2027-01
  const nowSec = fixedNow / 1000;
  let force423 = false;
  let routeMap = {
    "/api/chat/accounts": {
      status: "success",
      accounts: ["acc1", "key_only_acc"],
      switchable_accounts: ["acc1"],
    },
    "/api/chat/exports": { status: "success", jobs: [{ exportId: "fg-done", status: "done" }] },
    "/api/sns/exports": { status: "success", jobs: [] },
    "/api/ai/auto-reply/status?account=acc1": {
      state: "running",
      account: "acc1",
      active_account: "acc1",
      sessions: [{ session_id: "peer1", status: "running" }],
    },
    "/api/ai/auto-reply/status?account=key_only_acc": {
      state: "off",
      account: "key_only_acc",
      active_account: "acc1",
      sessions: [],
    },
    "/api/chat/scheduled-sends/calendar?account=acc1&year=2026&month=12": {
      jobs: [
        { job_id: "sched-missed", status: "missed", planned_at: nowSec - 3600 },
        { job_id: "sched-paused", status: "paused", planned_at: nowSec + 3600 },
        { job_id: "sched-future-dec", status: "pending", planned_at: nowSec + 1800 },
      ],
    },
    "/api/chat/scheduled-sends/calendar?account=acc1&year=2027&month=1": {
      jobs: [
        { job_id: "sched-future-jan", status: "pending", planned_at: nowSec + 86400 * 2 },
      ],
    },
    "/api/chat/scheduled-sends/calendar?account=key_only_acc&year=2026&month=12": { jobs: [] },
    "/api/chat/scheduled-sends/calendar?account=key_only_acc&year=2027&month=1": { jobs: [] },
    "/api/chat/exports?account=acc1&background=true": {
      status: "success",
      jobs: [
        { exportId: "bg-1", status: "running" },
        { exportId: "bg-2", status: "paused" },
      ],
    },
  };

  const prober = createBackendActiveTaskProber({
    getBackendOrigin: () => "http://127.0.0.1:10392",
    now: () => fixedNow,
    fetchImpl: async (url) => {
      if (force423) {
        return { ok: false, status: 423, text: async () => '{"detail":"locked"}' };
      }
      const parsed = new URL(url);
      const key = `${parsed.pathname}${parsed.search}`;
      assert.ok(Object.hasOwn(routeMap, key), `unexpected endpoint queried: ${key}`);
      return {
        ok: true,
        status: 200,
        json: async () => routeMap[key],
      };
    },
  });

  const active = await prober({});
  assert.equal(active.locked, false);
  assert.deepEqual(active.tasks, [
    { kind: "auto_reply", label: "自动回复运行中", count: 1 },
    { kind: "scheduled_send", label: "存在未到期定时发送", count: 2 },
    { kind: "background_export", label: "后台导出队列运行中", count: 1 },
  ]);

  // Paused / off / missed states produce 0 active tasks
  assert.equal(isAutoReplyActiveStatus({ state: "paused", sessions: [{ status: "paused" }] }), false);
  assert.equal(isAutoReplyActiveStatus({ state: "running", sessions: [{ status: "paused" }] }), false);
  assert.equal(isScheduledSendJobActive({ status: "missed", planned_at: nowSec - 600 }, nowSec), false);
  assert.equal(isScheduledSendJobActive({ status: "pending", planned_at: nowSec - 600 }, nowSec), false);
  assert.equal(isExportJobActive({ status: "paused" }), false);

  // HTTP 423 returns locked=true immediately
  force423 = true;
  const lockedRes = await prober({});
  assert.equal(lockedRes.locked, true);
  assert.deepEqual(lockedRes.tasks, []);
});

test("preload.cjs and main.cjs expose power-save IPC strictly to unlocked main window", async () => {
  const preloadPath = path.join(__dirname, "..", "src", "preload.cjs");
  const preloadSource = fs.readFileSync(preloadPath, "utf8");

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
    vm.runInNewContext(preloadSource, sandbox, { filename: preloadPath });
    return exposedApi;
  };

  const mainApi = runPreload(["electron"]);
  assert.equal(typeof mainApi.getPowerSaveStatus, "function");
  assert.equal(typeof mainApi.setPreventSleepDuringActiveTasks, "function");
  assert.equal(typeof mainApi.onPowerSaveStatusChanged, "function");

  for (const flag of ["--xwechat-session-window", "--xwechat-forward-window"]) {
    const restricted = runPreload(["electron", flag]);
    assert.equal(restricted.getPowerSaveStatus, undefined);
    assert.equal(restricted.setPreventSleepDuringActiveTasks, undefined);
    assert.equal(restricted.onPowerSaveStatusChanged, undefined);
  }

  const mainSource = fs.readFileSync(path.join(__dirname, "..", "src", "main.cjs"), "utf8");
  const mainSection = (startMarker, endMarker) => {
    const start = mainSource.indexOf(startMarker);
    const end = mainSource.indexOf(endMarker, start);
    assert.ok(start >= 0 && end > start, `missing ${startMarker} -> ${endMarker}`);
    return mainSource.slice(start, end);
  };

  const uiOrigin = "http://127.0.0.1:10392";
  const mainFrame = { url: `${uiOrigin}/chat` };
  const sent = [];
  const mainWindow = {
    id: 1,
    isDestroyed: () => false,
    webContents: { mainFrame, send: (ch, payload) => sent.push([ch, payload]) },
  };
  const sessionFrame = { url: `${uiOrigin}/chat/peer1?popout=1&account=acc1` };
  const sessionWindow = {
    id: 2,
    __sessionAccount: "acc1",
    __sessionUsername: "peer1",
    isDestroyed: () => false,
    webContents: { mainFrame: sessionFrame },
  };

  const blocker = createFakePowerSaveBlocker();
  const settings = { preventSleepDuringActiveTasks: false };
  const handlers = new Map();
  let appLocked = false;
  let desktopLockEpoch = 1;

  const guard = createPowerSaveGuard({
    powerSaveBlocker: blocker,
    isEnabled: () => settings.preventSleepDuringActiveTasks,
    isLocked: () => appLocked,
    isBackendRunning: () => true,
    isQuitting: () => false,
    getLockEpoch: () => desktopLockEpoch,
    pollIntervalMs: 0,
    probeActiveTasks: async () => ({
      locked: false,
      aborted: false,
      tasks: [{ kind: "auto_reply", label: "自动回复运行中", count: 1 }],
    }),
  });

  const context = {
    URL,
    Buffer,
    ipcMain: { handle: (ch, fn) => handlers.set(ch, fn), on() {} },
    mainWindow,
    windowManager: { getPopoutWindows: () => [sessionWindow], getForwardViewerWindows: () => [] },
    getDesktopUiUrl: () => `${uiOrigin}/`,
    appLock: { isLocked: () => appLocked },
    screenLocked: false,
    get desktopLockEpoch() { return desktopLockEpoch; },
    set desktopLockEpoch(v) { desktopLockEpoch = v; },
    loadDesktopSettings: () => settings,
    persistDesktopSettings: (next) => { Object.assign(settings, next); },
    powerSaveGuard: guard,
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
  context.registerWindowIpc();

  const mainEvent = { sender: mainWindow.webContents, senderFrame: mainFrame };
  const sessionEvent = { sender: sessionWindow.webContents, senderFrame: sessionFrame };

  assert.throws(() => handlers.get("app:getPowerSaveStatus")(sessionEvent), /受信任的桌面窗口/);
  assert.throws(() => handlers.get("app:setPreventSleepDuringActiveTasks")(sessionEvent, true), /受信任的桌面窗口/);
  await assert.rejects(() => handlers.get("app:setPreventSleepDuringActiveTasks")(mainEvent, "yes"), /布尔值/);

  const initial = await handlers.get("app:getPowerSaveStatus")(mainEvent);
  assert.equal(initial.enabled, false);
  assert.equal(initial.blockerCount, 0);

  const enabledStatus = await handlers.get("app:setPreventSleepDuringActiveTasks")(mainEvent, true);
  assert.equal(settings.preventSleepDuringActiveTasks, true);
  assert.equal(enabledStatus.holding, true);
  assert.equal(enabledStatus.blockerCount, 1);
  assert.equal(blocker.activeCount, 1);
  assert.equal(sent.some(([ch, p]) => ch === "desktop:settingsChanged" && p.preventSleepDuringActiveTasks === true), true);

  appLocked = true;
  assert.throws(() => handlers.get("app:getPowerSaveStatus")(mainEvent), /锁定/);
  guard.dispose();
  assert.equal(blocker.activeCount, 0);
});
