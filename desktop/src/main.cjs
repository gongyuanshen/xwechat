const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  Notification,
  nativeImage,
  nativeTheme,
  clipboard,
  ipcMain,
  globalShortcut,
  dialog,
  shell,
  session,
  screen,
  powerMonitor,
  powerSaveBlocker,
} = require("electron");

if (
  process.env.ELECTRON_ENABLE_GPU !== "1" &&
  (process.env.ELECTRON_DISABLE_GPU === "1" ||
    process.argv.includes("--disable-gpu") ||
    process.platform === "win32")
) {
  try {
    app.disableHardwareAcceleration();
    app.commandLine.appendSwitch("disable-gpu");
    app.commandLine.appendSwitch("disable-gpu-compositing");
    app.commandLine.appendSwitch("in-process-gpu");
    app.commandLine.appendSwitch("disable-gpu-sandbox");
  } catch {}
}
const { spawn, spawnSync } = require("child_process");
const crypto = require("crypto");
const { AppLockError, assertUnsealedOutputDirectory, createAppLockManager } = require("./app-lock.cjs");
const { createAppUnlockWindow } = require("./app-unlock-window.cjs");
const { createAppLockSettingsWindow } = require("./app-lock-settings-window.cjs");
const { invokeAppLockMaintenance } = require("./app-lock-maintenance.cjs");
const fs = require("fs");
const http = require("http");
const net = require("net");
const os = require("os");
const path = require("path");
const { Worker } = require("worker_threads");
const { crc32 } = require("node:zlib");
const { chooseChatImage, chooseChatFile, importChatAttachments, disposeChatAttachmentTemps } = require("./chat-image-picker.cjs");
const { copyImageToClipboard, saveMediaAs } = require("./chat-media-actions.cjs");
const { openMinutesArtifact, renderMinutesPdf, exportReportPdf } = require("./chat-minutes.cjs");
const chatAttachmentTempDirectories = new Set();
let chatAttachmentImportsInProgress = 0;
const {
  cleanupOutputDirectoryBackup,
  getDefaultOutputDirPath,
  getEffectiveOutputDirPath,
  isPathInsideOrEqual,
  isPathLexicallyInsideOrEqual,
  normalizeDirectoryPath,
  pathsReferToSameLocation,
} = require("./output-dir.cjs");
const {
  parseDesktopSettingsText,
  writeFileAtomic,
  writeDesktopSettingsFileAtomic,
  validateCloseBehavior,
  validateWindowBaseSurface,
  notificationSettingsForAccount,
  notificationSettingsView,
  updateNotificationSettings,
  validateDesktopSettings,
} = require("./desktop-settings.cjs");
const { createChatNotifications, previewKeywordNotification } = require("./chat-notifications.cjs");
const {
  createNotificationSoundPlayer,
  chooseNotificationSoundFile,
} = require("./notification-sounds.cjs");
const {
  createWindowManager,
  validateSessionTarget,
  validateForwardViewerPayload,
  validateMediaPreviewPayload,
} = require("./window-manager.cjs");
const { createTrayManager } = require("./tray.cjs");
const { createDiagnosticEntries, collectBackendDiagnostics } = require("./diagnostics-export.cjs");
const { createPerfSampler } = require("./perf-sampler.cjs");
const { createDesktopStorageCacheController } = require("./storage-cache.cjs");
const { createPowerSaveGuard, createBackendActiveTaskProber } = require("./power-save-guard.cjs");
const {
  isBackendHealthResponse,
  isBlockedPort,
  resolveBackendStartupTimeoutMs,
  shouldRetryBackendOnDifferentPort,
  validateBackendPort,
} = require("./backend-startup.cjs");
const { resolveDesktopFfmpegEnv } = require("./ffmpeg-runtime.cjs");
const { loadWithRedirect, resolveDesktopUiUrl } = require("./renderer-startup.cjs");
const { configureDesktopIdentity, applyDevTaskbarIdentity } = require("./desktop-identity.cjs");

// Pin persistent storage before Electron acquires its profile-specific instance lock.
configureDesktopIdentity(app);

const DEFAULT_BACKEND_HOST = "127.0.0.1";
const LAN_BACKEND_HOST = "0.0.0.0";
const DEFAULT_BACKEND_PORT = process.env.WECHAT_TOOL_PORT ?? 10392;
const DESKTOP_TITLEBAR_HEIGHT = 36;
const RESERVED_WINDOW_HOTKEYS = [
  "F12",
  "CommandOrControl+Shift+I",
  "Control+K",
  "Meta+K",
  "Control+Shift+F",
  "Meta+Shift+F",
];

let backendProc = null;
let resolvedDataDir = null;
let mainWindow = null;
let mainWindowLoaded = false;
const auxiliaryWindows = new Set();
let aiNotifications = null;
let aiDiagnostics = null;
let chatNotifications = null;
let notificationSoundPlayer = null;
let windowManager = null;
let trayManager = null;
let perfSampler = null;
let desktopStorageCache = null;
let powerSaveGuard = null;
let appLock = null;
let appUnlockWindow = null;
let appLockSettingsWindow = null;
let appLockSettingsOperation = false;
let desktopLockEpoch = 0;
let appLockRendererLocked = false;
let chatMinutesScopeEpoch = 0;
const pendingChatMinutesPdfs = new Map();
let reportPdfExportInProgress = false;
let appLockBackendControl = "";
let appLockMaintenance = null;
let pendingMediaPreviewLocate = null;
// Until the trusted renderer supplies its state, do not present message previews.
let privacyModeEnabled = true;
let screenLocked = false;
let userRequestedShowDuringStartup = false;
let mainWindowLaunchPromise = null;
let initialStartupPromise = null;
let isQuitting = false;
let desktopSettings = null;
let backendChange = null;
let outputDirChangeInProgress = false;
let outputDirChangeProgressState = null;

function normalizeTitleBarTheme(value) {
  return String(value || "").trim().toLowerCase() === "dark" ? "dark" : "light";
}

function getTitleBarOverlayOptions(theme) {
  const normalized = normalizeTitleBarTheme(theme);
  return {
    // Keep native window controls, but let the renderer/theme show through instead of
    // Electron painting the default gray title-bar strip behind the buttons.
    color: "rgba(0, 0, 0, 0)",
    symbolColor: normalized === "dark" ? "#d0d0d0" : "#111111",
    height: DESKTOP_TITLEBAR_HEIGHT,
  };
}

function setWindowTitleBarTheme(win, theme) {
  if (!win || typeof win.setTitleBarOverlay !== "function") return false;
  try {
    win.setTitleBarOverlay(getTitleBarOverlayOptions(theme));
    return true;
  } catch (err) {
    logMain(`[main] setTitleBarOverlay failed: ${err?.message || err}`);
    return false;
  }
}

const SOLID_SURFACE_BG_LIGHT = "#ebf3f0";
const SOLID_SURFACE_BG_DARK = "#121e1a";
const CLEAR_SURFACE_BG_MICA = "#00000000";
let currentWindowTheme = "light";

function isWin11MicaSupported(
  platform = typeof process !== "undefined" ? process.platform : "",
  release = typeof os !== "undefined" && typeof os.release === "function" ? os.release() : ""
) {
  if (platform !== "win32") return false;
  const match = /^(\d+)\.(\d+)\.(\d+)/.exec(String(release || "").trim());
  if (!match) return false;
  const major = Number(match[1]);
  const build = Number(match[3]);
  if (!Number.isInteger(major) || !Number.isInteger(build)) return false;
  return major > 10 || (major === 10 && build >= 22621);
}

function assertValidWindowBaseSurface(value, fallback) {
  if (typeof validateWindowBaseSurface === "function") {
    return validateWindowBaseSurface(value, fallback);
  }
  if (value === undefined) return fallback;
  if (typeof value !== "string") {
    throw new TypeError("窗口底层材质必须为字符串（clear / solid）");
  }
  if (value !== "clear" && value !== "solid") {
    throw new RangeError(`不支持的窗口底层材质：${value}（仅支持 clear / solid）`);
  }
  return value;
}

function getCurrentWindowBaseSurface() {
  if (typeof loadDesktopSettings === "function") {
    return assertValidWindowBaseSurface(loadDesktopSettings()?.windowBaseSurface, "clear");
  }
  if (typeof desktopSettings !== "undefined" && desktopSettings && desktopSettings.windowBaseSurface !== undefined) {
    return assertValidWindowBaseSurface(desktopSettings.windowBaseSurface, "clear");
  }
  if (typeof windowManager !== "undefined" && typeof windowManager?.getBaseSurface === "function") {
    return assertValidWindowBaseSurface(windowManager.getBaseSurface(), "clear");
  }
  return "clear";
}

function getWindowSurfaceBackgroundColor({
  baseSurface = "clear",
  theme = "light",
  supported = isWin11MicaSupported(),
} = {}) {
  const normalizedTheme = normalizeTitleBarTheme(theme);
  const normalizedSurface = assertValidWindowBaseSurface(baseSurface, "clear");
  if (supported && normalizedSurface === "clear") {
    return CLEAR_SURFACE_BG_MICA;
  }
  return normalizedTheme === "dark" ? SOLID_SURFACE_BG_DARK : SOLID_SURFACE_BG_LIGHT;
}

function applyWindowMaterial(
  win,
  {
    baseSurface = "clear",
    theme = "light",
    isMediaPreview = false,
    supported = isWin11MicaSupported(),
  } = {}
) {
  const isSupported = Boolean(supported);
  if (!win || win.isDestroyed?.()) {
    return { appliedMaterial: "none", supported: isSupported };
  }
  if (isMediaPreview) {
    return { appliedMaterial: "none", supported: isSupported };
  }
  const normalizedTheme = normalizeTitleBarTheme(theme);
  const normalizedSurface = assertValidWindowBaseSurface(baseSurface, "clear");
  if (isSupported) {
    if (normalizedSurface === "clear") {
      win.setBackgroundColor?.(CLEAR_SURFACE_BG_MICA);
      win.setBackgroundMaterial?.("mica");
      return { appliedMaterial: "mica", supported: true };
    }
    win.setBackgroundMaterial?.("none");
    win.setBackgroundColor?.(normalizedTheme === "dark" ? SOLID_SURFACE_BG_DARK : SOLID_SURFACE_BG_LIGHT);
    return { appliedMaterial: "none", supported: true };
  }
  win.setBackgroundColor?.(normalizedTheme === "dark" ? SOLID_SURFACE_BG_DARK : SOLID_SURFACE_BG_LIGHT);
  return { appliedMaterial: "none", supported: false };
}

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  // If we allow a second instance to boot it will try to spawn another backend on the same port.
  // Quit early to avoid leaving orphan backend processes around.
  try {
    app.quit();
  } catch {}
} else {
  app.on("second-instance", () => {
    try {
      if (app.isReady()) requestMainWindow("second-instance");
      else app.whenReady().then(() => requestMainWindow("second-instance"));
    } catch (err) {
      logMain(`[main] second-instance activation failed: ${err?.message || err}`);
    }
  });
}

function nowIso() {
  return new Date().toISOString();
}

function formatHostForUrl(host) {
  const h = String(host || "").trim();
  if (!h) return "127.0.0.1";
  // IPv6 literals must be wrapped in brackets in URLs.
  if (h.includes(":") && !(h.startsWith("[") && h.endsWith("]"))) return `[${h}]`;
  return h;
}

function getBackendBindHost() {
  const envHost = String(process.env.WECHAT_TOOL_HOST || "").trim();
  if (envHost === LAN_BACKEND_HOST || envHost === "::") return LAN_BACKEND_HOST;
  if (envHost === DEFAULT_BACKEND_HOST || envHost === "localhost" || envHost === "::1") return DEFAULT_BACKEND_HOST;
  if (!app.isPackaged) return DEFAULT_BACKEND_HOST;
  return loadDesktopSettings()?.mcpLanAccessEnabled ? LAN_BACKEND_HOST : DEFAULT_BACKEND_HOST;
}

function getBackendAccessHost() {
  // 0.0.0.0 / :: are fine bind hosts, but not a reachable client destination.
  const host = String(getBackendBindHost() || "").trim();
  if (host === "0.0.0.0" || host === "::") return "127.0.0.1";
  return host || "127.0.0.1";
}

function getInterfacePenalty(name) {
  const lower = String(name || "").toLowerCase();
  if (/(docker|hyper-v|loopback|npcap|tailscale|virtual|virtualbox|vmware|vethernet|wsl|zerotier)/i.test(lower)) {
    return 30;
  }
  if (/(ethernet|wi-fi|wifi|wireless|wlan|以太|无线)/i.test(lower)) {
    return 0;
  }
  return 10;
}

function isReachableClientIpv4(address) {
  const text = String(address || "").trim();
  const parts = text.split(".");
  if (parts.length !== 4) return false;
  const nums = parts.map((part) => Number(part));
  if (!nums.every((n) => Number.isInteger(n) && n >= 0 && n <= 255)) return false;
  if (nums[0] === 0 || nums[0] === 127 || nums[0] >= 224) return false;
  if (nums[0] === 169 && nums[1] === 254) return false;
  return true;
}

function isPrivateIpv4(address) {
  const nums = String(address || "").trim().split(".").map((part) => Number(part));
  if (nums.length !== 4 || !nums.every((n) => Number.isInteger(n))) return false;
  return (
    nums[0] === 10 ||
    (nums[0] === 172 && nums[1] >= 16 && nums[1] <= 31) ||
    (nums[0] === 192 && nums[1] === 168)
  );
}

function getLanAccessHost(defaultHost = DEFAULT_BACKEND_HOST) {
  const candidates = [];
  const seen = new Set();
  const addCandidate = (address, interfaceName = "", sourceOrder = 0) => {
    const value = String(address || "").trim();
    if (!isReachableClientIpv4(value) || seen.has(value)) return;
    seen.add(value);
    candidates.push([
      isPrivateIpv4(value) ? 0 : 1,
      getInterfacePenalty(interfaceName),
      sourceOrder,
      value,
    ]);
  };

  try {
    const interfaces = os.networkInterfaces();
    for (const [name, addresses] of Object.entries(interfaces || {})) {
      for (const item of addresses || []) {
        if (!item || (item.family !== "IPv4" && item.family !== 4) || item.internal) continue;
        addCandidate(item.address, name, 0);
      }
    }
  } catch {}

  candidates.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  return candidates[0]?.[3] || defaultHost;
}

function getMcpAccessHost(bindHost = getBackendBindHost()) {
  const host = String(bindHost || "").trim();
  if (host === LAN_BACKEND_HOST || host === "::") return getLanAccessHost(DEFAULT_BACKEND_HOST);
  return host || DEFAULT_BACKEND_HOST;
}

function getMcpAccessInfo(bindHost = getBackendBindHost(), port = getBackendPort()) {
  const accessHost = getMcpAccessHost(bindHost);
  const origin = `http://${formatHostForUrl(accessHost)}:${port}`;
  return {
    accessHost,
    mcpEndpoint: `${origin}/mcp`,
    skillBundleUrl: `${origin}/mcp/skill/bundle`,
    skillMarkdownUrl: `${origin}/mcp/skill`,
  };
}

function getBackendPort() {
  const envPort = process.env.WECHAT_TOOL_PORT;
  // In dev we intentionally ignore persisted packaged-app settings so the
  // launcher can keep Electron, Nuxt devProxy and the backend child aligned.
  if (envPort != null || !app.isPackaged) return validateBackendPort(envPort ?? DEFAULT_BACKEND_PORT);
  return loadDesktopSettings().backendPort;
}

function setBackendPortSetting(port) {
  persistDesktopSettings({ ...loadDesktopSettings(), backendPort: port });
  process.env.WECHAT_TOOL_PORT = String(port);
  return port;
}

function getMcpLanAccessEnabled() {
  return getBackendBindHost() === LAN_BACKEND_HOST;
}

function setMcpLanAccessSetting(enabled) {
  persistDesktopSettings({ ...loadDesktopSettings(), mcpLanAccessEnabled: !!enabled });
  process.env.WECHAT_TOOL_HOST = desktopSettings.mcpLanAccessEnabled ? LAN_BACKEND_HOST : DEFAULT_BACKEND_HOST;
  return desktopSettings.mcpLanAccessEnabled;
}

function getBackendHealthUrl() {
  const host = formatHostForUrl(getBackendAccessHost());
  const port = getBackendPort();
  return `http://${host}:${port}/api/health`;
}

function getBackendStartupTimeoutMs() {
  return resolveBackendStartupTimeoutMs({
    isPackaged: app.isPackaged,
    envValue: process.env.WECHAT_TOOL_BACKEND_STARTUP_TIMEOUT_MS,
  });
}

function getBackendUiUrl() {
  const host = formatHostForUrl(getBackendAccessHost());
  const port = getBackendPort();
  return `http://${host}:${port}/`;
}

function getDesktopUiUrl() {
  return resolveDesktopUiUrl({
    startUrl: process.env.ELECTRON_START_URL,
    backendUrl: getBackendUiUrl(),
    isPackaged: app.isPackaged,
    staticUi: process.env.WECHAT_TOOL_STATIC_UI === "1",
  });
}

function isPortAvailable(port, host) {
  return new Promise((resolve) => {
    try {
      const srv = net.createServer();
      srv.unref();
      srv.once("error", () => resolve(false));
      srv.listen({ port, host }, () => {
        srv.close(() => resolve(true));
      });
    } catch {
      resolve(false);
    }
  });
}

function getEphemeralPort(host) {
  return new Promise((resolve) => {
    try {
      const srv = net.createServer();
      srv.unref();
      srv.once("error", () => resolve(null));
      srv.listen({ port: 0, host }, () => {
        const addr = srv.address();
        const p = addr && typeof addr === "object" ? Number(addr.port) : null;
        srv.close(() => resolve(Number.isInteger(p) ? p : null));
      });
    } catch {
      resolve(null);
    }
  });
}

async function chooseAvailablePort(preferredPort, host) {
  // Keep the port close to the user's expectation when possible.
  for (let port = preferredPort; port <= preferredPort + 50 && port <= 65535; port += 1) {
    if (!isBlockedPort(port) && await isPortAvailable(port, host)) return port;
  }

  // Fall back to an OS-chosen ephemeral port.
  const random = await getEphemeralPort(host);
  if (random != null && !isBlockedPort(random) && await isPortAvailable(random, host)) return random;

  return null;
}

async function ensureBackendPortAvailableOnStartup() {
  // Avoid surprising behavior in dev: the frontend dev server expects a stable backend port.
  if (!app.isPackaged) return getBackendPort();

  const bindHost = getBackendBindHost();
  const currentPort = getBackendPort();
  const ok = await isPortAvailable(currentPort, bindHost);
  if (ok) return currentPort;

  const chosen = await chooseAvailablePort(currentPort, bindHost);
  if (chosen == null) {
    logMain(`[main] backend port unavailable: ${currentPort} host=${bindHost}; failed to find a free port`);
    return currentPort;
  }

  try {
    setBackendPortSetting(chosen);
    logMain(`[main] backend port ${currentPort} unavailable; switched to ${chosen}`);
  } catch (err) {
    logMain(`[main] failed to persist backend port ${chosen}: ${err?.message || err}`);
  }

  return getBackendPort();
}

function resolveDataDir() {
  if (resolvedDataDir) return resolvedDataDir;
  const chosen = String(process.env.WECHAT_TOOL_DATA_DIR || "").trim() || app.getPath("userData");
  fs.mkdirSync(chosen, { recursive: true });
  resolvedDataDir = chosen;
  process.env.WECHAT_TOOL_DATA_DIR = chosen;
  return chosen;
}

