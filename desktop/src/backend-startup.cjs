const DEVELOPMENT_BACKEND_STARTUP_TIMEOUT_MS = 30_000;
// PyInstaller onefile extraction/imports are silent; captured cold starts have exceeded 90 seconds.
const PACKAGED_BACKEND_STARTUP_TIMEOUT_MS = 180_000;
const MIN_BACKEND_STARTUP_TIMEOUT_MS = 5_000;
const MAX_BACKEND_STARTUP_TIMEOUT_MS = 600_000;

// A TCP bind and HTTP health probe can succeed on ports rejected by Fetch.
// https://fetch.spec.whatwg.org/#port-blocking (0 requests OS allocation).
const BLOCKED_PORTS = new Set(require("./fetch-blocked-ports.json"));

function isBlockedPort(port) {
  return BLOCKED_PORTS.has(Number(port));
}

function validateBackendPort(value) {
  const port = Number(value);
  if ((typeof value !== "number" && typeof value !== "string") || !Number.isInteger(port) || port < 1 || port > 65535) {
    throw new RangeError("后端端口无效，请输入 1-65535 的整数");
  }
  if (isBlockedPort(port)) {
    throw new RangeError(`后端端口 ${port} 受浏览器限制，请换一个端口`);
  }
  return port;
}

function resolveBackendStartupTimeoutMs({ isPackaged = false, envValue } = {}) {
  const defaultTimeout = isPackaged
    ? PACKAGED_BACKEND_STARTUP_TIMEOUT_MS
    : DEVELOPMENT_BACKEND_STARTUP_TIMEOUT_MS;
  const raw = String(envValue ?? "").trim();
  if (!raw) return defaultTimeout;

  const parsed = Number(raw);
  if (
    !Number.isInteger(parsed) ||
    parsed < MIN_BACKEND_STARTUP_TIMEOUT_MS ||
    parsed > MAX_BACKEND_STARTUP_TIMEOUT_MS
  ) {
    throw new RangeError(`后端启动超时必须为 ${MIN_BACKEND_STARTUP_TIMEOUT_MS}-${MAX_BACKEND_STARTUP_TIMEOUT_MS} 毫秒的整数`);
  }
  return parsed;
}

function shouldRetryBackendOnDifferentPort({
  isPackaged = false,
  portAvailableAfterFailure = true,
  backendProcessStillRunning = false,
} = {}) {
  return Boolean(
    isPackaged &&
      !backendProcessStillRunning &&
      portAvailableAfterFailure === false
  );
}

function parseHealthJson(response) {
  if (Number(response?.statusCode) !== 200) return null;
  try {
    const parsed = JSON.parse(String(response?.body || ""));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function isBackendHealthResponse(response) {
  const payload = parseHealthJson(response);
  return payload?.status === "healthy" && payload?.service === "xwechat";
}

module.exports = {
  BLOCKED_PORTS,
  isBlockedPort,
  validateBackendPort,
  DEVELOPMENT_BACKEND_STARTUP_TIMEOUT_MS,
  PACKAGED_BACKEND_STARTUP_TIMEOUT_MS,
  isBackendHealthResponse,
  resolveBackendStartupTimeoutMs,
  shouldRetryBackendOnDifferentPort,
};
