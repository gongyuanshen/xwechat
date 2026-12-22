const { monitorEventLoopDelay } = require("node:perf_hooks");
const { collectBackendDiagnostics } = require("./diagnostics-export.cjs");

const ROUTES = new Set([
  "/", "/chat", "/contacts", "/matters", "/connection", "/decrypt", "/detection-result", "/decrypt-result",
  "/import", "/sns", "/favorites", "/biz", "/mini-programs", "/finder", "/payments", "/calls",
  "/revokes", "/time-machine", "/library", "/agent", "/wrapped", "/settings",
]);
const PROCESS_TYPES = new Set(["Browser", "Tab", "Utility", "Zygote", "Sandbox helper", "GPU", "Pepper Plugin", "Pepper Plugin Broker"]);

function normalizeRouteCategory(pathname) {
  const first = "/" + (pathname.split("/", 2)[1] || "");
  return ROUTES.has(first) ? first : "/other";
}

function computeStats(values) {
  const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
  if (!sorted.length) return { count: 0, avg: null, p95: null, max: null };
  return {
    count: sorted.length,
    avg: Number((sorted.reduce((sum, n) => sum + n, 0) / sorted.length).toFixed(2)),
    p95: sorted[Math.ceil(sorted.length * 0.95) - 1],
    max: sorted.at(-1),
  };
}

function createPerfSampler({
  app, getBackendDiagnostics, onFailure = () => {}, processObj = process,
  now = Date.now, intervalMs = 2000, maxSamples = 1800, maxLongFrames = 500,
}) {
  let startedAt = null, stoppedAt = null, timer = null, loopMonitor = null, failed = false;
  let stoppedBackend = null;
  let samples = [], longFrames = [], lastCpu = null, lastTime = null;

  function sampleOnce() {
    const currentCpu = processObj.cpuUsage();
    const currentTime = processObj.hrtime.bigint();
    const elapsedUs = lastTime === null ? 0 : Number(currentTime - lastTime) / 1000;
    const mainCpuPercent = elapsedUs > 0 ? Number((100 *
      (currentCpu.user + currentCpu.system - lastCpu.user - lastCpu.system) / elapsedUs).toFixed(2)) : null;
    const mem = processObj.memoryUsage();
    const types = new Map();
    for (const item of app.getAppMetrics()) {
      const type = PROCESS_TYPES.has(item.type) ? item.type : "Unknown";
      const cpu = item.cpu.percentCPUUsage, wsKiB = item.memory.workingSetSize;
      if (!Number.isFinite(cpu) || cpu < 0 || !Number.isFinite(wsKiB) || wsKiB < 0) {
        throw new Error("Electron 进程指标无效");
      }
      const entry = types.get(type) ?? { type, count: 0, cpuPercent: 0, workingSetMb: 0 };
      entry.count++;
      entry.cpuPercent += cpu;
      entry.workingSetMb += wsKiB / 1024;
      types.set(type, entry);
    }
    const sample = {
      at: new Date(now()).toISOString(),
      mainCpuPercent,
      mainRssMb: Number((mem.rss / 1048576).toFixed(2)),
      rendererCpuPercent: types.get("Tab")?.cpuPercent ?? null,
      rendererWorkingSetMb: types.get("Tab")?.workingSetMb ?? null,
      totalWorkingSetMb: [...types.values()].reduce((sum, row) => sum + row.workingSetMb, 0),
      eventLoopLagP95Ms: loopMonitor.count > 0 ? Number((loopMonitor.percentile(95) / 1e6).toFixed(2)) : null,
      processMetrics: [...types.values()],
    };
    lastCpu = currentCpu;
    lastTime = currentTime;
    loopMonitor.reset();
    if (samples.length === maxSamples) samples.shift();
    samples.push(sample);
  }

  function start(commit) {
    if (timer) {
      commit?.();
      return getStatus();
    }
    const monitor = monitorEventLoopDelay({ resolution: 20 });
    const prior = { startedAt, stoppedAt, failed, samples, longFrames, lastCpu, lastTime };
    monitor.enable();
    loopMonitor = monitor;
    try {
      startedAt = now();
      stoppedAt = lastCpu = lastTime = null;
      failed = false;
      samples = [];
      longFrames = [];
      sampleOnce();
      commit?.();
      timer = setInterval(() => {
        try { sampleOnce(); }
        catch (error) {
          failed = true;
          stop();
          onFailure(error);
        }
      }, intervalMs);
      timer.unref();
      stoppedBackend = null;
    } catch (error) {
      monitor.disable();
      loopMonitor = null;
      ({ startedAt, stoppedAt, failed, samples, longFrames, lastCpu, lastTime } = prior);
      if (!commit) failed = true;
      throw error;
    }
    return getStatus();
  }

  function stop({ quitting = false } = {}) {
    if (timer) {
      clearInterval(timer);
      timer = null;
      loopMonitor.disable();
      loopMonitor = null;
      stoppedAt = now();
      // The backend rotates its last 128 stages even while this capture is stopped.
      if (!quitting) stoppedBackend = collectBackendDiagnostics(getBackendDiagnostics);
    }
    return getStatus();
  }

  function recordLongFrame(durationMs, pathname) {
    if (!timer || !Number.isFinite(durationMs) || durationMs < 50 || durationMs > 600000) return false;
    if (longFrames.length === maxLongFrames) longFrames.shift();
    longFrames.push({
      at: new Date(now()).toISOString(),
      durationMs: Number(durationMs.toFixed(2)),
      routeCategory: normalizeRouteCategory(pathname),
    });
    return true;
  }

  function getStatus() {
    return {
      enabled: timer !== null,
      startedAt: startedAt === null ? null : new Date(startedAt).toISOString(),
      sampleCount: samples.length,
      longFrameCount: longFrames.length,
      failed,
    };
  }

  async function buildReport() {
    if (startedAt === null) throw new Error("尚未开始采样");
    const from = startedAt, until = stoppedAt ?? now();
    const report = {
      schemaVersion: 1,
      exportedAt: new Date(now()).toISOString(),
      platform: process.platform,
      arch: process.arch,
      summary: {
        ...getStatus(),
        durationMs: Math.max(0, until - from),
        mainCpuPercent: computeStats(samples.map(s => s.mainCpuPercent)),
        rendererCpuPercent: computeStats(samples.map(s => s.rendererCpuPercent)),
        totalWorkingSetMb: computeStats(samples.map(s => s.totalWorkingSetMb)),
        longFrameDurationMs: computeStats(longFrames.map(s => s.durationMs)),
      },
      samples: [...samples],
      longFrames: [...longFrames],
    };
    const backend = await (stoppedBackend ?? collectBackendDiagnostics(getBackendDiagnostics));
    report.backendSnapshotTimings = {
      status: backend.status,
      snapshotSamples: backend.snapshotSamples.filter(sample => sample.finishedAtMs >= from && sample.finishedAtMs <= until),
    };
    return report;
  }

  return { start, stop, recordLongFrame, getStatus, buildReport };
}

module.exports = { createPerfSampler };
