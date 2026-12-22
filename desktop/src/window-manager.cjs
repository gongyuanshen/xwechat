const os = require("node:os");
const path = require("node:path");
const {
  DEFAULT_WINDOW_BASE_SURFACE,
  acceleratorIdentity,
  validateHotkeyAccelerator,
  validateWindowBaseSurface,
} = require("./desktop-settings.cjs");

const WINDOW_MATERIAL_TITLEBAR_HEIGHT = 36;
const SOLID_SURFACE_BG_LIGHT = "#ebf3f0";
const SOLID_SURFACE_BG_DARK = "#121e1a";
const CLEAR_SURFACE_BG_MICA = "#00000000";

function normalizeWindowTheme(theme) {
  return String(theme || "").trim().toLowerCase() === "dark" ? "dark" : "light";
}

function isWin11MicaSupported(platform = process.platform, release = os.release()) {
  if (platform !== "win32") return false;
  const match = /^(\d+)\.(\d+)\.(\d+)/.exec(String(release || "").trim());
  if (!match) return false;
  const major = Number(match[1]);
  const build = Number(match[3]);
  if (!Number.isInteger(major) || !Number.isInteger(build)) return false;
  return major > 10 || (major === 10 && build >= 22621);
}

function getWindowSurfaceBackgroundColor({
  baseSurface = DEFAULT_WINDOW_BASE_SURFACE,
  theme = "light",
  supported = isWin11MicaSupported(),
} = {}) {
  const normalizedTheme = normalizeWindowTheme(theme);
  const normalizedSurface = validateWindowBaseSurface(baseSurface, DEFAULT_WINDOW_BASE_SURFACE);
  if (supported && normalizedSurface === "clear") {
    return CLEAR_SURFACE_BG_MICA;
  }
  return normalizedTheme === "dark" ? SOLID_SURFACE_BG_DARK : SOLID_SURFACE_BG_LIGHT;
}

