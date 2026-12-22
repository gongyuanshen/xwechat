const ACTIVE_TASK_LABELS = Object.freeze({
  auto_reply: "自动回复运行中",
  scheduled_send: "存在未到期定时发送",
  background_export: "后台导出队列运行中",
});

const ACTIVE_EXPORT_STATUSES = new Set(["running", "queued"]);
const MISSED_SCHEDULE_GRACE_SEC = 60;

function formatTaskReason(task) {
  const label = String(task?.label || ACTIVE_TASK_LABELS[task?.kind] || "").trim();
  const count = Number(task?.count || 0);
  if (!label) return "";
  return count > 1 ? `${label}（${count} 项）` : label;
}

function summarizeStatus({ state, holding, reasons, lastError }) {
  if (state === "disabled") {
    return "未开启：默认允许系统按电源计划自动休眠";
  }
  if (state === "locked") {
    return "已暂停保活：应用或系统已锁定，防休眠租约已释放";
  }
  if (state === "backend_stopped") {
    return "已暂停保活：本地后端未运行，防休眠租约已释放";
  }
  if (state === "error") {
    return lastError
      ? `活跃任务状态检测失败（未持有防休眠租约）：${lastError}`
      : "活跃任务状态检测失败（未持有防休眠租约）";
  }
  if (state === "active" && holding) {
    return reasons.length
      ? `保活中（防止应用挂起）：${reasons.join("、")}`
      : "保活中（防止应用挂起）";
  }
  return "已开启，当前无活跃后台任务（未占用防休眠租约）";
}

function isAutoReplyActiveStatus(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return false;
  const state = String(payload.state || "").trim().toLowerCase();
  if (state === "starting") return true;
  if (state !== "running") return false;
  if (Array.isArray(payload.sessions) && payload.sessions.length > 0) {
    return payload.sessions.some((item) => {
      const s = String(item?.status || "").trim().toLowerCase();
      return s === "running" || s === "starting";
    });
  }
  return true;
}

function isScheduledSendJobActive(job, nowSec) {
  if (!job || typeof job !== "object" || Array.isArray(job)) return false;
  const status = String(job.status || "").trim().toLowerCase();
  if (status === "running") return true;
  if (status !== "pending") return false;
  const plannedAt = job.planned_at ?? job.next_run_at ?? job.scheduled_at;
  if (plannedAt === undefined || plannedAt === null) return true;
  const plannedNum = Number(plannedAt);
  if (!Number.isFinite(plannedNum)) return false;
  return plannedNum >= nowSec - MISSED_SCHEDULE_GRACE_SEC;
}

function isExportJobActive(job) {
  if (!job || typeof job !== "object" || Array.isArray(job)) return false;
  const status = String(job.status || "").trim().toLowerCase();
  return ACTIVE_EXPORT_STATUSES.has(status);
}

async function fetchJsonWithTimeout(url, { fetchImpl, signal, timeoutMs }) {
  const controller = new AbortController();
  const onParentAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener("abort", onParentAbort, { once: true });
    }
  }
  const timer =
    timeoutMs > 0
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;
  if (timer && typeof timer.unref === "function") timer.unref();

  try {
    const response = await fetchImpl(url, {
      method: "GET",
      redirect: "error",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (response.status === 423) {
      return { locked: true, data: null };
    }
    if (!response.ok) {
      let detail = "";
      try {
        const text = await response.text();
        if (text) {
          try {
            const parsed = JSON.parse(text);
            if (typeof parsed?.detail === "string") detail = parsed.detail;
            else if (typeof parsed?.detail?.message === "string") detail = parsed.detail.message;
            else if (typeof parsed?.message === "string") detail = parsed.message;
          } catch {
            detail = text.slice(0, 160);
          }
        }
      } catch (readError) {
        detail = `无法读取错误响应：${readError?.message || readError}`;
      }
      throw new Error(detail ? `HTTP ${response.status}：${detail}` : `HTTP ${response.status}`);
    }
    const data = await response.json();
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("后端返回了无效的 JSON 对象");
    }
    return { locked: false, data };
  } finally {
    if (timer) clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onParentAbort);
  }
}