function getUserDataDir() {
  const dir = app.getPath("userData");
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function getDefaultOutputDir() {
  return getDefaultOutputDirPath(resolveDataDir());
}

function syncOutputDirEnv(nextDir) {
  const normalized = normalizeDirectoryPath(nextDir);
  if (normalized) process.env.WECHAT_TOOL_OUTPUT_DIR = normalized;
  else delete process.env.WECHAT_TOOL_OUTPUT_DIR;
}

function normalizePendingOutputDirValue(value) {
  return value == null ? null : normalizeDirectoryPath(value);
}

function resolveOutputDir({ ensureExists = true } = {}) {
  const dataDir = resolveDataDir();
  if (!dataDir) return null;

  const envOutputDir = normalizeDirectoryPath(process.env.WECHAT_TOOL_OUTPUT_DIR || "");
  // Allow dev-mode desktop runs to persist the chosen output directory too.
  // An explicit environment variable still wins so local launch overrides keep working.
  const settings = loadDesktopSettings();
  const settingsOutputDir = normalizeDirectoryPath(settings?.outputDir || "");

  const chosen = getEffectiveOutputDirPath({ dataDir, envOutputDir, settingsOutputDir });

  const transactionPending = settings?.pendingOutputDir !== null;
  if (ensureExists && !outputDirChangeInProgress && !transactionPending) {
    fs.mkdirSync(chosen, { recursive: true });
  }

  syncOutputDirEnv(chosen);
  return chosen;
}

function getExeDir() {
  try {
    return path.dirname(process.execPath);
  } catch {
    return null;
  }
}

function ensureOutputLink() {
  // Users often expect an `output/` folder near the installed exe. We keep the real data
  // in the per-user data dir.
  //
  // NOTE: We intentionally avoid creating a junction/symlink inside the install directory.
  // Some uninstall/update flows may traverse reparse points and delete the target directory,
  // causing data loss (the install dir is removed on every update/reinstall).
  if (!app.isPackaged) return;

  const exeDir = getExeDir();
  const target = resolveOutputDir();
  if (!exeDir || !target) return;
  const legacyLinkPath = path.join(exeDir, "output");
  const legacyPathOverlapsConfiguredOutput =
    isPathLexicallyInsideOrEqual(legacyLinkPath, target) ||
    isPathLexicallyInsideOrEqual(target, legacyLinkPath);

  // Ensure the real output dir exists.
  try {
    fs.mkdirSync(target, { recursive: true });
  } catch (err) {
    logMain(`[main] ensure output dir failed (${target}): ${err?.message || err}`);
  }

  // Best-effort: remove a legacy junction/symlink at `exeDir/output` so uninstallers can't
  // accidentally traverse it and delete the real per-user output directory.
  if (legacyPathOverlapsConfiguredOutput) {
    logMain(`[main] preserving configured output path inside install directory: ${target}`);
  } else {
    try {
      const st = fs.lstatSync(legacyLinkPath);
      if (st.isSymbolicLink()) {
        try {
          fs.unlinkSync(legacyLinkPath);
          logMain(`[main] removed legacy output link: ${legacyLinkPath}`);
        } catch (err) {
          logMain(`[main] failed to remove legacy output link: ${err?.message || err}`);
        }
      } else if (st.isDirectory()) {
        const entries = fs.readdirSync(legacyLinkPath);
        if (Array.isArray(entries) && entries.length === 0) {
          // Remove an empty real directory to reduce confusion (it will be recreated by the backend if needed).
          fs.rmdirSync(legacyLinkPath);
        } else {
          // Do not overwrite non-empty directories to avoid data loss.
          // Note: data stored here will be wiped on update/reinstall.
          logMain(
            `[main] output dir exists in install dir (not a link): ${legacyLinkPath}. real data dir output: ${target}`
          );
        }
      } else {
        logMain(`[main] output path exists and is not a directory/link: ${legacyLinkPath}`);
      }
    } catch {
      // Doesn't exist yet.
    }
  }

  // Best-effort: drop a helper file next to the exe so users can find the real data.
  // This avoids the data-loss risks of using junctions/symlinks under the install directory.
  try {
    const p = path.join(exeDir, "output-location.txt");
    const text = `xwechat data directory\n\nOutput folder:\n${target}\n`;
    fs.writeFileSync(p, text, { encoding: "utf8" });
  } catch {}

  try {
    const p = path.join(exeDir, "output-location.path");
    fs.writeFileSync(p, `${target}\n`, { encoding: "utf8" });
  } catch {}

  try {
    const p = path.join(exeDir, "open-output.cmd");
    const text = `@echo off\r\nexplorer \"${target}\"\r\n`;
    fs.writeFileSync(p, text, { encoding: "utf8" });
  } catch {}
}

function getMainLogPath() {
  const dir = getUserDataDir();
  if (!dir) return null;
  return path.join(dir, "desktop-main.log");
}

function logMain(line) {
  try {
    const p = getMainLogPath();
    fs.appendFileSync(p, `[${nowIso()}] ${line}\n`, { encoding: "utf8" });
  } catch (err) {
    console.error("[main] desktop log write failed:", err);
  }
}

function getDesktopSettingsPath() {
  const dir = getUserDataDir();
  if (!dir) return null;
  return path.join(dir, "desktop-settings.json");
}

function getPackagedUiDir() {
  // 静态开发入口也加载生成文件，重建后必须失效旧页面缓存。
  if (!app.isPackaged && process.env.WECHAT_TOOL_STATIC_UI !== "1") return null;
  try {
    return process.env.WECHAT_TOOL_UI_DIR?.trim() || (app.isPackaged
      ? path.join(process.resourcesPath, "ui")
      : path.join(__dirname, "..", "..", "frontend", ".output", "public"));
  } catch {
    return null;
  }
}

function readPackagedUiBuildId() {
  const uiDir = getPackagedUiDir();
  if (!uiDir) return "";

  try {
    const indexPath = path.join(uiDir, "index.html");
    if (!fs.existsSync(indexPath)) return "";
    const html = fs.readFileSync(indexPath, { encoding: "utf8" });
    const match =
      html.match(/buildId:"([^"]+)"/) ||
      html.match(/\/_payload\.json\?([^"'&<>\s]+)/) ||
      html.match(/data-src="\/_payload\.json\?([^"]+)"/);
    return String(match?.[1] || "").trim();
  } catch (err) {
    logMain(`[main] failed to read packaged UI build id: ${err?.message || err}`);
    return "";
  }
}

function loadDesktopSettings() {
  if (desktopSettings) return desktopSettings;

  const p = getDesktopSettingsPath();
  const parsed = fs.existsSync(p) ? parseDesktopSettingsText(fs.readFileSync(p, "utf8")) : {};
  const settings = validateDesktopSettings(parsed, { defaultBackendPort: DEFAULT_BACKEND_PORT });
  settings.outputDir = normalizeDirectoryPath(settings.outputDir);
  settings.pendingOutputDir = normalizePendingOutputDirValue(settings.pendingOutputDir);
  desktopSettings = settings;
  return desktopSettings;
}

function persistDesktopSettings(settings) {
  writeDesktopSettingsFileAtomic(getDesktopSettingsPath(), settings);
  desktopSettings = settings;
}

function setPendingOutputDirSetting(nextDir) {
  persistDesktopSettings({ ...loadDesktopSettings(), pendingOutputDir: normalizePendingOutputDirValue(nextDir) });
  return desktopSettings.pendingOutputDir;
}

function setOutputDirLastError(message) {
  persistDesktopSettings({ ...loadDesktopSettings(), lastOutputDirError: String(message || "").trim() });
  return desktopSettings.lastOutputDirError;
}

function commitOutputDirSettings(nextDir) {
  const defaultDir = getDefaultOutputDir();
  const normalized = normalizeDirectoryPath(nextDir);
  persistDesktopSettings({
    ...loadDesktopSettings(),
    outputDir: !normalized || pathsReferToSameLocation(normalized, defaultDir) ? "" : normalized,
    pendingOutputDir: null,
    lastOutputDirError: "",
  });
  syncOutputDirEnv(desktopSettings.outputDir || defaultDir);
}

function getOutputDirInfo() {
  loadDesktopSettings();
  const defaultPath = getDefaultOutputDir() || "";
  const currentPath = resolveOutputDir({ ensureExists: false }) || defaultPath;
  const hasPending = desktopSettings.pendingOutputDir !== null;
  const canChange = !!defaultPath && !!currentPath;
  const pendingPath =
    desktopSettings.pendingOutputDir === null
      ? ""
      : desktopSettings.pendingOutputDir === ""
        ? defaultPath
        : normalizeDirectoryPath(desktopSettings.pendingOutputDir);
  return {
    path: currentPath || "",
    defaultPath,
    isDefault:
      !!currentPath && !!defaultPath && pathsReferToSameLocation(currentPath, defaultPath),
    pendingPath,
    hasPending,
    lastError: String(desktopSettings.lastOutputDirError || "").trim(),
    canChange,
    changeUnavailableReason: canChange ? "" : "无法定位 output 目录",
  };
}

function getCloseBehavior() {
  return loadDesktopSettings().closeBehavior;
}

function setCloseBehavior(next) {
  if (typeof next !== "string") throw new TypeError("关闭窗口行为必须为字符串");
  persistDesktopSettings({ ...loadDesktopSettings(), closeBehavior: validateCloseBehavior(next) });
  return desktopSettings.closeBehavior;
}

async function applyOutputDirChange(nextValue) {
  const defaultPath = getDefaultOutputDir();
  const currentPath = resolveOutputDir({ ensureExists: false });
  if (!defaultPath || !currentPath) {
    throw new Error("无法定位 output 目录");
  }

  const rawText = String(nextValue ?? "").trim();
  const nextPath = rawText ? normalizeDirectoryPath(rawText) : defaultPath;
  if (appLock.isLocked()) throw new Error("应用锁处于锁定状态，已阻止切换输出目录");
  assertUnsealedOutputDirectory(currentPath);
  assertUnsealedOutputDirectory(nextPath);
  const exeDir = app.isPackaged ? getExeDir() : null;
  if (
    exeDir &&
    (isPathLexicallyInsideOrEqual(exeDir, nextPath) || isPathInsideOrEqual(exeDir, nextPath))
  ) {
    throw new Error("output 目录不能位于安装目录内，更新或卸载时可能导致数据丢失");
  }

  if (pathsReferToSameLocation(nextPath, currentPath)) {
    commitOutputDirSettings(nextPath);
    ensureOutputLink();
    const info = getOutputDirInfo();
    return {
      success: true,
      changed: false,
      path: info.path,
      defaultPath: info.defaultPath,
      isDefault: info.isDefault,
      pendingPath: info.pendingPath,
      backupPath: "",
      sourceWasEmpty: false,
      message: "output 目录未变化",
    };
  }

  // 附件队列保存绝对路径；迁移会让仍在使用的文件和退出清理路径失效。
  if (chatAttachmentImportsInProgress || chatAttachmentTempDirectories.size) {
    throw new Error('本次运行仍有粘贴附件缓存，请先处理待发送附件，退出并重新打开应用后再迁移 output 目录');
  }

  const wasBackendRunning = !!backendProc;
  logMain(`[main] output dir change requested current=${currentPath} target=${nextPath}`);
  setOutputDirChangeProgressState({
    active: true,
    stage: "preparing",
    message: wasBackendRunning ? "正在等待后端完成写入并准备迁移 output 目录" : "正在准备迁移 output 目录",
    percent: 1,
  });
  // Do not leave a replayable migration or attempt a restart after an unconfirmed stop.
  if (wasBackendRunning) await stopBackendForChange();

  let migration = null;
  let migrationAttempted = false;
  let settingsSwitched = false;
  let retainedBackupPath = "";
  let backupCleanupWarning = "";

  try {
    // Persist the target before touching either directory. A restart can then
    // replay or recover every interruption point in the filesystem commit.
    setPendingOutputDirSetting(nextPath);

    migrationAttempted = true;
    migration = await runOutputDirWorker(
      "migrate",
      {
        currentDir: currentPath,
        nextDir: nextPath,
      },
      (progress) => {
        setOutputDirChangeProgressState({
          active: true,
          ...progress,
        });
      }
    );

    setOutputDirChangeProgressState({
      active: true,
      stage: "switching",
      message: "正在应用新的 output 目录设置",
      percent: 99,
      currentFile: "",
    });

    commitOutputDirSettings(nextPath);
    settingsSwitched = true;
    ensureOutputLink();

    if (wasBackendRunning) {
      setOutputDirChangeProgressState({
        active: true,
        stage: "restarting",
        message: "正在重启后端并应用新的 output 目录",
        percent: 99,
      });
      startBackend();
      await waitForDesktopBackend();
    }

    retainedBackupPath = migration?.backupDir || "";
    if (retainedBackupPath) {
      try {
        cleanupOutputDirectoryBackup(retainedBackupPath);
        retainedBackupPath = "";
      } catch (cleanupErr) {
        backupCleanupWarning = `；旧 output 目录未能自动删除：${cleanupErr?.message || cleanupErr}`;
        logMain(
          `[main] failed to clean output dir backup ${retainedBackupPath}: ${cleanupErr?.message || cleanupErr}`
        );
      }
    }

    setOutputDirChangeProgressState({
      active: true,
      stage: "complete",
      message: migration?.sourceWasEmpty ? "output 目录已切换" : "output 目录已迁移并切换",
      percent: 100,
    });
    const info = getOutputDirInfo();
    const successMessage =
      (migration?.sourceWasEmpty ? "output 目录已切换" : "output 目录已迁移并切换") + backupCleanupWarning;
    const result = {
      success: true,
      changed: true,
      path: info.path,
      defaultPath: info.defaultPath,
      isDefault: info.isDefault,
      pendingPath: info.pendingPath,
      backupPath: retainedBackupPath,
      sourceWasEmpty: !!migration?.sourceWasEmpty,
      message: successMessage,
    };
    logMain(`[main] output dir change completed current=${currentPath} target=${info.path}`);
    return result;
  } catch (err) {
    const message = err?.message || String(err);
    let rollbackMessage = "";
    let rollbackCompleted = false;

    // Once settings are durably committed, keep the verified target and its
    // backup even if backend startup fails. Rolling it back under a live or
    // slow-starting process can delete the only good copy.
    if (migration?.changed && settingsSwitched) {
      retainedBackupPath = migration?.backupDir || "";
      const preservedMessage =
        `output 目录已迁移到 ${nextPath}，但后端重启失败：${message}` +
        (retainedBackupPath ? `；旧目录备份已保留：${retainedBackupPath}` : "");
      setOutputDirLastError(preservedMessage);
      ensureOutputLink();
      throw new Error(preservedMessage);
    }

    // A worker can terminate after promoting the target and renaming the old
    // source, but before its result message reaches this process. In that state
    // `migration` is still null. Never recreate the missing old directory or
    // restart the backend against it; the persisted pending target lets the
    // next startup deterministically resume the transaction.
    let currentDirectoryStillExists = false;
    try {
      currentDirectoryStillExists = fs.statSync(currentPath).isDirectory();
    } catch {}
    if (migrationAttempted && !migration && !currentDirectoryStillExists) {
      syncOutputDirEnv(currentPath);
      const recoveryError = new Error(
        `output 目录迁移状态尚未确认：${message}；为避免写入空旧目录，请重启应用以自动恢复`
      );
      recoveryError.outputDirRecoveryRequired = true;
      throw recoveryError;
    }

    if (migration?.changed) {
      try {
        setOutputDirChangeProgressState({
          active: true,
          stage: "rolling-back",
          message: "迁移失败，正在回滚 output 目录",
          percent: 99,
        });
        await runOutputDirWorker("rollback", {
          previousDir: currentPath,
          currentDir: nextPath,
          backupDir: migration.backupDir,
          sourceWasEmpty: migration.sourceWasEmpty,
        });
        rollbackCompleted = true;
      } catch (rollbackErr) {
        logMain(`[main] output dir rollback failed: ${rollbackErr?.message || rollbackErr}`);
        rollbackMessage = `；回滚失败：${rollbackErr?.message || rollbackErr}`;
        if (migration?.backupDir) {
          rollbackMessage += `；备份目录：${migration.backupDir}`;
        }
      }
    }

    syncOutputDirEnv(currentPath);
    if (!migration?.changed || rollbackCompleted) ensureOutputLink();

    if (rollbackMessage) {
      const recoveryError = new Error(`切换 output 目录失败：${message}${rollbackMessage}`);
      recoveryError.outputDirRecoveryRequired = true;
      throw recoveryError;
    }

    if (wasBackendRunning) {
      try {
        startBackend();
        await waitForDesktopBackend();
      } catch (restartErr) {
        throw new Error(
          `切换 output 目录失败：${message}${rollbackMessage}；且旧后端恢复失败：${restartErr?.message || restartErr}`
        );
      }
    }

    throw err;
  }
}

async function applyPendingOutputDirOnStartup() {
  loadDesktopSettings();
  if (desktopSettings.pendingOutputDir === null) return;

  outputDirChangeInProgress = true;
  try {
    logMain(`[main] applying pending output dir: ${desktopSettings.pendingOutputDir || "(default)"}`);
    await applyOutputDirChange(desktopSettings.pendingOutputDir);
  } catch (err) {
    setOutputDirLastError(`待处理的 output 目录未能应用：${err?.message || err}`);
    logMain(`[main] failed to apply pending output dir: ${err?.message || err}`);
    if (err?.outputDirRecoveryRequired) throw err;
  } finally {
    outputDirChangeInProgress = false;
  }
}

async function refreshRendererCacheForPackagedUi() {
  if (!app.isPackaged && process.env.WECHAT_TOOL_STATIC_UI !== "1") return;

  const nextBuildId = readPackagedUiBuildId();
  if (!nextBuildId) return;

  const prevBuildId = String(loadDesktopSettings()?.lastSeenUiBuildId || "").trim();
  if (prevBuildId === nextBuildId) return;

  try {
    const ses = session?.defaultSession;
    if (ses) {
      await ses.clearCache();
      try {
        await ses.clearStorageData({ storages: ["serviceworkers"] });
      } catch (swErr) {
        logMain(`[main] clear serviceworkers storage failed: ${swErr?.message || swErr}`);
      }
    }
    logMain(`[main] cleared renderer cache for UI build change: ${prevBuildId || "(none)"} -> ${nextBuildId}`);
  } catch (err) {
    logMain(`[main] failed to clear renderer cache for UI build change: ${err?.message || err}`);
    return;
  }

  persistDesktopSettings({ ...loadDesktopSettings(), lastSeenUiBuildId: nextBuildId });
}

function sendToRenderer(channel, payload) {
  try {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    mainWindow.webContents.send(channel, payload);
  } catch (err) {
    logMain(`[main] failed to send ${channel}: ${err?.message || err}`);
  }
}

function setWindowProgressBar(value) {
  try {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    mainWindow.setProgressBar(value);
  } catch {}
}

function makeIdleOutputDirChangeProgressState() {
  return {
    active: false,
    stage: "idle",
    message: "",
    percent: 0,
    bytesTransferred: 0,
    bytesTotal: 0,
    itemsTransferred: 0,
    itemsTotal: 0,
    currentFile: "",
    error: "",
  };
}

function clampOutputDirProgressNumber(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n < 0) return 0;
  return n;
}

function normalizeOutputDirChangeProgressState(next = {}) {
  const active = next?.active !== false;
  const percent = Math.max(0, Math.min(100, Math.round(Number(next?.percent || 0))));
  return {
    active,
    stage: String(next?.stage || (active ? "running" : "idle")),
    message: String(next?.message || ""),
    percent,
    bytesTransferred: clampOutputDirProgressNumber(next?.bytesTransferred),
    bytesTotal: clampOutputDirProgressNumber(next?.bytesTotal),
    itemsTransferred: clampOutputDirProgressNumber(next?.itemsTransferred),
    itemsTotal: clampOutputDirProgressNumber(next?.itemsTotal),
    currentFile: String(next?.currentFile || ""),
    error: String(next?.error || ""),
  };
}

function getOutputDirChangeProgressState() {
  if (!outputDirChangeProgressState) {
    outputDirChangeProgressState = makeIdleOutputDirChangeProgressState();
  }
  return outputDirChangeProgressState;
}

function setOutputDirChangeProgressState(next = {}) {
  outputDirChangeProgressState = normalizeOutputDirChangeProgressState(next);
  sendToRenderer("app:outputDirChangeProgress", outputDirChangeProgressState);

  if (!outputDirChangeProgressState.active) {
    setWindowProgressBar(-1);
    return outputDirChangeProgressState;
  }

  const ratio =
    outputDirChangeProgressState.percent > 0
      ? Math.max(0.02, Math.min(1, outputDirChangeProgressState.percent / 100))
      : 2;
  setWindowProgressBar(ratio);
  return outputDirChangeProgressState;
}

function clearOutputDirChangeProgressState() {
  return setOutputDirChangeProgressState({ active: false });
}

function getOutputDirWorkerScriptPath() {
  return path.join(__dirname, "output-dir-worker.cjs");
}

function runOutputDirWorker(action, payload, onProgress) {
  return new Promise((resolve, reject) => {
    const worker = new Worker(getOutputDirWorkerScriptPath(), {
      workerData: {
        action: String(action || "migrate"),
        payload,
      },
    });

    let settled = false;
    const finish = (err, result) => {
      if (settled) return;
      settled = true;
      if (err) reject(err);
      else resolve(result);
    };

    worker.on("message", (message) => {
      if (!message || typeof message !== "object") return;
      if (message.type === "progress") {
        if (typeof onProgress === "function") onProgress(message.progress || {});
        return;
      }
      if (message.type === "result") {
        finish(null, message.result);
        return;
      }
      if (message.type === "error") {
        const workerError = new Error(message.error?.message || "output 目录迁移失败");
        if (message.error?.code) workerError.code = String(message.error.code);
        if (message.error?.path) workerError.path = String(message.error.path);
        finish(workerError);
      }
    });

    worker.once("error", (err) => {
      finish(err);
    });

    worker.once("exit", (code) => {
      if (settled || code === 0) return;
      finish(new Error(`output 目录任务异常退出（code=${code}）`));
    });
  });
}

function getTrayIconPath() {
  // Prefer an icon shipped in `src/` so it works both in dev and packaged (asar) builds.
  const shipped = path.join(__dirname, "icon.ico");
  try {
    if (fs.existsSync(shipped)) return shipped;
  } catch {}

  // Dev fallback (not available in packaged builds).
  const dev = path.resolve(__dirname, "..", "build", "icon.ico");
  try {
    if (fs.existsSync(dev)) return dev;
  } catch {}

  return null;
}

function showMainWindow() {
  if (isQuitting || !mainWindowLoaded || !mainWindow || mainWindow.isDestroyed() || appLock?.isLocked() || screenLocked) return false;
  mainWindow.setSkipTaskbar(false);
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  return true;
}

async function activateMainWindow() {
  if (isQuitting || screenLocked) return;
  if (appLockSettingsWindow?.focus() || appLockMaintenance) return;
  userRequestedShowDuringStartup = true;
  if (mainWindowLaunchPromise) {
    appUnlockWindow?.focus();
    return mainWindowLaunchPromise;
  }
  if (showMainWindow()) return mainWindow;
  if (appLock?.isLocked() && mainWindowLoaded) {
    await appUnlockWindow.waitForUnlock();
    if (!showMainWindow()) return;
    appUnlockWindow.dismiss();
    return mainWindow;
  }
  await initialStartupPromise;
  if (!isQuitting && !screenLocked) return ensureMainWindowReady();
}

async function requestMainWindow(reason = "request") {
  const epoch = desktopLockEpoch;
  try {
    const win = await activateMainWindow();
    if (reason === "tray-settings" && win && !win.isDestroyed() && !isQuitting &&
        !screenLocked && !appLock.isLocked() && epoch === desktopLockEpoch) {
      win.webContents.send("app:openSettings");
    }
  } catch (err) {
    const message = err?.message || String(err);
    logMain(`[main] failed to open window reason=${reason}: ${message}`);
    dialog.showErrorBox("xwechat", `无法打开主窗口：${message}`);
  }
}

function requestQuit() {
  if (isQuitting) return;
  isQuitting = true;
  setImmediate(() => app.quit());
}

function syncRendererLock(appLocked) {
  const locked = screenLocked || appLocked;
  if (appLockRendererLocked !== locked) {
    appLockRendererLocked = locked;
    windowManager?.broadcastToAllWindows("app:lock-changed", locked);
  }
}

// A closing renderer must not prevent us from concealing the other windows.
function applyLockEffect(operation, run) {
  try {
    run();
  } catch {
    setImmediate(() => reportAppLockError(new Error(`应用锁操作失败：${operation}`)));
  }
}

function revokeMinutesAccess() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    applyLockEffect("撤销纪要访问", () => mainWindow.webContents.send("chat:minutes-access-revoked"));
  }
}