function applyWindowMaterial(
  win,
  {
    baseSurface = DEFAULT_WINDOW_BASE_SURFACE,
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
  const normalizedTheme = normalizeWindowTheme(theme);
  const normalizedSurface = validateWindowBaseSurface(baseSurface, DEFAULT_WINDOW_BASE_SURFACE);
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

const MAX_FORWARD_PAYLOAD_BYTES = 4 * 1024 * 1024;
const MAX_FORWARD_RECORDS = 2000;
const MAX_FORWARD_DEPTH = 12;
const MAX_MEDIA_PREVIEW_ITEMS = 500;
const MAX_MEDIA_PREVIEW_PAYLOAD_BYTES = 2 * 1024 * 1024;
const ALLOWED_MEDIA_PREVIEW_KINDS = new Set(["image", "emoji", "video"]);
const ALLOWED_MEDIA_PREVIEW_PATHS = new Set([
  "/api/chat/media/image",
  "/api/chat/media/emoji",
  "/api/chat/media/video",
  "/api/chat/media/video_thumb",
]);
const VIDEO_PREVIEW_PATH_RE = /^\/api\/chat\/media\/video\/preview\/[a-f0-9]{64}$/;
const ALLOWED_FORWARD_RENDER_TYPES = new Set([
  "text",
  "chatHistory",
  "link",
  "image",
  "video",
  "voice",
  "emoji",
  "quote",
]);
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

function validateSessionTarget(payload = {}) {
  const account = typeof payload?.account === "string" ? payload.account.trim() : "";
  const username = typeof payload?.username === "string" ? payload.username.trim() : "";
  if (!account || account.length > 256 || /[\x00-\x1f\x7f/\\]/.test(account)) {
    throw new Error("无效的账号标识，无法打开独立会话窗口");
  }
  if (!username || username === "." || username === ".." || username.length > 256 || /[\x00-\x1f\x7f/\\]/.test(username)) {
    throw new Error("无效的会话标识，无法打开独立会话窗口");
  }
  return {
    account,
    username,
    key: `${account}\0${username}`,
  };
}

function buildPopoutUrl(baseUrl, { account, username }) {
  const originUrl = new URL(baseUrl);
  if (!["http:", "https:"].includes(originUrl.protocol)) throw new Error("独立会话窗口需要桌面应用地址");
  const targetPath = `/chat/${encodeURIComponent(username)}`;
  const target = new URL(targetPath, originUrl.origin);
  target.searchParams.set("popout", "1");
  target.searchParams.set("account", account);
  return target.toString();
}

function buildForwardViewerUrl(baseUrl) {
  let originUrl;
  try {
    originUrl = new URL(baseUrl);
  } catch {
    throw new Error("独立合并转发窗口需要有效的本机应用地址");
  }
  if (!["http:", "https:"].includes(originUrl.protocol) || !LOOPBACK_HOSTS.has(originUrl.hostname.toLowerCase())) {
    throw new Error("独立合并转发窗口只允许加载本机应用地址");
  }
  const target = new URL("/forward-viewer", originUrl.origin);
  target.searchParams.set("popout", "1");
  return target.toString();
}

function buildMediaPreviewUrl(baseUrl) {
  let originUrl;
  try {
    originUrl = new URL(baseUrl);
  } catch {
    throw new Error("独立媒体预览窗口需要有效的本机应用地址");
  }
  if (!["http:", "https:"].includes(originUrl.protocol) || !LOOPBACK_HOSTS.has(originUrl.hostname.toLowerCase())) {
    throw new Error("独立媒体预览窗口只允许加载本机应用地址");
  }
  const target = new URL("/media-preview", originUrl.origin);
  target.searchParams.set("popout", "1");
  return target.toString();
}

function isLoopbackHostName(hostname) {
  const host = String(hostname || "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  return (
    host === "localhost" ||
    host === "127.0.0.1" ||
    host === "::1" ||
    host.startsWith("127.")
  );
}

function validateMediaPreviewUrl(
  rawUrl,
  { account, username, allowVideoPreview = false, allowedLocalOrigins = null } = {}
) {
  if (typeof rawUrl !== "string") {
    throw new Error("独立媒体预览窗口仅允许本机 /api/ 媒体地址");
  }
  const trimmed = rawUrl.trim();
  if (!trimmed || trimmed.length > 2048 || /[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new Error("独立媒体预览窗口媒体地址无效");
  }
  if (trimmed.startsWith("//")) {
    throw new Error("独立媒体预览窗口禁止加载外部 URL");
  }

  let parsed;
  if (trimmed.startsWith("/")) {
    if (!trimmed.startsWith("/api/")) {
      throw new Error("独立媒体预览窗口仅允许加载本机 /api/ 媒体接口");
    }
    try {
      parsed = new URL(trimmed, "http://127.0.0.1");
    } catch {
      throw new Error("独立媒体预览窗口媒体地址格式无效");
    }
  } else {
    try {
      parsed = new URL(trimmed);
    } catch {
      throw new Error("独立媒体预览窗口媒体地址格式无效");
    }
    const protocol = String(parsed.protocol || "").toLowerCase();
    if (protocol !== "http:" && protocol !== "https:") {
      throw new Error(`独立媒体预览窗口不支持协议：${protocol || "unknown"}`);
    }
    if (!isLoopbackHostName(parsed.hostname)) {
      throw new Error("独立媒体预览窗口禁止加载外部 URL");
    }
    if (allowedLocalOrigins && allowedLocalOrigins.size > 0 && !allowedLocalOrigins.has(parsed.origin)) {
      throw new Error("独立媒体预览窗口禁止加载非当前本机服务的媒体地址");
    }
  }

  const pathname = parsed.pathname;
  const isVideoPreviewPath = allowVideoPreview && VIDEO_PREVIEW_PATH_RE.test(pathname);
  if (!ALLOWED_MEDIA_PREVIEW_PATHS.has(pathname) && !isVideoPreviewPath) {
    throw new Error(`独立媒体预览窗口不允许访问媒体路径：${pathname}`);
  }

  const accounts = parsed.searchParams.getAll("account");
  if (accounts.length !== 1 || accounts[0] !== account) {
    throw new Error("媒体地址账号与当前独立媒体预览窗口不一致");
  }

  const usernames = parsed.searchParams.getAll("username");
  if (isVideoPreviewPath) {
    if (usernames.length > 1 || (usernames.length === 1 && usernames[0] !== username)) {
      throw new Error("媒体地址会话与当前独立媒体预览窗口不一致");
    }
  } else if (usernames.length !== 1 || usernames[0] !== username) {
    throw new Error("媒体地址会话与当前独立媒体预览窗口不一致");
  }

  return `${parsed.pathname}${parsed.search}`;
}

function validateMediaPreviewPayload(payload, { allowedLocalOrigins = null } = {}) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("无效的媒体预览参数");
  }
  const target = validateSessionTarget({ account: payload.account, username: payload.username });
  if (!Array.isArray(payload.items) || payload.items.length === 0) {
    throw new Error("媒体预览列表为空，无法打开独立窗口");
  }
  if (payload.items.length > MAX_MEDIA_PREVIEW_ITEMS) {
    throw new Error(`媒体预览列表数量超过上限（最多 ${MAX_MEDIA_PREVIEW_ITEMS} 项）`);
  }

  const items = [];
  for (let i = 0; i < payload.items.length; i += 1) {
    const raw = payload.items[i];
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      throw new Error("媒体预览列表包含无效条目");
    }
    const kind = sanitizeForwardString(raw.kind, 16).trim().toLowerCase();
    if (!ALLOWED_MEDIA_PREVIEW_KINDS.has(kind)) {
      throw new Error(`不支持的媒体预览类型：${kind || "unknown"}`);
    }
    const url = validateMediaPreviewUrl(raw.url, {
      account: target.account,
      username: target.username,
      allowVideoPreview: kind === "video",
      allowedLocalOrigins,
    });
    const rawPoster = typeof raw.posterUrl === "string" ? raw.posterUrl.trim() : "";
    const posterUrl =
      kind === "video" && rawPoster
        ? validateMediaPreviewUrl(rawPoster, {
            account: target.account,
            username: target.username,
            allowVideoPreview: false,
            allowedLocalOrigins,
          })
        : "";
    const id = sanitizeForwardString(raw.id, 256).trim() || `${kind}:${i}:${url}`;
    const messageId = sanitizeForwardString(raw.messageId, 256).trim();
    const label = sanitizeForwardString(raw.label, 256).trim();
    const defaultFileName = sanitizeForwardString(raw.defaultFileName, 180).trim();
    const createTimeRaw = Number(raw.createTime || 0);
    const createTime = Number.isFinite(createTimeRaw) && createTimeRaw >= 0 ? createTimeRaw : 0;

    items.push({
      id,
      kind,
      url,
      posterUrl,
      messageId,
      label,
      defaultFileName,
      createTime,
    });
  }

  const rawIndex = payload.currentIndex === undefined ? 0 : Number(payload.currentIndex);
  if (!Number.isInteger(rawIndex) || rawIndex < 0 || rawIndex >= items.length) {
    throw new RangeError("媒体预览当前索引超出范围");
  }

  const sanitized = {
    account: target.account,
    username: target.username,
    conversationName: sanitizeForwardString(payload.conversationName, 256).trim(),
    privacyMode: Boolean(payload.privacyMode),
    currentIndex: rawIndex,
    items,
  };

  const bytes = Buffer.byteLength(JSON.stringify(sanitized), "utf8");
  if (bytes > MAX_MEDIA_PREVIEW_PAYLOAD_BYTES) {
    throw new Error("媒体预览内容超过独立窗口传输上限");
  }
  return sanitized;
}

function sanitizeForwardString(value, maxLen) {
  if (value == null) return "";
  if (typeof value !== "string") return "";
  return value.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, "").slice(0, maxLen);
}

function sanitizeForwardRelativeApiUrl(value) {
  const raw = sanitizeForwardString(value, 2048).trim();
  if (!raw) return "";
  if (raw.startsWith("/api/") && !raw.startsWith("//")) return raw;
  return "";
}

function sanitizeForwardExternalUrl(value) {
  const raw = sanitizeForwardString(value, 2048).trim();
  if (!raw || !URL.canParse(raw)) return "";
  const parsed = new URL(raw);
  if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed.toString();
  return "";
}

