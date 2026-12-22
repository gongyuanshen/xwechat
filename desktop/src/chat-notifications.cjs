const http = require("node:http");
const {
  isWithinQuietHours,
  createNotificationSoundPlayer,
} = require("./notification-sounds.cjs");

const POPUP_DEFAULT_WIDTH = 340;
const POPUP_DEFAULT_HEIGHT = 96;
const POPUP_MARGIN = 16;
const WINDOWS_NOTIFICATION_LIMIT = 20;
const NATIVE_TEST_RECEIPT_TIMEOUT_MS = 5000;
const TEST_PRESENTATION_CHANGED = "测试期间通知状态已变化，请重新测试";

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function resolveChatNotificationSoundRule(message) {
  if (!message || typeof message !== "object" || message.testNotification) return null;
  if (Array.isArray(message.matches) && message.matches.length > 0) return "keywordMatch";
  const isGroup = Boolean(message.is_group || String(message.username || "").endsWith("@chatroom"));
  if (!isGroup) return null;
  const mentioned = Array.isArray(message.matches)
    ? message.mentions_direct === true
    : message.mentions_me === true || message.mentions_direct === true;
  return mentioned ? "groupMention" : null;
}

function resolveBurstNotificationSoundRule(messages) {
  let rule = null;
  for (const msg of messages) {
    const candidate = resolveChatNotificationSoundRule(msg);
    if (candidate === "keywordMatch") return "keywordMatch";
    if (candidate === "groupMention") rule = "groupMention";
  }
  return rule;
}

function shouldNotifyMessage(message, settings, context = {}) {
  if (!message || typeof message !== "object") {
    return { allow: false, reason: "invalid_message" };
  }
  const username = String(message.username || "").trim();
  const account = String(message.account || "").trim();
  if (!username || !account) {
    return { allow: false, reason: "missing_identity" };
  }
  if (context.activeAccount && account !== context.activeAccount) {
    return { allow: false, reason: "account_mismatch" };
  }
  if (!settings || settings.enabled === false) {
    return { allow: false, reason: "disabled" };
  }
  if (settings.muted) {
    return { allow: false, reason: "muted" };
  }
  if (settings.quietHoursEnabled) {
    const now = context.now instanceof Date ? context.now : new Date(context.now ?? Date.now());
    if (isWithinQuietHours(now, settings.quietHoursStart, settings.quietHoursEnd)) {
      return { allow: false, reason: "quiet_hours" };
    }
  }

  const mode = String(settings.mode || "all").toLowerCase();
  const whitelist = Array.isArray(settings.whitelist) ? settings.whitelist : [];
  const blacklist = Array.isArray(settings.blacklist) ? settings.blacklist : [];

  if (mode === "whitelist" && !whitelist.includes(username)) {
    return { allow: false, reason: "not_in_whitelist" };
  }
  if (mode === "blacklist" && blacklist.includes(username)) {
    return { allow: false, reason: "in_blacklist" };
  }

  const isGroup = Boolean(message.is_group || username.endsWith("@chatroom"));
  const rule = settings.keywordRules?.find(item => item.username === username);
  if (!rule && isGroup && settings.groupOnlyAtMe) {
    // 严格区分 @我（mentions_me）与 @所有人（mentions_all），绝不让 mentions_all 静默放行。
    if (message.mentions_me !== true) {
      return { allow: false, reason: "group_not_at_me" };
    }
  }

  if (
    !context.isLocked &&
    typeof context.isFocusedOnChat === "function" &&
    context.isFocusedOnChat(account, username)
  ) {
    return { allow: false, reason: "chat_focused" };
  }

  if (rule) {
    if (message.previewTruncated) return { allow: false, reason: "read_text" };
    const text = String(message.matchText ?? message.preview).replace(/\s+/g, " ");
    const matches = rule.keywords.filter(key => text.includes(key));
    if (!matches.length && !(isGroup && message.mentions_direct)) {
      return { allow: false, reason: "keyword_miss" };
    }
    return { allow: true, reason: "important", matches };
  }
  return { allow: true, reason: "ok" };
}

function formatNotificationContent(message, settings, context = {}) {
  const locked = !!context.isLocked;
  const blurMasked = !!context.isPrivacyMode && settings?.hideBodyInBlurMode !== false;

  if (locked || blurMasked) {
    return {
      title: "xwechat",
      body: "有新消息",
      masked: true,
      showAvatar: false,
    };
  }

  const isGroup = Boolean(message.is_group || String(message.username || "").endsWith("@chatroom"));
  const sessionName = String(
    message.session_name || message.session_display_name || message.display_name || message.sender_name || "新消息"
  )
    .trim()
    .slice(0, 80);
  const senderName = String(message.sender_name || message.sender_display_name || "").trim().slice(0, 48);
  const preview = String(
    message.preview || message.text_preview || message.body || message.content_preview || "收到一条新消息"
  )
    .replace(/\s+/g, " ")
    .trim();

  let body = preview || "收到一条新消息";
  if (isGroup && senderName && senderName !== sessionName) {
    body = `${senderName}: ${body}`;
  }
  if (message.matches?.length) body = `[关键词：${message.matches.join("、")}] ${body}`;
  const mention = message.matches ? message.mentions_direct : message.mentions_me;
  if (mention === true && isGroup && !body.startsWith("[有人@我]")) {
    body = `[有人@我] ${body}`;
  }

  return {
    title: sessionName || "xwechat",
    body: body.slice(0, 180),
    masked: false,
    showAvatar: true,
    ...(message.matches && { reason: [
      mention && isGroup && "有人@我",
      message.matches.length && `命中 ${message.matches.length} 个关键词`,
    ].filter(Boolean).join(" · ") }),
  };
}