function syncPopoutLock(locked) {
  applyLockEffect(locked ? "隐藏独立会话" : "恢复独立会话", () => windowManager?.setPopoutsLocked(locked));
}

function withdrawLockNotifications() {
  if (typeof notificationSoundPlayer !== "undefined") {
    applyLockEffect("停止提醒音效", () => notificationSoundPlayer?.onLockStateChange(true));
  }
  applyLockEffect("撤回聊天通知", () => chatNotifications?.onLockStateChange({ locked: true }));
  applyLockEffect("撤回 AI 通知", () => aiNotifications?.invalidatePresentation());
}

function concealAppWindows({ locked }) {
  syncRendererLock(locked);
  if (locked) {
    ++desktopLockEpoch;
    pendingMediaPreviewLocate = null;
    applyLockEffect("关闭密码设置", () => appLockSettingsWindow?.closeIdle());
    revokeMinutesAccess();
    if (mainWindow && !mainWindow.isDestroyed()) {
      applyLockEffect("保护主窗口内容", () => mainWindow.setContentProtection(true));
      applyLockEffect("隐藏主窗口", () => mainWindow.hide());
      applyLockEffect("关闭主窗口调试工具", () => mainWindow.webContents.closeDevTools());
    }
    syncPopoutLock(true);
    for (const win of windowManager?.getPopoutWindows() || []) {
      applyLockEffect("关闭独立会话调试工具", () => win.webContents.closeDevTools());
    }
    for (const win of [...auxiliaryWindows]) {
      if (!win.isDestroyed()) applyLockEffect("关闭辅助窗口", () => win.destroy());
    }
    withdrawLockNotifications();
  } else if (mainWindow && !mainWindow.isDestroyed()) {
    applyLockEffect("恢复主窗口内容", () => mainWindow.setContentProtection(false));
    if (!screenLocked) syncPopoutLock(false);
  }
  if (typeof powerSaveGuard !== "undefined") {
    powerSaveGuard?.onLockStateChange(locked || screenLocked);
  }
  trayManager?.refresh();
}

function reportAppLockError(error) {
  logMain(`[app-lock] ${error.message}`);
  if (!isQuitting) dialog.showErrorBox("xwechat 应用锁", error.message);
}

function requireAppLockSettingsReady(epoch) {
  if (epoch !== desktopLockEpoch || appLock.isLocked() || isQuitting || screenLocked ||
      !mainWindowLoaded || !backendProc || !appLock.getState().backendSynced ||
      appLockMaintenance || backendChange || outputDirChangeInProgress) {
    throw new AppLockError("APP_LOCK_OPERATION_SUPERSEDED", "应用或后端状态已变更，请重新打开应用锁设置");
  }
}

async function executeAppLockSettings(action, payload, epoch, assertSender) {
  if (appLockSettingsOperation) throw new Error("应用锁设置正在处理另一项操作");
  if (!["enable", "disable", "changePassword", "resetPasswordWithRecovery", "setRecovery", "updatePolicy"].includes(action)) {
    throw new Error("不支持的应用锁操作");
  }
  const authorize = () => {
    assertSender();
    requireAppLockSettingsReady(epoch);
  };
  authorize();
  if ((action === "enable") === appLock.isEnabled()) throw new Error("应用锁状态已变更，请重新打开设置");
  appLockSettingsOperation = true;
  try {
    if (action === "updatePolicy") return await appLock.updatePolicy(payload);
    return await appLock[action](payload, authorize);
  } finally {
    appLockSettingsOperation = false;
  }
}

async function executeAppUnlockRecovery(payload, assertSender) {
  if (appLockSettingsOperation) throw new Error("应用锁正在处理另一项操作");
  const authorize = () => {
    assertSender();
    if (!appLock.isLocked() || isQuitting || screenLocked || !backendProc ||
        !appLock.getState().backendSynced || appLockMaintenance || backendChange || outputDirChangeInProgress) {
      throw new AppLockError("APP_LOCK_OPERATION_SUPERSEDED", "应用或后端状态已变更，请重新尝试");
    }
  };
  authorize();
  appLockSettingsOperation = true;
  try {
    return await appLock.resetPasswordWithRecovery(payload, authorize);
  } finally {
    appLockSettingsOperation = false;
  }
}

function isMainWindowVisible() {
  return Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && !mainWindow.isMinimized());
}

function toggleMainWindow(reason) {
  if (!isMainWindowVisible()) return requestMainWindow(reason);
  try {
    windowManager.hideMainToTray(mainWindow);
  } catch (error) {
    logMain(`[main] failed to hide window: ${error.message}`);
    dialog.showErrorBox("xwechat", error.message);
  }
}

function getBackendStdioLogPath(dataDir) {
  return path.join(dataDir, "backend-stdio.log");
}

function attachBackendStdio(proc, logPath, { mirrorToConsole = false } = {}) {
  // Capture backend stdout/stderr to a persistent file in both packaged and dev modes
  // so sudden exits or pre-logger crashes never disappear without a trace.
  let stream = null;
  const attachedAt = Date.now();
  let outputChunks = 0;
  try {
    fs.mkdirSync(path.dirname(logPath), { recursive: true });
    stream = fs.createWriteStream(logPath, { flags: "a" });
    stream.on("error", (err) => {
      logMain(`[main] child stdio log error path=${logPath}: ${err?.message || err}`);
      stream = null;
    });
    stream.write(`[${nowIso()}] [main] backend stdio -> ${logPath} pid=${proc?.pid || "?"}\n`);
  } catch (err) {
    logMain(`[main] open child stdio log failed path=${logPath}: ${err?.message || err}`);
    stream = null;
  }

  const write = (prefix, chunk) => {
    if (!stream) return;
    try {
      const text = Buffer.isBuffer(chunk) ? chunk.toString("utf8") : String(chunk);
      stream.write(`[${nowIso()}] ${prefix} ${text}`);
      if (!text.endsWith("\n")) stream.write("\n");
    } catch {}
  };

  if (proc.stdout)
    proc.stdout.on("data", (d) => {
      outputChunks += 1;
      if (mirrorToConsole) {
        try {
          process.stdout.write(d);
        } catch {}
      }
      write("[backend:stdout]", d);
    });
  if (proc.stderr)
    proc.stderr.on("data", (d) => {
      outputChunks += 1;
      if (mirrorToConsole) {
        try {
          process.stderr.write(d);
        } catch {}
      }
      write("[backend:stderr]", d);
    });
  proc.on("error", (err) => write("[backend:error]", err?.stack || String(err)));
  proc.once("exit", (code, signal) => {
    write(
      "[backend:exit]",
      `code=${code} signal=${signal} pid=${proc?.pid || "?"} killed=${Boolean(proc?.killed)} elapsedMs=${Date.now() - attachedAt} outputChunks=${outputChunks}`
    );
  });
  proc.on("close", (code, signal) => {
    write(
      "[backend:close]",
      `code=${code} signal=${signal} elapsedMs=${Date.now() - attachedAt} outputChunks=${outputChunks}`
    );
    try {
      stream?.end();
    } catch {}
    stream = null;
  });
}

function repoRoot() {
  // desktop/src -> desktop -> repo root
  return path.resolve(__dirname, "..", "..");
}

function getPackagedBackendPath() {
  return path.join(process.resourcesPath, "backend", "wechat-backend.exe");
}

function getFfmpegPath() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, "ffmpeg", "ffmpeg.exe");
  }

  try {
    return String(require("ffmpeg-static") || "").trim();
  } catch {
    return "";
  }
}

function getBackendFaultLogPath(outputDir) {
  return outputDir ? path.join(outputDir, "logs", "backend_fault.log") : "";
}

function inspectSilentExternalPythonKill({
  code,
  signal,
  isPackaged,
  platform = process.platform,
  faultLogPath = "",
  startedAtMs = 0,
}) {
  if (isPackaged || platform !== "win32" || code !== 1 || signal != null || !faultLogPath) {
    return { suspected: false, reason: "not_applicable" };
  }
  let fd = null;
  try {
    const stat = fs.statSync(faultLogPath);
    if (!stat.isFile() || stat.size <= 0) {
      return { suspected: false, reason: "empty_fault_log" };
    }
    const readSize = Math.min(stat.size, 65536);
    const offset = Math.max(0, stat.size - readSize);
    const buf = Buffer.allocUnsafe(readSize);
    fd = fs.openSync(faultLogPath, "r");
    const bytesRead = fs.readSync(fd, buf, 0, readSize, offset);
    const lines = buf
      .subarray(0, bytesRead)
      .toString("utf8")
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);

    let lastInstalledIdx = -1;
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      if (lines[i].includes("[diagnostics.installed]")) {
        lastInstalledIdx = i;
        break;
      }
    }
    if (lastInstalledIdx === -1) {
      return { suspected: false, reason: "no_installed_marker" };
    }
    if (startedAtMs > 0) {
      const tsMatch = /^\[([^\]]+)\]/.exec(lines[lastInstalledIdx]);
      const installedAtMs = tsMatch ? Date.parse(tsMatch[1]) : Number.NaN;
      if (!Number.isFinite(installedAtMs) || installedAtMs < startedAtMs - 5000) {
        return { suspected: false, reason: "stale_installed_marker" };
      }
    }
    const trailingLines = lines.slice(lastInstalledIdx + 1);
    if (trailingLines.length > 0) {
      return { suspected: false, reason: "hook_recorded" };
    }
    return { suspected: true, reason: "silent_code1_without_exit_hook" };
  } catch (err) {
    if (err && err.code === "ENOENT") {
      return { suspected: false, reason: "missing_fault_log" };
    }
    logMain(`[backend] inspect fault log failed path=${faultLogPath}: ${err?.message || err}`);
    return { suspected: false, reason: "read_error" };
  } finally {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch (closeErr) {
        logMain(`[backend] close fault log failed path=${faultLogPath}: ${closeErr?.message || closeErr}`);
      }
    }
  }
}

function buildUnexpectedBackendExitDetail({
  code,
  signal,
  externalKillHint = false,
  faultLogPath = "",
}) {
  const reason = `code=${code} signal=${signal}`;
  const base = `本地服务已停止（${reason}）。请保存草稿后重新启动 xwechat。发送结果不明时，请先在微信中核对，避免重复发送。`;
  if (!externalKillHint) return base;
  const logHint = faultLogPath ? `（详见 ${faultLogPath}）` : "";
  return (
    `${base}\n\n` +
    `诊断提示：开发模式下的 python.exe 未触发任何进程内退出或崩溃钩子即返回 code=1，` +
    `可能被外部软件强制结束（TerminateProcess，例如防录屏、播放器或安全软件的进程黑名单）。` +
    `请关闭可能拦截 python.exe 的后台软件后重试${logHint}。`
  );
}

function showUnexpectedBackendExitDialog({ detail }) {
  const options = {
    type: "error",
    title: "xwechat 后端意外退出",
    message: "xwechat 后端意外退出",
    detail,
    buttons: ["确定"],
    defaultId: 0,
    noLink: true,
  };
  const ownerWindow =
    typeof mainWindow !== "undefined" &&
    mainWindow &&
    !mainWindow.isDestroyed() &&
    (typeof mainWindow.isVisible !== "function" || mainWindow.isVisible())
      ? mainWindow
      : null;
  const pending = ownerWindow
    ? dialog.showMessageBox(ownerWindow, options)
    : dialog.showMessageBox(options);
  return Promise.resolve(pending).catch((err) => {
    logMain(`[main] backend exit dialog failed: ${err?.message || err}`);
  });
}

function startBackend() {
  if (appLockMaintenance || isQuitting) throw new Error("凭据维护或退出期间不能启动后端");
  if (backendProc && backendProc.exitCode == null) return backendProc;
  backendProc = null;
  appLock.reloadFromDisk();
  appLockBackendControl = crypto.randomBytes(32).toString("hex");

  const resolvedDataPath = resolveDataDir() || getUserDataDir() || repoRoot();
  const resolvedOutputPath = resolveOutputDir() || getDefaultOutputDir() || path.join(resolvedDataPath, "output");
  const env = {
    ...process.env,
    WECHAT_TOOL_DESKTOP_PARENT_PID: String(process.pid),
    WECHAT_TOOL_APP_LOCK_CONTROL: appLockBackendControl,
    // A same-secret Uvicorn reload would reset the receiver's replay counter.
    WECHAT_TOOL_RELOAD: "0",
    WECHAT_TOOL_HOST: getBackendBindHost(),
    WECHAT_TOOL_PORT: String(getBackendPort()),
    WECHAT_TOOL_DATA_DIR: resolvedDataPath,
    WECHAT_TOOL_OUTPUT_DIR: resolvedOutputPath,
    // The packaged backend cannot rely on Finder/Explorer inheriting a shell PATH.
    // Reuse this exact Electron executable as Node only for the SNS WASM child.
    WECHAT_TOOL_NODE_EXECUTABLE: process.execPath,
    WECHAT_TOOL_NODE_MODE: "electron-run-as-node",
    // Electron decodes the backend pipe as UTF-8. Do not inherit an ambient
    // Windows code page such as cp950, which cannot encode Simplified Chinese.
    PYTHONIOENCODING: "utf-8",
  };
  // Never turn the backend (or the Electron main process) globally into Node.
  // Python scopes this flag to the single WASM helper subprocess.
  delete env.ELECTRON_RUN_AS_NODE;
  logMain(
    `[main] startBackend packaged=${app.isPackaged} port=${env.WECHAT_TOOL_PORT} dataDir=${env.WECHAT_TOOL_DATA_DIR} outputDir=${env.WECHAT_TOOL_OUTPUT_DIR}`
  );

  // In packaged mode we expect to provide the generated Nuxt output dir via env.
  if (app.isPackaged && !env.WECHAT_TOOL_UI_DIR) {
    env.WECHAT_TOOL_UI_DIR = path.join(process.resourcesPath, "ui");
  }

  const ffmpegResolution = resolveDesktopFfmpegEnv({
    currentEnvValue: env.WECHAT_TOOL_FFMPEG,
    bundledPath: getFfmpegPath(),
    isPackaged: app.isPackaged,
  });
  if (ffmpegResolution.envValue) {
    env.WECHAT_TOOL_FFMPEG = ffmpegResolution.envValue;
  }
  logMain(ffmpegResolution.logMessage);

  const backendFaultLogPath = getBackendFaultLogPath(resolvedOutputPath);
  const backendStartedAtMs = Date.now();
  if (app.isPackaged) {
    try {
      fs.mkdirSync(env.WECHAT_TOOL_DATA_DIR, { recursive: true });
      fs.mkdirSync(env.WECHAT_TOOL_OUTPUT_DIR, { recursive: true });
    } catch (err) {
      logMain(`[main] ensure packaged data/output dir failed: ${err?.message || err}`);
    }

    const backendExe = getPackagedBackendPath();
    if (!fs.existsSync(backendExe)) {
      throw new Error(`Packaged backend not found: ${backendExe}. Run the platform backend build before packaging.`);
    }
    const backendCwd = path.dirname(backendExe);
    backendProc = spawn(backendExe, [], {
      cwd: backendCwd,
      env,
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    });
    attachBackendStdio(backendProc, getBackendStdioLogPath(env.WECHAT_TOOL_DATA_DIR));
  } else {
    // The desktop backend only needs runtime dependencies. Letting `uv run`
    // include the default dev group can block Electron startup on an unrelated
    // pytest/Pygments download before Python is even launched.
    const voiceExtras = ["--extra", "voice-transcription"];
    if (env.WECHAT_TOOL_QWEN_GPU === "1") voiceExtras.push("--extra", "voice-transcription-gpu");
    backendProc = spawn("uv", ["run", "--no-dev", ...voiceExtras, "main.py"], {
      cwd: repoRoot(),
      env,
      // Detach stdin so Nuxt's interactive dev terminal does not share stdin with the backend,
      // while piping stdout/stderr to both the console and backend-stdio.log for crash forensics.
      stdio: ["ignore", "pipe", "pipe"],
      windowsHide: true,
    });
    attachBackendStdio(backendProc, getBackendStdioLogPath(env.WECHAT_TOOL_DATA_DIR), {
      mirrorToConsole: true,
    });
  }

  const proc = backendProc;
  let backendSpawnSucceeded = false;
  logMain(
    `[main] backend spawned pid=${proc?.pid || "?"} port=${env.WECHAT_TOOL_PORT} startupTimeoutMs=${getBackendStartupTimeoutMs()}`
  );
  proc.once("spawn", () => {
    backendSpawnSucceeded = true;
  });
  proc.on("error", (err) => {
    logMain(`[backend] process error: ${err?.stack || String(err)}`);
    if (!backendSpawnSucceeded && backendProc === proc) backendProc = null;
  });
  proc.on("exit", (code, signal) => {
    // Planned stops disconnect before signalling the process. Startup owns pre-approval errors.
    const unexpected = backendProc === proc && !isQuitting && appLock.getState().backendSynced;
    if (backendProc === proc) {
      backendProc = null;
      appLock.backendDisconnected();
      if (typeof powerSaveGuard !== "undefined") powerSaveGuard?.onBackendStateChange(false);
    }
    const reason = `code=${code} signal=${signal}`;
    logMain(`[backend] exited ${reason} pid=${proc?.pid || "?"} killed=${Boolean(proc?.killed)}`);
    // eslint-disable-next-line no-console
    console.log(`[backend] exited ${reason}`);
    if (unexpected) {
      const inspection = inspectSilentExternalPythonKill({
        code,
        signal,
        isPackaged: Boolean(app?.isPackaged),
        faultLogPath: backendFaultLogPath,
        startedAtMs: backendStartedAtMs,
      });
      if (inspection.suspected) {
        logMain(
          `[backend] suspected external TerminateProcess pid=${proc?.pid || "?"} reason=${inspection.reason} faultLog=${backendFaultLogPath}`
        );
      }
      const detail = buildUnexpectedBackendExitDetail({
        code,
        signal,
        externalKillHint: inspection.suspected,
        faultLogPath: backendFaultLogPath,
      });
      showUnexpectedBackendExitDialog({ detail });
    }
  });

  return backendProc;
}

function stopBackend() {
  if (!backendProc) return;
  stopProcessTree(backendProc);
}

function stopProcessTree(proc) {
  const pid = proc.pid;
  logMain(`[main] stopBackend pid=${pid || "?"}`);

  // Wait for taskkill before returning from an emergency stop.
  if (process.platform === "win32" && pid) {
    const systemRoot = process.env.SystemRoot || process.env.WINDIR || "C:\\Windows";
    const taskkillExe = path.join(systemRoot, "System32", "taskkill.exe");
    const args = ["/pid", String(pid), "/T", "/F"];

    try {
      const exe = fs.existsSync(taskkillExe) ? taskkillExe : "taskkill";
      const r = spawnSync(exe, args, { stdio: "ignore", windowsHide: true, timeout: 5000 });
      if (r?.error) logMain(`[main] taskkill failed: ${r.error?.message || r.error}`);
      else if (typeof r?.status === "number" && r.status !== 0)
        logMain(`[main] taskkill exit code=${r.status}`);
    } catch (err) {
      logMain(`[main] taskkill exception: ${err?.message || err}`);
    }
  }

  // Fallback: kill the direct process (taskkill might be missing from PATH in some envs).
  try {
    proc.kill();
  } catch {}
}

