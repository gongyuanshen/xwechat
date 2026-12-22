const fs = require("fs");
const path = require("path");
const { validateBackendPort } = require("./backend-startup.cjs");
const {
  DEFAULT_NOTIFICATION_SOUNDS,
  NOTIFICATION_SOUND_RULE_KEYS,
  VALID_NOTIFICATION_SOUND_PRESETS,
  VALID_CUSTOM_SOUND_EXTENSIONS,
  cloneDefaultNotificationSounds,
  validateNotificationSoundsConfig,
  inspectNotificationSoundStatuses,
  assertValidLocalSoundFile,
} = require("./notification-sounds.cjs");

const VALID_CLOSE_BEHAVIORS = new Set(["ask", "tray", "quit"]);
const DEFAULT_WINDOW_BASE_SURFACE = "clear";
const VALID_WINDOW_BASE_SURFACES = new Set(["clear", "solid"]);
const VALID_NOTIFICATION_MODES = new Set(["all", "whitelist", "blacklist"]);
const VALID_NOTIFICATION_STYLES = new Set(["native", "popup", "both"]);
const VALID_POPUP_POSITIONS = new Set([
  "top-left",
  "top-right",
  "top-center",
  "bottom-left",
  "bottom-right",
]);

const DEFAULT_NOTIFICATION_SETTINGS = Object.freeze({
  enabled: true,
  muted: false,
  mode: "all",
  whitelist: [],
  blacklist: [],
  keywordRules: [],
  groupOnlyAtMe: false,
  quietHoursEnabled: false,
  quietHoursStart: "23:00",
  quietHoursEnd: "08:00",
  hideBodyInBlurMode: true,
  style: "native",
  popupPosition: "bottom-right",
  popupDurationMs: 5000,
  sounds: DEFAULT_NOTIFICATION_SOUNDS,
});

const HOTKEY_MODIFIERS = new Set([
  "command",
  "cmd",
  "control",
  "ctrl",
  "commandorcontrol",
  "cmdorctrl",
  "alt",
  "option",
  "altgr",
  "shift",
  "super",
  "meta",
]);

const HOTKEY_SPECIAL_KEYS = new Set([
  "space",
  "tab",
  "capslock",
  "numlock",
  "scrolllock",
  "backspace",
  "delete",
  "insert",
  "return",
  "enter",
  "up",
  "down",
  "left",
  "right",
  "home",
  "end",
  "pageup",
  "pagedown",
  "escape",
  "esc",
  "plus",
  "minus",
  "equal",
  "comma",
  "period",
  "slash",
  "backslash",
  "semicolon",
  "quote",
  "backquote",
  "bracketleft",
  "bracketright",
]);

function cloneDefaultNotifications() {
  return {
    ...DEFAULT_NOTIFICATION_SETTINGS,
    keywordRules: [],
    whitelist: [],
    blacklist: [],
    sounds: cloneDefaultNotificationSounds(),
  };
}

function parseDesktopSettingsText(rawText) {
  const text = String(rawText ?? "").replace(/^\uFEFF/, "");
  const parsed = JSON.parse(text);
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new TypeError("桌面设置必须为 JSON 对象");
  }
  return parsed;
}

function writeFileAtomic(filePath, contents) {
  const targetPath = path.resolve(String(filePath || ""));
  const parentDir = path.dirname(targetPath);
  const tempPath = path.join(
    parentDir,
    `.${path.basename(targetPath)}.tmp-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}`
  );
  let fd = null;

  fs.mkdirSync(parentDir, { recursive: true });
  try {
    fd = fs.openSync(tempPath, "wx");
    fs.writeFileSync(fd, contents, { encoding: "utf8" });
    fs.fsyncSync(fd);
    fs.closeSync(fd);
    fd = null;
    fs.renameSync(tempPath, targetPath);
  } catch (err) {
    if (fd != null) {
      try {
        fs.closeSync(fd);
      } catch {}
    }
    try {
      fs.rmSync(tempPath, { force: true });
    } catch {}
    throw err;
  }
}

function writeDesktopSettingsFileAtomic(filePath, settings) {
  writeFileAtomic(filePath, JSON.stringify(settings, null, 2));
}

function validateBooleanField(value, fieldName, defaultValue) {
  if (value === undefined) return defaultValue;
  if (typeof value !== "boolean") {
    throw new TypeError(`设置项 ${fieldName} 必须为布尔值`);
  }
  return value;
}