function validateForwardViewerPayload(payload) {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("无效的合并转发内容");
  }
  const account = typeof payload.account === "string" ? payload.account.trim() : "";
  if (!account || account === "." || account === ".." || account.length > 256 || /[\x00-\x1f\x7f/\\]/.test(account)) {
    throw new Error("无效的账号标识，无法打开独立合并转发窗口");
  }
  if (!Array.isArray(payload.records) || payload.records.length === 0) {
    throw new Error("合并转发子记录为空，无法打开独立窗口");
  }

  let totalRecords = 0;
  const sanitizeList = (list, depth) => {
    if (!Array.isArray(list)) return [];
    const out = [];
    for (const raw of list) {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
      totalRecords += 1;
      if (totalRecords > MAX_FORWARD_RECORDS) {
        throw new Error(`合并转发子记录数量超过上限（最多 ${MAX_FORWARD_RECORDS} 条）`);
      }
      const renderTypeRaw = sanitizeForwardString(raw.renderType, 32).trim() || "text";
      const renderType = ALLOWED_FORWARD_RENDER_TYPES.has(renderTypeRaw) ? renderTypeRaw : "text";
      const senderDisplayName = sanitizeForwardString(raw.senderDisplayName || raw.sourcename, 256).trim();
      const fullTime = sanitizeForwardString(raw.fullTime || raw.sourcetime, 128).trim();
      const item = {
        id: sanitizeForwardString(raw.id, 128).trim(),
        renderType,
        senderDisplayName,
        sourcename: sanitizeForwardString(raw.sourcename || senderDisplayName, 256).trim(),
        fullTime,
        sourcetime: sanitizeForwardString(raw.sourcetime || fullTime, 128).trim(),
        content: sanitizeForwardString(raw.content, 65536),
        title: sanitizeForwardString(raw.title, 512).trim(),
        from: sanitizeForwardString(raw.from, 256).trim(),
        url: sanitizeForwardExternalUrl(raw.url),
        linkType: sanitizeForwardString(raw.linkType, 64).trim(),
        voiceTranscript: sanitizeForwardString(raw.voiceTranscript, 65536),
        voiceDuration: sanitizeForwardString(raw.voiceDuration, 32).trim(),
        videoDuration: sanitizeForwardString(raw.videoDuration, 32).trim(),
        senderAvatar: sanitizeForwardRelativeApiUrl(raw.senderAvatar),
        imageUrl: sanitizeForwardRelativeApiUrl(raw.imageUrl),
        emojiUrl: sanitizeForwardRelativeApiUrl(raw.emojiUrl),
        videoThumbUrl: sanitizeForwardRelativeApiUrl(raw.videoThumbUrl),
        videoUrl: sanitizeForwardRelativeApiUrl(raw.videoUrl),
        preview: sanitizeForwardRelativeApiUrl(raw.preview),
      };
      if (renderType === "quote" && raw.quote && typeof raw.quote === "object" && !Array.isArray(raw.quote)) {
        item.quote = {
          kind: sanitizeForwardString(raw.quote.kind, 32).trim(),
          label: sanitizeForwardString(raw.quote.label, 512).trim(),
          duration: sanitizeForwardString(raw.quote.duration, 32).trim(),
          thumbUrl: sanitizeForwardRelativeApiUrl(raw.quote.thumbUrl),
        };
      }
      if (renderType === "chatHistory") {
        item.previewLines = Array.isArray(raw.previewLines)
          ? raw.previewLines.slice(0, 20).map(line => sanitizeForwardString(line, 512).trim()).filter(Boolean)
          : [];
        const nestedSource = Array.isArray(raw.children)
          ? raw.children
          : (Array.isArray(raw.records) ? raw.records : []);
        item.children = depth < MAX_FORWARD_DEPTH ? sanitizeList(nestedSource, depth + 1) : [];
      }
      out.push(item);
    }
    return out;
  };

  const sanitizedRecords = sanitizeList(payload.records, 0);
  if (sanitizedRecords.length === 0) {
    throw new Error("合并转发子记录为空，无法打开独立窗口");
  }

  const sanitized = {
    account,
    title: sanitizeForwardString(payload.title, 256).trim() || "聊天记录",
    isChatRoom: Boolean(payload.isChatRoom),
    privacyMode: Boolean(payload.privacyMode),
    records: sanitizedRecords,
  };

  const bytes = Buffer.byteLength(JSON.stringify(sanitized), "utf8");
  if (bytes > MAX_FORWARD_PAYLOAD_BYTES) {
    throw new Error("合并转发内容超过独立窗口传输上限");
  }
  return sanitized;
}