function runOfflineAppLockMigration(body) {
  if (appLockMaintenance || isQuitting || backendChange || outputDirChangeInProgress) {
    throw new Error("后端正在切换、维护或退出，不能迁移凭据");
  }
  const output = fs.realpathSync.native(resolveOutputDir({ ensureExists: false }));
  const data = resolveDataDir();
  const job = (async () => {
    if (!backendProc || !(await stopBackendAndWait({ graceful: true, timeoutMs: 45_000 })) || backendProc) {
      throw new Error("未能确认原后端进程已停止，未启动凭据维护");
    }
    if (isQuitting) throw new Error("应用正在退出，未启动凭据维护");
    await invokeAppLockMaintenance({
      body,
      stopChild: stopProcessTree,
      spawnChild: flag => {
        const env = {
          ...process.env,
          WECHAT_TOOL_DATA_DIR: data,
          WECHAT_TOOL_OUTPUT_DIR: output,
          WECHAT_TOOL_DESKTOP_PARENT_PID: String(process.pid),
          PYTHONIOENCODING: "utf-8",
        };
        delete env.WECHAT_TOOL_APP_LOCK_CONTROL;
        delete env.ELECTRON_RUN_AS_NODE;
        if (app.isPackaged) {
          const exe = getPackagedBackendPath();
          return spawn(exe, [flag], { cwd: path.dirname(exe), env, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
        }
        env.PYTHONPATH = [path.join(repoRoot(), "src"), env.PYTHONPATH].filter(Boolean).join(path.delimiter);
        return spawn("uv", ["run", "--no-dev", "--no-sync", "python", "-m", "wechat_decrypt_tool.backend_entry", flag], {
          cwd: repoRoot(), env, stdio: ["pipe", "pipe", "pipe"], windowsHide: true,
        });
      },
    });
  })();
  appLockMaintenance = job.finally(() => { appLockMaintenance = null; });
  return appLockMaintenance;
}

async function resumeOfflineAppLockMigration(expected) {
  if (appLockMaintenance || isQuitting || backendProc) {
    throw new Error("无法确认维护与旧后端均已退出，未重新打开应用数据");
  }
  startBackend();
  await waitForDesktopBackend({ expected });
  const state = appLock.getState();
  if (state.enabled !== expected.enabled || state.keyId !== expected.keyId || !state.backendSynced) {
    throw new Error("新后端未确认预期的凭据迁移结果");
  }
  return state;
}

async function stopBackendAndWait({ timeoutMs = 10_000, graceful = false } = {}) {
  if (!backendProc) return true;
  const proc = backendProc;
  appLock.backendDisconnected();
  if (graceful) await appLock.requestBackendShutdown();
  else stopBackend();
  await waitForBackendExit(proc, timeoutMs);
  if (graceful) return proc.exitCode === 0 && !backendProc;
  return backendProc !== proc || proc.exitCode != null;
}

function waitForBackendExit(proc, timeoutMs) {
  if (backendProc !== proc) return;
  return new Promise(resolve => {
    const finish = () => {
      clearTimeout(timer);
      proc.removeListener("exit", finish);
      resolve();
    };
    const timer = setTimeout(finish, timeoutMs);
    proc.once("exit", finish);
  });
}

async function restartBackend({ timeoutMs = getBackendStartupTimeoutMs() } = {}) {
  const stopped = await stopBackendAndWait({ timeoutMs: 10_000 });
  if (!stopped) {
    throw new Error("后端进程未能在 10 秒内停止，已取消重启");
  }
  startBackend();
  await waitForDesktopBackend({ timeoutMs });
}

function runBackendChange(operation) {
  const previousPort = getBackendPort();
  backendChange = operation().finally(() => {
    backendChange = null;
    if (isQuitting) return;
    chatNotifications?.setBackendChanging(false);
    aiNotifications?.setBackendChanging(false);
    if (typeof powerSaveGuard !== "undefined") {
      powerSaveGuard?.onBackendStateChange(Boolean(backendProc && backendProc.exitCode == null));
    }
    // A port switch reloads the renderer. Never resume its old origin.
    if (getBackendPort() === previousPort) {
      windowManager?.broadcastToAllWindows("app:backend-changing", false);
    }
  });
  return backendChange;
}

async function stopBackendForChange() {
  if (isQuitting) throw new Error("应用正在退出，未应用更改");
  windowManager?.cancelPendingOpens?.();
  try {
    windowManager?.clearForwardViewerWindows?.("backend-changing");
  } catch (error) {
    if (typeof logMain === "function") logMain(`[main] failed to clear forward viewer windows before backend change: ${error?.message || error}`);
    throw error;
  }
  if (typeof pendingMediaPreviewLocate !== "undefined") pendingMediaPreviewLocate = null;
  try {
    windowManager?.clearMediaPreviewWindow?.("backend-changing");
  } catch (error) {
    if (typeof logMain === "function") logMain(`[main] failed to clear media preview window before backend change: ${error?.message || error}`);
    throw error;
  }
  windowManager?.broadcastToAllWindows("app:backend-changing", true);
  chatNotifications?.setBackendChanging(true);
  aiNotifications?.setBackendChanging(true);
  if (typeof powerSaveGuard !== "undefined") powerSaveGuard?.onBackendStateChange(false);
  if (!(await stopBackendAndWait({ graceful: true, timeoutMs: 45_000 }))) {
    throw new Error("未确认原后端正常退出，未应用更改。请检查后端日志。");
  }
  if (isQuitting) throw new Error("应用正在退出，未应用更改");
}

async function changeBackendSetting(write, next, previous) {
  // The authenticated shutdown must reach the old address, before the setting changes.
  await stopBackendForChange();
  let saved = false;
  try {
    write(next);
    saved = true;
    startBackend();
    await waitForDesktopBackend();
  } catch (error) {
    try {
      if (saved) write(previous);
      await restartBackend();
    } catch (restoreError) {
      throw new Error(`后端设置切换失败：${error.message}；恢复原后端失败：${restoreError.message}`, { cause: error });
    }
    throw error;
  }
}

async function confirmDesktopBackend(timeoutMs, expected) {
  const proc = backendProc;
  if (!proc || proc.exitCode != null) throw new Error("后端进程在应用锁核对前退出");
  try {
    const state = await appLock.confirmBackendStartup({ timeoutMs, expected });
    if (backendProc !== proc || proc.exitCode != null) throw new Error("后端进程在应用锁核对时退出");
    if (typeof powerSaveGuard !== "undefined") powerSaveGuard?.onBackendStateChange(true);
    return state;
  } catch (err) {
    if (backendProc === proc && !(await stopBackendAndWait())) {
      throw new Error("应用锁启动核对失败，且未能确认后端进程已停止", { cause: err });
    }
    throw err;
  }
}

async function waitForDesktopBackend({ timeoutMs = getBackendStartupTimeoutMs(), expected } = {}) {
  await waitForBackend({ timeoutMs });
  await confirmDesktopBackend(timeoutMs, expected);
}

function httpGet(url) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      const chunks = [];
      let totalBytes = 0;
      let tooLarge = false;
      res.on("data", (chunk) => {
        const data = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        totalBytes += data.length;
        if (totalBytes <= 64 * 1024) chunks.push(data);
        else tooLarge = true;
      });
      res.on("error", reject);
      res.on("end", () => {
        if (tooLarge) {
          reject(new Error("health response too large"));
          return;
        }
        resolve({
          statusCode: res.statusCode || 0,
          body: Buffer.concat(chunks).toString("utf8"),
        });
      });
    });
    req.on("error", reject);
    req.setTimeout(1000, () => {
      req.destroy(new Error("timeout"));
    });
  });
}

async function waitForBackend({ timeoutMs, healthUrl } = {}) {
  const url = String(healthUrl || getBackendHealthUrl()).trim();
  const effectiveTimeoutMs =
    Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : getBackendStartupTimeoutMs();
  const startedAt = Date.now();
  let lastProgressLogAt = startedAt;
  logMain(
    `[main] waiting for backend pid=${backendProc?.pid || "?"} timeoutMs=${effectiveTimeoutMs} url=${url}`
  );
  // eslint-disable-next-line no-constant-condition
  while (true) {
    // If the backend process died, fail fast (otherwise we'd wait for the full timeout).
    if (!backendProc) {
      throw new Error(`Backend process exited before becoming ready: ${url}`);
    }
    if (backendProc.exitCode != null) {
      throw new Error(
        `Backend process exited (code=${backendProc.exitCode} signal=${backendProc.signalCode || "null"}): ${url}`
      );
    }

    try {
      const procDuringRequest = backendProc;
      const response = await httpGet(url);
      if (
        isBackendHealthResponse(response) &&
        procDuringRequest &&
        backendProc === procDuringRequest &&
        procDuringRequest.exitCode == null
      ) {
        logMain(
          `[main] backend ready pid=${backendProc?.pid || "?"} elapsedMs=${Date.now() - startedAt} url=${url}`
        );
        return;
      }
    } catch {}

    const now = Date.now();
    const elapsedMs = now - startedAt;
    if (now - lastProgressLogAt >= 15_000) {
      lastProgressLogAt = now;
      logMain(
        `[main] backend still starting pid=${backendProc?.pid || "?"} elapsedMs=${elapsedMs} timeoutMs=${effectiveTimeoutMs} url=${url}`
      );
    }

    if (elapsedMs > effectiveTimeoutMs) {
      throw new Error(
        `Backend did not become ready in ${effectiveTimeoutMs}ms (pid=${backendProc?.pid || "?"}, process was still running at timeout): ${url}`
      );
    }

    await new Promise((r) => setTimeout(r, 300));
  }
}

function debugEnabled() {
  // Enable debug helpers in dev by default; in packaged builds require explicit opt-in.
  if (!app.isPackaged) return true;
  if (process.env.WECHAT_DESKTOP_DEBUG === "1") return true;
  return process.argv.includes("--debug") || process.argv.includes("--devtools");
}

function registerDebugShortcuts() {
  const toggleDevTools = () => {
    if (appLock?.isLocked() || screenLocked) return;
    const win = BrowserWindow.getFocusedWindow() || BrowserWindow.getAllWindows()[0];
    if (!win) return;

    if (win.webContents.isDevToolsOpened()) win.webContents.closeDevTools();
    else win.webContents.openDevTools({ mode: "detach" });
  };

  // When we remove the app menu, Electron no longer provides the default DevTools accelerators.
  const devToolsShortcutOk = globalShortcut.register("CommandOrControl+Shift+I", toggleDevTools);
  const f12ShortcutOk = globalShortcut.register("F12", toggleDevTools);
  logMain(`[main] shortcut registration devTools=${devToolsShortcutOk} f12=${f12ShortcutOk}`);
}

function getRendererConsoleLogPath() {
  try {
    const dir = app.getPath("userData");
    fs.mkdirSync(dir, { recursive: true });
    return path.join(dir, "renderer-console.log");
  } catch {
    return null;
  }
}

function getRendererDebugLogPath() {
  try {
    const dir = app.getPath("userData");
    fs.mkdirSync(dir, { recursive: true });
    return path.join(dir, "renderer-debug.log");
  } catch {
    return null;
  }
}

function appendRendererDebugLog(line) {
  const logPath = getRendererDebugLogPath();
  if (!logPath) return;
  try {
    fs.appendFileSync(logPath, line, { encoding: "utf8" });
  } catch {}
}

function stringifyDebugDetails(details) {
  if (details == null) return "";
  if (typeof details === "string") return details;
  try {
    return JSON.stringify(details);
  } catch (err) {
    return `[unserializable:${err?.message || err}]`;
  }
}

function setupRendererConsoleLogging(win) {
  if (!debugEnabled()) return;

  const logPath = getRendererConsoleLogPath();
  if (!logPath) return;

  const append = (line) => {
    try {
      fs.appendFileSync(logPath, line, { encoding: "utf8" });
    } catch {}
  };

  append(`[${new Date().toISOString()}] [main] renderer console -> ${logPath}\n`);

  win.webContents.on("console-message", (_event, level, message, line, sourceId) => {
    append(
      `[${new Date().toISOString()}] [renderer] level=${level} ${message} (${sourceId}:${line})\n`
    );
  });
}

function setupRendererLifecycleLogging(win) {
  if (!debugEnabled()) return;

  const logRendererLifecycle = (message) => {
    logMain(`[renderer] ${message}`);
  };
  win.on('show', () => logRendererLifecycle('window-show'));
  win.on('hide', () => logRendererLifecycle('window-hide'));

  logRendererLifecycle(`window-created id=${win.id}`);

  win.webContents.on("did-start-loading", () => {
    logRendererLifecycle("did-start-loading");
  });

  win.webContents.on("dom-ready", () => {
    logRendererLifecycle(`dom-ready url=${win.webContents.getURL()}`);
  });

  win.webContents.on("did-stop-loading", () => {
    logRendererLifecycle("did-stop-loading");
  });

  win.webContents.on("did-finish-load", () => {
    logRendererLifecycle(`did-finish-load url=${win.webContents.getURL()}`);
  });

  win.webContents.on("did-fail-load", (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    logRendererLifecycle(
      `did-fail-load code=${errorCode} mainFrame=${!!isMainFrame} url=${validatedURL} error=${errorDescription}`
    );
  });

  win.webContents.on("did-navigate", (_event, url, httpResponseCode, httpStatusText) => {
    logRendererLifecycle(
      `did-navigate url=${url} code=${httpResponseCode || 0} status=${httpStatusText || ""}`
    );
  });

  win.webContents.on("did-navigate-in-page", (_event, url, isMainFrame) => {
    logRendererLifecycle(`did-navigate-in-page mainFrame=${!!isMainFrame} url=${url}`);
  });

  win.webContents.on("render-process-gone", (_event, details) => {
    logRendererLifecycle(
      `render-process-gone reason=${details?.reason || ""} exitCode=${details?.exitCode ?? ""}`
    );
  });

  win.on("unresponsive", () => {
    logRendererLifecycle("window-unresponsive");
  });

  win.on("responsive", () => {
    logRendererLifecycle("window-responsive");
  });
}

function setupChildWindowBranding(win, windowIcon) {
  if (typeof applyDevTaskbarIdentity === "function") {
    applyDevTaskbarIdentity(win, windowIcon, { app });
  }
  const deferShowForDevTaskbarIdentity =
    typeof applyDevTaskbarIdentity === "function" &&
    typeof process !== "undefined" &&
    process.platform === "win32" &&
    Boolean(app && !app.isPackaged);
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (appLock?.isLocked()) return { action: "deny" };
    const overrideBrowserWindowOptions = {
      icon: windowIcon,
      title: new URL(url).hostname === "mp.weixin.qq.com" ? "" : "xwechat",
    };
    if (deferShowForDevTaskbarIdentity) {
      overrideBrowserWindowOptions.show = false;
    }
    return {
      action: "allow",
      overrideBrowserWindowOptions,
    };
  });
  win.webContents.on("did-create-window", (child, { url }) => {
    if (appLock?.isLocked()) {
      child.destroy();
      return;
    }
    auxiliaryWindows.add(child);
    child.once("closed", () => auxiliaryWindows.delete(child));
    if (new URL(url).hostname === "mp.weixin.qq.com") {
      child.setTitle("");
      child.on("page-title-updated", (event) => event.preventDefault());
    }
    setupChildWindowBranding(child, windowIcon);
    if (
      deferShowForDevTaskbarIdentity &&
      typeof child.show === "function" &&
      !(typeof child.isDestroyed === "function" && child.isDestroyed())
    ) {
      child.show();
    }
  });
}

function createMainWindow() {
  const windowIcon =
    (typeof getTrayIconPath === "function" ? getTrayIconPath() : null) ||
    path.join(__dirname, "icon.ico");
  const initialTheme =
    typeof windowManager !== "undefined" && typeof windowManager?.getTheme === "function"
      ? windowManager.getTheme()
      : (typeof currentWindowTheme === "string" ? currentWindowTheme : "light");
  const baseSurface =
    typeof getCurrentWindowBaseSurface === "function" ? getCurrentWindowBaseSurface() : "clear";
  const supported =
    typeof isWin11MicaSupported === "function" ? isWin11MicaSupported() : false;
  const backgroundColor =
    typeof getWindowSurfaceBackgroundColor === "function"
      ? getWindowSurfaceBackgroundColor({ baseSurface, theme: initialTheme, supported })
      : "#ebf3f0";
  const win = new BrowserWindow({
    icon: windowIcon,
    title: "xwechat",
    show: false,
    width: 1200,
    height: 800,
    minWidth: 980,
    minHeight: 700,
    titleBarStyle: "hidden",
    titleBarOverlay: getTitleBarOverlayOptions(initialTheme),
    backgroundColor,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      // Allow DevTools to be opened in packaged builds (F12 / Ctrl+Shift+I).
      // We still only auto-open it when debugEnabled() returns true.
      devTools: true,
    },
  });
  if (typeof applyWindowMaterial === "function") {
    applyWindowMaterial(win, { baseSurface, theme: initialTheme, isMediaPreview: false, supported });
  }

  // 原生子窗口及其后代统一项目图标；公众号文章保持空标题。
  setupChildWindowBranding(win, windowIcon);

  win.on("close", (event) => {
    windowManager.handleMainWindowClose(event, win, {
      isQuitting,
      onShowBalloon: () => trayManager.displayBalloon("xwechat", "已最小化到托盘，可从托盘图标再次打开。"),
    });
  });
  for (const event of ["show", "hide", "minimize", "restore"]) {
    win.on(event, () => trayManager.refresh());
  }

  win.on("closed", () => {
    if (mainWindow === win) {
      mainWindow = null;
      mainWindowLoaded = false;
    }
  });

  const resetNotificationContext = () => {
    privacyModeEnabled = true;
    let cleanupError = null;
    try {
      windowManager?.cancelPendingOpens?.();
    } catch (error) {
      cleanupError = error;
      if (typeof logMain === "function") logMain(`[main] failed to cancel pending windows on context reset: ${error?.message || error}`);
    }
    try {
      windowManager?.clearForwardViewerWindows?.("context-reset");
    } catch (error) {
      cleanupError = cleanupError || error;
      if (typeof logMain === "function") logMain(`[main] failed to clear forward viewer windows on context reset: ${error?.message || error}`);
    }
    if (typeof pendingMediaPreviewLocate !== "undefined") pendingMediaPreviewLocate = null;
    try {
      windowManager?.clearMediaPreviewWindow?.("context-reset");
    } catch (error) {
      cleanupError = cleanupError || error;
      if (typeof logMain === "function") logMain(`[main] failed to clear media preview window on context reset: ${error?.message || error}`);
    }
    chatNotifications.setActiveAccount("");
    if (cleanupError && !isQuitting) {
      dialog.showErrorBox("xwechat", `清理独立窗口失败：${cleanupError?.message || cleanupError}`);
    }
  };
  win.webContents.on("did-start-navigation", ({ isMainFrame, isSameDocument }) => {
    if (isMainFrame && !isSameDocument) resetNotificationContext();
  });
  win.webContents.on("render-process-gone", resetNotificationContext);

  setupRendererConsoleLogging(win);
  setupRendererLifecycleLogging(win);

  return win;
}

async function loadWithRetry(win, url) {
  const startedAt = Date.now();
  let attempt = 0;
  // eslint-disable-next-line no-constant-condition
  while (true) {
    attempt += 1;
    logMain(`[main] loadWithRetry attempt=${attempt} url=${url}`);
    try {
      const remaining = Math.max(1, 60_000 - (Date.now() - startedAt));
      await loadWithRedirect(win, url, Math.min(5000, remaining), remaining);
      logMain(`[main] loadWithRetry success attempt=${attempt} elapsedMs=${Date.now() - startedAt} url=${url}`);
      return;
    } catch (err) {
      logMain(
        `[main] loadWithRetry failure attempt=${attempt} elapsedMs=${Date.now() - startedAt} url=${url} error=${err?.message || err}`
      );
      if (Date.now() - startedAt >= 60_000) throw new Error(`Failed to load URL in time: ${url}`);
      await new Promise((r) => setTimeout(r, 500));
    }
  }
}

// ---------------------------------------------------------------------------
// 年度总结出图 / 批量打包
// ---------------------------------------------------------------------------

// 文件名安全化：既挡路径穿越（/ \ ..），也挡 Windows 不允许的字符。
function sanitizeCaptureName(value, fallback = "wrapped") {
  const safe = String(value || "")
    .replace(/[\\/:*?"<>|\x00-\x1f]/g, "_")
    .replace(/^\.+/, "_")
    .slice(0, 80);
  return safe || fallback;
}

// 截取核心。走 CDP Page.captureScreenshot 而不是 webContents.capturePage：
//  - capturePage 的输出像素 = CSS 尺寸 × 显示器缩放比，2K/4K/Retina 上各出各的尺寸，不可控；
//  - CDP 的 clip.scale 是真·按目标倍率重新栅格化，文字/描边/backdrop-filter 的模糊半径
//    全部按新倍率重画，能稳定出 1080×1920 这类平台规格。
// 两者都走真实合成器，所以 WebGL / backdrop-filter / CSS 3D 全部保真 ——
// 这正是不选任何 DOM 序列化截图库（html2canvas / html-to-image 一类）的原因：
// 本 deck 同时用了 three.js、backdrop-filter、preserve-3d，没有一个序列化方案能同时抓全。
// 单页导出（app:captureRegion）与批量导出（app:wrappedBatchCapture）共用这一份，
// 两条路的出图规格必须完全一致，别再复制一份出来。
async function captureRegionToPngBuffer(wc, options = {}) {
  const width = Math.max(1, Math.round(Number(options?.width) || 0));
  const height = Math.max(1, Math.round(Number(options?.height) || 0));
  const x = Math.max(0, Math.round(Number(options?.x) || 0));
  const y = Math.max(0, Math.round(Number(options?.y) || 0));
  const scale = Math.min(6, Math.max(0.1, Number(options?.scale) || 1));
  if (width < 2 || height < 2) throw new Error("截取区域无效");

  let attached = false;
  try {
    if (!wc.debugger.isAttached()) {
      wc.debugger.attach("1.3");
      attached = true;
    }
    const { data } = await wc.debugger.sendCommand("Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: false,
      clip: { x, y, width, height, scale },
    });
    if (!data) throw new Error("截图为空");

    let buffer = Buffer.from(data, "base64");
    const rawWidth = Math.round(width * scale);
    const rawHeight = Math.round(height * scale);
    let outWidth = rawWidth;
    let outHeight = rawHeight;

    // CDP 的 clip×scale×dpr 会各自取整，出图常差 1px（实测 1080x1919）。
    // 平台规格是硬要求（小红书/朋友圈按比例裁），这里收口到精确目标尺寸。
    const targetW = Math.round(Number(options?.outWidth) || 0);
    const targetH = Math.round(Number(options?.outHeight) || 0);
    if (targetW > 1 && targetH > 1) {
      let img = nativeImage.createFromBuffer(buffer);
      const cur = img.getSize();
      if (cur.width !== targetW || cur.height !== targetH) {
        img = img.resize({ width: targetW, height: targetH, quality: "best" });
        buffer = img.toPNG();
      }
      outWidth = targetW;
      outHeight = targetH;
    }
    return { buffer, width: outWidth, height: outHeight, rawWidth, rawHeight };
  } finally {
    if (attached) wc.debugger.detach();
  }
}

// --- 零依赖 ZIP（store 模式，压缩方法 0）--------------------------------------
// PNG 内部已经是 deflate，再压一遍几乎不省体积，所以直接 store：
// 少一个依赖（desktop/package.json 的运行依赖仅保留 ffmpeg-static），
// 产物依然是标准合法 zip。文件都是几 MB 级别，不需要 zip64。
// zip 用的是 MS-DOS 时间格式：秒只有 5 位（2 秒精度），年份从 1980 起算。
function toDosDateTime(date) {
  const year = date.getFullYear();
  const dosYear = Math.min(127, Math.max(0, year - 1980));
  return {
    time:
      ((date.getHours() & 0x1f) << 11) |
      ((date.getMinutes() & 0x3f) << 5) |
      ((date.getSeconds() >> 1) & 0x1f),
    date: ((dosYear & 0x7f) << 9) | (((date.getMonth() + 1) & 0x0f) << 5) | (date.getDate() & 0x1f),
  };
}

// entries: [{ name, data: Buffer }]，name 按 UTF-8 写入并置通用标志位 bit 11，
// 否则中文名在 Windows 自带解压里会按 CP936 解读成乱码。
function buildStoreZipBuffer(entries, when = new Date()) {
  const stamp = toDosDateTime(when);
  const localParts = [];
  const centralParts = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBuf = Buffer.from(String(entry?.name || ""), "utf8");
    const data = Buffer.isBuffer(entry?.data) ? entry.data : Buffer.from(entry?.data || "");
    if (!nameBuf.length) throw new Error("zip 条目缺少文件名");
    const crc = crc32(data);

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0); // local file header signature
    local.writeUInt16LE(20, 4); // version needed to extract (2.0)
    local.writeUInt16LE(0x0800, 6); // general purpose flag: bit 11 = 文件名是 UTF-8
    local.writeUInt16LE(0, 8); // compression method: 0 = stored
    local.writeUInt16LE(stamp.time, 10);
    local.writeUInt16LE(stamp.date, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(data.length, 18); // compressed size
    local.writeUInt32LE(data.length, 22); // uncompressed size
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28); // extra field length
    localParts.push(local, nameBuf, data);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0); // central directory header signature
    // version made by 的高字节是「宿主系统」。这里必须是 3（Unix）不能是 0（MS-DOS）：
    // Info-ZIP（macOS 自带 unzip）看到 MS-DOS 宿主就会拿 CP437 去翻译文件名，
    // 哪怕 bit 11 已经声明是 UTF-8 也照翻，中文名当场变乱码、解压直接 Illegal byte sequence。
    central.writeUInt16LE(0x0314, 4); // version made by: 3 = Unix, 0x14 = 2.0
    central.writeUInt16LE(20, 6); // version needed to extract
    central.writeUInt16LE(0x0800, 8);
    central.writeUInt16LE(0, 10);
    central.writeUInt16LE(stamp.time, 12);
    central.writeUInt16LE(stamp.date, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt16LE(0, 30); // extra field length
    central.writeUInt16LE(0, 32); // file comment length
    central.writeUInt16LE(0, 34); // disk number start
    central.writeUInt16LE(0, 36); // internal file attributes
    // 宿主是 Unix，外部属性的高 16 位就是 st_mode：0o100644 普通文件
    central.writeUInt32LE(0x81a40000, 38); // external file attributes
    central.writeUInt32LE(offset, 42); // relative offset of local header
    centralParts.push(central, nameBuf);

    offset += local.length + nameBuf.length + data.length;
    if (offset > 0xffffffff) throw new Error("压缩包超过 4GB，暂不支持");
  }

  const centralBuf = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0); // end of central directory signature
  eocd.writeUInt16LE(0, 4); // number of this disk
  eocd.writeUInt16LE(0, 6); // disk where central directory starts
  eocd.writeUInt16LE(entries.length, 8); // entries on this disk
  eocd.writeUInt16LE(entries.length, 10); // total entries
  eocd.writeUInt32LE(centralBuf.length, 12);
  eocd.writeUInt32LE(offset, 16); // offset of central directory
  eocd.writeUInt16LE(0, 20); // comment length
  return Buffer.concat([...localParts, centralBuf, eocd]);
}