function computePopupBounds(workArea, popupSize = {}, position = "bottom-right", margin = POPUP_MARGIN) {
  const area = {
    x: Number(workArea?.x) || 0,
    y: Number(workArea?.y) || 0,
    width: Math.max(320, Number(workArea?.width) || 1280),
    height: Math.max(200, Number(workArea?.height) || 720),
  };
  const width = Math.max(220, Math.min(area.width - margin * 2, Number(popupSize.width) || POPUP_DEFAULT_WIDTH));
  const height = Math.max(64, Math.min(area.height - margin * 2, Number(popupSize.height) || POPUP_DEFAULT_HEIGHT));

  let x;
  let y;
  switch (String(position || "bottom-right").toLowerCase()) {
    case "top-left":
      x = area.x + margin;
      y = area.y + margin;
      break;
    case "top-right":
      x = area.x + area.width - width - margin;
      y = area.y + margin;
      break;
    case "top-center":
      x = area.x + Math.round((area.width - width) / 2);
      y = area.y + margin;
      break;
    case "bottom-left":
      x = area.x + margin;
      y = area.y + area.height - height - margin;
      break;
    case "bottom-right":
    default:
      x = area.x + area.width - width - margin;
      y = area.y + area.height - height - margin;
      break;
  }

  const minX = area.x;
  const maxX = area.x + Math.max(0, area.width - width);
  const minY = area.y;
  const maxY = area.y + Math.max(0, area.height - height);
  return {
    x: Math.max(minX, Math.min(maxX, Math.round(x))),
    y: Math.max(minY, Math.min(maxY, Math.round(y))),
    width: Math.round(width),
    height: Math.round(height),
  };
}

// Retain only an in-memory working set. An avatar must not outlive its presentation scope.
class AvatarLruCache {
  constructor({ maxEntries = 64, maxBytes = 256 * 1024 } = {}) {
    this.maxEntries = Math.max(1, Number(maxEntries) || 64);
    this.maxBytes = Math.max(4096, Number(maxBytes) || 256 * 1024);
    this.map = new Map();
  }

  get(key) {
    if (!this.map.has(key)) return null;
    const value = this.map.get(key);
    this.map.delete(key);
    this.map.set(key, value);
    return value;
  }

  set(key, dataUrl) {
    const value = String(dataUrl || "");
    if (!key || !/^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/.test(value)) {
      return false;
    }
    if (Buffer.byteLength(value, "utf8") > this.maxBytes * 2) return false;

    this.map.delete(key);
    this.map.set(key, value);
    while (this.map.size > this.maxEntries) {
      this.map.delete(this.map.keys().next().value);
    }
    return true;
  }

  size() {
    return this.map.size;
  }

  clear() {
    this.map.clear();
  }
}

function fetchLocalAvatarDataUrl(avatarUrl, { backendOrigin, account, username, diagnostics, maxBytes = 256 * 1024, timeoutMs = 2000 }) {
  return new Promise((resolve) => {
    // An unrelated loopback URL must never populate this account's avatar cache.
    const originUrl = new URL(backendOrigin);
    const resolved = URL.parse(avatarUrl, originUrl);
    if (!resolved || resolved.origin !== originUrl.origin || !["127.0.0.1", "localhost"].includes(resolved.hostname) ||
        resolved.username || resolved.password || resolved.hash || resolved.pathname !== "/api/chat/avatar" ||
        resolved.searchParams.size !== 2 || resolved.searchParams.get("account") !== account ||
        resolved.searchParams.get("username") !== username) {
      diagnostics.record("sse.invalid", { component: "notification", reason_code: "rejected" });
      resolve(null);
      return;
    }

    const req = http.get(resolved, { timeout: timeoutMs }, (res) => {
      if (res.statusCode !== 200) {
        res.resume();
        resolve(null);
        return;
      }
      const rawType = String(res.headers["content-type"] || "").toLowerCase().split(";")[0].trim();
      const mime =
        rawType === "image/jpg"
          ? "image/jpeg"
          : ["image/png", "image/jpeg", "image/webp", "image/gif"].includes(rawType)
            ? rawType
            : "image/png";
      const chunks = [];
      let total = 0;
      res.on("data", (chunk) => {
        total += chunk.length;
        if (total > maxBytes) {
          req.destroy();
          resolve(null);
          return;
        }
        chunks.push(chunk);
      });
      res.on("error", () => resolve(null));
      res.on("end", () => {
        if (!chunks.length || total > maxBytes) {
          resolve(null);
          return;
        }
        const b64 = Buffer.concat(chunks).toString("base64");
        resolve(`data:${mime};base64,${b64}`);
      });
    });
    req.on("error", () => resolve(null));
    req.on("timeout", () => {
      req.destroy();
      resolve(null);
    });
  });
}