function createWindowManager({
  BrowserWindow,
  dialog,
  globalShortcut,
  getMainWindow,
  getBaseUrl,
  getWindowIcon,
  getTitleBarOverlayOptions,
  initialBaseSurface,
  isMicaSupported,
  applyWindowMaterial: applyWindowMaterialOpt,
  preloadPath = path.join(__dirname, "preload.cjs"),
  getSettings,
  updateSettings,
  onSettingsChanged = () => {},
  isLocked = () => false,
  onMinimizeToTray = () => {},
  ensureTray = () => {},
  requestQuit = () => {},
  toggleMainWindow = () => {},
  setupChildWindowBranding = () => {},
  auxiliaryWindows = new Set(),
  getLockEpoch = null,
  logMain = () => {},
} = {}) {
  const popouts = new Map();
  const forwardWindows = new Map();
  let mediaPreviewEntry = null;
  const hiddenForLock = new Set();
  let closePromptOpen = false;
  let lockEpoch = 0;
  let trayBalloonShown = false;
  let currentTheme = "light";
  let currentBaseSurface = validateWindowBaseSurface(
    initialBaseSurface !== undefined ? initialBaseSurface : getSettings?.()?.windowBaseSurface,
    DEFAULT_WINDOW_BASE_SURFACE
  );
  let registeredHotkey = null;
  let hotkeyError = "";

  const checkMicaSupported =
    typeof isMicaSupported === "function" ? isMicaSupported : () => isWin11MicaSupported();

  const applySurfaceMaterial =
    typeof applyWindowMaterialOpt === "function"
      ? (win, opts = {}) =>
          applyWindowMaterialOpt(win, {
            ...opts,
            supported: opts.supported !== undefined ? opts.supported : Boolean(checkMicaSupported()),
          })
      : (win, opts = {}) =>
          applyWindowMaterial(win, {
            ...opts,
            supported: opts.supported !== undefined ? opts.supported : Boolean(checkMicaSupported()),
          });

  const resolveTitleBarOverlayOptions = (theme) => {
    if (typeof getTitleBarOverlayOptions === "function") {
      return getTitleBarOverlayOptions(theme);
    }
    const normalized = normalizeWindowTheme(theme);
    return {
      color: "rgba(0, 0, 0, 0)",
      symbolColor: normalized === "dark" ? "#d0d0d0" : "#111111",
      height: WINDOW_MATERIAL_TITLEBAR_HEIGHT,
    };
  };

  function syncManagedSurfaceWindows({ updateOverlay = false } = {}) {
    const overlay = updateOverlay ? resolveTitleBarOverlayOptions(currentTheme) : null;
    const supported = Boolean(checkMicaSupported());
    const errors = [];
    for (const win of [...getPopoutWindows(), ...getForwardViewerWindows()]) {
      if (!win || win.isDestroyed?.()) continue;
      try {
        if (updateOverlay && typeof win.setTitleBarOverlay === "function") {
          win.setTitleBarOverlay(overlay);
        }
        applySurfaceMaterial(win, {
          baseSurface: currentBaseSurface,
          theme: currentTheme,
          isMediaPreview: false,
          supported,
        });
      } catch (error) {
        logMain(`[window-manager] failed to sync window material/theme for window ${win.id}: ${error?.message || error}`);
        errors.push(error);
      }
    }
    if (errors.length) {
      throw new AggregateError(errors, "有独立窗口未能同步外观材质");
    }
  }

  const currentLockEpoch = () => (typeof getLockEpoch === "function" ? Number(getLockEpoch()) : lockEpoch);

  function hideMainToTray(win, { remember = false, onShowBalloon = null } = {}) {
    if (!ensureTray()) throw new Error("系统托盘不可用，主窗口未隐藏");
    if (remember) {
      updateSettings({ closeBehavior: "tray" });
      onSettingsChanged({ closeBehavior: "tray" });
    }
    win.setSkipTaskbar(true);
    try {
      win.hide();
    } catch (error) {
      win.setSkipTaskbar(false);
      throw error;
    }
    onMinimizeToTray();
    if (onShowBalloon && !trayBalloonShown) {
      trayBalloonShown = true;
      onShowBalloon();
    }
  }

  function handleMainWindowClose(event, win, { isQuitting = false, onShowBalloon = null } = {}) {
    if (isQuitting) return;
    const { closeBehavior: behavior } = getSettings();
    event.preventDefault();
    if (behavior === "quit") {
      requestQuit();
      return;
    }

    const report = error => {
      logMain(`[window-manager] close action failed: ${error.message}`);
      dialog.showErrorBox("xwechat", error.message);
    };
    if (behavior === "tray") {
      try { hideMainToTray(win, { onShowBalloon }); } catch (error) { report(error); }
      return;
    }

    if (closePromptOpen) return;
    closePromptOpen = true;
    const epoch = lockEpoch;

    return Promise.resolve()
      .then(() =>
        dialog.showMessageBox(win, {
          type: "question",
          title: "关闭 xwechat",
          message: "关闭主窗口时要执行什么操作？",
          detail: "选择“最小化到托盘”后，新消息通知将继续在后台运行。",
          buttons: ["最小化到托盘", "直接退出", "取消"],
          defaultId: 0,
          cancelId: 2,
          noLink: true,
          checkboxLabel: "记住我的选择，不再提示",
          checkboxChecked: false,
        })
      )
      .then(({ response, checkboxChecked: remember }) => {
        if (win.isDestroyed() || isLocked() || epoch !== lockEpoch || getSettings().closeBehavior !== "ask") return;
        if (response === 0) {
          hideMainToTray(win, { remember, onShowBalloon });
        } else if (response === 1) {
          if (remember) {
            updateSettings({ closeBehavior: "quit" });
            onSettingsChanged({ closeBehavior: "quit" });
          }
          requestQuit();
        }
      })
      .catch(report)
      .finally(() => {
        closePromptOpen = false;
      });
  }

  async function openSessionChatWindow(payload) {
    if (isLocked()) throw new Error("锁定时无法打开独立会话窗口");
    const target = validateSessionTarget(payload);
    const existing = popouts.get(target.key);
    if (existing && !existing.isDestroyed()) {
      if (existing.__sessionLoad) await existing.__sessionLoad;
      if (existing.isDestroyed() || isLocked()) throw new Error("独立会话窗口已关闭或应用已锁定");
      if (existing.isMinimized()) existing.restore();
      existing.show();
      existing.focus();
      return {
        ok: true,
        created: false,
        key: target.key,
        windowId: existing.id,
      };
    }

    const popoutUrl = buildPopoutUrl(getBaseUrl(), target);
    const windowIcon = typeof getWindowIcon === "function" ? getWindowIcon() : undefined;
    const titleOverlay = resolveTitleBarOverlayOptions(currentTheme);
    const supported = Boolean(checkMicaSupported());
    const backgroundColor = getWindowSurfaceBackgroundColor({
      baseSurface: currentBaseSurface,
      theme: currentTheme,
      supported,
    });

    const win = new BrowserWindow({
      icon: windowIcon,
      title: "xwechat",
      show: false,
      width: 560,
      height: 720,
      minWidth: 420,
      minHeight: 500,
      titleBarStyle: "hidden",
      titleBarOverlay: titleOverlay,
      backgroundColor,
      webPreferences: {
        preload: preloadPath,
        contextIsolation: true,
        nodeIntegration: false,
        additionalArguments: ["--xwechat-session-window"],
        devTools: true,
      },
    });
    applySurfaceMaterial(win, {
      baseSurface: currentBaseSurface,
      theme: currentTheme,
      isMediaPreview: false,
      supported,
    });

    win.__sessionKey = target.key;
    win.__sessionAccount = target.account;
    win.__sessionUsername = target.username;
    popouts.set(target.key, win);

    // Session drafts and in-flight attachments belong to this renderer until app exit.
    win.on("close", event => {
      event.preventDefault();
      hiddenForLock.delete(win);
      win.hide();
    });
    win.on("closed", () => {
      hiddenForLock.delete(win);
      if (popouts.get(target.key) === win) {
        popouts.delete(target.key);
      }
    });

    win.__sessionLoad = (async () => {
      try {
        setupChildWindowBranding(win, windowIcon);
        for (const name of ["will-navigate", "will-redirect"]) {
          win.webContents.on(name, event => {
            if (event.url !== popoutUrl) event.preventDefault();
          });
        }
        win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
        await win.loadURL(popoutUrl);
        if (win.isDestroyed() || isLocked()) throw new Error("独立会话窗口已关闭或应用已锁定");
        win.__sessionLoad = null;
        win.show();
      } catch (error) {
        if (!win.isDestroyed()) win.destroy();
        throw new Error("无法加载独立会话窗口", { cause: error });
      }
    })();
    await win.__sessionLoad;

    return {
      ok: true,
      created: true,
      key: target.key,
      windowId: win.id,
    };
  }

  async function openForwardViewerWindow(rawPayload, { expectedLockEpoch } = {}) {
    if (isLocked()) throw new Error("锁定时无法打开独立合并转发窗口");
    const openEpoch = expectedLockEpoch !== undefined ? Number(expectedLockEpoch) : currentLockEpoch();
    const sanitized = validateForwardViewerPayload(rawPayload);
    const viewerUrl = buildForwardViewerUrl(getBaseUrl());
    const windowIcon = typeof getWindowIcon === "function" ? getWindowIcon() : undefined;
    const titleOverlay = resolveTitleBarOverlayOptions(currentTheme);
    const supported = Boolean(checkMicaSupported());
    const backgroundColor = getWindowSurfaceBackgroundColor({
      baseSurface: currentBaseSurface,
      theme: currentTheme,
      supported,
    });

    const win = new BrowserWindow({
      icon: windowIcon,
      title: "聊天记录 - xwechat",
      show: false,
      width: 640,
      height: 760,
      minWidth: 440,
      minHeight: 460,
      titleBarStyle: "hidden",
      titleBarOverlay: titleOverlay,
      backgroundColor,
      webPreferences: {
        preload: preloadPath,
        contextIsolation: true,
        nodeIntegration: false,
        additionalArguments: ["--xwechat-forward-window"],
        devTools: true,
      },
    });
    applySurfaceMaterial(win, {
      baseSurface: currentBaseSurface,
      theme: currentTheme,
      isMediaPreview: false,
      supported,
    });

    const entry = {
      payload: sanitized,
      account: sanitized.account,
      lockEpoch: openEpoch,
      loaded: false,
      viewerUrl,
    };
    win.__forwardViewerAccount = sanitized.account;
    win.__forwardViewerLockEpoch = openEpoch;
    win.__forwardViewerUrl = viewerUrl;
    forwardWindows.set(win, entry);
    auxiliaryWindows.add(win);

    const cleanupEntry = () => {
      auxiliaryWindows.delete(win);
      const current = forwardWindows.get(win);
      if (current) {
        current.payload = null;
        forwardWindows.delete(win);
      }
    };
    win.once("closed", cleanupEntry);

    try {
      setupChildWindowBranding(win, windowIcon);
      for (const name of ["will-navigate", "will-redirect"]) {
        win.webContents.on(name, (event, navUrl) => {
          const targetUrl = typeof event?.url === "string" ? event.url : navUrl;
          if (targetUrl !== viewerUrl) event.preventDefault();
        });
      }
      win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
      await win.loadURL(viewerUrl);
      if (win.isDestroyed() || isLocked() || currentLockEpoch() !== openEpoch || !forwardWindows.has(win)) {
        cleanupEntry();
        if (!win.isDestroyed()) win.destroy();
        throw new Error("独立合并转发窗口已关闭或应用已锁定");
      }
      entry.loaded = true;
      win.show();
      win.focus();
      return {
        ok: true,
        windowId: win.id,
        lockEpoch: openEpoch,
      };
    } catch (error) {
      cleanupEntry();
      if (!win.isDestroyed()) win.destroy();
      if (error?.message === "独立合并转发窗口已关闭或应用已锁定") throw error;
      throw new Error("无法加载独立合并转发窗口", { cause: error });
    }
  }

  function getForwardViewerWindows() {
    const result = [];
    for (const [win, entry] of [...forwardWindows.entries()]) {
      if (!win || win.isDestroyed?.()) {
        if (entry) entry.payload = null;
        forwardWindows.delete(win);
        auxiliaryWindows.delete(win);
        continue;
      }
      result.push(win);
    }
    return result;
  }

  function getForwardViewerContext(win) {
    if (isLocked()) throw new Error("应用已锁定，暂不能读取合并转发内容");
    const entry = forwardWindows.get(win);
    if (!entry || !entry.payload || !win || win.isDestroyed?.() || entry.lockEpoch !== currentLockEpoch()) {
      if (entry) {
        entry.payload = null;
        forwardWindows.delete(win);
      }
      if (win) auxiliaryWindows.delete(win);
      throw new Error("合并转发窗口内容已失效");
    }
    return JSON.parse(JSON.stringify(entry.payload));
  }

  function setForwardViewerPrivacyMode(enabled) {
    const next = Boolean(enabled);
    for (const [win, entry] of [...forwardWindows.entries()]) {
      if (!win || win.isDestroyed?.()) {
        if (entry) entry.payload = null;
        forwardWindows.delete(win);
        auxiliaryWindows.delete(win);
        continue;
      }
      if (entry?.payload) entry.payload.privacyMode = next;
      try {
        win.webContents?.send?.("forward-viewer:privacy-changed", next);
      } catch {
        logMain(`[window-manager] failed to sync privacy mode to forward window ${win.id}`);
      }
    }
  }

  function clearForwardViewerWindows(reason = "cleared") {
    const errors = [];
    for (const [win, entry] of [...forwardWindows.entries()]) {
      if (entry) entry.payload = null;
      forwardWindows.delete(win);
      auxiliaryWindows.delete(win);
      if (!win || win.isDestroyed?.()) continue;
      try {
        win.webContents?.send?.("forward-viewer:clear", { reason });
      } catch (error) {
        logMain(`[window-manager] failed to notify clear (${reason}) to forward window ${win.id}: ${error?.message || error}`);
      }
      if (reason === "lock") {
        try {
          win.webContents?.closeDevTools?.();
        } catch (error) {
          logMain(`[window-manager] failed to close DevTools for forward window ${win.id}: ${error?.message || error}`);
        }
      }
      try {
        win.hide?.();
      } catch (error) {
        errors.push(error);
      }
      try {
        win.destroy();
      } catch (error) {
        errors.push(error);
      }
    }
    if (errors.length) {
      throw new AggregateError(errors, "有独立合并转发窗口未能清理");
    }
  }

  async function openMediaPreviewWindow(rawPayload, { expectedLockEpoch, allowedLocalOrigins = null } = {}) {
    if (isLocked()) throw new Error("锁定时无法打开独立媒体预览窗口");
    const openEpoch = expectedLockEpoch !== undefined ? Number(expectedLockEpoch) : currentLockEpoch();
    const sanitized = validateMediaPreviewPayload(rawPayload, { allowedLocalOrigins });
    const viewerUrl = buildMediaPreviewUrl(getBaseUrl());

    // Singleton reuse when an unlocked, loaded media preview window is already open in the same epoch.
    if (mediaPreviewEntry?.win && !mediaPreviewEntry.win.isDestroyed?.()) {
      const existingWin = mediaPreviewEntry.win;
      if (mediaPreviewEntry.loaded && mediaPreviewEntry.lockEpoch === openEpoch) {
        mediaPreviewEntry.payload = sanitized;
        mediaPreviewEntry.account = sanitized.account;
        mediaPreviewEntry.username = sanitized.username;
        mediaPreviewEntry.lockEpoch = openEpoch;
        existingWin.__mediaPreviewAccount = sanitized.account;
        existingWin.__mediaPreviewUsername = sanitized.username;
        existingWin.__mediaPreviewLockEpoch = openEpoch;
        auxiliaryWindows.add(existingWin);
        try {
          existingWin.webContents?.send?.("media-preview:context", JSON.parse(JSON.stringify(sanitized)));
        } catch (error) {
          logMain(`[window-manager] failed to push context to media preview window ${existingWin.id}: ${error?.message || error}`);
          throw new Error("无法同步媒体预览内容到独立窗口", { cause: error });
        }
        if (existingWin.isMinimized?.()) existingWin.restore?.();
        existingWin.show();
        existingWin.focus();
        return {
          ok: true,
          created: false,
          windowId: existingWin.id,
          lockEpoch: openEpoch,
        };
      }
      clearMediaPreviewWindow("replaced");
    }

    const windowIcon = typeof getWindowIcon === "function" ? getWindowIcon() : undefined;
    const titleOverlay =
      typeof getTitleBarOverlayOptions === "function"
        ? getTitleBarOverlayOptions(currentTheme)
        : undefined;

    const win = new BrowserWindow({
      icon: windowIcon,
      title: "媒体预览 - xwechat",
      show: false,
      width: 960,
      height: 720,
      minWidth: 560,
      minHeight: 420,
      titleBarStyle: "hidden",
      titleBarOverlay: titleOverlay,
      backgroundColor: currentTheme === "dark" ? "#111111" : "#181818",
      webPreferences: {
        preload: preloadPath,
        contextIsolation: true,
        nodeIntegration: false,
        additionalArguments: ["--xwechat-media-preview-window"],
        devTools: true,
      },
    });

    const entry = {
      win,
      payload: sanitized,
      account: sanitized.account,
      username: sanitized.username,
      lockEpoch: openEpoch,
      loaded: false,
      viewerUrl,
    };
    win.__mediaPreviewAccount = sanitized.account;
    win.__mediaPreviewUsername = sanitized.username;
    win.__mediaPreviewLockEpoch = openEpoch;
    win.__mediaPreviewUrl = viewerUrl;
    mediaPreviewEntry = entry;
    auxiliaryWindows.add(win);

    const cleanupEntry = () => {
      auxiliaryWindows.delete(win);
      if (mediaPreviewEntry?.win === win) {
        mediaPreviewEntry.payload = null;
        mediaPreviewEntry = null;
      }
      win.__mediaPreviewAccount = "";
      win.__mediaPreviewUsername = "";
    };
    win.once("closed", cleanupEntry);

    try {
      setupChildWindowBranding(win, windowIcon);
      for (const name of ["will-navigate", "will-redirect"]) {
        win.webContents.on(name, (event, navUrl) => {
          const targetUrl = typeof event?.url === "string" ? event.url : navUrl;
          if (targetUrl !== viewerUrl) event.preventDefault();
        });
      }
      win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
      await win.loadURL(viewerUrl);
      if (
        win.isDestroyed() ||
        isLocked() ||
        currentLockEpoch() !== openEpoch ||
        mediaPreviewEntry !== entry
      ) {
        cleanupEntry();
        if (!win.isDestroyed()) win.destroy();
        throw new Error("独立媒体预览窗口已关闭或应用已锁定");
      }
      entry.loaded = true;
      win.show();
      win.focus();
      return {
        ok: true,
        created: true,
        windowId: win.id,
        lockEpoch: openEpoch,
      };
    } catch (error) {
      cleanupEntry();
      if (!win.isDestroyed()) win.destroy();
      if (error?.message === "独立媒体预览窗口已关闭或应用已锁定") throw error;
      throw new Error("无法加载独立媒体预览窗口", { cause: error });
    }
  }

  function getMediaPreviewWindow() {
    if (!mediaPreviewEntry) return null;
    const { win } = mediaPreviewEntry;
    if (!win || win.isDestroyed?.()) {
      mediaPreviewEntry.payload = null;
      mediaPreviewEntry = null;
      if (win) auxiliaryWindows.delete(win);
      return null;
    }
    return win;
  }

  function getMediaPreviewContext(win) {
    if (isLocked()) throw new Error("应用已锁定，暂不能读取媒体预览内容");
    const entry = mediaPreviewEntry;
    if (
      !entry ||
      entry.win !== win ||
      !entry.payload ||
      !win ||
      win.isDestroyed?.() ||
      entry.lockEpoch !== currentLockEpoch()
    ) {
      if (entry && entry.win === win) {
        entry.payload = null;
        mediaPreviewEntry = null;
      }
      if (win) {
        auxiliaryWindows.delete(win);
        win.__mediaPreviewAccount = "";
        win.__mediaPreviewUsername = "";
      }
      throw new Error("独立媒体预览窗口内容已失效");
    }
    return JSON.parse(JSON.stringify(entry.payload));
  }

  function clearMediaPreviewWindow(reason = "cleared") {
    const entry = mediaPreviewEntry;
    if (!entry) return;
    mediaPreviewEntry = null;
    entry.payload = null;
    const { win } = entry;
    if (win) {
      auxiliaryWindows.delete(win);
      win.__mediaPreviewAccount = "";
      win.__mediaPreviewUsername = "";
    }
    if (!win || win.isDestroyed?.()) return;

    const errors = [];
    try {
      win.webContents?.send?.("media-preview:clear", { reason });
    } catch (error) {
      logMain(`[window-manager] failed to notify clear (${reason}) to media preview window ${win.id}: ${error?.message || error}`);
    }
    if (reason === "lock") {
      try {
        win.webContents?.closeDevTools?.();
      } catch (error) {
        logMain(`[window-manager] failed to close DevTools for media preview window ${win.id}: ${error?.message || error}`);
      }
    }
    try {
      win.hide?.();
    } catch (error) {
      errors.push(error);
    }
    try {
      win.destroy();
    } catch (error) {
      errors.push(error);
    }
    if (errors.length) {
      throw new AggregateError(errors, "独立媒体预览窗口未能清理");
    }
  }

  function getPopoutWindows() {
    const result = [];
    for (const [key, win] of [...popouts.entries()]) {
      if (!win || win.isDestroyed?.()) {
        popouts.delete(key);
        continue;
      }
      result.push(win);
    }
    return result;
  }

  function cancelPendingOpens() {
    const errors = [];
    // Only a window that has never been shown can be discarded without losing a draft.
    for (const win of getPopoutWindows()) {
      if (win.__sessionLoad) {
        try {
          win.destroy();
        } catch (error) {
          logMain(`[window-manager] failed to destroy pending popout window ${win.id}: ${error?.message || error}`);
          errors.push(error);
        }
      }
    }
    for (const [win, entry] of [...forwardWindows.entries()]) {
      if (!entry?.loaded) {
        if (entry) entry.payload = null;
        forwardWindows.delete(win);
        auxiliaryWindows.delete(win);
        if (win && !win.isDestroyed?.()) {
          try {
            win.destroy();
          } catch (error) {
            logMain(`[window-manager] failed to destroy pending forward window ${win.id}: ${error?.message || error}`);
            errors.push(error);
          }
        }
      }
    }
    if (mediaPreviewEntry && !mediaPreviewEntry.loaded) {
      try {
        clearMediaPreviewWindow("cancel-pending");
      } catch (error) {
        logMain(`[window-manager] failed to destroy pending media preview window: ${error?.message || error}`);
        if (error instanceof AggregateError) errors.push(...error.errors);
        else errors.push(error);
      }
    }
    if (errors.length) {
      throw new AggregateError(errors, "有待打开的独立窗口未能取消");
    }
  }

  function setPopoutsLocked(locked) {
    const errors = [];
    if (locked) {
      ++lockEpoch;
      try {
        clearForwardViewerWindows("lock");
      } catch (error) {
        if (error instanceof AggregateError) errors.push(...error.errors);
        else errors.push(error);
      }
      try {
        clearMediaPreviewWindow("lock");
      } catch (error) {
        if (error instanceof AggregateError) errors.push(...error.errors);
        else errors.push(error);
      }
      for (const win of getPopoutWindows()) {
        try {
          if (win.__sessionLoad) win.destroy();
          else if (win.isVisible()) {
            win.hide();
            hiddenForLock.add(win);
          }
        } catch (error) {
          errors.push(error);
        }
      }
    } else if (!isLocked()) {
      for (const win of hiddenForLock) {
        try {
          if (!win.isDestroyed()) win.showInactive();
          hiddenForLock.delete(win);
        } catch (error) {
          errors.push(error);
        }
      }
    }
    if (errors.length) throw new AggregateError(errors, locked ? "有独立会话窗口未能隐藏" : "有独立会话窗口未能恢复");
  }

  function closeAllPopouts() {
    const errors = [];
    try {
      clearForwardViewerWindows("dispose");
    } catch (error) {
      logMain(`[window-manager] failed to clear forward windows on closeAllPopouts: ${error?.message || error}`);
      if (error instanceof AggregateError) errors.push(...error.errors);
      else errors.push(error);
    }
    try {
      clearMediaPreviewWindow("dispose");
    } catch (error) {
      logMain(`[window-manager] failed to clear media preview window on closeAllPopouts: ${error?.message || error}`);
      if (error instanceof AggregateError) errors.push(...error.errors);
      else errors.push(error);
    }
    for (const win of getPopoutWindows()) {
      try {
        win.destroy();
      } catch (error) {
        logMain(`[window-manager] failed to destroy popout window ${win.id}: ${error?.message || error}`);
        errors.push(error);
      }
    }
    popouts.clear();
    if (errors.length) {
      throw new AggregateError(errors, "有独立窗口未能清理");
    }
  }

  function broadcastToAllWindows(channel, payload) {
    const targets = [];
    const mainWin = getMainWindow?.();
    if (mainWin && !mainWin.isDestroyed?.()) targets.push(mainWin);
    for (const win of getPopoutWindows()) targets.push(win);
    for (const win of getForwardViewerWindows()) targets.push(win);
    const mediaWin = getMediaPreviewWindow();
    if (mediaWin) targets.push(mediaWin);
    for (const win of targets) {
      try {
        win.webContents.send(channel, payload);
      } catch {
        logMain(`[window-manager] failed to send ${channel} to window ${win.id}`);
      }
    }
  }

  function setTheme(theme) {
    currentTheme = normalizeWindowTheme(theme);
    syncManagedSurfaceWindows({ updateOverlay: true });
    return currentTheme;
  }

  function getTheme() {
    return currentTheme;
  }

  function setBaseSurface(surface) {
    if (surface === undefined) {
      throw new TypeError("窗口底层材质必须为字符串（clear / solid）");
    }
    currentBaseSurface = validateWindowBaseSurface(surface);
    syncManagedSurfaceWindows({ updateOverlay: false });
    return currentBaseSurface;
  }

  function getBaseSurface() {
    return currentBaseSurface;
  }

  function adoptHotkey(next) {
    const previous = registeredHotkey;
    registeredHotkey = next;
    hotkeyError = "";
    if (!previous) return;
    try {
      globalShortcut.unregister(previous.accelerator);
    } catch (error) {
      hotkeyError = `无法释放旧快捷键 ${previous.accelerator}：${error.message}`;
      logMain(`[window-manager] ${hotkeyError}`);
    }
  }

  function applyGlobalHotkey(rawAccelerator, { persist = true, reservedAccelerators = [] } = {}) {
    if (typeof rawAccelerator !== "string") throw new TypeError("全局快捷键必须为字符串");
    const validated = validateHotkeyAccelerator(rawAccelerator);
    const identity = acceleratorIdentity(validated);
    const reserved = new Set(reservedAccelerators.map(acceleratorIdentity));

    if (validated && reserved.has(identity)) {
      throw new Error(`快捷键 ${validated} 与应用内置快捷方式或应用锁快捷键冲突，请更换其他组合键`);
    }

    if (!validated) {
      if (persist) {
        updateSettings({ globalShowHideHotkey: "" });
      }
      adoptHotkey(null);
      if (persist) onSettingsChanged({ globalShowHideHotkey: "" });
      return { hotkey: "", registered: false, error: hotkeyError };
    }

    if (registeredHotkey?.identity === identity) {
      if (persist) {
        updateSettings({ globalShowHideHotkey: validated });
        onSettingsChanged({ globalShowHideHotkey: validated });
      }
      hotkeyError = "";
      return { hotkey: validated, registered: true, error: "" };
    }

    const next = { accelerator: validated, identity };
    let ok;
    try {
      ok = globalShortcut.register(validated, () => {
        if (registeredHotkey === next) toggleMainWindow("global-hotkey");
      });
    } catch (error) {
      throw new Error(`注册全局快捷键 ${validated} 失败：${error.message}`, { cause: error });
    }
    if (!ok) {
      throw new Error(`全局快捷键 ${validated} 注册失败，可能已被系统或其他应用占用`);
    }

    // Keep the working shortcut until its replacement is registered and saved.
    try {
      if (persist) updateSettings({ globalShowHideHotkey: validated });
    } catch (error) {
      try {
        globalShortcut.unregister(validated);
      } catch (cleanupError) {
        throw new AggregateError([error, cleanupError], `${error.message}；同时无法释放候选快捷键：${cleanupError.message}`);
      }
      throw error;
    }
    adoptHotkey(next);
    if (persist) onSettingsChanged({ globalShowHideHotkey: validated });
    return { hotkey: validated, registered: true, error: hotkeyError };
  }

  function initGlobalHotkey({ reservedAccelerators = [] } = {}) {
    const persisted = String(getSettings?.()?.globalShowHideHotkey || "").trim();
    if (!persisted) {
      adoptHotkey(null);
      return getGlobalHotkeyStatus();
    }
    try {
      return applyGlobalHotkey(persisted, { persist: false, reservedAccelerators });
    } catch (err) {
      hotkeyError = err?.message || String(err);
      logMain(`[window-manager] failed to register persisted hotkey ${persisted}: ${hotkeyError}`);
      return getGlobalHotkeyStatus();
    }
  }

  function getGlobalHotkeyStatus() {
    const configured = String(getSettings?.()?.globalShowHideHotkey || "").trim();
    return {
      hotkey: configured,
      registered: !!configured && registeredHotkey?.identity === acceleratorIdentity(configured),
      error: hotkeyError,
    };
  }

  function dispose() {
    adoptHotkey(null);
    closeAllPopouts();
  }

  return {
    hideMainToTray,
    handleMainWindowClose,
    openSessionChatWindow,
    openForwardViewerWindow,
    getForwardViewerWindows,
    getForwardViewerContext,
    setForwardViewerPrivacyMode,
    clearForwardViewerWindows,
    openMediaPreviewWindow,
    getMediaPreviewWindow,
    getMediaPreviewContext,
    clearMediaPreviewWindow,
    cancelPendingOpens,
    getPopoutWindows,
    setPopoutsLocked,
    closeAllPopouts,
    broadcastToAllWindows,
    setTheme,
    getTheme,
    setBaseSurface,
    getBaseSurface,
    applyGlobalHotkey,
    initGlobalHotkey,
    getGlobalHotkeyStatus,
    dispose,
  };
}

module.exports = {
  WINDOW_MATERIAL_TITLEBAR_HEIGHT,
  SOLID_SURFACE_BG_LIGHT,
  SOLID_SURFACE_BG_DARK,
  CLEAR_SURFACE_BG_MICA,
  MAX_FORWARD_PAYLOAD_BYTES,
  MAX_FORWARD_RECORDS,
  MAX_FORWARD_DEPTH,
  MAX_MEDIA_PREVIEW_ITEMS,
  MAX_MEDIA_PREVIEW_PAYLOAD_BYTES,
  isWin11MicaSupported,
  getWindowSurfaceBackgroundColor,
  applyWindowMaterial,
  validateSessionTarget,
  buildPopoutUrl,
  buildForwardViewerUrl,
  buildMediaPreviewUrl,
  validateForwardViewerPayload,
  validateMediaPreviewUrl,
  validateMediaPreviewPayload,
  createWindowManager,
};