// --- 批次登记簿 --------------------------------------------------------------
// batchId → 临时目录。只认自己发出去的 id（Map 查不到就拒），
// 所以渲染进程递什么字符串过来都碰不到 batch 目录以外的路径。
async function verifyWrappedSelection({ account, exclusionVersion }) {
  if (typeof account !== "string" || !account.trim() || typeof exclusionVersion !== "string" || !/^[a-f0-9]{64}$/.test(exclusionVersion)) {
    throw new Error("年度报告缺少有效账号或排除名单版本");
  }
  const url = new URL(`http://127.0.0.1:${getBackendPort()}/api/wrapped/annual/exclusions`);
  url.searchParams.set("account", account);
  const response = await fetch(url, { redirect: "error", signal: AbortSignal.timeout(3000) });
  if (!response.ok) throw new Error(`核对年度报告排除名单失败（HTTP ${response.status}）`);
  const current = await response.json();
  if (current.account !== account || current.exclusionVersion !== exclusionVersion) {
    throw new Error("年度报告排除名单已变更，已停止保存，请重新统计");
  }
}

const wrappedExportBatches = new Map();
const WRAPPED_BATCH_MAX_LIVE = 4;
const WRAPPED_BATCH_TTL_MS = 30 * 60 * 1000;

function disposeWrappedBatch(batchId) {
  const batch = wrappedExportBatches.get(batchId);
  if (!batch) return false;
  wrappedExportBatches.delete(batchId);
  try {
    fs.rmSync(batch.dir, { recursive: true, force: true });
  } catch (err) {
    logMain(`[main] wrappedBatch cleanup failed ${batch.dir}: ${err?.message || err}`);
  }
  return true;
}

async function removeWrappedBatchDirAsync(dir) {
  if (!dir) return;
  try {
    await fs.promises.rm(dir, { recursive: true, force: true });
  } catch (err) {
    logMain(`[main] wrappedBatch cleanup failed ${dir}: ${err?.message || err}`);
  }
}

async function disposeWrappedBatchAsync(batchId) {
  const batch = wrappedExportBatches.get(batchId);
  if (!batch) return false;
  wrappedExportBatches.delete(batchId);
  await removeWrappedBatchDirAsync(batch.dir);
  return true;
}

async function sweepStaleWrappedBatchesAsync() {
  const now = Date.now();
  for (const [batchId, batch] of [...wrappedExportBatches]) {
    if (now - batch.createdAt > WRAPPED_BATCH_TTL_MS) {
      logMain(`[main] wrappedBatch expired ${batchId}`);
      await disposeWrappedBatchAsync(batchId);
    }
  }
}

function disposeAllWrappedBatches() {
  for (const batchId of [...wrappedExportBatches.keys()]) disposeWrappedBatch(batchId);
}

function getWrappedBatch(rawId) {
  const batchId = String(rawId || "");
  if (!/^wb_[0-9a-z]+_[0-9a-f]{12}$/.test(batchId)) return null;
  return wrappedExportBatches.get(batchId) || null;
}

function isTrustedDesktopFrame(event, win) {
  const contents = win?.webContents;
  const frame = event.senderFrame;
  return Boolean(contents && event.sender === contents && frame && frame === contents.mainFrame && URL.canParse(frame.url) &&
    new URL(frame.url).origin === new URL(getDesktopUiUrl()).origin);
}

function requireChatToolWindow(event) {
  if (screenLocked || appLock?.isLocked()) throw new Error("聊天工具只允许已解锁的桌面聊天窗口调用");
  if (isTrustedDesktopFrame(event, mainWindow)) return mainWindow;
  const popout = trustedSessionWindow(event);
  if (!popout) throw new Error("聊天工具只允许已解锁的桌面聊天窗口调用");
  return popout;
}

function trustedSessionWindow(event) {
  const win = windowManager.getPopoutWindows().find(candidate => isTrustedDesktopFrame(event, candidate));
  if (!win) return;
  const match = /^\/chat\/([^/]+)$/.exec(new URL(event.senderFrame.url).pathname);
  if (!match) return;
  // Nuxt dev rewrites %40 to @. Compare the single decoded route param with the main-process pin.
  try {
    return decodeURIComponent(match[1]) === win.__sessionUsername ? win : undefined;
  } catch (error) {
    if (error instanceof URIError) return;
    throw error;
  }
}

function trustedForwardWindow(event) {
  const win = windowManager?.getForwardViewerWindows?.().find(candidate => isTrustedDesktopFrame(event, candidate));
  if (!win) return;
  const parsed = new URL(event.senderFrame.url);
  return parsed.pathname === "/forward-viewer" ? win : undefined;
}

function trustedMediaPreviewWindow(event) {
  const win = windowManager?.getMediaPreviewWindow?.();
  if (!win || !isTrustedDesktopFrame(event, win)) return;
  const parsed = new URL(event.senderFrame.url);
  return parsed.pathname === "/media-preview" ? win : undefined;
}

function requireMediaActionWindow(event) {
  if (screenLocked || appLock?.isLocked()) throw new Error("聊天工具只允许已解锁的桌面聊天窗口调用");
  if (isTrustedDesktopFrame(event, mainWindow)) return mainWindow;
  const popout = trustedSessionWindow(event);
  if (popout) return popout;
  const mediaWin = trustedMediaPreviewWindow(event);
  if (mediaWin) return mediaWin;
  throw new Error("聊天工具只允许已解锁的桌面聊天窗口调用");
}

async function getBackendDiagnostics() {
  const response = await fetch(`http://127.0.0.1:${getBackendPort()}/api/system/desktop-diagnostics`, {
    redirect: "error", signal: AbortSignal.timeout(3000), headers: { Accept: "application/json" },
  });
  if (!response.ok) throw new Error(`后端诊断接口返回 HTTP ${response.status}`);
  return response.json();
}

function registerDiagnosticsIpc() {
  const allowed = event => isTrustedDesktopFrame(event, mainWindow) && !screenLocked && !appLock?.isLocked();
  const requireAccess = event => {
    if (!allowed(event)) throw new Error("诊断工具只允许已解锁的桌面主窗口调用");
  };
  const handle = (channel, fn) => ipcMain.handle(channel, (event, value) => {
    requireAccess(event);
    return fn(event, value);
  });
  async function save(event, extension, collect) {
    const { canceled, filePath } = await dialog.showSaveDialog(mainWindow, {
      title: extension === "zip" ? "保存脱敏诊断包" : "保存性能采样报告",
      defaultPath: `xwechat-${extension === "zip" ? "diagnostics" : "performance"}-${new Date().toISOString().slice(0, 10)}.${extension}`,
      filters: [{ name: extension.toUpperCase(), extensions: [extension] }],
    });
    if (canceled) return { canceled: true };
    if (!filePath || !path.isAbsolute(filePath)) throw new Error("诊断文件保存路径无效");
    requireAccess(event);
    const { data, ...metadata } = await collect();
    requireAccess(event);
    writeFileAtomic(filePath, data);
    return { ok: true, path: filePath, bytes: data.length, ...metadata };
  }
  handle("perf:getStatus", () => perfSampler.getStatus());
  handle("perf:setEnabled", (_event, enabled) => {
    if (typeof enabled !== "boolean") throw new TypeError("性能采样开关必须为布尔值");
    const persist = () => persistDesktopSettings({ ...desktopSettings, perfSamplerEnabled: enabled });
    if (enabled) perfSampler.start(persist);
    else { persist(); perfSampler.stop(); }
    mainWindow.webContents.send("desktop:settingsChanged", { perfSamplerEnabled: enabled });
    return perfSampler.getStatus();
  });
  ipcMain.on("perf:recordLongFrame", (event, durationMs) => {
    if (allowed(event)) perfSampler.recordLongFrame(durationMs, new URL(event.senderFrame.url).pathname);
  });
  handle("diagnostics:export", event => save(event, "zip", async () => {
    const backend = await collectBackendDiagnostics(getBackendDiagnostics);
    const { entries, ...metadata } = createDiagnosticEntries({
      appVersion: app.getVersion(), isPackaged: app.isPackaged, settings: desktopSettings,
      eventCounts: aiDiagnostics.getEventCounts(), backend,
    });
    return { ...metadata, data: buildStoreZipBuffer(entries) };
  }));
  handle("perf:exportReport", event => save(event, "json", async () => {
    const report = await perfSampler.buildReport();
    return { data: Buffer.from(JSON.stringify(report, null, 2), "utf8"),
      backendIncluded: report.backendSnapshotTimings.status === "available" };
  }));
}

function registerChatNotificationIpc() {
  function handleNotificationIpc(channel, handle) {
    ipcMain.handle(channel, (event, payload) => {
      if (!isTrustedDesktopFrame(event, mainWindow)) throw new Error("此桌面接口只允许桌面主窗口调用");
      if (screenLocked && (channel === "chat:takeNavigation" || channel === "ai:takeNavigation")) return null;
      if (screenLocked || appLock?.isLocked()) throw new Error("应用已锁定，暂不能使用桌面接口");
      return handle(payload, event);
    });
  }
  const chatIdentifier = value => {
    if (typeof value !== "string" || value.length > 256 || /[\x00-\x1f\x7f/\\]/.test(value)) {
      throw new Error("桌面通知账号或会话标识无效");
    }
    return value.trim();
  };
  function requireNotificationAccount(account) {
    if (backendChange) throw new Error("后端正在切换，请稍后再使用通知设置");
    if (account !== chatNotifications.getActiveAccount()) throw new Error("通知设置的账号已改变，请重新加载");
  }
  handleNotificationIpc("notifications:getSettings", account => {
    requireNotificationAccount(account);
    return notificationSettingsView(desktopSettings, account);
  });
  handleNotificationIpc("notifications:setSettings", ({ account, patch }) => {
    requireNotificationAccount(account);
    const nextSettings = updateNotificationSettings(desktopSettings, account, patch, {
      validateCustomSoundFiles: true,
    });
    persistDesktopSettings(nextSettings);
    if (typeof notificationSoundPlayer !== "undefined") {
      notificationSoundPlayer?.stopIfSilenced?.(nextSettings.notifications);
    }
    chatNotifications.invalidatePresentation();
    trayManager.refresh();
    return notificationSettingsView(desktopSettings, account);
  });
  handleNotificationIpc("notifications:previewKeywords", payload => {
    const { account, username, keywords } = payload;
    requireNotificationAccount(account);
    const trial = updateNotificationSettings(desktopSettings, account, { keywordRules: [{ username, keywords }] });
    return previewKeywordNotification(notificationSettingsForAccount(trial, account), payload, {
      activeAccount: account, isPrivacyMode: privacyModeEnabled,
    });
  });
  handleNotificationIpc("notifications:sendTest", async account => {
    requireNotificationAccount(account);
    const { delivered, nativeAccepted, popupShown } = await chatNotifications.sendTestNotification();
    if (!delivered) throw new Error("未确认测试通知结果");
    return { nativeAccepted, popupShown };
  });
  handleNotificationIpc("notifications:chooseSoundFile", async (_payload, event) => {
    if (backendChange) throw new Error("后端正在切换，请稍后再选择提醒音效");
    return chooseNotificationSoundFile({
      event,
      parentWindow: mainWindow,
      dialog,
      isTrustedSender: senderEvent => isTrustedDesktopFrame(senderEvent, mainWindow),
      isLocked: () => screenLocked || appLock?.isLocked() === true || isQuitting,
      getLockEpoch: () => desktopLockEpoch,
    });
  });
  handleNotificationIpc("notifications:previewSound", async (payload, event) => {
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new TypeError("试听提醒音效参数无效");
    }
    const { account, rule, sound } = payload;
    requireNotificationAccount(account);
    const epoch = desktopLockEpoch;
    const currentSettings = notificationSettingsForAccount(desktopSettings, account);
    const result = await notificationSoundPlayer.previewRuleSound({
      rule,
      sound,
      settings: currentSettings,
    });
    if (!isTrustedDesktopFrame(event, mainWindow) || screenLocked || appLock?.isLocked() || epoch !== desktopLockEpoch) {
      throw new Error("应用已锁定，提醒音效试听已失效");
    }
    return result;
  });
  handleNotificationIpc("app:setPrivacyMode", enabled => {
    if (typeof enabled !== "boolean") throw new TypeError("模糊模式必须为布尔值");
    if (enabled !== privacyModeEnabled) {
      privacyModeEnabled = enabled;
      ++chatMinutesScopeEpoch;
      if (typeof pendingMediaPreviewLocate !== "undefined") pendingMediaPreviewLocate = null;
      chatNotifications.invalidatePresentation();
      windowManager?.setForwardViewerPrivacyMode?.(enabled);
      windowManager?.clearMediaPreviewWindow?.("privacy-changed");
    }
  });
  handleNotificationIpc("chat:setActiveAccount", account => {
    const next = chatIdentifier(account);
    let cleanupError = null;
    if (next !== chatNotifications.getActiveAccount()) {
      ++chatMinutesScopeEpoch;
      if (typeof pendingMediaPreviewLocate !== "undefined") pendingMediaPreviewLocate = null;
      try {
        windowManager?.cancelPendingOpens?.();
      } catch (error) {
        cleanupError = error;
        if (typeof logMain === "function") logMain(`[main] failed to cancel pending windows on account switch: ${error?.message || error}`);
      }
      try {
        windowManager?.clearForwardViewerWindows?.("account-changed");
      } catch (error) {
        cleanupError = cleanupError || error;
        if (typeof logMain === "function") logMain(`[main] failed to clear forward viewer windows on account switch: ${error?.message || error}`);
      }
      try {
        windowManager?.clearMediaPreviewWindow?.("account-changed");
      } catch (error) {
        cleanupError = cleanupError || error;
        if (typeof logMain === "function") logMain(`[main] failed to clear media preview window on account switch: ${error?.message || error}`);
      }
    }
    const result = chatNotifications.setActiveAccount(next);
    if (cleanupError) throw cleanupError;
    return result;
  });
  handleNotificationIpc("chat:setActiveChat", ({ account, username }) => {
    const nextAccount = chatIdentifier(account);
    if (nextAccount !== chatNotifications.getActiveAccount()) return;
    const nextUsername = chatIdentifier(username);
    const current = chatNotifications.getActiveChat();
    if (current.account !== nextAccount || current.username !== nextUsername) ++chatMinutesScopeEpoch;
    chatNotifications.setActiveChat({ account: nextAccount, username: nextUsername });
  });
  handleNotificationIpc("chat:takeNavigation", () => backendChange ? null : chatNotifications.takeTarget());
  handleNotificationIpc("ai:takeNavigation", () => backendChange ? null : (aiNotifications?.takeTarget() ?? null));
  handleNotificationIpc("app:getCloseBehavior", getCloseBehavior);
  handleNotificationIpc("app:setCloseBehavior", value => {
    const closeBehavior = setCloseBehavior(value);
    mainWindow.webContents.send("desktop:settingsChanged", { closeBehavior });
    return closeBehavior;
  });
  handleNotificationIpc("app:getSilentStart", () => desktopSettings.silentStart);
  handleNotificationIpc("app:setSilentStart", silentStart => {
    if (typeof silentStart !== "boolean") throw new TypeError("静默启动必须为布尔值");
    persistDesktopSettings({ ...desktopSettings, silentStart });
    mainWindow.webContents.send("desktop:settingsChanged", { silentStart });
    return silentStart;
  });
  handleNotificationIpc("app:getGlobalHotkey", () => windowManager.getGlobalHotkeyStatus());
  handleNotificationIpc("app:setGlobalHotkey", accelerator => {
    return windowManager.applyGlobalHotkey(accelerator, {
      reservedAccelerators: [...RESERVED_WINDOW_HOTKEYS, appLock.getState().policy.lockHotkey],
    });
  });
  handleNotificationIpc("window:openSessionChatWindow", payload => {
    if (backendChange) throw new Error("后端正在切换，请稍后再打开独立会话窗口");
    const target = validateSessionTarget(payload);
    if (target.account !== chatNotifications.getActiveAccount()) throw new Error("独立窗口账号与当前账号不一致");
    return windowManager.openSessionChatWindow(target);
  });
  ipcMain.handle("window:getSessionContext", event => {
    if (screenLocked || appLock?.isLocked()) throw new Error("应用已锁定，暂不能读取会话");
    const win = trustedSessionWindow(event);
    if (!win) throw new Error("当前窗口没有固定会话");
    return { account: win.__sessionAccount, username: win.__sessionUsername };
  });
  ipcMain.handle("window:openForwardViewerWindow", (event, payload) => {
    if (screenLocked || appLock?.isLocked() || isQuitting) {
      throw new Error("应用已锁定，暂不能打开独立合并转发窗口");
    }
    const isMainCaller = isTrustedDesktopFrame(event, mainWindow);
    const popoutCaller = isMainCaller ? null : trustedSessionWindow(event);
    if (!isMainCaller && !popoutCaller) {
      throw new Error("独立合并转发窗口只允许受信任的桌面聊天窗口打开");
    }
    if (backendChange) throw new Error("后端正在切换，请稍后再打开独立合并转发窗口");
    const sanitized = validateForwardViewerPayload(payload);
    if (popoutCaller) {
      if (sanitized.account !== popoutCaller.__sessionAccount) {
        throw new Error("独立合并转发窗口账号与当前会话窗口不一致");
      }
    } else if (sanitized.account !== chatNotifications.getActiveAccount()) {
      throw new Error("独立合并转发窗口账号与当前账号不一致");
    }
    sanitized.privacyMode = Boolean(sanitized.privacyMode || privacyModeEnabled);
    return windowManager.openForwardViewerWindow(sanitized, { expectedLockEpoch: desktopLockEpoch });
  });
  ipcMain.handle("window:getForwardViewerContext", event => {
    if (screenLocked || appLock?.isLocked() || isQuitting) {
      throw new Error("应用已锁定，暂不能读取合并转发内容");
    }
    const win = trustedForwardWindow(event);
    if (!win) throw new Error("当前窗口无权读取合并转发内容");
    return windowManager.getForwardViewerContext(win);
  });
  ipcMain.handle("window:openMediaPreviewWindow", (event, payload) => {
    if (screenLocked || appLock?.isLocked() || isQuitting) {
      throw new Error("应用已锁定，暂不能打开独立媒体预览窗口");
    }
    const isMainCaller = isTrustedDesktopFrame(event, mainWindow);
    const popoutCaller = isMainCaller ? null : trustedSessionWindow(event);
    if (!isMainCaller && !popoutCaller) {
      throw new Error("独立媒体预览窗口只允许受信任的桌面聊天窗口打开");
    }
    if (backendChange) throw new Error("后端正在切换，请稍后再打开独立媒体预览窗口");
    const allowedLocalOrigins = new Set();
    if (typeof getBackendAccessHost === "function" && typeof getBackendPort === "function" && typeof formatHostForUrl === "function") {
      allowedLocalOrigins.add(`http://${formatHostForUrl(getBackendAccessHost())}:${getBackendPort()}`);
    }
    const uiUrl = getDesktopUiUrl();
    if (URL.canParse(uiUrl)) {
      allowedLocalOrigins.add(new URL(uiUrl).origin);
    }
    const sanitized = validateMediaPreviewPayload(payload, { allowedLocalOrigins });
    if (popoutCaller) {
      if (
        sanitized.account !== popoutCaller.__sessionAccount ||
        sanitized.username !== popoutCaller.__sessionUsername
      ) {
        throw new Error("独立媒体预览窗口账号或会话与当前会话窗口不一致");
      }
    } else if (sanitized.account !== chatNotifications.getActiveAccount()) {
      throw new Error("独立媒体预览窗口账号与当前账号不一致");
    }
    if (privacyModeEnabled || sanitized.privacyMode) {
      throw new Error("隐私模式下暂不能打开独立媒体预览窗口，请先关闭隐私模式");
    }
    return windowManager.openMediaPreviewWindow(sanitized, {
      expectedLockEpoch: desktopLockEpoch,
      allowedLocalOrigins,
    });
  });
  ipcMain.handle("window:getMediaPreviewContext", event => {
    if (screenLocked || appLock?.isLocked() || isQuitting) {
      throw new Error("应用已锁定，暂不能读取媒体预览内容");
    }
    const win = trustedMediaPreviewWindow(event);
    if (!win) throw new Error("当前窗口无权读取媒体预览内容");
    return windowManager.getMediaPreviewContext(win);
  });
  ipcMain.handle("media-preview:locateMessage", async (event, payload) => {
    if (screenLocked || appLock?.isLocked() || isQuitting || backendChange) {
      throw new Error("应用已锁定或后端正在切换，暂不能定位原消息");
    }
    const win = trustedMediaPreviewWindow(event);
    if (!win) throw new Error("仅允许独立媒体预览窗口请求定位原消息");
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new TypeError("定位原消息参数无效");
    }
    const account = chatIdentifier(payload.account);
    const username = chatIdentifier(payload.username);
    const messageId = typeof payload.messageId === "string" ? payload.messageId.trim() : "";
    if (!account || !username || !messageId || messageId.length > 256 || /[\x00-\x1f\x7f]/.test(messageId)) {
      throw new Error("定位原消息缺少有效的账号、会话或消息标识");
    }
    const epoch = desktopLockEpoch;
    if (
      win.__mediaPreviewLockEpoch !== epoch ||
      account !== win.__mediaPreviewAccount ||
      username !== win.__mediaPreviewUsername ||
      account !== chatNotifications.getActiveAccount()
    ) {
      throw new Error("媒体预览窗口账号、会话或锁屏状态已变化，无法定位原消息");
    }
    const target = { account, username, messageId };
    if (typeof pendingMediaPreviewLocate !== "undefined") {
      pendingMediaPreviewLocate = { ...target, epoch };
    }
    const revealedMain = typeof activateMainWindow === "function" ? await activateMainWindow() : mainWindow;
    if (
      !revealedMain ||
      revealedMain.isDestroyed?.() ||
      isQuitting ||
      screenLocked ||
      appLock?.isLocked() ||
      backendChange ||
      epoch !== desktopLockEpoch ||
      account !== chatNotifications.getActiveAccount()
    ) {
      if (typeof pendingMediaPreviewLocate !== "undefined") pendingMediaPreviewLocate = null;
      throw new Error("主窗口状态已变化，定位原消息已取消");
    }
    revealedMain.webContents.send("media-preview:locate-message", target);
    return { ok: true };
  });
  handleNotificationIpc("media-preview:takeLocateMessage", () => {
    if (backendChange || typeof pendingMediaPreviewLocate === "undefined" || !pendingMediaPreviewLocate) {
      return null;
    }
    const current = pendingMediaPreviewLocate;
    pendingMediaPreviewLocate = null;
    if (current.epoch !== desktopLockEpoch || current.account !== chatNotifications.getActiveAccount()) {
      return null;
    }
    return {
      account: current.account,
      username: current.username,
      messageId: current.messageId,
    };
  });
}