function renderPopupHtml({ title, body, avatarDataUrl = "", timeLabel = "" } = {}) {
  const safeTitle = escapeHtml(title || "xwechat");
  const safeBody = escapeHtml(body || "有新消息");
  const safeTime = escapeHtml(timeLabel || "");
  const safeAvatar = /^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/.test(String(avatarDataUrl || ""))
    ? avatarDataUrl
    : "";
  const avatarBlock = safeAvatar
    ? `<img class="avatar" src="${safeAvatar}" alt="" />`
    : `<div class="avatar fallback">${escapeHtml((title || "微").slice(0, 1))}</div>`;

  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; user-select: none; }
  html, body { width: 100%; height: 100%; overflow: hidden; background: transparent; font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; }
  .card {
    display: flex; align-items: center; gap: 12px;
    width: calc(100% - 8px); height: calc(100% - 8px); margin: 4px;
    padding: 12px 14px; border-radius: 12px;
    background: rgba(255, 255, 255, 0.97);
    border: 1px solid rgba(15, 23, 42, 0.12);
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.18);
    cursor: pointer; position: relative;
  }
  .avatar { width: 44px; height: 44px; border-radius: 10px; object-fit: cover; flex-shrink: 0; }
  .avatar.fallback {
    display: flex; align-items: center; justify-content: center;
    background: #07c160; color: #fff; font-weight: 600; font-size: 18px;
  }
  .meta { flex: 1; min-width: 0; }
  .top { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; padding-right: 18px; }
  .title { font-size: 13px; font-weight: 600; color: #111827; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .time { font-size: 11px; color: #6b7280; margin-left: auto; flex-shrink: 0; }
  .body {
    font-size: 12px; color: #374151; line-height: 1.4;
    display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  }
  .close {
    position: absolute; top: 8px; right: 8px; width: 20px; height: 20px;
    border: 0; border-radius: 5px; background: transparent; color: #6b7280;
    cursor: pointer; font-size: 14px; line-height: 20px; text-align: center;
  }
  .close:hover { background: rgba(15, 23, 42, 0.08); color: #111827; }
</style>
</head>
<body>
  <div class="card" onclick="location.href='xwechat-popup://click'">
    ${avatarBlock}
    <div class="meta">
      <div class="top">
        <div class="title">${safeTitle}</div>
        ${safeTime ? `<div class="time">${safeTime}</div>` : ""}
      </div>
      <div class="body">${safeBody}</div>
    </div>
    <button class="close" type="button" aria-label="关闭" onclick="event.stopPropagation();location.href='xwechat-popup://close'">×</button>
  </div>
</body>
</html>`;
}

function createUnreadBadgeBitmap(count) {
  const n = Math.max(0, Math.floor(Number(count) || 0));
  if (n <= 0) return null;
  const size = 16;
  const buf = Buffer.alloc(size * size * 4, 0);
  const cx = 7.5;
  const cy = 7.5;
  const radius = 7.2;
  // Electron nativeImage.createFromBitmap expects BGRA on Windows.
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const dx = x - cx;
      const dy = y - cy;
      const dist = Math.sqrt(dx * dx + dy * dy);
      if (dist <= radius) {
        const idx = (y * size + x) * 4;
        // White dot in center to make the badge crisp at 16x16.
        const isDot = dist <= 2.3;
        buf[idx + 0] = isDot ? 255 : 53; // B
        buf[idx + 1] = isDot ? 255 : 57; // G
        buf[idx + 2] = isDot ? 255 : 229; // R (#E53935)
        buf[idx + 3] = 255; // A
      }
    }
  }
  return { buffer: buf, width: size, height: size };
}

function previewKeywordNotification(settings, { account, username, sample, mention }, context) {
  if (typeof sample !== "string" || typeof mention !== "boolean" ||
      !settings.keywordRules.some(rule => rule.username === username)) {
    throw new Error("请选择会话并填写关键词");
  }
  const message = { account, username, preview: sample, mentions_direct: mention, session_name: "本机样例" };
  const decision = shouldNotifyMessage(message, settings, context);
  if (!decision.allow) {
    const reasons = {
      muted: "已静音", disabled: "通知已关闭", quiet_hours: "当前处于免打扰时段",
      not_in_whitelist: "会话不在白名单", in_blacklist: "会话在黑名单", keyword_miss: "未命中关键词或直接提及",
    };
    return `不会提醒：${reasons[decision.reason] || decision.reason}`;
  }
  return formatNotificationContent({ ...message, matches: decision.matches }, settings, context).body;
}

function normalizeIncomingMessage(raw, fallbackAccount = "") {
  if (!raw || typeof raw !== "object") return null;
  const account = String(raw.account || fallbackAccount || "").trim();
  const username = String(raw.username || raw.session_username || "").trim();
  if (!account || !username) return null;
  const serverId = raw.server_id != null ? String(raw.server_id) : "";
  const localId = raw.local_id != null ? String(raw.local_id) : "";
  const createTime = Number(raw.create_time) || 0;
  const messageId = serverId && serverId !== "0" ? `server:${serverId}` : `local:${raw.anchorId || localId}:${createTime}`;
  return {
    account,
    username,
    sender_username: String(raw.sender_username || ""),
    sender_name: String(raw.sender_display_name || raw.sender_name || ""),
    session_name: String(raw.session_display_name || raw.session_name || raw.display_name || ""),
    is_group: Boolean(raw.is_group || username.endsWith("@chatroom")),
    mentions_me: raw.mentions_me === true,
    mentions_direct: raw.mentions_direct === true,
    previewTruncated: raw.previewTruncated === true,
    anchorId: raw.anchorId,
    mentions_all: raw.mentions_all === true,
    kind: String(raw.kind || raw.message_kind || "text"),
    local_type: raw.local_type ?? null,
    preview: String(raw.preview || raw.text_preview || raw.body || ""),
    create_time: createTime,
    server_id: serverId,
    local_id: localId,
    avatar_url: String(raw.avatar_path || raw.sender_avatar_path || raw.avatar_url || ""),
    snapshot_generation: raw.snapshotGeneration ?? raw.snapshot_generation ?? null,
    dedupeKey: `${account}\0${username}\0${messageId}`,
  };
}

function createChatNotifications({
  Notification,
  platform = process.platform,
  BrowserWindow = null,
  screen = null,
  getPort,
  getBackendOrigin = null,
  getSettings,
  isLocked = () => false,
  isPrivacyMode = () => false,
  getMainWindow = () => null,
  getPopoutWindows = () => [],
  onNavigate = () => {},
  onUnreadChange = () => {},
  onStreamError = () => {},
  onSoundWarning = () => {},
  soundPlayer = null,
  diagnostics = { record() {} },
  log = () => {},
  nowFn = () => Date.now(),
  ssePathBuilder = (account, sinceSeq, streamId) => {
    const qs = new URLSearchParams({ account, include_messages: "true" });
    if (sinceSeq !== null) {
      qs.set("since_message_seq", String(sinceSeq));
      if (streamId) qs.set("since_stream_id", streamId);
    }
    return `/api/decrypt/snapshot-refresh/events?${qs.toString()}`;
  },
  sseEventNames = ["new_messages", "new_message"],
} = {}) {
  let stopped = false, backendChanging = false;
  let activeAccount = "";
  let activeChat = { account: "", username: "" };
  let lastMessageSeq = null;
  let messageStreamId = null;
  let request = null;
  let reconnectTimer = null;
  let disconnected = false;
  let pendingTarget = null;
  let unreadCount = 0;
  const unreadByChat = new Map();
  let presentationVersion = 0;
  let popupVersion = 0;
  let popupWindow = null;
  let popupCloseTimer = null;

  const seenKeys = new Set();
  const seenQueue = [];
  const MAX_SEEN = 5000;
  const isWindows = platform === "win32";
  const pendingNativeNotifications = new Set();
  const activeNativeNotifications = new Set();
  const avatarCache = new AvatarLruCache();
  const acceptedEventNames = new Set(sseEventNames.map((n) => String(n).toLowerCase()));
  const fallbackSoundPlayer = soundPlayer
    ? null
    : createNotificationSoundPlayer({ isLocked, log, diagnostics });

  function resolveOrigin() {
    if (typeof getBackendOrigin === "function") return getBackendOrigin();
    return `http://127.0.0.1:${getPort()}`;
  }

  function rememberDedupeKey(key) {
    if (seenKeys.has(key)) return false;
    seenKeys.add(key);
    seenQueue.push(key);
    if (seenQueue.length > MAX_SEEN) {
      const evicted = seenQueue.shift();
      seenKeys.delete(evicted);
    }
    return true;
  }

  function focusedUsername() {
    const focused = win => win && !win.isDestroyed?.() && win.isVisible() && !win.isMinimized?.() && win.isFocused();
    if (focused(getMainWindow())) return activeChat.account === activeAccount ? activeChat.username : "";
    const popout = getPopoutWindows().find(win => win.__sessionAccount === activeAccount && focused(win));
    return popout?.__sessionUsername;
  }

  function updateUnread(nextCount) {
    if (nextCount === unreadCount) return;
    unreadCount = nextCount;
    onUnreadChange(unreadCount);
  }

  function markFocusedChatRead() {
    if (!unreadCount || stopped || backendChanging || isLocked()) return;
    const username = focusedUsername();
    const count = unreadByChat.get(username);
    if (unreadByChat.delete(username)) updateUnread(unreadCount - count);
  }

  function dismissPopup() {
    popupVersion += 1;
    if (popupCloseTimer) {
      clearTimeout(popupCloseTimer);
      popupCloseTimer = null;
    }
    const popup = popupWindow;
    popupWindow = null;
    if (popup && !popup.isDestroyed?.()) {
      try {
        popup.close();
      } catch {
        log("[chat-notifications] popup.close.failed");
        diagnostics.record("notification.failed", { component: "notification" });
        // A disposable preview cannot remain visible when privacy or lock state changes.
        popup.destroy();
      }
    }
  }

  function closeAcceptedNative(notification) {
    activeNativeNotifications.delete(notification);
    try {
      notification.close();
    } catch {
      // Revoke every other history item even when the OS fails to remove one.
      log("[chat-notifications] native.close.failed");
      diagnostics.record("notification.failed", { component: "notification" });
    }
  }

  function invalidatePresentation() {
    presentationVersion += 1;
    pendingTarget = null;
    avatarCache.clear();
    dismissPopup();
    // On Windows an early close detaches the delegate without cancelling the queued submission.
    for (const notification of activeNativeNotifications) closeAcceptedNative(notification);
  }

  async function triggerNavigate(target, version) {
    if (stopped || version !== presentationVersion || isLocked() || backendChanging || target.account !== activeAccount) return;
    const selected = {
      account: String(target.account || ""),
      username: String(target.username || ""),
      source: String(target.source || "notification"),
      ...(target.origin && { origin: target.origin }),
    };
    pendingTarget = selected;
    try {
      await onNavigate(selected);
    } catch {
      if (pendingTarget === selected) pendingTarget = null;
      log("[chat-notifications] navigation.failed");
      diagnostics.record("navigation.failed", { component: "notification" });
    }
  }

  async function resolveAvatar(message, showAvatar, current) {
    if (!showAvatar) return "";
    const key = `${message.account}\0${message.username}`;
    const cached = avatarCache.get(key);
    if (cached) return cached;

    const candidateUrl =
      message.avatar_url ||
      `/api/chat/avatar?account=${encodeURIComponent(message.account)}&username=${encodeURIComponent(message.username)}`;
    const fetched = await fetchLocalAvatarDataUrl(candidateUrl, {
      backendOrigin: resolveOrigin(), account: message.account, username: message.username, diagnostics,
    });
    if (fetched && current()) {
      avatarCache.set(key, fetched);
      return fetched;
    }
    return "";
  }

  function showNativeNotification(content, target, version, onReceipt, { silent = false } = {}) {
    if (!Notification || (typeof Notification.isSupported === "function" && !Notification.isSupported())) {
      onReceipt?.("当前系统不支持原生桌面通知");
      return false;
    }
    if (pendingNativeNotifications.size >= WINDOWS_NOTIFICATION_LIMIT) {
      diagnostics.record("notification.failed", { component: "notification", reason_code: "overflow" });
      onReceipt?.("待处理的原生通知过多，未提交测试通知");
      return false;
    }
    let notification;
    let failed = false;
    const forget = () => pendingNativeNotifications.delete(notification) || activeNativeNotifications.delete(notification);
    const fail = () => {
      if (failed) return;
      failed = true;
      if (!stopped && version === presentationVersion) {
        diagnostics.record("notification.failed", { component: "notification" });
      }
      onReceipt?.(stopped || version !== presentationVersion ? TEST_PRESENTATION_CHANGED : "系统未接受原生测试通知");
    };
    try {
      // Windows may retain an accepted toast even after the app closes it.
      const options = isWindows
        ? { title: "xwechat", body: onReceipt ? "这是一条原生测试通知，点击可返回主窗口。" : content.reason || "有新消息" }
        : { title: content.title, body: content.body };
      if (silent) options.silent = true;
      notification = new Notification(options);
      if (isWindows) pendingNativeNotifications.add(notification);
      else activeNativeNotifications.add(notification);
      if (isWindows || onReceipt) {
        notification.once("show", () => {
          if (isWindows && !pendingNativeNotifications.delete(notification)) return;
          if (stopped || version !== presentationVersion) {
            if (isWindows) closeAcceptedNative(notification);
            onReceipt?.(TEST_PRESENTATION_CHANGED);
            return;
          }
          if (isWindows) {
            activeNativeNotifications.add(notification);
            if (activeNativeNotifications.size > WINDOWS_NOTIFICATION_LIMIT) {
              closeAcceptedNative(activeNativeNotifications.values().next().value);
            }
          }
          onReceipt?.();
        });
      }
      notification.on("click", () => {
        if (activeNativeNotifications.delete(notification)) triggerNavigate(target, version);
      });
      notification.on("close", () => {
        // Windows reports that the banner left the screen, not that its history item was removed.
        if (!isWindows) forget();
      });
      notification.on("failed", () => {
        if (forget()) fail();
      });
      notification.show();
    } catch {
      forget();
      fail();
    }
    // A successful submission can still fail later on the platform.
    return !failed;
  }

  function confirmNativeTestReceipt(content, target, version) {
    let timer;
    return new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error(stopped || version !== presentationVersion
        ? TEST_PRESENTATION_CHANGED : "等待系统通知回执超时，无法确认原生测试通知结果")), NATIVE_TEST_RECEIPT_TIMEOUT_MS);
      showNativeNotification(content, target, version, error => {
        if (error) reject(new Error(error));
        else resolve(true);
      });
    }).finally(() => clearTimeout(timer));
  }

  async function showPopupNotification(content, target, settings, message, version) {
    if (!BrowserWindow || !screen) return false;
    dismissPopup();
    const ownPopup = popupVersion;
    const current = () => !stopped && version === presentationVersion && ownPopup === popupVersion
      && (content.masked || (!isLocked() && (!isPrivacyMode() || settings.hideBodyInBlurMode === false)));
    const avatarDataUrl = await resolveAvatar(message, content.showAvatar, current);
    if (!current()) return false;

    const display = screen.getPrimaryDisplay?.() || { workArea: { x: 0, y: 0, width: 1280, height: 720 } };
    const bounds = computePopupBounds(
      display.workArea,
      { width: POPUP_DEFAULT_WIDTH, height: POPUP_DEFAULT_HEIGHT },
      settings.popupPosition
    );

    const win = new BrowserWindow({
      x: bounds.x,
      y: bounds.y,
      width: bounds.width,
      height: bounds.height,
      frame: false,
      transparent: true,
      alwaysOnTop: !isWindows,
      focusable: false,
      skipTaskbar: true,
      resizable: false,
      movable: false,
      minimizable: false,
      maximizable: false,
      show: false,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });
    popupWindow = win;

    const now = new Date(nowFn());
    const timeLabel = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    const html = renderPopupHtml({
      title: content.title,
      body: content.body,
      avatarDataUrl,
      timeLabel,
    });

    win.webContents.on("will-navigate", event => {
      event.preventDefault();
      if (!current() || popupWindow !== win) return;
      const { url } = event;
      if (url === "xwechat-popup://click") {
        dismissPopup();
        triggerNavigate(target, version);
      } else if (url === "xwechat-popup://close") {
        dismissPopup();
      }
    });
    win.on("closed", () => {
      if (popupWindow === win) popupWindow = null;
    });

    try {
      await win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
      if (!current() || popupWindow !== win || win.isDestroyed?.()) return false;
      // Electron's floating level follows the taskbar and loses topmost when it recedes.
      if (isWindows) win.setAlwaysOnTop(true, "pop-up-menu");
      win.showInactive();
    } catch (error) {
      if (!current() || popupWindow !== win) return false;
      dismissPopup();
      throw error;
    }

    const duration = Math.max(1500, Math.min(30000, Number(settings.popupDurationMs) || 5000));
    popupCloseTimer = setTimeout(() => {
      if (popupWindow === win) dismissPopup();
    }, duration);
    popupCloseTimer.unref?.();
    return true;
  }

  async function deliverSingle(message, settings, { soundRule: overrideSoundRule } = {}) {
    const version = presentationVersion;
    const content = formatNotificationContent(message, settings, {
      isLocked: isLocked(),
      isPrivacyMode: isPrivacyMode(),
    });
    if (message.testNotification) content.showAvatar = false;
    const target = {
      account: message.account,
      username: message.testNotification ? "" : message.username,
      source: "notification",
      ...(message.anchorId && { origin: {
        anchor: message.anchorId, generation: message.snapshot_generation,
        serverId: message.server_id, createTime: message.create_time,
      } }),
    };
    const style = String(settings?.style || "native").toLowerCase();
    const wantsNative = style === "native" || (style === "both" && !message.matches);
    const wantsPopup = style === "popup" || style === "both";
    const soundRule = overrideSoundRule !== undefined ? overrideSoundRule : resolveChatNotificationSoundRule(message);
    const soundIntegrationActive = Boolean(
      !message.testNotification && (soundPlayer || (settings && typeof settings.sounds === "object" && settings.sounds !== null))
    );
    const activePlayer = soundIntegrationActive ? (soundPlayer || fallbackSoundPlayer) : null;
    const soundPlan = activePlayer
      ? activePlayer.prepareRuleSound(soundRule, settings, {
          now: new Date(nowFn()),
          checkEnabled: true,
        })
      : null;
    const nativeSilent = Boolean(
      soundPlan && (soundPlan.silenced || soundPlan.mode === "preset" || soundPlan.mode === "custom")
    );
    const native = wantsNative && (message.testNotification
      ? confirmNativeTestReceipt(content, target, version)
      : showNativeNotification(content, target, version, undefined, { silent: nativeSilent }));
    const popup = wantsPopup && showPopupNotification(content, target, settings, message, version);
    if (!message.testNotification) {
      const popupShown = await popup;
      const delivered = Boolean(popupShown || native);
      let soundResult = null;
      if (delivered && soundPlan && activePlayer && !stopped && version === presentationVersion) {
        const nativeSoundActive = Boolean(wantsNative && native && !nativeSilent);
        soundResult = await activePlayer.playPlan(soundPlan, {
          nativeSoundActive,
          now: new Date(nowFn()),
          settings,
          checkEnabled: true,
        });
        if (soundResult?.fallbackUsed && soundResult.warning) {
          if (soundPlan.fallbackUsed) {
            diagnostics.record("notification.failed", {
              component: "notification",
              reason_code: soundPlan.code === "INVALID_AUDIO_HEADER" ? "parse" : "missing",
            });
          }
          onSoundWarning({
            rule: soundRule,
            warning: soundResult.warning,
            filePath: soundResult.filePath || soundPlan.filePath || "",
            code: soundResult.code || soundPlan.code || "SOUND_FALLBACK",
            fallbackToSystem: true,
          });
        }
      }
      return { delivered, content, target, ...(soundResult ? { sound: soundResult } : {}) };
    }

    const [nativeResult, popupResult] = await Promise.allSettled([native, popup]);
    if (stopped || version !== presentationVersion) throw new Error(TEST_PRESENTATION_CHANGED);
    const failures = [nativeResult, popupResult].filter(result => result.status === "rejected").map(result => result.reason);
    if (wantsPopup && popupResult.value === false) failures.push(new Error("测试浮窗未显示"));
    if (failures.length === 1) throw failures[0];
    if (failures.length) throw new AggregateError(failures, failures.map(error => error.message).join("；"));
    return { delivered: nativeResult.value || popupResult.value, nativeAccepted: nativeResult.value, popupShown: popupResult.value };
  }

  // SSE keeps bounded previews. Only a configured, truncated text needs a full local read.
  async function matchingText(msg) {
    const query = new URLSearchParams({
      account: msg.account, username: msg.username, anchor_id: msg.anchorId, before: "0", after: "0",
    });
    const response = await fetch(`http://127.0.0.1:${getPort()}/api/chat/messages/around?${query}`, {
      redirect: "error", signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) throw new Error("通知原文读取失败");
    const result = await response.json();
    const row = result.messages[result.anchorIndex];
    if (result.account !== msg.account || result.username !== msg.username || result.anchorId !== msg.anchorId ||
        row?.id !== msg.anchorId || row.createTime !== msg.create_time || row.isSent !== false ||
        result.anchorServerId !== msg.server_id || typeof row.content !== "string" ||
        (msg.server_id === "0" && result.snapshotGeneration !== msg.snapshot_generation)) {
      throw new Error("通知原文已变化");
    }
    return row.content;
  }

  async function handleIncomingPayload(payload) {
    if (stopped || backendChanging || !payload || typeof payload !== "object") return { notified: 0, skipped: 0 };
    const batchAccount = String(payload.account || "").trim();
    if (!activeAccount || batchAccount !== activeAccount) {
      return { notified: 0, skipped: 1, reason: "account_mismatch" };
    }
    const seqNum = Number(payload.sequence);
    if (Number.isSafeInteger(seqNum) && seqNum > lastMessageSeq) {
      lastMessageSeq = seqNum;
    }

    const rawItems = Array.isArray(payload.messages)
      ? payload.messages
      : Array.isArray(payload.items)
        ? payload.items
        : [payload];

    const settings = getSettings?.() || {};
    const eligible = [];
    const batchVersion = presentationVersion;
    let skipped = 0;

    for (const raw of rawItems) {
      const msg = normalizeIncomingMessage(raw, batchAccount);
      if (!msg || msg.account !== batchAccount) {
        diagnostics.record("sse.invalid", { component: "notification", reason_code: "rejected" });
        skipped += 1;
        continue;
      }
      if (!rememberDedupeKey(msg.dedupeKey)) {
        skipped += 1;
        continue;
      }
      const decide = () => shouldNotifyMessage(msg, settings, {
        activeAccount,
        isLocked: isLocked(),
        isPrivacyMode: isPrivacyMode(),
        isFocusedOnChat: (_account, username) => username === focusedUsername(),
        now: new Date(nowFn()),
      });
      let decision = decide();
      if (decision.reason === "read_text") {
        try {
          msg.matchText = await matchingText(msg);
        } catch {
          if (batchVersion === presentationVersion) onStreamError({ account: batchAccount, code: "KEYWORD_SOURCE_CHANGED" });
          skipped += 1;
          continue;
        }
        if (batchVersion !== presentationVersion) return { notified: 0, skipped: rawItems.length };
        msg.previewTruncated = false;
        decision = decide();
        delete msg.matchText;
      }
      if (!decision.allow) {
        skipped += 1;
        continue;
      }
      msg.matches = decision.matches;
      eligible.push(msg);
    }

    if (!eligible.length || batchVersion !== presentationVersion) {
      return { notified: 0, skipped };
    }

    // Coalescing changes the presentation, not which chats have unread messages.
    for (const { username } of eligible) {
      unreadByChat.set(username, (unreadByChat.get(username) ?? 0) + 1);
    }
    const totalBurst = eligible.length;
    updateUnread(unreadCount + totalBurst);
    if (totalBurst > 3) {
      const latest = eligible[eligible.length - 1];
      const summaryMsg = {
        ...latest,
        preview:
          isLocked() || (isPrivacyMode() && settings.hideBodyInBlurMode !== false)
            ? "有新消息"
            : `收到 ${totalBurst} 条新消息：${latest.preview || ""}`,
      };
      const burstSoundRule = resolveBurstNotificationSoundRule(eligible);
      const { delivered } = await deliverSingle(summaryMsg, settings, { soundRule: burstSoundRule });
      return { notified: Number(delivered), skipped, coalescedCount: totalBurst };
    }

    const version = presentationVersion;
    let notified = 0;
    for (const msg of eligible) {
      if (version !== presentationVersion) break;
      if ((await deliverSingle(msg, settings)).delivered) notified += 1;
    }
    return { notified, skipped };
  }

  function closeStream() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    const old = request;
    request = null;
    old?.destroy();
  }

  function scheduleReconnect(expectedAccount) {
    if (stopped || !expectedAccount || activeAccount !== expectedAccount) return;
    if (!disconnected) {
      diagnostics.record("sse.disconnected", { component: "notification" });
    }
    disconnected = true;
    if (!reconnectTimer) {
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        if (!stopped && activeAccount === expectedAccount) {
          connectStream(expectedAccount);
        }
      }, 3000);
      reconnectTimer.unref?.();
    }
  }

  function connectStream(account) {
    closeStream();
    if (stopped || backendChanging || !account) return;
    const expectedAccount = account;
    let buffer = "";
    const reqPath = ssePathBuilder(expectedAccount, lastMessageSeq, messageStreamId);
    const req = http.get(
      {
        hostname: "127.0.0.1",
        port: getPort(),
        path: reqPath,
        headers: { Accept: "text/event-stream" },
      },
      (res) => {
        if (request !== req || stopped) {
          res.resume();
          return;
        }
        if (res.statusCode !== 200) {
          res.resume();
          scheduleReconnect(expectedAccount);
          return;
        }
        diagnostics.record(disconnected ? "sse.recovered" : "sse.open", { component: "notification" });
        disconnected = false;
        res.setEncoding("utf8");
        res.on("data", (chunk) => {
          if (request !== req || stopped) return;
          buffer += chunk.replace(/\r\n/g, "\n");
          if (buffer.length > 1024 * 1024) {
            req.destroy();
            return;
          }
          let end;
          while ((end = buffer.indexOf("\n\n")) >= 0) {
            const frame = buffer.slice(0, end);
            buffer = buffer.slice(end + 2);
            let eventName = "message";
            const dataLines = [];
            for (const line of frame.split("\n")) {
              if (line.startsWith("event:")) {
                eventName = line.slice(6).trim().toLowerCase();
              } else if (line.startsWith("data:")) {
                dataLines.push(line.slice(5).trim());
              }
            }
            if (eventName !== "new_messages_error" && eventName !== "message_cursor" && !acceptedEventNames.has(eventName)) continue;
            let parsed;
            try {
              parsed = JSON.parse(dataLines.join("\n"));
            } catch {
              diagnostics.record("sse.invalid", { component: "notification", reason_code: "parse" });
              continue;
            }
            if (parsed?.account !== expectedAccount || !Number.isSafeInteger(parsed.sequence) || parsed.sequence < 0) {
              diagnostics.record("sse.invalid", { component: "notification", reason_code: "rejected" });
              continue;
            }
            if (eventName === "message_cursor") {
              if (typeof parsed.stream_id !== "string" || !/^[0-9a-f]{32}$/.test(parsed.stream_id)) {
                diagnostics.record("sse.invalid", { component: "notification", reason_code: "parse" });
                continue;
              }
              lastMessageSeq = parsed.sequence;
              messageStreamId = parsed.stream_id;
              if (parsed.reason !== "subscribed") {
                diagnostics.record("response.stale", { component: "notification", reason_code: parsed.reason === "expired" ? "overflow" : "stale" });
              }
            } else if (eventName === "new_messages_error") {
              lastMessageSeq = parsed.sequence;
              diagnostics.record("source.failed", { component: "notification", reason_code: "http" });
              onStreamError(parsed);
            } else {
              void handleIncomingPayload(parsed).catch(error => {
                diagnostics.record("notification.failed", { component: "notification" });
                onStreamError({ account: expectedAccount, code: "NOTIFICATION_DELIVERY_FAILED", message: error.message });
              });
            }
          }
        });
        res.on("end", () => { if (request === req) scheduleReconnect(expectedAccount); });
        res.on("error", () => { if (request === req) scheduleReconnect(expectedAccount); });
      }
    );
    request = req;
    req.on("error", () => { if (request === req) scheduleReconnect(expectedAccount); });
    req.on("close", () => {
      if (request === req) {
        request = null;
        scheduleReconnect(expectedAccount);
      }
    });
  }

  function setActiveAccount(nextAccount) {
    const normalized = String(nextAccount || "").trim();
    if (normalized === activeAccount) {
      return activeAccount;
    }
    activeAccount = normalized;
    invalidatePresentation();
    activeChat = { account: normalized, username: "" };
    lastMessageSeq = null;
    messageStreamId = null;
    unreadByChat.clear();
    updateUnread(0);
    closeStream();
    if (activeAccount && !stopped) {
      connectStream(activeAccount);
    }
    return activeAccount;
  }

  function setActiveChat({ account = "", username = "" } = {}) {
    activeChat = {
      account: String(account || activeAccount || "").trim(),
      username: String(username || "").trim(),
    };
    markFocusedChatRead();
  }

  async function sendTestNotification() {
    if (stopped) throw new Error(TEST_PRESENTATION_CHANGED);
    if (backendChanging) throw new Error("后端正在切换，请稍后再测试通知");
    const settings = getSettings?.() || {};
    const testMsg = {
      testNotification: true,
      account: activeAccount || "test",
      username: "filehelper",
      session_name: "xwechat 通知测试",
      sender_name: "系统测试",
      is_group: false,
      preview: "这是一条测试桌面通知，点击可返回主窗口。",
      create_time: Math.floor(nowFn() / 1000),
    };
    return deliverSingle(testMsg, settings);
  }

  function onLockStateChange(state) {
    if (state?.locked) {
      soundPlayer?.onLockStateChange?.(true);
      fallbackSoundPlayer?.onLockStateChange?.(true);
      invalidatePresentation();
    }
  }

  function setBackendChanging(active) {
    if (stopped || active === backendChanging) return;
    backendChanging = active;
    if (active) {
      closeStream();
      invalidatePresentation();
    }
    else connectStream(activeAccount);
  }

  function stop() {
    stopped = true;
    closeStream();
    fallbackSoundPlayer?.stop?.();
    invalidatePresentation();
  }

  return {
    setActiveAccount,
    setBackendChanging,
    getActiveAccount: () => activeAccount,
    setActiveChat,
    getActiveChat: () => ({ ...activeChat }),
    markFocusedChatRead,
    getUnreadCount: () => unreadCount,
    handleIncomingPayload,
    sendTestNotification,
    onLockStateChange,
    invalidatePresentation,
    takeTarget: () => {
      const value = pendingTarget;
      pendingTarget = null;
      return value;
    },
    getAvatarCache: () => avatarCache,
    stop,
  };
}

module.exports = {
  isWithinQuietHours,
  shouldNotifyMessage,
  resolveChatNotificationSoundRule,
  resolveBurstNotificationSoundRule,
  previewKeywordNotification,
  formatNotificationContent,
  computePopupBounds,
  AvatarLruCache,
  renderPopupHtml,
  createUnreadBadgeBitmap,
  createChatNotifications,
};