function validateCloseBehavior(value, defaultValue = "tray") {
  if (value === undefined) return defaultValue;
  if (typeof value !== "string") {
    throw new TypeError("关闭窗口行为必须为字符串（ask / tray / quit）");
  }
  const normalized = value.trim().toLowerCase();
  // 兼容旧版桌面配置中的 "exit"，升级时平滑映射为 "quit" 以保留已有用户设置。
  if (normalized === "exit") return "quit";
  if (!VALID_CLOSE_BEHAVIORS.has(normalized)) {
    throw new RangeError(`不支持的关闭窗口行为：${value}（仅支持 ask / tray / quit）`);
  }
  return normalized;
}

function validateWindowBaseSurface(value, fallback = DEFAULT_WINDOW_BASE_SURFACE) {
  if (value === undefined) return fallback;
  if (typeof value !== "string") {
    throw new TypeError("窗口底层材质必须为字符串（clear / solid）");
  }
  if (!VALID_WINDOW_BASE_SURFACES.has(value)) {
    throw new RangeError(`不支持的窗口底层材质：${value}（仅支持 clear / solid）`);
  }
  return value;
}

function validateQuietTime(value, fieldName, defaultValue) {
  if (value === undefined) return defaultValue;
  if (typeof value !== "string") {
    throw new TypeError(`设置项 ${fieldName} 必须为 HH:MM 时间字符串`);
  }
  const trimmed = value.trim();
  const match = /^(\d{2}):(\d{2})$/.exec(trimmed);
  if (!match) {
    throw new RangeError(`设置项 ${fieldName} 格式无效：${value}（应为 HH:MM）`);
  }
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59) {
    throw new RangeError(`设置项 ${fieldName} 超出 24 小时范围：${value}`);
  }
  return trimmed;
}

function validateUsernameList(value, fieldName, defaultValue = []) {
  if (value === undefined) return [...defaultValue];
  if (!Array.isArray(value)) {
    throw new TypeError(`设置项 ${fieldName} 必须为字符串数组`);
  }
  const seen = new Set();
  const result = [];
  for (const item of value) {
    if (typeof item !== "string") {
      throw new TypeError(`设置项 ${fieldName} 包含非字符串项`);
    }
    const trimmed = item.trim();
    if (!trimmed) {
      throw new RangeError(`设置项 ${fieldName} 不能包含空字符串`);
    }
    if (/[\x00-\x1f\x7f]/.test(trimmed) || trimmed.length > 256) {
      throw new RangeError(`设置项 ${fieldName} 包含无效标识`);
    }
    if (!seen.has(trimmed)) {
      seen.add(trimmed);
      result.push(trimmed);
    }
  }
  return result;
}

const COMMAND_OR_CONTROL = process.platform === "darwin" ? "command" : "control";
const HOTKEY_ALIASES = {
  ctrl: "control", cmd: "command", option: "alt", meta: process.platform === "darwin" ? "command" : "super",
  super: process.platform === "darwin" ? "command" : "super",
  commandorcontrol: COMMAND_OR_CONTROL, cmdorctrl: COMMAND_OR_CONTROL, enter: "return", esc: "escape",
};

function acceleratorTokenIdentity(token) {
  const key = token.toLowerCase();
  return Object.hasOwn(HOTKEY_ALIASES, key) ? HOTKEY_ALIASES[key] : key;
}

function acceleratorIdentity(accelerator) {
  return accelerator.split("+").map(acceleratorTokenIdentity).sort().join("+");
}