function registerWindowIpc() {
  registerChatNotificationIpc();
  registerDiagnosticsIpc();
  const sessionChannels = new Set([
    "window:minimize", "window:close", "window:toggleMaximize", "window:isMaximized",
    "window:setTitleBarTheme", "window:getMaterialStatus",
    "app:isDebugEnabled", "backend:getPort", "dialog:chooseImage", "dialog:chooseFile",
    "chat:importAttachments", "media:copyImage", "media:saveAs", "app:openExternalUrl",
  ]);
  const forwardChannels = new Set([
    "window:minimize", "window:close", "window:toggleMaximize", "window:isMaximized",
    "window:setTitleBarTheme", "window:getMaterialStatus",
    "app:isDebugEnabled", "app:openExternalUrl",
  ]);
  const mediaPreviewChannels = new Set([
    "window:minimize", "window:close", "window:toggleMaximize", "window:isMaximized", "window:setTitleBarTheme",
    "app:isDebugEnabled", "media:copyImage", "media:saveAs",
  ]);
  registerOrdinaryWindowIpc({
    handle: (channel, handler) => ipcMain.handle(channel, (event, ...args) => {
      if (screenLocked || appLock?.isLocked()) throw new Error("应用已锁定，暂不能使用桌面接口");
      if (
        !isTrustedDesktopFrame(event, mainWindow)
        && !(sessionChannels.has(channel) && trustedSessionWindow(event))
        && !(forwardChannels.has(channel) && trustedForwardWindow(event))
        && !(mediaPreviewChannels.has(channel) && trustedMediaPreviewWindow(event))
      ) {
        throw new Error("此接口只允许受信任的桌面窗口调用");
      }
      const epoch = desktopLockEpoch;
      const result = handler(event, ...args);
      return result?.then ? result.then(value => {
        requireCurrentDesktopAccess(epoch);
        return value;
      }) : result;
    }),
    on: (channel, handler) => ipcMain.on(channel, (event, ...args) => {
      if (!screenLocked && !appLock?.isLocked() && isTrustedDesktopFrame(event, mainWindow)) handler(event, ...args);
    }),
  });
}

function requireCurrentDesktopAccess(epoch) {
  if (epoch !== desktopLockEpoch || screenLocked || appLock?.isLocked()) throw new Error("应用已锁定，先前的桌面操作已失效");
}

function chatMinutesAccess(event, account) {
  const lockEpoch = desktopLockEpoch;
  const scopeEpoch = chatMinutesScopeEpoch;
  const outputDir = resolveOutputDir({ ensureExists: false });
  const authorizeCommit = () => {
    requireCurrentDesktopAccess(lockEpoch);
    if (!isTrustedDesktopFrame(event, mainWindow) || screenLocked || isQuitting || scopeEpoch !== chatMinutesScopeEpoch ||
        !account || account !== chatNotifications.getActiveAccount()) {
      throw new Error("聊天纪要操作已失效，请在当前账号重新发起。");
    }
    if (privacyModeEnabled) throw new Error("隐私模式下暂不能生成或打开聊天纪要。");
    if (!outputDir || outputDirChangeInProgress || loadDesktopSettings().pendingOutputDir !== null ||
        resolveOutputDir({ ensureExists: false }) !== outputDir) {
      throw new Error("输出目录已变更或正在迁移，请重新发起聊天纪要操作。");
    }
  };
  authorizeCommit();
  return { outputDir, authorizeCommit };
}

async function renderPendingChatMinutesPdf(event, { account, id, document }) {
  const { outputDir, authorizeCommit } = chatMinutesAccess(event, account);
  if (pendingChatMinutesPdfs.has(id)) throw new Error("该聊天纪要正在生成 PDF。");
  const pending = { account, frame: event.senderFrame, cancelled: false, committed: false };
  pendingChatMinutesPdfs.set(id, pending);
  try {
    return await renderMinutesPdf({
      BrowserWindow, outputDir, account, id, document,
      authorizeCommit: () => {
        if (pending.cancelled) throw new Error("聊天纪要 PDF 已取消。");
        authorizeCommit();
      },
      onPublished: () => { pending.committed = true; },
    });
  } finally {
    pendingChatMinutesPdfs.delete(id);
  }
}

function cancelPendingChatMinutesPdf(event, { account, id }) {
  const pending = pendingChatMinutesPdfs.get(id);
  if (!pending || pending.account !== account || pending.frame !== event.senderFrame ||
      pending.cancelled || pending.committed) return false;
  pending.cancelled = true;
  return true;
}

async function exportPendingReportPdf(event, payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("PDF 导出参数无效。");
  }
  const { account, filename, document } = payload;
  if (typeof account !== "string" || !account || account.trim() !== account || account.length > 255) {
    throw new Error("导出 PDF 缺少有效账号标识。");
  }
  if (reportPdfExportInProgress) {
    throw new Error("正在导出 PDF，请先完成当前导出。");
  }
  const lockEpoch = desktopLockEpoch;
  const scopeEpoch = chatMinutesScopeEpoch;
  const authorizeCommit = () => {
    requireCurrentDesktopAccess(lockEpoch);
    if (!isTrustedDesktopFrame(event, mainWindow) || screenLocked || isQuitting) {
      throw new Error("PDF 导出已失效，请在主窗口重新发起。");
    }
    if (scopeEpoch !== chatMinutesScopeEpoch) {
      throw new Error("账号或隐私状态已变更，PDF 导出已取消。");
    }
    if (privacyModeEnabled) {
      throw new Error("隐私模式下暂不能导出 PDF，请先关闭隐私模式。");
    }
    if (outputDirChangeInProgress || loadDesktopSettings().pendingOutputDir !== null) {
      throw new Error("数据目录正在迁移，请稍后再导出 PDF。");
    }
  };
  authorizeCommit();
  reportPdfExportInProgress = true;
  try {
    return await exportReportPdf({
      BrowserWindow,
      dialog,
      parentWindow: mainWindow,
      filename,
      document,
      authorizeCommit,
    });
  } finally {
    reportPdfExportInProgress = false;
  }
}