function createBackendActiveTaskProber({
  getBackendOrigin,
  getActiveAccount = () => "",
  fetchImpl = globalThis.fetch,
  now = () => Date.now(),
  timeoutMs = 3000,
} = {}) {
  return async function probeActiveTasks({ signal } = {}) {
    if (signal?.aborted) return { locked: false, aborted: true, tasks: [] };
    if (typeof fetchImpl !== "function") {
      throw new Error("当前运行时缺少 fetch 实现，无法检测后台活跃任务");
    }
    const origin = String(getBackendOrigin?.() || "").trim().replace(/\/+$/, "");
    if (!origin) {
      throw new Error("无法解析本机后端地址");
    }

    const request = async (pathname) => {
      try {
        return await fetchJsonWithTimeout(`${origin}${pathname}`, { fetchImpl, signal, timeoutMs });
      } catch (error) {
        if (signal?.aborted) return { aborted: true, locked: false, data: null };
        throw error;
      }
    };

    const accountsRes = await request("/api/chat/accounts");
    if (accountsRes.aborted || signal?.aborted) return { locked: false, aborted: true, tasks: [] };
    if (accountsRes.locked) return { locked: true, aborted: false, tasks: [] };

    const accountSet = new Set();
    if (Array.isArray(accountsRes.data?.accounts)) {
      for (const acc of accountsRes.data.accounts) {
        const trimmed = typeof acc === "string" ? acc.trim() : "";
        if (trimmed) accountSet.add(trimmed);
      }
    }
    const switchableRaw = Array.isArray(accountsRes.data?.switchable_accounts)
      ? accountsRes.data.switchable_accounts
      : Array.isArray(accountsRes.data?.switchableAccounts)
        ? accountsRes.data.switchableAccounts
        : null;
    const exportAccountSet = new Set();
    if (switchableRaw) {
      for (const acc of switchableRaw) {
        const trimmed = typeof acc === "string" ? acc.trim() : "";
        if (trimmed) {
          accountSet.add(trimmed);
          exportAccountSet.add(trimmed);
        }
      }
    }
    const activeAccount = String(getActiveAccount?.() || "").trim();
    if (activeAccount) accountSet.add(activeAccount);
    const accounts = [...accountSet];
    const exportAccounts = switchableRaw ? exportAccountSet : accountSet;

    const nowMs = Number(now());
    const nowSec = nowMs / 1000;
    const baseDate = new Date(nowMs);
    const year1 = baseDate.getFullYear();
    const month1 = baseDate.getMonth() + 1;
    const year2 = month1 === 12 ? year1 + 1 : year1;
    const month2 = month1 === 12 ? 1 : month1 + 1;

    const autoReplyActiveAccounts = new Set();
    const scheduledActiveJobIds = new Set();
    const activeExportIds = new Set();
    let locked = false;

    const collectExports = (payload, prefix) => {
      const jobs = Array.isArray(payload?.jobs) ? payload.jobs : [];
      for (const job of jobs) {
        if (isExportJobActive(job)) {
          const id = String(job.exportId || job.export_id || job.id || `${prefix}:${activeExportIds.size}`).trim();
          activeExportIds.add(`${prefix}:${id}`);
        }
      }
    };

    // Global in-memory chat exports + SNS exports
    const [fgExportsRes, snsExportsRes] = await Promise.all([
      request("/api/chat/exports"),
      request("/api/sns/exports"),
    ]);
    if (signal?.aborted || fgExportsRes.aborted || snsExportsRes.aborted) {
      return { locked: false, aborted: true, tasks: [] };
    }
    if (fgExportsRes.locked || snsExportsRes.locked) {
      return { locked: true, aborted: false, tasks: [] };
    }
    collectExports(fgExportsRes.data, "chat-fg");
    collectExports(snsExportsRes.data, "sns");

    const checkedAutoReplyAccounts = new Set();
    const checkAutoReplyForAccount = async (acc) => {
      if (!acc || checkedAutoReplyAccounts.has(acc)) return;
      checkedAutoReplyAccounts.add(acc);
      const res = await request(`/api/ai/auto-reply/status?account=${encodeURIComponent(acc)}`);
      if (res.aborted || signal?.aborted) return;
      if (res.locked) {
        locked = true;
        return;
      }
      if (isAutoReplyActiveStatus(res.data)) {
        autoReplyActiveAccounts.add(acc);
      }
      const otherActive = typeof res.data?.active_account === "string" ? res.data.active_account.trim() : "";
      if (otherActive && !checkedAutoReplyAccounts.has(otherActive)) {
        await checkAutoReplyForAccount(otherActive);
      }
    };

    await Promise.all(
      accounts.map(async (acc) => {
        const enc = encodeURIComponent(acc);
        const [, sched1, sched2, bgExports] = await Promise.all([
          checkAutoReplyForAccount(acc),
          request(`/api/chat/scheduled-sends/calendar?account=${enc}&year=${year1}&month=${month1}`),
          request(`/api/chat/scheduled-sends/calendar?account=${enc}&year=${year2}&month=${month2}`),
          exportAccounts.has(acc)
            ? request(`/api/chat/exports?account=${enc}&background=true`)
            : Promise.resolve({ locked: false, aborted: false, data: { jobs: [] } }),
        ]);
        if (signal?.aborted || sched1.aborted || sched2.aborted || bgExports.aborted) return;
        if (sched1.locked || sched2.locked || bgExports.locked) {
          locked = true;
          return;
        }
        for (const res of [sched1, sched2]) {
          const jobs = Array.isArray(res.data?.jobs) ? res.data.jobs : [];
          for (const job of jobs) {
            if (isScheduledSendJobActive(job, nowSec)) {
              const id = String(job.job_id || `${acc}:${scheduledActiveJobIds.size}`).trim();
              scheduledActiveJobIds.add(`${acc}:${id}`);
            }
          }
        }
        collectExports(bgExports.data, `chat-bg:${acc}`);
      })
    );

    if (signal?.aborted) return { locked: false, aborted: true, tasks: [] };
    if (locked) return { locked: true, aborted: false, tasks: [] };

    const tasks = [];
    if (autoReplyActiveAccounts.size > 0) {
      tasks.push({
        kind: "auto_reply",
        label: ACTIVE_TASK_LABELS.auto_reply,
        count: autoReplyActiveAccounts.size,
      });
    }
    if (scheduledActiveJobIds.size > 0) {
      tasks.push({
        kind: "scheduled_send",
        label: ACTIVE_TASK_LABELS.scheduled_send,
        count: scheduledActiveJobIds.size,
      });
    }
    if (activeExportIds.size > 0) {
      tasks.push({
        kind: "background_export",
        label: ACTIVE_TASK_LABELS.background_export,
        count: activeExportIds.size,
      });
    }

    return { locked: false, aborted: false, tasks };
  };
}