function validateHotkeyAccelerator(value, defaultValue = "") {
  if (value === undefined) return defaultValue;
  if (typeof value !== "string") {
    throw new TypeError("全局快捷键必须为字符串");
  }
  const trimmed = value.trim();
  if (!trimmed) return "";
  if (trimmed.length > 64 || /[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new RangeError("全局快捷键包含非法字符或长度超限");
  }
  const parts = trimmed.split("+").map((p) => p.trim());
  if (parts.some((p) => !p)) {
    throw new RangeError(`全局快捷键格式无效：${trimmed}`);
  }
  let modifierCount = 0;
  let mainKey = "";
  const seenModifiers = new Set();
  for (let i = 0; i < parts.length; i += 1) {
    const token = parts[i];
    const lower = token.toLowerCase();
    const isLast = i === parts.length - 1;
    if (HOTKEY_MODIFIERS.has(lower)) {
      if (isLast) {
        throw new RangeError(`全局快捷键缺少主键：${trimmed}`);
      }
      const identity = acceleratorTokenIdentity(token);
      if (seenModifiers.has(identity)) {
        throw new RangeError(`全局快捷键存在重复修饰键：${trimmed}`);
      }
      seenModifiers.add(identity);
      modifierCount += 1;
      continue;
    }
    if (!isLast) {
      throw new RangeError(`全局快捷键修饰键无效：${token}`);
    }
    mainKey = token;
  }

  const lowerKey = mainKey.toLowerCase();
  const isFunctionKey = /^f([1-9]|1[0-9]|2[0-4])$/.test(lowerKey);
  const isSinglePrintable = /^[a-z0-9`\-=[\]\\;',./]$/.test(lowerKey);
  const isSpecial = HOTKEY_SPECIAL_KEYS.has(lowerKey);
  if (!isFunctionKey && !isSinglePrintable && !isSpecial) {
    throw new RangeError(`不支持的快捷键主键：${mainKey}`);
  }
  if (!isFunctionKey && modifierCount === 0) {
    throw new RangeError("非功能键快捷键必须至少包含一个修饰键（如 Ctrl / Alt / Shift）");
  }
  return parts.join("+");
}

function validateKeywordRules(rules) {
  if (!Array.isArray(rules)) throw new TypeError("会话关键词必须为列表");
  const sessions = new Set();
  return rules.map(rule => {
    const username = rule?.username;
    if (typeof username !== "string" || !username || username.length > 256 ||
        /[\s\x00-\x1f\x7f/\\]/.test(username) || sessions.has(username)) {
      throw new Error("关键词会话标识无效或重复");
    }
    sessions.add(username);
    if (!Array.isArray(rule.keywords) || !rule.keywords.length || rule.keywords.some(key =>
        typeof key !== "string" || !key || key !== key.trim() || /[\x00-\x1f\x7f]/.test(key))) {
      throw new TypeError("每个会话至少需要一个有效关键词，每行一个");
    }
    const keywords = rule.keywords.map(key => key.replace(/\s+/g, " "));
    if (new Set(keywords).size !== keywords.length) throw new Error("同一会话的关键词不能重复");
    return { username, keywords };
  });
}

function validateNotificationFilter(raw, base) {
  const mode = raw.mode === undefined ? base.mode : raw.mode;
  if (typeof mode !== "string" || !VALID_NOTIFICATION_MODES.has(mode.trim().toLowerCase())) {
    throw new RangeError(`不支持的通知模式：${mode}（仅支持 all / whitelist / blacklist）`);
  }
  return {
    mode: mode.trim().toLowerCase(),
    keywordRules: validateKeywordRules(raw.keywordRules === undefined ? base.keywordRules : raw.keywordRules),
    whitelist: validateUsernameList(raw.whitelist, "notifications.whitelist", base.whitelist),
    blacklist: validateUsernameList(raw.blacklist, "notifications.blacklist", base.blacklist),
  };
}

function validateNotificationSettings(raw, base = DEFAULT_NOTIFICATION_SETTINGS) {
  if (raw === undefined) {
    return {
      ...base,
      whitelist: [...(base.whitelist || [])],
      blacklist: [...(base.blacklist || [])],
      sounds: validateNotificationSoundsConfig(undefined, base.sounds),
    };
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new TypeError("通知设置必须为 JSON 对象");
  }

  const quietHoursStart = validateQuietTime(raw.quietHoursStart, "notifications.quietHoursStart", base.quietHoursStart);
  const quietHoursEnd = validateQuietTime(raw.quietHoursEnd, "notifications.quietHoursEnd", base.quietHoursEnd);
  if (quietHoursStart === quietHoursEnd) throw new RangeError("免打扰开始时间与结束时间不能相同");

  const styleRaw = raw.style === undefined ? base.style : raw.style;
  if (typeof styleRaw !== "string" || !VALID_NOTIFICATION_STYLES.has(styleRaw.trim().toLowerCase())) {
    throw new RangeError(`不支持的通知样式：${styleRaw}（仅支持 native / popup / both）`);
  }
  const style = styleRaw.trim().toLowerCase();

  const posRaw = raw.popupPosition === undefined ? base.popupPosition : raw.popupPosition;
  if (typeof posRaw !== "string" || !VALID_POPUP_POSITIONS.has(posRaw.trim().toLowerCase())) {
    throw new RangeError(
      `不支持的弹窗位置：${posRaw}（仅支持 top-left / top-right / top-center / bottom-left / bottom-right）`
    );
  }
  const popupPosition = posRaw.trim().toLowerCase();

  const durationRaw = raw.popupDurationMs === undefined ? base.popupDurationMs : raw.popupDurationMs;
  if (
    typeof durationRaw !== "number" ||
    !Number.isInteger(durationRaw) ||
    durationRaw < 1500 ||
    durationRaw > 30000
  ) {
    throw new RangeError("浮窗停留时间必须为 1500 到 30000 之间的整数毫秒值");
  }

  return {
    enabled: validateBooleanField(raw.enabled, "notifications.enabled", base.enabled),
    muted: validateBooleanField(raw.muted, "notifications.muted", base.muted),
    ...validateNotificationFilter(raw, base),
    groupOnlyAtMe: validateBooleanField(
      raw.groupOnlyAtMe,
      "notifications.groupOnlyAtMe",
      base.groupOnlyAtMe
    ),
    quietHoursEnabled: validateBooleanField(
      raw.quietHoursEnabled,
      "notifications.quietHoursEnabled",
      base.quietHoursEnabled
    ),
    quietHoursStart,
    quietHoursEnd,
    hideBodyInBlurMode: validateBooleanField(
      raw.hideBodyInBlurMode,
      "notifications.hideBodyInBlurMode",
      base.hideBodyInBlurMode
    ),
    style,
    popupPosition,
    popupDurationMs: durationRaw,
    sounds: validateNotificationSoundsConfig(raw.sounds, base.sounds),
  };
}

const FILTER_KEYS = ["mode", "whitelist", "blacklist"];

function validateNotificationFilters(raw = {}) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new TypeError("分账号通知规则必须为 JSON 对象");
  return Object.fromEntries(Object.entries(raw).map(([account, filter]) => {
    if (!account || account !== account.trim() || account.length > 256 || /[\x00-\x1f\x7f/\\]/.test(account)) {
      throw new Error("通知规则中的账号标识无效");
    }
    if (!filter || Object.keys(filter).some(key => !FILTER_KEYS.includes(key) && key !== "keywordRules") || FILTER_KEYS.some(key => filter[key] === undefined)) {
      throw new TypeError("分账号通知规则必须包含模式、白名单和黑名单");
    }
    return [account, validateNotificationFilter(filter, DEFAULT_NOTIFICATION_SETTINGS)];
  }));
}

function notificationSettingsForAccount({ notifications, notificationFilters }, account) {
  return Object.hasOwn(notificationFilters, account)
    ? { ...notifications, ...notificationFilters[account] }
    : notifications;
}

function notificationSettingsView(settings, account, { fsModule } = {}) {
  const effective = notificationSettingsForAccount(settings, account);
  const sounds = validateNotificationSoundsConfig(undefined, effective.sounds);
  // Legacy filters still apply, but have no known owner. Never send their IDs to a renderer before import.
  const usesLegacyFilter = !Object.hasOwn(settings.notificationFilters, account) &&
    (effective.mode !== "all" || effective.whitelist.length > 0 || effective.blacklist.length > 0);
  return {
    ...effective,
    sounds,
    soundStatuses: inspectNotificationSoundStatuses(sounds, { fsModule }),
    account,
    usesLegacyFilter,
    ...(usesLegacyFilter && { whitelist: [], blacklist: [] }),
  };
}

function updateNotificationSettings(settings, account, patch, { validateCustomSoundFiles = false, fsModule } = {}) {
  if (!patch || typeof patch !== "object" || Array.isArray(patch)) throw new TypeError("通知设置必须为 JSON 对象");
  const { notifications, notificationFilters } = settings;
  const current = notificationSettingsView(settings, account, { fsModule });
  if (Object.hasOwn(patch, "importLegacyFilter")) {
    if (patch.importLegacyFilter !== true || Object.keys(patch).length !== 1 || !current.usesLegacyFilter) {
      throw new Error("无法导入旧名单，请检查当前账号的通知规则");
    }
    const { mode, whitelist, blacklist } = notifications;
    patch = { mode, whitelist, blacklist };
  }
  if (Object.keys(patch).some(key => !Object.hasOwn(DEFAULT_NOTIFICATION_SETTINGS, key) || patch[key] === undefined)) {
    throw new TypeError("通知设置包含无效字段");
  }
  const changesFilter = Object.hasOwn(patch, "keywordRules") || FILTER_KEYS.some(key => Object.hasOwn(patch, key));
  if (changesFilter && !account) throw new Error("请先选择通知规则所属的账号");
  if (changesFilter && current.usesLegacyFilter && !Object.hasOwn(patch, "mode")) {
    throw new Error("请先导入旧名单或为当前账号选择新的通知模式");
  }
  const { mode, whitelist, blacklist, keywordRules, ...shared } = validateNotificationSettings(patch, current);
  if (validateCustomSoundFiles && Object.hasOwn(patch, "sounds") && patch.sounds && typeof patch.sounds === "object") {
    for (const ruleKey of Object.keys(patch.sounds)) {
      const ruleConfig = shared.sounds?.[ruleKey];
      if (ruleConfig?.preset === "custom") {
        assertValidLocalSoundFile(ruleConfig.filePath, { fsModule });
      }
    }
  }
  return {
    ...settings,
    notifications: { ...notifications, ...shared },
    notificationFilters: changesFilter ? { ...notificationFilters, [account]: { mode, whitelist, blacklist, keywordRules } } : notificationFilters,
  };
}

function validateDesktopSettings(parsed, { defaultBackendPort = 10392 } = {}) {
  if (parsed?.notifications?.keywordRules?.length) throw new Error("会话关键词必须归属具体账号");
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new TypeError("桌面设置必须为 JSON 对象");
  }

  const backendPort = validateBackendPort(parsed.backendPort === undefined ? defaultBackendPort : parsed.backendPort);

  if (parsed.outputDir !== undefined && typeof parsed.outputDir !== "string") {
    throw new TypeError("桌面设置中的 outputDir 必须为字符串");
  }
  if (
    parsed.pendingOutputDir !== undefined &&
    parsed.pendingOutputDir !== null &&
    typeof parsed.pendingOutputDir !== "string"
  ) {
    throw new TypeError("桌面设置中的 pendingOutputDir 必须为字符串或 null");
  }
  if (parsed.lastOutputDirError !== undefined && typeof parsed.lastOutputDirError !== "string") {
    throw new TypeError("桌面设置中的 lastOutputDirError 必须为字符串");
  }
  if (parsed.lastSeenUiBuildId !== undefined && typeof parsed.lastSeenUiBuildId !== "string") {
    throw new TypeError("桌面设置中的 lastSeenUiBuildId 必须为字符串");
  }

  return {
    ...parsed,
    closeBehavior: validateCloseBehavior(parsed.closeBehavior, "tray"),
    windowBaseSurface: validateWindowBaseSurface(
      parsed.windowBaseSurface,
      DEFAULT_WINDOW_BASE_SURFACE
    ),
    backendPort,
    mcpLanAccessEnabled: validateBooleanField(
      parsed.mcpLanAccessEnabled,
      "mcpLanAccessEnabled",
      false
    ),
    outputDir: parsed.outputDir === undefined ? "" : parsed.outputDir,
    pendingOutputDir: parsed.pendingOutputDir === undefined ? null : parsed.pendingOutputDir,
    lastOutputDirError:
      parsed.lastOutputDirError === undefined ? "" : parsed.lastOutputDirError.trim(),
    lastSeenUiBuildId:
      parsed.lastSeenUiBuildId === undefined ? "" : parsed.lastSeenUiBuildId.trim(),
    silentStart: validateBooleanField(parsed.silentStart, "silentStart", false),
    preventSleepDuringActiveTasks: validateBooleanField(
      parsed.preventSleepDuringActiveTasks,
      "preventSleepDuringActiveTasks",
      false
    ),
    globalShowHideHotkey: validateHotkeyAccelerator(parsed.globalShowHideHotkey, ""),
    perfSamplerEnabled: validateBooleanField(
      parsed.perfSamplerEnabled,
      "perfSamplerEnabled",
      false
    ),
    notifications: validateNotificationSettings(parsed.notifications, cloneDefaultNotifications()),
    notificationFilters: validateNotificationFilters(parsed.notificationFilters),
  };
}

module.exports = {
  DEFAULT_NOTIFICATION_SETTINGS,
  DEFAULT_NOTIFICATION_SOUNDS,
  DEFAULT_WINDOW_BASE_SURFACE,
  NOTIFICATION_SOUND_RULE_KEYS,
  VALID_CLOSE_BEHAVIORS,
  VALID_WINDOW_BASE_SURFACES,
  VALID_NOTIFICATION_MODES,
  VALID_NOTIFICATION_STYLES,
  VALID_POPUP_POSITIONS,
  VALID_NOTIFICATION_SOUND_PRESETS,
  VALID_CUSTOM_SOUND_EXTENSIONS,
  cloneDefaultNotifications,
  cloneDefaultNotificationSounds,
  parseDesktopSettingsText,
  writeFileAtomic,
  writeDesktopSettingsFileAtomic,
  validateCloseBehavior,
  validateWindowBaseSurface,
  validateQuietTime,
  validateUsernameList,
  acceleratorIdentity,
  validateHotkeyAccelerator,
  validateNotificationSoundsConfig,
  inspectNotificationSoundStatuses,
  validateNotificationSettings,
  notificationSettingsForAccount,
  notificationSettingsView,
  updateNotificationSettings,
  validateDesktopSettings,
};