function registerOrdinaryWindowIpc(ipcMain) {
  ipcMain.handle("chat:renderMinutesPdf", renderPendingChatMinutesPdf);
  ipcMain.handle("chat:cancelMinutesPdf", cancelPendingChatMinutesPdf);
  ipcMain.handle("chat:openMinutes", (event, { account, id, format }) =>
    openMinutesArtifact({ shell, account, id, format, ...chatMinutesAccess(event, account) }));
  ipcMain.handle("library:exportReportPdf", (event, payload) => exportPendingReportPdf(event, payload));
  const requireDesktopStorageCache = () => {
    if (!desktopStorageCache) throw new Error("桌面界面缓存服务尚未就绪");
    return desktopStorageCache;
  };
  ipcMain.handle("storage:getDesktopCacheStats", (event) =>
    requireDesktopStorageCache().getDesktopCacheStats(event));
  ipcMain.handle("storage:clearDesktopCache", (event, options) =>
    requireDesktopStorageCache().clearDesktopCache(event, options));
  ipcMain.handle("storage:cancelDesktopCacheCleanup", (event, options) =>
    requireDesktopStorageCache().cancelDesktopCacheCleanup(event, options));
  ipcMain.handle("app:getPowerSaveStatus", async () => {
    if (typeof powerSaveGuard === "undefined" || !powerSaveGuard) {
      throw new Error("防休眠守护服务尚未就绪");
    }
    return await powerSaveGuard.refreshNow();
  });
  ipcMain.handle("app:setPreventSleepDuringActiveTasks", async (_event, enabled) => {
    if (typeof enabled !== "boolean") throw new TypeError("防休眠守护开关必须为布尔值");
    if (typeof powerSaveGuard === "undefined" || !powerSaveGuard) {
      throw new Error("防休眠守护服务尚未就绪");
    }
    persistDesktopSettings({ ...loadDesktopSettings(), preventSleepDuringActiveTasks: enabled });
    mainWindow?.webContents?.send("desktop:settingsChanged", { preventSleepDuringActiveTasks: enabled });
    return await powerSaveGuard.onEnabledChanged(enabled);
  });
  ipcMain.handle("app:openAppLockSettings", (event, ...args) => {
    if (args.length || !isTrustedDesktopFrame(event, mainWindow)) throw new Error("此接口只允许主窗口打开应用锁设置");
    return appLockSettingsWindow.open(desktopLockEpoch);
  });
  ipcMain.handle('ai:diagnosticFallback', (event, entries) => {
    if (event.sender !== mainWindow?.webContents) return false;
    return require('./ai-diagnostics.cjs').writeFallback(entries, logMain);
  });
  const getWin = (event) => BrowserWindow.fromWebContents(event.sender);

  ipcMain.handle("window:minimize", (event) => {
    const win = getWin(event);
    win?.minimize();
  });

  ipcMain.handle("window:toggleMaximize", (event) => {
    const win = getWin(event);
    if (!win) return;
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
  });

  ipcMain.handle("window:close", (event) => {
    const win = getWin(event);
    win?.close();
  });

  ipcMain.handle("window:isMaximized", (event) => {
    const win = getWin(event);
    return !!win?.isMaximized();
  });

  ipcMain.handle("window:setTitleBarTheme", (event, theme) => {
    const win = getWin(event);
    const normalizedTheme = normalizeTitleBarTheme(theme);
    const isMainCaller = isTrustedDesktopFrame(event, mainWindow);
    const isMediaPreviewCaller = Boolean(
      typeof windowManager !== "undefined" &&
      win &&
      win === windowManager?.getMediaPreviewWindow?.()
    );

    if (isMediaPreviewCaller) {
      return setWindowTitleBarTheme(win, normalizedTheme);
    }

    const baseSurface = getCurrentWindowBaseSurface();
    if (isMainCaller) {
      currentWindowTheme = normalizedTheme;
      if (typeof nativeTheme !== "undefined" && nativeTheme) {
        nativeTheme.themeSource = normalizedTheme;
      }
      if (typeof windowManager !== "undefined" && typeof windowManager?.setTheme === "function") {
        windowManager.setTheme(normalizedTheme);
      }
    }

    const applied = setWindowTitleBarTheme(win, normalizedTheme);
    if (win && !win.isDestroyed?.()) {
      applyWindowMaterial(win, {
        baseSurface,
        theme: normalizedTheme,
        isMediaPreview: false,
      });
    }
    return applied;
  });

  ipcMain.handle("window:getMaterialStatus", () => {
    const supported = isWin11MicaSupported();
    const baseSurface = getCurrentWindowBaseSurface();
    const platform = typeof process !== "undefined" ? String(process.platform || "") : "";
    return {
      supported,
      platform,
      mode: supported && baseSurface === "clear" ? "mica" : "none",
      baseSurface,
    };
  });

  ipcMain.handle("window:setBaseSurface", (event, rawSurface) => {
    if (!isTrustedDesktopFrame(event, mainWindow)) {
      throw new Error("窗口材质设置仅允许桌面主窗口修改");
    }
    if (rawSurface === undefined) {
      throw new TypeError("窗口底层材质必须为字符串（clear / solid）");
    }
    const surface = assertValidWindowBaseSurface(rawSurface);
    const currentSettings = loadDesktopSettings();
    persistDesktopSettings({ ...currentSettings, windowBaseSurface: surface });
    const supported = isWin11MicaSupported();
    const theme =
      typeof windowManager !== "undefined" && typeof windowManager?.getTheme === "function"
        ? windowManager.getTheme()
        : normalizeTitleBarTheme(typeof currentWindowTheme === "string" ? currentWindowTheme : "light");
    if (mainWindow && !mainWindow.isDestroyed?.()) {
      applyWindowMaterial(mainWindow, { baseSurface: surface, theme, isMediaPreview: false, supported });
    }
    if (typeof windowManager !== "undefined" && typeof windowManager?.setBaseSurface === "function") {
      windowManager.setBaseSurface(surface);
    }
    if (typeof windowManager !== "undefined" && typeof windowManager?.broadcastToAllWindows === "function") {
      windowManager.broadcastToAllWindows("desktop:settingsChanged", { windowBaseSurface: surface });
    } else if (mainWindow && !mainWindow.isDestroyed?.()) {
      mainWindow.webContents?.send?.("desktop:settingsChanged", { windowBaseSurface: surface });
    }
    return {
      ok: true,
      appliedMaterial: supported && surface === "clear" ? "mica" : "none",
      supported,
    };
  });

  ipcMain.handle("app:getAutoLaunch", () => {
    const settings = app.getLoginItemSettings();
    return !!(settings.openAtLogin || settings.executableWillLaunchAtLogin);
  });

  ipcMain.handle("app:setAutoLaunch", (_event, enabled) => {
    app.setLoginItemSettings({ openAtLogin: !!enabled });
    const settings = app.getLoginItemSettings();
    return !!(settings.openAtLogin || settings.executableWillLaunchAtLogin);
  });

  ipcMain.handle("app:isDebugEnabled", () => {
    try {
      return debugEnabled();
    } catch (err) {
      logMain(`[main] app:isDebugEnabled failed: ${err?.message || err}`);
      return false;
    }
  });

  ipcMain.on("debug:log", (_event, payload) => {
    if (!debugEnabled()) return;
    const scope = String(payload?.scope || "renderer").trim() || "renderer";
    const message = String(payload?.message || "").trim() || "(empty)";
    const details = stringifyDebugDetails(payload?.details);
    const suffix = details ? ` details=${details}` : "";
    appendRendererDebugLog(`[${nowIso()}] [${scope}] ${message}${suffix}\n`);
  });

  ipcMain.handle("backend:getPort", () => getBackendPort());

  ipcMain.handle("backend:setPort", async (_event, port) => {
    if (appLockSettingsOperation) throw new Error("应用锁设置操作期间不能切换后端");
    if (appLock.isEnabled()) throw new Error("已启用应用锁，请在退出应用后调整后端端口");
    if (backendChange) throw new Error("后端切换中，请稍后重试");
    if (outputDirChangeInProgress) {
      throw new Error("后端维护中，请稍后重试");
    }
    if (!app.isPackaged) {
      throw new Error("开发模式不支持界面修改端口；请设置 WECHAT_TOOL_PORT 环境变量后重启");
    }

    const nextPort = validateBackendPort(port);

    const prevPort = getBackendPort();
    if (nextPort === prevPort) {
      return { success: true, changed: false, port: prevPort, uiUrl: getDesktopUiUrl() };
    }

    if (windowManager?.getPopoutWindows().length) {
      throw new Error("请先关闭独立会话窗口，避免它们继续访问旧端口");
    }
    return runBackendChange(async () => {
      const bindHost = getBackendBindHost();
      const ok = await isPortAvailable(nextPort, bindHost);
      if (!ok) throw new Error(`端口 ${nextPort} 已被占用，请换一个端口`);

      await changeBackendSetting(setBackendPortSetting, nextPort, prevPort);

      const uiUrl = getDesktopUiUrl();
      setTimeout(() => {
        try {
          if (!mainWindow || mainWindow.isDestroyed()) return;
          void loadWithRetry(mainWindow, uiUrl);
        } catch (err) {
          logMain(`[main] failed to reload UI after backend port change: ${err?.message || err}`);
        }
      }, 50);

      return { success: true, changed: true, port: nextPort, uiUrl };
    });
  });

  ipcMain.handle("backend:getMcpLanAccess", () => {
    const host = getBackendBindHost();
    const port = getBackendPort();
    return { enabled: getMcpLanAccessEnabled(), host, port, uiUrl: getDesktopUiUrl(), ...getMcpAccessInfo(host, port) };
  });

  ipcMain.handle("backend:setMcpLanAccess", async (_event, enabled) => {
    if (appLockSettingsOperation) throw new Error("应用锁设置操作期间不能切换后端");
    if (appLock.isEnabled()) throw new Error("已启用应用锁，请在退出应用后调整局域网访问");
    if (backendChange) throw new Error("后端切换中，请稍后重试");
    if (outputDirChangeInProgress) {
      throw new Error("后端维护中，请稍后重试");
    }

    const nextEnabled = !!enabled;
    const prevEnabled = getMcpLanAccessEnabled();
    if (nextEnabled === prevEnabled) {
      const host = getBackendBindHost();
      const port = getBackendPort();
      return {
        success: true,
        changed: false,
        enabled: prevEnabled,
        host,
        port,
        uiUrl: getDesktopUiUrl(),
        ...getMcpAccessInfo(host, port),
      };
    }

    return runBackendChange(async () => {
      await changeBackendSetting(setMcpLanAccessSetting, nextEnabled, prevEnabled);

      const uiUrl = getDesktopUiUrl();
      logMain(`[main] MCP access changed enabled=${nextEnabled}; backend restarted without UI reload`);

      return {
        success: true,
        changed: true,
        enabled: nextEnabled,
        host: getBackendBindHost(),
        port: getBackendPort(),
        uiUrl,
        ...getMcpAccessInfo(),
      };
    });
  });

  ipcMain.handle("app:getVersion", () => app.getVersion());
  ipcMain.handle("app:getOutputDirInfo", () => getOutputDirInfo());

  ipcMain.handle("app:getOutputDir", () => {
    return resolveOutputDir() || "";
  });

  ipcMain.handle("app:getOutputDirChangeProgress", () => {
    return getOutputDirChangeProgressState();
  });

  ipcMain.handle("app:openOutputDir", async () => {
    const outputTransactionPending =
      outputDirChangeInProgress || loadDesktopSettings()?.pendingOutputDir !== null;
    const outDir = resolveOutputDir({ ensureExists: !outputTransactionPending });
    if (!outDir) throw new Error("无法定位 output 目录");
    if (outputTransactionPending && !fs.existsSync(outDir)) {
      throw new Error("output 目录迁移待恢复，暂时无法打开目录");
    }
    if (!outputTransactionPending) {
      try {
        fs.mkdirSync(outDir, { recursive: true });
      } catch (err) {
        logMain(`[main] ensure output dir before open failed (${outDir}): ${err?.message || err}`);
      }
    }
    try {
      const err = await shell.openPath(outDir);
      if (err) throw new Error(err);
      return { success: true, path: outDir };
    } catch (e) {
      const message = e?.message || String(e);
      logMain(`[main] openOutputDir failed: ${message}`);
      throw new Error(message);
    }
  });

  // 年度总结分享出图（单页）。截取与收口逻辑在 captureRegionToPngBuffer 里，
  // 这里只负责落盘到 output/年度总结/ 并在访达里揭示。
  ipcMain.handle("app:captureRegion", async (event, options = {}) => {
    const epoch = desktopLockEpoch;
    const wc = event?.sender;
    if (!wc || wc.isDestroyed()) return { ok: false, error: "窗口不可用" };

    const safeName = sanitizeCaptureName(options?.name, "wrapped");

    try {
      const outDir = path.join(resolveOutputDir({ ensureExists: false }) || app.getPath("pictures"), "年度总结");
      await fs.promises.mkdir(outDir, { recursive: true });

      const shot = await captureRegionToPngBuffer(wc, options);

      const stamp = new Date()
        .toISOString()
        .replace(/[:.]/g, "-")
        .replace("T", "_")
        .slice(0, 19);
      await verifyWrappedSelection(options);
      requireCurrentDesktopAccess(epoch);
      let file = path.join(outDir, `${safeName}_${stamp}.png`);
      for (let seq = 1; ; seq += 1) {
        const candidate = seq === 1
          ? path.join(outDir, `${safeName}_${stamp}.png`)
          : path.join(outDir, `${safeName}_${stamp}_${seq}.png`);
        try {
          await fs.promises.writeFile(candidate, shot.buffer, { flag: "wx" });
          file = candidate;
          break;
        } catch (writeErr) {
          if (writeErr?.code === "EEXIST" && seq < 99) continue;
          throw writeErr;
        }
      }
      try {
        requireCurrentDesktopAccess(epoch);
      } catch (lockErr) {
        await fs.promises.unlink(file).catch(() => {});
        throw lockErr;
      }
      logMain(`[main] captureRegion saved ${file} (${shot.rawWidth}x${shot.rawHeight})`);
      // 存完直接在访达/资源管理器里选中它——不然用户根本不知道图去哪了
      try {
        shell.showItemInFolder(file);
      } catch (revealErr) {
        logMain(`[main] captureRegion reveal failed: ${revealErr?.message || revealErr}`);
      }
      return { ok: true, path: file, width: shot.rawWidth, height: shot.rawHeight };
    } catch (err) {
      const message = err?.message || String(err);
      logMain(`[main] captureRegion failed: ${message}`);
      return { ok: false, error: message };
    }
  });

  // 年度总结批量导出：begin 开一个临时目录 → 每页 capture 一张进去 → finish 打成 zip。
  // 拆成三步而不是一次性导出，是因为「翻到第 N 页并等动画停稳」只有渲染进程知道；
  // 主进程这边只提供攒图和打包的容器。
  ipcMain.handle("app:wrappedBatchBegin", async (_event, options = {}) => {
    try {
      const epoch = desktopLockEpoch;
      const { account, exclusionVersion } = options;
      await verifyWrappedSelection({ account, exclusionVersion });
      requireCurrentDesktopAccess(epoch);
      await sweepStaleWrappedBatchesAsync();
      if (wrappedExportBatches.size >= WRAPPED_BATCH_MAX_LIVE) {
        return { ok: false, error: "已有导出任务在进行中，请稍后再试" };
      }
      const label = String(options?.label || "年度总结").slice(0, 120);
      const dir = await fs.promises.mkdtemp(path.join(app.getPath("temp"), "xwechat-wrapped-"));
      try {
        requireCurrentDesktopAccess(epoch);
      } catch (lockErr) {
        await fs.promises.rm(dir, { recursive: true, force: true }).catch(() => {});
        throw lockErr;
      }
      if (wrappedExportBatches.size >= WRAPPED_BATCH_MAX_LIVE) {
        await fs.promises.rm(dir, { recursive: true, force: true }).catch(() => {});
        return { ok: false, error: "已有导出任务在进行中，请稍后再试" };
      }
      const batchId = `wb_${Date.now().toString(36)}_${crypto.randomBytes(6).toString("hex")}`;
      wrappedExportBatches.set(batchId, {
        dir,
        label,
        epoch,
        account,
        exclusionVersion,
        createdAt: Date.now(),
        count: 0,
        finishing: false,
      });
      logMain(`[main] wrappedBatchBegin ${batchId} label=${label} dir=${dir}`);
      return { ok: true, batchId };
    } catch (err) {
      const message = err?.message || String(err);
      logMain(`[main] wrappedBatchBegin failed: ${message}`);
      return { ok: false, error: message };
    }
  });

  // 与 app:captureRegion 同一套截取/收口逻辑，只是落到 batch 的临时目录、不揭示
  ipcMain.handle("app:wrappedBatchCapture", async (event, options = {}) => {
    const wc = event?.sender;
    if (!wc || wc.isDestroyed()) return { ok: false, error: "窗口不可用" };
    const batch = getWrappedBatch(options?.batchId);
    if (!batch || batch.finishing) return { ok: false, error: "导出任务不存在或已结束" };

    try {
      const shot = await captureRegionToPngBuffer(wc, options);
      await verifyWrappedSelection(batch);
      requireCurrentDesktopAccess(batch.epoch);
      if (getWrappedBatch(options.batchId) !== batch || batch.finishing) throw new Error("年度导出已取消");
      const index = Math.max(0, Math.min(999, Math.round(Number(options?.index) || 0)));
      // index 是数字、name 过了安全化，拼出来的名字里不可能有分隔符，写不出 batch 目录
      const fileName = `${String(index).padStart(2, "0")}_${sanitizeCaptureName(options?.name, "page")}.png`;
      const targetFile = path.join(batch.dir, fileName);
      await fs.promises.writeFile(targetFile, shot.buffer);
      try {
        requireCurrentDesktopAccess(batch.epoch);
        if (getWrappedBatch(options.batchId) !== batch || batch.finishing) throw new Error("年度导出已取消");
      } catch (postWriteErr) {
        await fs.promises.rm(targetFile, { force: true }).catch(() => {});
        if (getWrappedBatch(options.batchId) !== batch) {
          await removeWrappedBatchDirAsync(batch.dir);
        }
        throw postWriteErr;
      }
      batch.count += 1;
      logMain(`[main] wrappedBatchCapture ${batch.label} ${fileName} (${shot.width}x${shot.height})`);
      return { ok: true, width: shot.width, height: shot.height };
    } catch (err) {
      const message = err?.message || String(err);
      logMain(`[main] wrappedBatchCapture failed: ${message}`);
      return { ok: false, error: message };
    }
  });

  ipcMain.handle("app:wrappedBatchFinish", async (_event, options = {}) => {
    const batchId = String(options?.batchId || "");
    const batch = getWrappedBatch(batchId);
    if (!batch || batch.finishing) return { ok: false, error: "导出任务不存在或已结束" };
    batch.finishing = true;

    try {
      // 按文件名排序就是按 index 排序（前面 padStart 过），解压出来即页面顺序
      const rawNames = await fs.promises.readdir(batch.dir);
      const names = rawNames
        .filter((name) => name.toLowerCase().endsWith(".png"))
        .sort();
      if (!names.length) throw new Error("没有可打包的图片");

      const entries = [];
      for (const name of names) {
        requireCurrentDesktopAccess(batch.epoch);
        if (getWrappedBatch(batchId) !== batch) throw new Error("年度导出已取消");
        entries.push({
          name,
          data: await fs.promises.readFile(path.join(batch.dir, name)),
        });
      }
      requireCurrentDesktopAccess(batch.epoch);
      if (getWrappedBatch(batchId) !== batch) throw new Error("年度导出已取消");
      const zipBuffer = buildStoreZipBuffer(entries);

      const outDir = path.join(resolveOutputDir({ ensureExists: false }) || app.getPath("pictures"), "年度总结");
      await fs.promises.mkdir(outDir, { recursive: true });
      await verifyWrappedSelection(batch);
      requireCurrentDesktopAccess(batch.epoch);
      if (getWrappedBatch(batchId) !== batch) throw new Error("年度导出已取消");
      const zipBase = sanitizeCaptureName(options?.zipName, "年度总结");
      let file = path.join(outDir, `${zipBase}.zip`);
      // 同名不覆盖：以 wx 原子写入并在撞名时顺序递增，避免并发或连点覆盖上一包
      for (let seq = 1; ; seq += 1) {
        const candidate = seq === 1 ? path.join(outDir, `${zipBase}.zip`) : path.join(outDir, `${zipBase}_${seq}.zip`);
        try {
          await fs.promises.writeFile(candidate, zipBuffer, { flag: "wx" });
          file = candidate;
          break;
        } catch (writeErr) {
          if (writeErr?.code === "EEXIST" && seq < 99) continue;
          throw writeErr;
        }
      }
      try {
        requireCurrentDesktopAccess(batch.epoch);
        if (getWrappedBatch(batchId) !== batch) throw new Error("年度导出已取消");
      } catch (postWriteErr) {
        await fs.promises.unlink(file).catch(() => {});
        throw postWriteErr;
      }
      logMain(`[main] wrappedBatchFinish ${batchId} -> ${file} (${entries.length} images, ${zipBuffer.length} bytes)`);
      try {
        shell.showItemInFolder(file);
      } catch (revealErr) {
        logMain(`[main] wrappedBatchFinish reveal failed: ${revealErr?.message || revealErr}`);
      }
      return { ok: true, path: file, count: entries.length, bytes: zipBuffer.length };
    } catch (err) {
      const message = err?.message || String(err);
      logMain(`[main] wrappedBatchFinish failed: ${message}`);
      return { ok: false, error: message };
    } finally {
      // 成功失败都要把临时目录收掉，batchId 用完即废；
      // 若中断/锁屏在文件句柄打开期间提前移除了 batchId（Windows EBUSY），收尾再清一次目录。
      const disposed = await disposeWrappedBatchAsync(batchId);
      if (!disposed) {
        await removeWrappedBatchDirAsync(batch.dir);
      }
    }
  });

  ipcMain.handle("app:wrappedBatchAbort", async (_event, options = {}) => {
    const batchId = String(options?.batchId || "");
    // 校验只是为了不去 rm 一个来路不明的路径；找不到也回 ok，中断路径不该再抛错
    const removed = getWrappedBatch(batchId) ? await disposeWrappedBatchAsync(batchId) : false;
    logMain(`[main] wrappedBatchAbort ${batchId} removed=${removed}`);
    return { ok: true };
  });

  ipcMain.handle("app:openExternalUrl", async (_event, rawUrl) => {
    const url = String(rawUrl || "").trim();
    if (!url) throw new Error("外部链接为空");
    let protocol = "";
    try {
      protocol = new URL(url).protocol.toLowerCase();
    } catch {
      throw new Error("外部链接格式无效");
    }
    if (!["http:", "https:", "weixin:"].includes(protocol)) {
      throw new Error(`不支持的外部链接协议：${protocol || "unknown"}`);
    }
    try {
      await shell.openExternal(url);
      return { success: true };
    } catch (e) {
      const message = e?.message || String(e);
      logMain(`[main] openExternalUrl failed: ${message}`);
      throw new Error(message);
    }
  });

  ipcMain.handle("app:setOutputDir", async (_event, nextDir) => {
    if (appLockSettingsOperation) throw new Error("应用锁设置操作期间不能迁移输出目录");
    if (outputDirChangeInProgress || backendChange) {
      return {
        success: false,
        error: "后端或 output 目录维护中，请稍后重试",
      };
    }
    outputDirChangeInProgress = true;
    try {
      return await runBackendChange(() => applyOutputDirChange(nextDir));
    } catch (err) {
      const message = err?.message || String(err);
      logMain(`[main] app:setOutputDir failed: ${message}`);
      return {
        success: false,
        error: message,
      };
    } finally {
      outputDirChangeInProgress = false;
      clearOutputDirChangeProgressState();
    }
  });

  ipcMain.handle("dialog:chooseDirectory", async (_event, options) => {
    if (screenLocked || isQuitting) throw new Error("当前无法从桌面窗口选择目录");
    let result;
    try {
      result = await dialog.showOpenDialog(mainWindow, {
        title: String(options?.title || "选择文件夹"),
        properties: ["openDirectory", "createDirectory"],
      });
    } catch (err) {
      logMain(`[main] dialog:chooseDirectory failed: ${err?.message || err}`);
      throw err;
    }
    if (result?.canceled === true) return { canceled: true, filePaths: [] };
    if (result?.canceled !== false || !Array.isArray(result.filePaths) || result.filePaths.length !== 1 ||
        typeof result.filePaths[0] !== "string" || !path.isAbsolute(result.filePaths[0])) {
      throw new Error("系统未返回有效的目录选择结果");
    }
    return { canceled: false, filePaths: result.filePaths };
  });

  ipcMain.handle("dialog:chooseImage", async (event) => {
    try {
      return await chooseChatImage({ event, parentWindow: requireChatToolWindow(event), dialog, nativeImage });
    } catch (err) {
      logMain(`[main] dialog:chooseImage failed: ${err?.stack || err}`);
      throw err;
    }
  });

  ipcMain.handle("dialog:chooseFile", async (event) => {
    try {
      return await chooseChatFile({ event, parentWindow: requireChatToolWindow(event), dialog, nativeImage });
    } catch (err) {
      logMain(`[main] dialog:chooseFile failed: ${err?.stack || err}`);
      throw err;
    }
  });

  ipcMain.handle('chat:importAttachments', async (event, entries) => {
    const parentWindow = requireChatToolWindow(event);
    chatAttachmentImportsInProgress += 1;
    try {
      if (outputDirChangeInProgress || loadDesktopSettings().pendingOutputDir !== null) {
        throw new Error('output 目录正在迁移或等待恢复，暂时无法添加附件');
      }
      const outputDir = resolveOutputDir({ ensureExists: false });
      if (!outputDir) throw new Error('无法定位 output 目录，不能保存粘贴附件');
      return await importChatAttachments({ event, parentWindow, entries, nativeImage,
        tempRoot: path.join(outputDir, 'cache', 'chat-attachments'), tempDirectories: chatAttachmentTempDirectories });
    } catch (err) {
      logMain(`[main] chat:importAttachments failed: ${err?.stack || err}`);
      throw err;
    } finally {
      chatAttachmentImportsInProgress -= 1;
    }
  });

  ipcMain.handle("dialog:chooseArchive", async (_event, options) => {
    try {
      return await dialog.showOpenDialog({
        title: String(options?.title || "请选择账号归档 ZIP"),
        defaultPath: String(options?.defaultPath || "") || undefined,
        properties: ["openFile"],
        filters: [
          { name: "微信账号归档", extensions: ["zip"] },
          { name: "所有文件", extensions: ["*"] },
        ],
      });
    } catch (err) {
      logMain(`[main] dialog:chooseArchive failed: ${err?.message || err}`);
      throw err;
    }
  });

  function isLocalOrLoopbackHost(hostname) {
    const host = String(hostname || "").trim().toLowerCase().replace(/^\[|\]$/g, "");
    return (
      host === "localhost" ||
      host.endsWith(".localhost") ||
      host === "0.0.0.0" ||
      host === "::" ||
      host === "::1" ||
      host.startsWith("127.") ||
      host.startsWith("::ffff:7f") ||
      host.startsWith("::ffff:127.")
    );
  }

  function hasValidSessionPin(win) {
    return typeof win?.__sessionAccount === "string" && win.__sessionAccount.trim() !== ""
      && typeof win?.__sessionUsername === "string" && win.__sessionUsername.trim() !== "";
  }

  function hasValidMediaPreviewPin(win) {
    return typeof win?.__mediaPreviewAccount === "string" && win.__mediaPreviewAccount.trim() !== ""
      && typeof win?.__mediaPreviewUsername === "string" && win.__mediaPreviewUsername.trim() !== "";
  }

  const ALLOWED_MEDIA_PREVIEW_ACTION_PATHS = new Set([
    "/api/chat/media/image",
    "/api/chat/media/emoji",
    "/api/chat/media/video",
    "/api/chat/media/video_thumb",
  ]);
  const MEDIA_PREVIEW_VIDEO_PREVIEW_PATH_RE = /^\/api\/chat\/media\/video\/preview\/[a-f0-9]{64}$/;

  function assertMediaPreviewUrlScope(rawUrl, win, backendOrigin, actionLabel) {
    const trimmed = typeof rawUrl === "string" ? rawUrl.trim() : "";
    if (!trimmed || trimmed.startsWith("//")) {
      throw new Error(`独立媒体预览窗口仅允许本机 /api/ 媒体地址，${actionLabel}已取消`);
    }
    let parsed;
    let backendParsed;
    try {
      backendParsed = new URL(backendOrigin);
      parsed = trimmed.startsWith("/") ? new URL(trimmed, backendOrigin) : new URL(trimmed);
    } catch {
      throw new Error(`媒体 URL 格式无效，${actionLabel}已取消`);
    }
    const protocol = String(parsed.protocol || "").toLowerCase();
    if (protocol !== "http:" && protocol !== "https:") {
      throw new Error(`不支持的媒体 URL 协议：${protocol || "unknown"}`);
    }
    const allowedLocalOrigins = new Set([backendParsed.origin]);
    const uiUrl = getDesktopUiUrl();
    if (URL.canParse(uiUrl)) {
      allowedLocalOrigins.add(new URL(uiUrl).origin);
    }
    if (!isLocalOrLoopbackHost(parsed.hostname) || !allowedLocalOrigins.has(parsed.origin)) {
      throw new Error(`独立媒体预览窗口禁止访问外部媒体 URL，${actionLabel}已取消`);
    }
    const isVideoPreview = MEDIA_PREVIEW_VIDEO_PREVIEW_PATH_RE.test(parsed.pathname);
    if (!ALLOWED_MEDIA_PREVIEW_ACTION_PATHS.has(parsed.pathname) && !isVideoPreview) {
      throw new Error(`独立媒体预览窗口仅允许访问本机聊天媒体接口，${actionLabel}已取消`);
    }
    const accounts = parsed.searchParams.getAll("account");
    const usernames = parsed.searchParams.getAll("username");
    if (accounts.length !== 1 || accounts[0] !== win.__mediaPreviewAccount) {
      throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
    }
    if (isVideoPreview) {
      if (usernames.length > 1 || (usernames.length === 1 && usernames[0] !== win.__mediaPreviewUsername)) {
        throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
      }
    } else if (usernames.length !== 1 || usernames[0] !== win.__mediaPreviewUsername) {
      throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
    }
  }

  function collectExplicitMediaScopes(options) {
    const scopes = [];
    if (!options || typeof options !== "object" || Array.isArray(options)) return scopes;
    if (options.verifiedFile != null) scopes.push(options.verifiedFile);
    if (options.imageScope != null) scopes.push(options.imageScope);
    if (options.account !== undefined || options.username !== undefined) {
      scopes.push({ account: options.account, username: options.username });
    }
    return scopes;
  }

  function assertPopoutMediaUrlScope(rawUrl, win, backendOrigin, actionLabel) {
    const trimmed = typeof rawUrl === "string" ? rawUrl.trim() : "";
    if (!trimmed) {
      throw new Error(`媒体 URL 无效，${actionLabel}已取消`);
    }
    let parsed;
    let backendParsed;
    try {
      backendParsed = new URL(backendOrigin);
      parsed = trimmed.startsWith("/") ? new URL(trimmed, backendOrigin) : new URL(trimmed);
    } catch {
      throw new Error(`媒体 URL 格式无效，${actionLabel}已取消`);
    }
    const protocol = String(parsed.protocol || "").toLowerCase();
    if (protocol !== "http:" && protocol !== "https:") {
      throw new Error(`不支持的媒体 URL 协议：${protocol || "unknown"}`);
    }
    const allowedLocalOrigins = new Set([backendParsed.origin]);
    const uiUrl = getDesktopUiUrl();
    if (URL.canParse(uiUrl)) {
      allowedLocalOrigins.add(new URL(uiUrl).origin);
    }
    const targetsLocal =
      trimmed.startsWith("/") ||
      allowedLocalOrigins.has(parsed.origin) ||
      isLocalOrLoopbackHost(parsed.hostname);
    if (!targetsLocal) return;
    if (!allowedLocalOrigins.has(parsed.origin) || !parsed.pathname.startsWith("/api/")) {
      throw new Error(`独立会话窗口仅允许访问本机 /api/ 媒体路径，${actionLabel}已取消`);
    }
    const accounts = parsed.searchParams.getAll("account");
    const usernames = parsed.searchParams.getAll("username");
    if (
      accounts.length !== 1 ||
      usernames.length !== 1 ||
      accounts[0] !== win.__sessionAccount ||
      usernames[0] !== win.__sessionUsername
    ) {
      throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
    }
  }

  function authorizeMediaAction({ event, senderWindow, options, actionLabel, epoch, scope, backendOrigin }) {
    requireCurrentDesktopAccess(epoch);
    const win = requireMediaActionWindow(event);
    if (win !== senderWindow || win.isDestroyed?.()) {
      throw new Error(`${actionLabel}请求来源窗口已失效`);
    }
    const isMain = win === mainWindow;
    const isMediaPreview = !isMain && win === windowManager?.getMediaPreviewWindow?.();
    const isPopout = !isMain && !isMediaPreview;
    if (isPopout && !hasValidSessionPin(win)) {
      throw new Error(`独立会话窗口缺少会话标识，${actionLabel}已取消`);
    }
    if (isMediaPreview && (!hasValidMediaPreviewPin(win) || win.__mediaPreviewLockEpoch !== epoch)) {
      throw new Error(`独立媒体预览窗口缺少有效会话标识，${actionLabel}已取消`);
    }
    const activeAccount = chatNotifications?.getActiveAccount?.();
    const current = isMain
      ? (chatNotifications?.getActiveChat?.() || {})
      : isMediaPreview
        ? { account: win.__mediaPreviewAccount, username: win.__mediaPreviewUsername }
        : { account: win.__sessionAccount, username: win.__sessionUsername };
    const scopes = collectExplicitMediaScopes(options);

    if (isPopout) {
      if (win.__sessionAccount !== activeAccount || isQuitting || outputDirChangeInProgress) {
        throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
      }
      if (options && typeof options === "object" && !Array.isArray(options)) {
        if (options.sourcePath !== undefined && options.sourcePath !== null && String(options.sourcePath).trim() !== "") {
          throw new Error(`独立会话窗口不支持按本地路径读取媒体，${actionLabel}已取消`);
        }
        if (options.sourceUrl !== undefined && options.sourceUrl !== null && String(options.sourceUrl).trim() !== "") {
          assertPopoutMediaUrlScope(options.sourceUrl, win, backendOrigin, actionLabel);
        }
      }
    } else if (isMediaPreview) {
      if (win.__mediaPreviewAccount !== activeAccount || isQuitting || outputDirChangeInProgress) {
        throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
      }
      if (options && typeof options === "object" && !Array.isArray(options)) {
        if (options.sourcePath !== undefined && options.sourcePath !== null && String(options.sourcePath).trim() !== "") {
          throw new Error(`独立媒体预览窗口不支持按本地路径读取媒体，${actionLabel}已取消`);
        }
        if (options.sourceUrl !== undefined && options.sourceUrl !== null && String(options.sourceUrl).trim() !== "") {
          assertMediaPreviewUrlScope(options.sourceUrl, win, backendOrigin, actionLabel);
        }
      }
    }

    for (const source of scopes) {
      if (!source || typeof source !== "object" || Array.isArray(source)) {
        throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
      }
      if (
        (isMain && scope !== chatMinutesScopeEpoch) ||
        source.account !== activeAccount ||
        source.account !== current.account ||
        source.username !== current.username ||
        isQuitting ||
        outputDirChangeInProgress
      ) {
        throw new Error(`账号、会话或资料已变化，${actionLabel}已取消`);
      }
    }
  }

  ipcMain.handle("media:copyImage", async (event, options) => {
    const epoch = desktopLockEpoch;
    const scope = chatMinutesScopeEpoch;
    try {
      const senderWindow = requireMediaActionWindow(event);
      const isMediaPreview = senderWindow !== mainWindow && senderWindow === windowManager?.getMediaPreviewWindow?.();
      const backendOrigin = `http://${formatHostForUrl(getBackendAccessHost())}:${getBackendPort()}`;
      const allowedRoots = [resolveOutputDir({ ensureExists: false }), resolveDataDir()].filter(Boolean);
      const authorize = () => authorizeMediaAction({
        event,
        senderWindow,
        options,
        actionLabel: "复制图片",
        epoch,
        scope,
        backendOrigin,
      });
      authorize();
      const validateFinalUrl = senderWindow === mainWindow
        ? null
        : isMediaPreview
          ? (finalUrl) => assertMediaPreviewUrlScope(finalUrl, senderWindow, backendOrigin, "复制图片")
          : (finalUrl) => assertPopoutMediaUrlScope(finalUrl, senderWindow, backendOrigin, "复制图片");
      return await copyImageToClipboard({
        event,
        parentWindow: senderWindow,
        options,
        nativeImage,
        clipboard,
        backendOrigin,
        allowedRoots,
        authorizeCommit: authorize,
        validateFinalUrl,
      });
    } catch (err) {
      logMain(`[main] media:copyImage failed: ${err?.stack || err}`);
      throw err;
    }
  });

  ipcMain.handle("media:saveAs", async (event, options) => {
    const epoch = desktopLockEpoch;
    const scope = chatMinutesScopeEpoch;
    try {
      const senderWindow = requireMediaActionWindow(event);
      const isMediaPreview = senderWindow !== mainWindow && senderWindow === windowManager?.getMediaPreviewWindow?.();
      const backendOrigin = `http://${formatHostForUrl(getBackendAccessHost())}:${getBackendPort()}`;
      const allowedRoots = [resolveOutputDir({ ensureExists: false }), resolveDataDir()].filter(Boolean);
      const authorize = () => authorizeMediaAction({
        event,
        senderWindow,
        options,
        actionLabel: "另存为",
        epoch,
        scope,
        backendOrigin,
      });
      authorize();
      const validateFinalUrl = senderWindow === mainWindow
        ? null
        : isMediaPreview
          ? (finalUrl) => assertMediaPreviewUrlScope(finalUrl, senderWindow, backendOrigin, "另存为")
          : (finalUrl) => assertPopoutMediaUrlScope(finalUrl, senderWindow, backendOrigin, "另存为");
      return await saveMediaAs({
        event,
        parentWindow: senderWindow,
        options,
        dialog,
        backendOrigin,
        allowedRoots,
        authorizeCommit: authorize,
        validateFinalUrl,
      });
    } catch (err) {
      logMain(`[main] media:saveAs failed: ${err?.stack || err}`);
      throw err;
    }
  });
}

