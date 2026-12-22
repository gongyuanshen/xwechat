const os = require("node:os");
const { diagnosticEventCounts } = require("./ai-diagnostics.cjs");

const SNAPSHOT_STAGES = new Set([
  "source", "source_probe", "source_read", "capacity", "build",
  "copy", "reuse", "decrypt", "source_changed", "publish", "new_messages", "archive", "retention",
]);

function projectSnapshotTimings(value) {
  if (value?.schemaVersion !== 1 || !Array.isArray(value.snapshotSamples) || value.snapshotSamples.length > 128) {
    throw new TypeError("后端诊断格式无效");
  }
  return value.snapshotSamples.map(row => {
    if (!SNAPSHOT_STAGES.has(row?.stage) || typeof row.ok !== "boolean" ||
        !Number.isFinite(row.durationMs) || row.durationMs < 0 ||
        !Number.isSafeInteger(row.finishedAtMs) || row.finishedAtMs < 0) {
      throw new TypeError("快照阶段采样格式无效");
    }
    return { stage: row.stage, ok: row.ok, durationMs: row.durationMs, finishedAtMs: row.finishedAtMs };
  });
}

async function collectBackendDiagnostics(getBackendDiagnostics) {
  try {
    return { status: "available", snapshotSamples: projectSnapshotTimings(await getBackendDiagnostics()) };
  } catch {
    // Never serialize the transport exception: it may contain private input.
    return { status: "unavailable", snapshotSamples: [] };
  }
}

function numericVersion(value) {
  return typeof value === "string" ? (value.match(/^\d{1,6}(?:\.\d{1,6}){1,3}/)?.[0] ?? null) : null;
}

function createDiagnosticEntries({
  appVersion, isPackaged, versions = process.versions, settings, eventCounts, backend,
}) {
  const exportedAt = new Date().toISOString();
  const backendIncluded = backend.status === "available";
  const names = ["manifest.json", "desktop-events.json", "backend-diagnostics.json"];
  const desktop = {
    appVersion: numericVersion(appVersion),
    isPackaged: isPackaged === true,
    platform: process.platform,
    arch: process.arch,
    osRelease: numericVersion(os.release()),
    runtime: { electron: numericVersion(versions.electron), node: numericVersion(versions.node), chrome: numericVersion(versions.chrome) },
    settings: {
      silentStart: settings.silentStart === true,
      perfSamplerEnabled: settings.perfSamplerEnabled === true,
      notificationsEnabled: settings.notifications.enabled === true,
      notificationsMuted: settings.notifications.muted === true,
    },
    eventCounts: diagnosticEventCounts(eventCounts),
  };
  const sanitizedBackend = backendIncluded
    ? { status: "available", snapshotSamples: projectSnapshotTimings({ schemaVersion: 1, snapshotSamples: backend.snapshotSamples }) }
    : { status: "unavailable", snapshotSamples: [] };
  const values = [{ schemaVersion: 1, exportedAt, backendIncluded, files: names }, desktop, sanitizedBackend];
  return {
    backendIncluded,
    files: names,
    entries: names.map((name, index) => ({ name, data: Buffer.from(JSON.stringify(values[index], null, 2), "utf8") })),
  };
}

module.exports = { collectBackendDiagnostics, createDiagnosticEntries };