function normalizeActiveTasks(rawTasks) {
  if (!Array.isArray(rawTasks)) {
    throw new TypeError("活跃任务检测结果必须为数组");
  }
  const normalized = [];
  for (const raw of rawTasks) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const kind = String(raw.kind || "").trim();
    if (!Object.hasOwn(ACTIVE_TASK_LABELS, kind)) continue;
    const count = Math.max(1, Math.trunc(Number(raw.count || 1)));
    const label = String(raw.label || ACTIVE_TASK_LABELS[kind]).trim() || ACTIVE_TASK_LABELS[kind];
    normalized.push({ kind, label, count });
  }
  return normalized;
}

function createPowerSaveGuard({
  powerSaveBlocker,
  isEnabled = () => false,
  isLocked = () => false,
  isBackendRunning = () => false,
  isQuitting = () => false,
  getLockEpoch = () => 0,
  probeActiveTasks = async () => ({ locked: false, aborted: false, tasks: [] }),
  pollIntervalMs = 5000,
  onStatusChanged = () => {},
  log = () => {},
  now = () => Date.now(),
} = {}) {
  let blockerId = null;
  let pollTimer = null;
  let inFlightController = null;
  let probeGeneration = 0;
  let disposed = false;
  let state = "disabled";
  let activeTasks = [];
  let lastCheckedAt = null;
  let lastError = "";
  let lastEmittedSignature = "";

  function isBlockerStarted() {
    if (blockerId === null) return false;
    if (typeof powerSaveBlocker?.isStarted === "function") {
      try {
        return Boolean(powerSaveBlocker.isStarted(blockerId));
      } catch (error) {
        log(`[power-save] powerSaveBlocker.isStarted(${blockerId}) failed: ${error?.message || error}`);
        return false;
      }
    }
    return true;
  }

  function releaseBlocker(reason = "") {
    if (blockerId === null) return false;
    const id = blockerId;
    blockerId = null;
    try {
      if (typeof powerSaveBlocker?.isStarted !== "function" || powerSaveBlocker.isStarted(id)) {
        powerSaveBlocker.stop(id);
      }
      log(`[power-save] released blocker id=${id}${reason ? ` reason=${reason}` : ""}`);
    } catch (error) {
      log(`[power-save] failed to stop blocker id=${id}: ${error?.message || error}`);
    }
    return true;
  }

  function acquireBlocker() {
    if (isBlockerStarted()) return blockerId;
    blockerId = null;
    if (typeof powerSaveBlocker?.start !== "function") {
      throw new Error("当前运行环境不支持 Electron powerSaveBlocker");
    }
    const id = powerSaveBlocker.start("prevent-app-suspension");
    if (typeof id !== "number" || !Number.isInteger(id) || id < 0) {
      throw new Error(`powerSaveBlocker.start 返回无效租约标识：${String(id)}`);
    }
    blockerId = id;
    log(`[power-save] acquired prevent-app-suspension blocker id=${id}`);
    return id;
  }

  function stopPolling() {
    if (!pollTimer) return;
    clearInterval(pollTimer);
    pollTimer = null;
  }

  function abortInFlight() {
    probeGeneration += 1;
    if (inFlightController) {
      const prev = inFlightController;
      inFlightController = null;
      try {
        prev.abort();
      } catch (error) {
        log(`[power-save] failed to abort in-flight probe: ${error?.message || error}`);
      }
    }
  }

  function getStatus() {
    const enabled = Boolean(isEnabled());
    const holding = isBlockerStarted();
    const blockerCount = holding ? 1 : 0;
    const tasksCopy = activeTasks.map((item) => ({ ...item }));
    const reasons = tasksCopy.map(formatTaskReason).filter(Boolean);
    const effectiveState = !enabled ? "disabled" : (state === "disabled" ? "idle" : state);
    return {
      enabled,
      holding,
      blockerCount,
      state: effectiveState,
      reasons,
      activeTasks: tasksCopy,
      summary: summarizeStatus({
        state: effectiveState,
        holding,
        reasons,
        lastError,
      }),
      lastCheckedAt,
      lastError,
    };
  }

  function emitStatusIfChanged() {
    const status = getStatus();
    const signature = JSON.stringify({
      enabled: status.enabled,
      holding: status.holding,
      blockerCount: status.blockerCount,
      state: status.state,
      reasons: status.reasons,
      lastError: status.lastError,
    });
    if (signature === lastEmittedSignature) return;
    lastEmittedSignature = signature;
    try {
      onStatusChanged(status);
    } catch (error) {
      log(`[power-save] onStatusChanged listener error: ${error?.message || error}`);
    }
  }

  function evaluateEligibility() {
    if (disposed || isQuitting()) {
      return { eligible: false, nextState: "disabled", reason: "quitting" };
    }
    if (!isEnabled()) {
      return { eligible: false, nextState: "disabled", reason: "disabled" };
    }
    if (isLocked()) {
      return { eligible: false, nextState: "locked", reason: "locked" };
    }
    if (!isBackendRunning()) {
      return { eligible: false, nextState: "backend_stopped", reason: "backend-stopped" };
    }
    return { eligible: true, nextState: state, reason: "" };
  }

  function ensurePolling() {
    if (pollTimer || disposed || !(pollIntervalMs > 0)) return;
    pollTimer = setInterval(() => {
      void refreshNow();
    }, pollIntervalMs);
    if (typeof pollTimer.unref === "function") pollTimer.unref();
  }

  function reconcileIneligible(reasonOverride = "") {
    const check = evaluateEligibility();
    if (check.eligible) return false;
    abortInFlight();
    stopPolling();
    releaseBlocker(reasonOverride || check.reason);
    activeTasks = [];
    lastError = "";
    state = check.nextState;
    emitStatusIfChanged();
    return true;
  }

  async function refreshNow() {
    if (reconcileIneligible()) {
      return getStatus();
    }

    ensurePolling();
    abortInFlight();
    const gen = probeGeneration;
    const epoch = Number(getLockEpoch());
    const controller = new AbortController();
    inFlightController = controller;

    try {
      const result = await probeActiveTasks({ signal: controller.signal });
      if (inFlightController === controller) {
        inFlightController = null;
      }

      if (disposed || isQuitting() || gen !== probeGeneration) {
        if (!evaluateEligibility().eligible) reconcileIneligible("stale-ineligible");
        return getStatus();
      }
      if (Number(getLockEpoch()) !== epoch || !evaluateEligibility().eligible) {
        reconcileIneligible("epoch-or-state-changed");
        return getStatus();
      }
      if (result?.aborted) {
        return getStatus();
      }

      lastCheckedAt = new Date(Number(now())).toISOString();

      if (result?.locked) {
        releaseBlocker("backend-locked-423");
        activeTasks = [];
        lastError = "";
        state = "locked";
        emitStatusIfChanged();
        return getStatus();
      }

      const tasks = normalizeActiveTasks(result?.tasks ?? []);
      activeTasks = tasks;
      lastError = "";

      if (tasks.length > 0) {
        try {
          acquireBlocker();
          state = "active";
        } catch (error) {
          releaseBlocker("acquire-failed");
          state = "error";
          lastError = error?.message || String(error);
          log(`[power-save] failed to acquire blocker: ${lastError}`);
        }
      } else {
        releaseBlocker("no-active-tasks");
        state = "idle";
      }
      emitStatusIfChanged();
      return getStatus();
    } catch (error) {
      if (inFlightController === controller) {
        inFlightController = null;
      }
      if (
        controller.signal.aborted ||
        disposed ||
        isQuitting() ||
        gen !== probeGeneration ||
        Number(getLockEpoch()) !== epoch ||
        !evaluateEligibility().eligible
      ) {
        if (!evaluateEligibility().eligible) reconcileIneligible("aborted-ineligible");
        return getStatus();
      }

      releaseBlocker("probe-error");
      activeTasks = [];
      lastCheckedAt = new Date(Number(now())).toISOString();
      lastError = error?.message || String(error);
      state = "error";
      log(`[power-save] active task probe failed: ${lastError}`);
      emitStatusIfChanged();
      return getStatus();
    }
  }

  async function onEnabledChanged(enabled) {
    if (!enabled) {
      reconcileIneligible("setting-disabled");
      return getStatus();
    }
    return await refreshNow();
  }

  function onLockStateChange(locked) {
    if (locked || isLocked()) {
      reconcileIneligible("locked");
      return getStatus();
    }
    if (evaluateEligibility().eligible) {
      void refreshNow();
    }
    return getStatus();
  }

  function onBackendStateChange(running) {
    if (!running || !isBackendRunning()) {
      reconcileIneligible("backend-stopped");
      return getStatus();
    }
    if (evaluateEligibility().eligible) {
      void refreshNow();
    }
    return getStatus();
  }

  function start() {
    if (disposed) return getStatus();
    if (!evaluateEligibility().eligible) {
      reconcileIneligible("startup-ineligible");
      return getStatus();
    }
    void refreshNow();
    return getStatus();
  }

  function dispose() {
    disposed = true;
    abortInFlight();
    stopPolling();
    releaseBlocker("dispose");
    activeTasks = [];
    lastError = "";
    state = "disabled";
  }

  // Initialize deterministic state synchronously without starting any blocker.
  reconcileIneligible("init");

  return {
    start,
    refreshNow,
    getStatus,
    onEnabledChanged,
    onLockStateChange,
    onBackendStateChange,
    dispose,
    getBlockerId: () => blockerId,
    getLeaseCount: () => (isBlockerStarted() ? 1 : 0),
  };
}

module.exports = {
  ACTIVE_TASK_LABELS,
  isAutoReplyActiveStatus,
  isScheduledSendJobActive,
  isExportJobActive,
  createBackendActiveTaskProber,
  createPowerSaveGuard,
};