async function ensureBackendReadyWithFallback() {
  startBackend();
  const startupTimeoutMs = getBackendStartupTimeoutMs();
  try {
    await waitForBackend({ timeoutMs: startupTimeoutMs });
  } catch (err) {
    // In some environments a specific port may be blocked/reserved (WSAEACCES) or taken.
    // Only change ports when the failed port cannot be bound. A PyInstaller onefile
    // cold start leaves it available while extracting and must be given more time,
    // not mistaken for a port conflict.
    if (app.isPackaged) {
      const prevPort = getBackendPort();
      const bindHost = getBackendBindHost();
      const portAvailableAfterFailure = await isPortAvailable(prevPort, bindHost);
      const backendProcessStillRunning = !!backendProc && backendProc.exitCode == null;
      const shouldRetryPort = shouldRetryBackendOnDifferentPort({
        isPackaged: app.isPackaged,
        portAvailableAfterFailure,
        backendProcessStillRunning,
      });
      if (!shouldRetryPort) {
        logMain(
          `[main] backend startup failed while port ${prevPort} remains available; not changing persisted port: ${err?.message || err}`
        );
        throw err;
      }

      const nextPort = await chooseAvailablePort(prevPort + 1, bindHost);
      if (nextPort != null && nextPort !== prevPort) {
        logMain(`[main] backend not ready on port ${prevPort}; retrying on ${nextPort}`);
        try {
          setBackendPortSetting(nextPort);
          await restartBackend({ timeoutMs: startupTimeoutMs });
          logMain(`[main] backend retry succeeded on port ${nextPort}`);
          return;
        } catch (retryErr) {
          logMain(`[main] backend retry failed: ${retryErr?.stack || String(retryErr)}`);
          try {
            setBackendPortSetting(prevPort);
            logMain(`[main] restored backend port setting to ${prevPort} after failed retry`);
          } catch (restoreErr) {
            logMain(
              `[main] failed to restore backend port ${prevPort}: ${restoreErr?.message || restoreErr}`
            );
          }
          throw retryErr;
        }
      } else {
        throw err;
      }
    } else {
      throw err;
    }
  }
  await confirmDesktopBackend(startupTimeoutMs);
}

async function ensureMainWindowReady({ silent = false } = {}) {
  if (showMainWindow()) return mainWindow;
  if (mainWindowLaunchPromise) return mainWindowLaunchPromise;

  mainWindowLaunchPromise = (async () => {
    await ensureBackendReadyWithFallback();

    if (showMainWindow()) return mainWindow;

    const needsUnlock = appLock?.isLocked() === true;
    if (needsUnlock) {
      await appUnlockWindow.waitForUnlock();
      if (appLock.isLocked()) throw new Error("启动解锁已失效，未加载主窗口");
    }
    const win = createMainWindow();
    mainWindow = win;
    mainWindowLoaded = false;
    // Keep at least one BrowserWindow alive during the cold-start handoff.
    appUnlockWindow?.dismiss();
    const startUrl = getDesktopUiUrl();
    logMain(`[main] debugEnabled=${debugEnabled()} startUrl=${startUrl}`);
    await loadWithRetry(win, startUrl);

    if (mainWindow === win && !win.isDestroyed()) {
      mainWindowLoaded = true;
      if (appLock?.isLocked()) {
        if (!screenLocked) {
          await appUnlockWindow.waitForUnlock();
          if (showMainWindow()) appUnlockWindow.dismiss();
        }
      } else if (needsUnlock || !silent || userRequestedShowDuringStartup) {
        showMainWindow();
      } else {
        try {
          windowManager.hideMainToTray(win);
        } catch (error) {
          showMainWindow();
          logMain(`[main] silent startup failed: ${error.message}`);
          dialog.showErrorBox("xwechat", error.message);
        }
      }
    }

    // 常规开发版启动也先显示应用；仅显式调试启动自动打开工具窗口。
    if (!appLock?.isLocked() && !screenLocked && debugEnabled() && (process.env.WECHAT_DESKTOP_DEBUG === "1" || process.argv.includes("--debug") || process.argv.includes("--devtools"))) {
      try {
        // 调试窗口不抢走主窗口焦点，启动后用户能直接看到应用。
        win.webContents.openDevTools({ mode: "detach", activate: false });
      } catch {}
    }

    return win;
  })();

  try {
    return await mainWindowLaunchPromise;
  } finally {
    mainWindowLaunchPromise = null;
  }
}

async function main() {
  await app.whenReady();
  await refreshRendererCacheForPackagedUi();
  Menu.setApplicationMenu(null);
  desktopStorageCache = createDesktopStorageCacheController({
    session,
    app,
    isTrustedSender: (event) => isTrustedDesktopFrame(event, mainWindow),
    isBlocked: () => screenLocked || appLock?.isLocked() === true || isQuitting,
    getLockEpoch: () => desktopLockEpoch,
    log: logMain,
  });
  registerWindowIpc();
  registerDebugShortcuts();

  // Resolve/create the data dir early so we can log reliably and place helper files
  // next to the installed exe for easier access.
  resolveDataDir();
  loadDesktopSettings();
  appLock = createAppLockManager({
    vaultFilePath: path.join(resolveDataDir(), "app-lock.vault.json"),
    getBackendOrigin: () => `http://127.0.0.1:${getBackendPort()}`,
    getBackendControl: () => appLockBackendControl,
    getOutputDir: () => resolveOutputDir({ ensureExists: false }),
    runOfflineMigration: runOfflineAppLockMigration,
    resumeAfterOfflineMigration: resumeOfflineAppLockMigration,
    getPopoutWindows: () => windowManager?.getPopoutWindows() || [],
    powerMonitor,
    globalShortcut,
    getReservedAccelerators: () => [...RESERVED_WINDOW_HOTKEYS, desktopSettings.globalShowHideHotkey],
    onLockStateChange: concealAppWindows,
    onBackendSessionUnknown: async (error) => {
      if (!(await stopBackendAndWait())) throw new Error("应用锁未能确认后端已停止", { cause: error });
    },
    log: logMain,
  });
  const applyTaskbarIdentity = (win, icon) => applyDevTaskbarIdentity(win, icon, { app });
  appUnlockWindow = createAppUnlockWindow({
    BrowserWindow, ipcMain, session, manager: appLock, executeRecovery: executeAppUnlockRecovery, getIcon: getTrayIconPath, applyTaskbarIdentity,
    canUnlock: () => !isQuitting && !screenLocked && !appLockSettingsOperation, onClose: requestQuit,
  });
  appLockSettingsWindow = createAppLockSettingsWindow({
    BrowserWindow, ipcMain, session, getIcon: getTrayIconPath, applyTaskbarIdentity,
    getState: appLock.getState, authorize: requireAppLockSettingsReady,
    execute: executeAppLockSettings, onClose: ({ restartRequired }) => {
      if (restartRequired) requestQuit();
      else requestMainWindow("app-lock-settings-closed");
    },
  });
  if (appLock.isLocked() && desktopSettings.pendingOutputDir !== null) {
    throw new Error("应用锁处于锁定状态，已阻止启动时切换输出目录");
  }
  await applyPendingOutputDirOnStartup();
  ensureOutputLink();
  await ensureBackendPortAvailableOnStartup();
  logMain(`[main] app.isPackaged=${app.isPackaged} argv=${JSON.stringify(process.argv)}`);

  trayManager = createTrayManager({
    Tray, Menu, nativeImage, getIconPath: getTrayIconPath,
    getMainWindow: () => mainWindow, isMainWindowVisible, showMainWindow: requestMainWindow, toggleMainWindow,
    openSettings: () => requestMainWindow(appLock.isLocked() ? "tray-settings-locked" : "tray-settings"),
    getMuted: () => desktopSettings.notifications.muted,
    setMuted: muted => {
      const notifications = { ...desktopSettings.notifications, muted };
      persistDesktopSettings({ ...desktopSettings, notifications });
      if (muted) notificationSoundPlayer?.stopPlayback?.();
      chatNotifications.invalidatePresentation();
      mainWindow?.webContents.send("desktop:settingsChanged", { notificationsMuted: muted });
    },
    getUnreadCount: () => chatNotifications?.getUnreadCount() ?? 0,
    isAppLockEnabled: appLock.isEnabled,
    isAppLocked: appLock.isLocked,
    lockAppNow: () => { void appLock.lock("tray").catch(reportAppLockError); },
    safeQuit: requestQuit,
    logMain,
    reportError: error => dialog.showErrorBox("xwechat", error.message),
  });
  windowManager = createWindowManager({
    BrowserWindow, dialog, globalShortcut, getMainWindow: () => mainWindow, getBaseUrl: getDesktopUiUrl,
    getWindowIcon: getTrayIconPath, getTitleBarOverlayOptions, setupChildWindowBranding,
    initialBaseSurface: desktopSettings.windowBaseSurface,
    isMicaSupported: () => isWin11MicaSupported(),
    applyWindowMaterial,
    auxiliaryWindows,
    getLockEpoch: () => desktopLockEpoch,
    getSettings: () => desktopSettings,
    updateSettings: patch => persistDesktopSettings({ ...desktopSettings, ...patch }),
    onSettingsChanged: patch => mainWindow?.webContents.send("desktop:settingsChanged", patch),
    isLocked: () => screenLocked || appLock?.isLocked() === true,
    ensureTray: () => trayManager.ensure(),
    onMinimizeToTray: () => { void appLock.handleMinimizeToTray().catch(reportAppLockError); },
    requestQuit, toggleMainWindow, logMain,
  });

  const { createAiNotifications } = require('./ai-notifications.cjs');
  aiDiagnostics = require('./ai-diagnostics.cjs').createAiDiagnostics({ getPort: getBackendPort, log: logMain });
  perfSampler = createPerfSampler({ app, getBackendDiagnostics, onFailure: error => {
    logMain(`[perf] sampling stopped: ${error.message}`);
    mainWindow?.webContents.send("desktop:settingsChanged", { perfSamplerEnabled: false });
  } });
  if (desktopSettings.perfSamplerEnabled) {
    try { perfSampler.start(); }
    catch (error) { logMain(`[perf] startup failed: ${error.message}`); }
  }
  screenLocked = powerMonitor.getSystemIdleState(1) === "locked";
  powerSaveGuard = createPowerSaveGuard({
    powerSaveBlocker,
    isEnabled: () => Boolean(loadDesktopSettings()?.preventSleepDuringActiveTasks),
    isLocked: () => screenLocked || appLock?.isLocked() === true,
    isBackendRunning: () =>
      Boolean(
        backendProc &&
        backendProc.exitCode == null &&
        !backendChange &&
        !outputDirChangeInProgress &&
        appLock?.getState?.()?.backendSynced !== false
      ),
    isQuitting: () => isQuitting,
    getLockEpoch: () => desktopLockEpoch,
    probeActiveTasks: createBackendActiveTaskProber({
      getBackendOrigin: () => `http://${formatHostForUrl(getBackendAccessHost())}:${getBackendPort()}`,
      getActiveAccount: () => chatNotifications?.getActiveAccount?.() || "",
    }),
    onStatusChanged: (status) => {
      sendToRenderer("app:powerSaveStatusChanged", status);
    },
    log: logMain,
  });
  notificationSoundPlayer = createNotificationSoundPlayer({
    BrowserWindow,
    shell,
    isLocked: () => screenLocked || appLock?.isLocked() === true || isQuitting,
    getLockEpoch: () => desktopLockEpoch,
    log: logMain,
    diagnostics: aiDiagnostics,
  });
  const reportNotificationSoundWarning = (warningPayload) => {
    logMain(`[notification-sounds] rule=${warningPayload?.rule || "unknown"} code=${warningPayload?.code || "UNKNOWN"} fallback=system`);
    if (!screenLocked && !appLock?.isLocked() && !isQuitting && mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("notifications:soundWarning", warningPayload);
    }
  };
  chatNotifications = createChatNotifications({
    Notification, BrowserWindow, screen, getPort: getBackendPort,
    getSettings: () => notificationSettingsForAccount(desktopSettings, chatNotifications.getActiveAccount()),
    getMainWindow: () => mainWindow,
    getPopoutWindows: () => windowManager.getPopoutWindows(),
    isLocked: () => screenLocked || appLock?.isLocked() === true,
    isPrivacyMode: () => privacyModeEnabled,
    soundPlayer: notificationSoundPlayer,
    onSoundWarning: reportNotificationSoundWarning,
    diagnostics: aiDiagnostics,
    log: logMain,
    onUnreadChange: () => trayManager.refresh(),
    onNavigate: async () => {
      const win = await activateMainWindow();
      if (!win || win.isDestroyed() || isQuitting || screenLocked || appLock.isLocked() || backendChange) {
        throw new Error("通知目标窗口已失效");
      }
      win.webContents.send("chat:navigate");
    },
    onStreamError: ({ code }) => {
      logMain(`[chat-notifications] ${code}`);
      mainWindow?.webContents.send("chat:notificationError", { code });
    },
  });
  app.on("browser-window-focus", chatNotifications.markFocusedChatRead);
  powerMonitor.on("lock-screen", () => {
    screenLocked = true;
    ++desktopLockEpoch;
    pendingMediaPreviewLocate = null;
    powerSaveGuard?.onLockStateChange(true);
    syncRendererLock(appLock.isLocked());
    revokeMinutesAccess();
    applyLockEffect("关闭密码设置", () => appLockSettingsWindow.closeIdle());
    applyLockEffect("隐藏密码设置", () => appLockSettingsWindow.hide());
    withdrawLockNotifications();
    syncPopoutLock(true);
    for (const win of [...auxiliaryWindows]) {
      if (!win.isDestroyed()) applyLockEffect("关闭辅助窗口", () => win.destroy());
    }
    void Promise.resolve(appLock.lockForSystemSession()).catch(reportAppLockError);
  });
  powerMonitor.on("unlock-screen", () => {
    screenLocked = false;
    syncRendererLock(appLock.isLocked());
    syncPopoutLock(false);
    powerSaveGuard?.onLockStateChange(Boolean(appLock?.isLocked()));
  });

  trayManager.ensure();
  windowManager.initGlobalHotkey({
    reservedAccelerators: [...RESERVED_WINDOW_HOTKEYS, appLock.getState().policy.lockHotkey],
  });
  await ensureMainWindowReady({ silent: desktopSettings.silentStart });

  aiNotifications = createAiNotifications({
    diagnostics: aiDiagnostics,
    Notification,
    getPort: getBackendPort,
    log: logMain,
    dataDir: app.getPath('userData'),
    isLocked: () => screenLocked || appLock?.isLocked() === true,
    getSettings: () => desktopSettings.notifications,
    soundPlayer: notificationSoundPlayer,
    onSoundWarning: reportNotificationSoundWarning,
    navigate: async () => {
      if (screenLocked || appLock.isLocked() || backendChange || isQuitting) return;
      const epoch = desktopLockEpoch;
      await ensureMainWindowReady();
      if (screenLocked || appLock.isLocked() || backendChange || isQuitting || epoch !== desktopLockEpoch) return;
      requestMainWindow('ai-notification');
      if (mainWindowLoaded && !screenLocked && !appLock.isLocked()) mainWindow?.webContents.send('ai:navigate');
    },
  });
  aiNotifications.start();
  powerSaveGuard?.start();

}

app.on("window-all-closed", () => {
  app.quit();
});

app.on("activate", () => {
  requestMainWindow("activate");
});

let quitDrainPending = false;

function releaseDesktopResources() {
  if (typeof powerSaveGuard !== "undefined") {
    try {
      powerSaveGuard?.dispose();
    } catch (err) {
      logMain(`[main] power-save cleanup failed: ${err?.stack || err}`);
    }
  }
  try {
    globalShortcut.unregisterAll();
  } catch (err) {
    logMain(`[main] shortcut cleanup failed: ${err?.stack || err}`);
  }
  // 导出到一半退出时，临时目录里可能还躺着几十 MB 的 PNG
  disposeAllWrappedBatches();
  // Keep pasted files alive for pending sends and explicit retries until the app exits.
  try {
    disposeChatAttachmentTemps(chatAttachmentTempDirectories);
  } catch (err) {
    logMain(`[main] chat attachment cleanup failed: ${err?.stack || err}`);
    console.error(err);
  }
}

async function drainBackendForQuit(proc) {
  let accepted = false;
  let detail;
  while (backendProc === proc) {
    try {
      if (!accepted) {
        await appLock.requestBackendShutdown();
        accepted = true;
      }
      await waitForBackendExit(proc, 45_000);
      if (backendProc !== proc) break;
      detail = "后端已接受退出请求，等待 45 秒后仍未停止。";
    } catch (err) {
      detail = err.message;
      if (backendProc !== proc) break;
    }
    logMain(`[main] backend quit pending: ${detail}`);
    const { response } = await dialog.showMessageBox({
      type: "warning", title: "xwechat", message: "后端尚未正常退出",
      detail: `${detail}\n强制退出可能中断正在保存的文件。`,
      buttons: [accepted ? "继续等待" : "重试正常退出", "强制退出"],
      defaultId: 0, cancelId: 0, noLink: true,
    });
    if (response === 1 && backendProc === proc) {
      stopProcessTree(proc);
      return 1;
    }
  }
  if (accepted && proc.exitCode === 0 && !backendProc) return 0;
  const message = `后端未正常退出：${accepted ? "" : detail} (code=${proc.exitCode}, signal=${proc.signalCode})`;
  logMain(`[main] ${message}`);
  dialog.showErrorBox("xwechat", message);
  return 1;
}

// Close renderer streams first; keep the parent and pasted files alive until writers exit.
app.on("will-quit", async event => {
  if (quitDrainPending) return event.preventDefault();
  if (!backendProc) return releaseDesktopResources();
  event.preventDefault();
  quitDrainPending = true;
  let code = 1;
  try {
    code = await drainBackendForQuit(backendProc);
  } catch (err) {
    logMain(`[main] quit failed: ${err?.stack || err}`);
    dialog.showErrorBox("xwechat 退出失败", err.message);
  } finally {
    releaseDesktopResources();
    app.exit(code);
  }
});

app.on("before-quit", event => {
  if (quitDrainPending) return event.preventDefault();
  isQuitting = true;
  if (typeof powerSaveGuard !== "undefined") powerSaveGuard?.dispose();
  const maintenance = appLockMaintenance || backendChange;
  if (maintenance) {
    event.preventDefault();
    const finishQuit = () => setImmediate(() => app.quit());
    void maintenance.then(finishQuit, finishQuit);
    return;
  }
  if (typeof notificationSoundPlayer !== "undefined") notificationSoundPlayer?.stop();
  chatNotifications?.stop();
  aiNotifications?.stop();
  aiDiagnostics?.stop();
  perfSampler?.stop({ quitting: true });
  appLock?.dispose();
  try {
    windowManager?.dispose();
  } finally {
    trayManager?.destroy();
  }
});

function handleStartupFailure(err) {
  console.error(err);
  try {
    logMain(`[main] fatal: ${err?.stack || String(err)}`);
    dialog.showErrorBox("xwechat 启动失败", `启动失败：${err?.stack || String(err)}`);
  } finally {
    // Use the same shutdown path as a normal quit.
    app.quit();
  }
}

if (gotSingleInstanceLock) {
  initialStartupPromise = main();
  initialStartupPromise.catch(handleStartupFailure);
}
