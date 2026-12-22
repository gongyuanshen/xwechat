const fs = require("node:fs");
const path = require("node:path");

const NOTIFICATION_SOUND_RULE_KEYS = Object.freeze([
  "groupMention",
  "keywordMatch",
  "pendingApproval",
]);

const NOTIFICATION_SOUND_RULE_META = Object.freeze({
  groupMention: Object.freeze({
    key: "groupMention",
    label: "普通群提及",
    description: "群聊中有人 @ 我时播放",
  }),
  keywordMatch: Object.freeze({
    key: "keywordMatch",
    label: "会话关键词命中",
    description: "命中高优先级会话关键词时播放",
  }),
  pendingApproval: Object.freeze({
    key: "pendingApproval",
    label: "待审批自动回复",
    description: "自动回复生成草稿等待审批时播放",
  }),
});

const BUILTIN_SOUND_PRESETS = Object.freeze(["chime", "ping", "urgent"]);
const VALID_NOTIFICATION_SOUND_PRESETS = new Set(["system", ...BUILTIN_SOUND_PRESETS, "custom"]);
const VALID_CUSTOM_SOUND_EXTENSIONS = new Set([".wav", ".ogg"]);
const MAX_CUSTOM_SOUND_PATH_LENGTH = 4096;
const MAX_CUSTOM_SOUND_BYTES = 5 * 1024 * 1024;
const AUDIO_WINDOW_IDLE_MS = 20_000;
const AUDIO_PLAYBACK_TIMEOUT_MS = 10_000;

const DEFAULT_NOTIFICATION_SOUNDS = Object.freeze({
  groupMention: Object.freeze({ preset: "system", filePath: "" }),
  keywordMatch: Object.freeze({ preset: "system", filePath: "" }),
  pendingApproval: Object.freeze({ preset: "system", filePath: "" }),
});

const presetWavCache = new Map();

function cloneDefaultNotificationSounds() {
  return {
    groupMention: { ...DEFAULT_NOTIFICATION_SOUNDS.groupMention },
    keywordMatch: { ...DEFAULT_NOTIFICATION_SOUNDS.keywordMatch },
    pendingApproval: { ...DEFAULT_NOTIFICATION_SOUNDS.pendingApproval },
  };
}

function parseMinutesFromHHMM(text) {
  const match = /^(\d{2}):(\d{2})$/.exec(String(text || "").trim());
  if (!match) return null;
  const h = Number(match[1]);
  const m = Number(match[2]);
  if (h < 0 || h > 23 || m < 0 || m > 59) return null;
  return h * 60 + m;
}

function isWithinQuietHours(nowDate, startHHMM, endHHMM) {
  const start = parseMinutesFromHHMM(startHHMM);
  const end = parseMinutesFromHHMM(endHHMM);
  if (start === null || end === null || start === end) return false;
  const date = nowDate instanceof Date ? nowDate : new Date(nowDate);
  if (Number.isNaN(date.getTime())) return false;
  const current = date.getHours() * 60 + date.getMinutes();
  if (start < end) {
    return current >= start && current < end;
  }
  // Overnight quiet window (e.g. 23:00 -> 08:00)
  return current >= start || current < end;
}

function isValidSoundRuleKey(rule) {
  return typeof rule === "string" && Object.hasOwn(NOTIFICATION_SOUND_RULE_META, rule);
}

function validateSoundFilePathSyntax(filePath) {
  if (typeof filePath !== "string") {
    throw new TypeError("自定义提示音路径必须为字符串");
  }
  const trimmed = filePath.trim();
  if (!trimmed) {
    throw new RangeError("选择自定义提示音时必须指定本地 .wav 或 .ogg 文件");
  }
  if (trimmed.length > MAX_CUSTOM_SOUND_PATH_LENGTH || /[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new RangeError("自定义提示音路径包含非法字符或长度超限");
  }
  if (/^(\\\\|\/\/)/.test(trimmed) || !path.isAbsolute(trimmed)) {
    throw new RangeError("自定义提示音必须为本地绝对文件路径");
  }
  const ext = path.extname(trimmed).toLowerCase();
  if (!VALID_CUSTOM_SOUND_EXTENSIONS.has(ext)) {
    throw new RangeError(`不支持的提示音格式：${ext || "无扩展名"}（仅支持 .wav / .ogg）`);
  }
  return trimmed;
}

function validateRuleSoundConfig(raw, ruleKey, baseRule = DEFAULT_NOTIFICATION_SOUNDS[ruleKey]) {
  if (!isValidSoundRuleKey(ruleKey)) {
    throw new RangeError(`未知的通知音效规则：${String(ruleKey)}`);
  }
  const fallback = baseRule || { preset: "system", filePath: "" };
  if (raw === undefined) {
    return { preset: fallback.preset, filePath: fallback.filePath };
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new TypeError(`通知音效规则 ${ruleKey} 必须为 JSON 对象`);
  }
  for (const key of Object.keys(raw)) {
    if (key !== "preset" && key !== "filePath") {
      throw new TypeError(`通知音效规则 ${ruleKey} 包含无效字段：${key}`);
    }
  }

  const presetRaw = raw.preset === undefined ? fallback.preset : raw.preset;
  if (typeof presetRaw !== "string" || !VALID_NOTIFICATION_SOUND_PRESETS.has(presetRaw.trim().toLowerCase())) {
    throw new RangeError(
      `不支持的通知音效预设：${String(presetRaw)}（仅支持 system / chime / ping / urgent / custom）`
    );
  }
  const preset = presetRaw.trim().toLowerCase();

  if (preset === "custom") {
    const filePathRaw =
      raw.filePath !== undefined
        ? raw.filePath
        : fallback.preset === "custom"
          ? fallback.filePath
          : "";
    return {
      preset: "custom",
      filePath: validateSoundFilePathSyntax(filePathRaw),
    };
  }

  if (raw.filePath !== undefined) {
    if (typeof raw.filePath !== "string") {
      throw new TypeError(`通知音效规则 ${ruleKey} 的 filePath 必须为字符串`);
    }
    if (raw.filePath.trim() !== "") {
      throw new RangeError("非自定义提示音不能指定本地音频路径");
    }
  }
  return { preset, filePath: "" };
}

function validateNotificationSoundsConfig(raw, base = DEFAULT_NOTIFICATION_SOUNDS) {
  const safeBase = base && typeof base === "object" ? base : DEFAULT_NOTIFICATION_SOUNDS;
  if (raw === undefined) {
    const cloned = {};
    for (const key of NOTIFICATION_SOUND_RULE_KEYS) {
      cloned[key] = validateRuleSoundConfig(safeBase[key], key, DEFAULT_NOTIFICATION_SOUNDS[key]);
    }
    return cloned;
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new TypeError("通知音效设置必须为 JSON 对象");
  }
  for (const key of Object.keys(raw)) {
    if (!isValidSoundRuleKey(key)) {
      throw new TypeError(`通知音效设置包含未知规则：${key}`);
    }
  }
  const result = {};
  for (const key of NOTIFICATION_SOUND_RULE_KEYS) {
    const baseRule = safeBase[key] || DEFAULT_NOTIFICATION_SOUNDS[key];
    result[key] = validateRuleSoundConfig(raw[key], key, baseRule);
  }
  return result;
}

function hasValidAudioHeader(buffer, ext) {
  if (!Buffer.isBuffer(buffer)) return false;
  if (ext === ".wav") {
    return (
      buffer.length >= 12 &&
      buffer.toString("ascii", 0, 4) === "RIFF" &&
      buffer.toString("ascii", 8, 12) === "WAVE"
    );
  }
  if (ext === ".ogg") {
    return buffer.length >= 4 && buffer.toString("ascii", 0, 4) === "OggS";
  }
  return false;
}

function inspectLocalSoundFile(filePath, { fsModule = fs } = {}) {
  let trimmed;
  try {
    trimmed = validateSoundFilePathSyntax(filePath);
  } catch (error) {
    const ext = typeof filePath === "string" ? path.extname(filePath.trim()).toLowerCase() : "";
    const isBadExt = Boolean(ext) && !VALID_CUSTOM_SOUND_EXTENSIONS.has(ext);
    return {
      ok: false,
      status: isBadExt ? "invalid_format" : "invalid_path",
      code: isBadExt ? "UNSUPPORTED_EXTENSION" : "INVALID_PATH",
      warning: `${error.message}，已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: typeof filePath === "string" ? filePath.trim() : "",
      fileName: typeof filePath === "string" ? path.basename(filePath.trim()) : "",
    };
  }

  const ext = path.extname(trimmed).toLowerCase();
  const fileName = path.basename(trimmed);
  let stat;
  try {
    stat = fsModule.statSync(trimmed);
  } catch (error) {
    const missing = error?.code === "ENOENT" || error?.code === "ENOTDIR";
    return {
      ok: false,
      status: missing ? "missing" : "unreadable",
      code: missing ? "FILE_NOT_FOUND" : "FILE_UNREADABLE",
      warning: missing
        ? `自定义提示音文件不存在或已被删除（${fileName}），已回退为系统默认提示音`
        : `自定义提示音文件无法读取（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  }

  if (!stat.isFile()) {
    return {
      ok: false,
      status: "invalid_path",
      code: "NOT_A_FILE",
      warning: `自定义提示音路径不是普通文件（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  }
  if (stat.size <= 0) {
    return {
      ok: false,
      status: "invalid_format",
      code: "EMPTY_FILE",
      warning: `自定义提示音文件为空（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  }
  if (stat.size > MAX_CUSTOM_SOUND_BYTES) {
    return {
      ok: false,
      status: "invalid_format",
      code: "FILE_TOO_LARGE",
      warning: `自定义提示音文件超过 5 MB 大小限制（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  }

  let fd = null;
  const header = Buffer.alloc(16);
  let bytesRead = 0;
  try {
    fd = fsModule.openSync(trimmed, "r");
    bytesRead = fsModule.readSync(fd, header, 0, header.length, 0);
  } catch {
    return {
      ok: false,
      status: "unreadable",
      code: "FILE_UNREADABLE",
      warning: `自定义提示音文件无法读取（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  } finally {
    if (fd !== null) {
      try {
        fsModule.closeSync(fd);
      } catch {}
    }
  }

  if (!hasValidAudioHeader(header.subarray(0, bytesRead), ext)) {
    return {
      ok: false,
      status: "invalid_format",
      code: "INVALID_AUDIO_HEADER",
      warning: `自定义提示音文件格式无效或已损坏（${fileName}），已回退为系统默认提示音`,
      fallbackToSystem: true,
      filePath: trimmed,
      fileName,
    };
  }

  return {
    ok: true,
    status: "ok",
    code: "OK",
    warning: "",
    fallbackToSystem: false,
    filePath: trimmed,
    fileName,
    ext,
    mimeType: ext === ".ogg" ? "audio/ogg" : "audio/wav",
    sizeBytes: stat.size,
  };
}

function assertValidLocalSoundFile(filePath, { fsModule = fs } = {}) {
  const info = inspectLocalSoundFile(filePath, { fsModule });
  if (!info.ok) {
    // Strip the runtime fallback suffix when rejecting an explicit selection/save.
    const message = info.warning.replace(/，已回退为系统默认提示音$/, "");
    const error = new Error(message);
    error.code = info.code;
    throw error;
  }
  return info;
}

function inspectNotificationSoundStatuses(sounds, { fsModule = fs } = {}) {
  const statuses = {};
  for (const key of NOTIFICATION_SOUND_RULE_KEYS) {
    const cfg = sounds?.[key] || DEFAULT_NOTIFICATION_SOUNDS[key];
    if (cfg?.preset !== "custom") {
      statuses[key] = {
        status: "ok",
        code: "OK",
        warning: "",
        fallbackToSystem: false,
      };
      continue;
    }
    const info = inspectLocalSoundFile(cfg.filePath, { fsModule });
    statuses[key] = {
      status: info.status,
      code: info.code,
      warning: info.warning,
      fallbackToSystem: info.fallbackToSystem,
    };
  }
  return statuses;
}

function evaluateNotificationSilence({ settings = null, isLocked = false, now = new Date(), checkEnabled = false } = {}) {
  if (isLocked === true) {
    return { silenced: true, reason: "locked" };
  }
  if (checkEnabled && settings?.enabled === false) {
    return { silenced: true, reason: "disabled" };
  }
  if (settings?.muted === true) {
    return { silenced: true, reason: "muted" };
  }
  if (
    settings?.quietHoursEnabled === true &&
    isWithinQuietHours(now, settings.quietHoursStart, settings.quietHoursEnd)
  ) {
    return { silenced: true, reason: "quiet_hours" };
  }
  return { silenced: false, reason: "" };
}

function renderPcmWav(segments, { sampleRate = 22050 } = {}) {
  const totalSamples = segments.reduce((sum, seg) => sum + Math.max(1, Math.round((seg.durationMs / 1000) * sampleRate)), 0);
  const dataSize = totalSamples * 2;
  const buffer = Buffer.alloc(44 + dataSize);

  buffer.write("RIFF", 0, 4, "ascii");
  buffer.writeUInt32LE(36 + dataSize, 4);
  buffer.write("WAVE", 8, 4, "ascii");
  buffer.write("fmt ", 12, 4, "ascii");
  buffer.writeUInt32LE(16, 16); // PCM chunk size
  buffer.writeUInt16LE(1, 20); // PCM format
  buffer.writeUInt16LE(1, 22); // Mono
  buffer.writeUInt32LE(sampleRate, 24);
  buffer.writeUInt32LE(sampleRate * 2, 28); // ByteRate
  buffer.writeUInt16LE(2, 32); // BlockAlign
  buffer.writeUInt16LE(16, 34); // BitsPerSample
  buffer.write("data", 36, 4, "ascii");
  buffer.writeUInt32LE(dataSize, 40);

  let offset = 44;
  for (const seg of segments) {
    const count = Math.max(1, Math.round((seg.durationMs / 1000) * sampleRate));
    const freq = Number(seg.freq) || 0;
    const harmonic = Number(seg.harmonic) || 0;
    const gain = Math.max(0, Math.min(0.6, Number(seg.gain) || 0));
    const attackSamples = Math.min(count, Math.max(1, Math.round(0.01 * sampleRate)));
    const releaseSamples = Math.min(count, Math.max(1, Math.round(0.03 * sampleRate)));

    for (let i = 0; i < count; i += 1) {
      let sample = 0;
      if (freq > 0 && gain > 0) {
        const t = i / sampleRate;
        let env = 1;
        if (i < attackSamples) env = i / attackSamples;
        else if (i > count - releaseSamples) env = Math.max(0, (count - i) / releaseSamples);
        const decay = Math.exp(-3.2 * (i / count));
        const wave = Math.sin(2 * Math.PI * freq * t) +
          (harmonic > 0 ? 0.28 * Math.sin(2 * Math.PI * harmonic * t) : 0);
        sample = Math.max(-1, Math.min(1, wave * gain * env * decay));
      }
      buffer.writeInt16LE(Math.round(sample * 32767), offset);
      offset += 2;
    }
  }
  return buffer;
}

function buildPresetWavBuffer(preset) {
  const normalized = String(preset || "").trim().toLowerCase();
  if (!BUILTIN_SOUND_PRESETS.includes(normalized)) {
    throw new RangeError(`不支持的内置提示音预设：${String(preset)}`);
  }
  if (presetWavCache.has(normalized)) {
    return presetWavCache.get(normalized);
  }
  const definitions = {
    // 柔和双音：普通群提及
    chime: [
      { freq: 523.25, harmonic: 1046.5, durationMs: 110, gain: 0.34 },
      { freq: 0, durationMs: 25, gain: 0 },
      { freq: 659.25, harmonic: 1318.5, durationMs: 190, gain: 0.36 },
    ],
    // 清亮短音：会话关键词命中
    ping: [
      { freq: 880, harmonic: 1760, durationMs: 120, gain: 0.36 },
      { freq: 0, durationMs: 20, gain: 0 },
      { freq: 1108.73, harmonic: 2217.46, durationMs: 180, gain: 0.38 },
    ],
    // 醒目三连音：待审批自动回复
    urgent: [
      { freq: 783.99, harmonic: 1567.98, durationMs: 85, gain: 0.38 },
      { freq: 0, durationMs: 35, gain: 0 },
      { freq: 987.77, harmonic: 1975.53, durationMs: 85, gain: 0.38 },
      { freq: 0, durationMs: 35, gain: 0 },
      { freq: 1174.66, harmonic: 2349.32, durationMs: 180, gain: 0.4 },
    ],
  };
  const wav = renderPcmWav(definitions[normalized]);
  presetWavCache.set(normalized, wav);
  return wav;
}

async function chooseNotificationSoundFile({
  event,
  parentWindow,
  dialog,
  isTrustedSender,
  isLocked = () => false,
  getLockEpoch = () => 0,
  fsModule = fs,
} = {}) {
  if (typeof isTrustedSender === "function" && !isTrustedSender(event)) {
    throw new Error("此桌面接口只允许桌面主窗口调用");
  }
  if (!parentWindow || (event?.sender && parentWindow.webContents && event.sender !== parentWindow.webContents)) {
    throw new Error("提示音文件选择请求来源不是主窗口");
  }
  if (isLocked()) {
    throw new Error("应用已锁定，暂不能选择提醒音效文件");
  }
  const epoch = Number(getLockEpoch());
  const result = await dialog.showOpenDialog(parentWindow, {
    title: "选择提醒音效文件（.wav / .ogg）",
    properties: ["openFile"],
    filters: [{ name: "提醒音效 (*.wav, *.ogg)", extensions: ["wav", "ogg"] }],
  });
  if (isLocked() || Number(getLockEpoch()) !== epoch) {
    throw new Error("应用已锁定，提醒音效文件选择已中止");
  }
  if (typeof isTrustedSender === "function" && !isTrustedSender(event)) {
    throw new Error("此桌面接口只允许桌面主窗口调用");
  }
  if (result?.canceled === true) {
    return { canceled: true };
  }
  if (
    result?.canceled !== false ||
    !Array.isArray(result.filePaths) ||
    result.filePaths.length !== 1
  ) {
    throw new Error("系统未返回有效的音频文件选择结果");
  }
  const info = assertValidLocalSoundFile(result.filePaths[0], { fsModule });
  return {
    canceled: false,
    filePath: info.filePath,
    fileName: info.fileName,
    ext: info.ext,
    sizeBytes: info.sizeBytes,
  };
}

function createNotificationSoundPlayer({
  BrowserWindow = null,
  shell = null,
  isLocked = () => false,
  getLockEpoch = () => 0,
  nowFn = () => Date.now(),
  log = () => {},
  diagnostics = { record() {} },
  playAudioDataUrl = null,
  playSystemDefault = null,
  fsModule = fs,
} = {}) {
  let stopped = false;
  let playbackGeneration = 0;
  let audioWindow = null;
  let audioWindowReady = null;
  let idleTimer = null;

  function clearIdleTimer() {
    if (idleTimer) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
  }

  function destroyAudioWindow() {
    clearIdleTimer();
    const win = audioWindow;
    audioWindow = null;
    audioWindowReady = null;
    if (win && !win.isDestroyed?.()) {
      try {
        win.destroy();
      } catch {}
    }
  }

  function scheduleIdleDestroy() {
    clearIdleTimer();
    idleTimer = setTimeout(() => {
      idleTimer = null;
      destroyAudioWindow();
    }, AUDIO_WINDOW_IDLE_MS);
    idleTimer.unref?.();
  }

  async function ensureAudioWindow() {
    if (audioWindow && !audioWindow.isDestroyed?.() && audioWindowReady) {
      const existingWin = audioWindow;
      try {
        await audioWindowReady;
      } catch (error) {
        if (audioWindow === existingWin) destroyAudioWindow();
        throw error;
      }
      if (audioWindow === existingWin && !existingWin.isDestroyed?.()) {
        return existingWin;
      }
    }
    if (!BrowserWindow) {
      throw new Error("当前运行环境不支持本地音频播放窗口");
    }
    const win = new BrowserWindow({
      width: 1,
      height: 1,
      show: false,
      focusable: false,
      skipTaskbar: true,
      frame: false,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        backgroundThrottling: false,
      },
    });
    win.webContents?.on?.("will-navigate", (event) => event.preventDefault());
    win.webContents?.setWindowOpenHandler?.(() => ({ action: "deny" }));
    win.on?.("closed", () => {
      if (audioWindow === win) {
        audioWindow = null;
        audioWindowReady = null;
        clearIdleTimer();
      }
    });
    audioWindow = win;
    const html = "<!doctype html><html><head><meta charset=\"utf-8\"></head><body></body></html>";
    const readyPromise = Promise.resolve(
      win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`)
    );
    audioWindowReady = readyPromise;
    try {
      await readyPromise;
    } catch (error) {
      if (audioWindow === win) {
        destroyAudioWindow();
      } else if (!win.isDestroyed?.()) {
        try {
          win.destroy();
        } catch {}
      }
      throw error;
    }
    return win;
  }

  async function defaultPlayAudioDataUrl(dataUrl, { epoch, generation }) {
    if (!/^data:audio\/(wav|ogg);base64,[A-Za-z0-9+/=]+$/.test(String(dataUrl || ""))) {
      throw new Error("音频数据格式无效");
    }
    const win = await ensureAudioWindow();
    if (
      !win ||
      win.isDestroyed?.() ||
      stopped ||
      isLocked() ||
      Number(getLockEpoch()) !== epoch ||
      generation !== playbackGeneration
    ) {
      return false;
    }
    clearIdleTimer();
    const script = `(() => new Promise((resolve, reject) => {
      try {
        if (typeof window.__xwechatStopAudio === 'function') window.__xwechatStopAudio();
        const audio = new Audio(${JSON.stringify(dataUrl)});
        let settled = false;
        let timer = null;
        const finish = (ok, err) => {
          if (settled) return;
          settled = true;
          if (timer) clearTimeout(timer);
          if (window.__xwechatStopAudio === stop) window.__xwechatStopAudio = null;
          if (ok) resolve(true);
          else reject(err || new Error('音频播放失败'));
        };
        const stop = () => {
          try { audio.pause(); audio.src = ''; } catch {}
          finish(true);
        };
        window.__xwechatStopAudio = stop;
        audio.onended = () => finish(true);
        audio.onerror = () => finish(false, new Error('音频解码或播放失败'));
        timer = setTimeout(stop, ${AUDIO_PLAYBACK_TIMEOUT_MS});
        const p = audio.play();
        if (p && typeof p.catch === 'function') p.catch(err => finish(false, err));
      } catch (err) {
        reject(err);
      }
    }))()`;
    try {
      await win.webContents.executeJavaScript(script, true);
      scheduleIdleDestroy();
      return true;
    } catch (error) {
      scheduleIdleDestroy();
      throw error;
    }
  }

  function invokeSystemDefault() {
    if (typeof playSystemDefault === "function") {
      return playSystemDefault();
    }
    if (typeof shell?.beep === "function") {
      shell.beep();
      return true;
    }
    return false;
  }

  function prepareRuleSound(rule, settings, { now = new Date(), checkEnabled = false } = {}) {
    const silence = evaluateNotificationSilence({
      settings,
      isLocked: Boolean(isLocked?.()),
      now,
      checkEnabled,
    });
    const validRule = isValidSoundRuleKey(rule) ? rule : null;
    const ruleConfig =
      validRule && settings?.sounds && typeof settings.sounds === "object"
        ? settings.sounds[validRule]
        : null;
    const preset =
      typeof ruleConfig?.preset === "string" && VALID_NOTIFICATION_SOUND_PRESETS.has(ruleConfig.preset)
        ? ruleConfig.preset
        : "system";
    const filePath = preset === "custom" ? String(ruleConfig?.filePath || "").trim() : "";

    if (silence.silenced) {
      return {
        rule: validRule,
        silenced: true,
        silenceReason: silence.reason,
        mode: "silent",
        preset,
        filePath,
        fallbackUsed: false,
        warning: "",
        code: "SILENCED",
      };
    }

    if (!validRule || preset === "system") {
      return {
        rule: validRule,
        silenced: false,
        silenceReason: "",
        mode: "system",
        preset: "system",
        filePath: "",
        fallbackUsed: false,
        warning: "",
        code: "OK",
      };
    }

    if (BUILTIN_SOUND_PRESETS.includes(preset)) {
      return {
        rule: validRule,
        silenced: false,
        silenceReason: "",
        mode: "preset",
        preset,
        filePath: "",
        fallbackUsed: false,
        warning: "",
        code: "OK",
      };
    }

    const inspection = inspectLocalSoundFile(filePath, { fsModule });
    if (inspection.ok) {
      return {
        rule: validRule,
        silenced: false,
        silenceReason: "",
        mode: "custom",
        preset: "custom",
        filePath: inspection.filePath,
        fileName: inspection.fileName,
        ext: inspection.ext,
        mimeType: inspection.mimeType,
        fallbackUsed: false,
        warning: "",
        code: "OK",
      };
    }

    return {
      rule: validRule,
      silenced: false,
      silenceReason: "",
      mode: "system",
      preset: "custom",
      filePath: inspection.filePath,
      fileName: inspection.fileName,
      fallbackUsed: true,
      warning: inspection.warning,
      code: inspection.code,
    };
  }

  async function playPlan(
    plan,
    { nativeSoundActive = false, now = new Date(), settings = null, checkEnabled = false } = {}
  ) {
    if (stopped || !plan) {
      return { played: false, silenced: true, silenceReason: "stopped", fallbackUsed: false, warning: "", code: "STOPPED" };
    }
    const currentSilence = evaluateNotificationSilence({
      settings,
      isLocked: Boolean(isLocked?.()),
      now,
      checkEnabled,
    });
    if (plan.silenced || plan.mode === "silent" || currentSilence.silenced) {
      return {
        played: false,
        silenced: true,
        silenceReason: currentSilence.silenced ? currentSilence.reason : plan.silenceReason || "silenced",
        rule: plan.rule || null,
        mode: "silent",
        preset: plan.preset || "system",
        fallbackUsed: false,
        warning: "",
        code: "SILENCED",
      };
    }

    const epoch = Number(getLockEpoch());
    const generation = ++playbackGeneration;
    const isStillValid = () =>
      !stopped &&
      !isLocked() &&
      Number(getLockEpoch()) === epoch &&
      generation === playbackGeneration;

    const triggerAudio = typeof playAudioDataUrl === "function" ? playAudioDataUrl : defaultPlayAudioDataUrl;

    if (plan.mode === "system") {
      if (!nativeSoundActive) {
        await Promise.resolve(invokeSystemDefault());
      }
      return {
        played: true,
        silenced: false,
        silenceReason: "",
        channel: nativeSoundActive ? "native-system" : "system-default",
        rule: plan.rule || null,
        mode: "system",
        preset: plan.preset || "system",
        fallbackUsed: Boolean(plan.fallbackUsed),
        warning: plan.warning || "",
        code: plan.code || "OK",
      };
    }

    if (plan.mode === "preset") {
      const wav = buildPresetWavBuffer(plan.preset);
      const dataUrl = `data:audio/wav;base64,${wav.toString("base64")}`;
      try {
        await triggerAudio(dataUrl, {
          epoch,
          generation,
          rule: plan.rule || null,
          mode: "preset",
          preset: plan.preset,
        });
        if (!isStillValid()) {
          return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
        }
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "audio",
          rule: plan.rule || null,
          mode: "preset",
          preset: plan.preset,
          fallbackUsed: false,
          warning: "",
          code: "OK",
        };
      } catch (error) {
        log(`[notification-sounds] preset playback failed rule=${plan.rule} preset=${plan.preset}`);
        diagnostics.record("notification.failed", { component: "notification", reason_code: "rejected" });
        if (!isStillValid()) {
          return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
        }
        await Promise.resolve(invokeSystemDefault());
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "system-default",
          rule: plan.rule || null,
          mode: "system",
          preset: plan.preset,
          fallbackUsed: true,
          warning: "内置提示音播放失败，已回退为系统默认提示音",
          code: "PLAYBACK_FAILED",
          error,
        };
      }
    }

    if (plan.mode === "custom") {
      const fileName = plan.fileName || path.basename(plan.filePath || "");
      let bytes;
      try {
        const readPromise = fsModule.promises?.readFile
          ? fsModule.promises.readFile(plan.filePath)
          : Promise.resolve(fsModule.readFileSync(plan.filePath));
        bytes = await readPromise;
      } catch {
        if (!isStillValid()) {
          return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
        }
        const warning = `自定义提示音文件无法读取（${fileName}），已回退为系统默认提示音`;
        log(`[notification-sounds] custom file read failed rule=${plan.rule}`);
        diagnostics.record("notification.failed", { component: "notification", reason_code: "missing" });
        await Promise.resolve(invokeSystemDefault());
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "system-default",
          rule: plan.rule || null,
          mode: "system",
          preset: "custom",
          filePath: plan.filePath,
          fallbackUsed: true,
          warning,
          code: "FILE_UNREADABLE",
        };
      }

      if (!isStillValid()) {
        return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
      }

      const ext = plan.ext || path.extname(plan.filePath || "").toLowerCase();
      if (!Buffer.isBuffer(bytes) || bytes.length <= 0 || bytes.length > MAX_CUSTOM_SOUND_BYTES || !hasValidAudioHeader(bytes, ext)) {
        const warning = `自定义提示音文件格式无效或已损坏（${fileName}），已回退为系统默认提示音`;
        log(`[notification-sounds] custom file invalid header rule=${plan.rule}`);
        diagnostics.record("notification.failed", { component: "notification", reason_code: "parse" });
        await Promise.resolve(invokeSystemDefault());
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "system-default",
          rule: plan.rule || null,
          mode: "system",
          preset: "custom",
          filePath: plan.filePath,
          fallbackUsed: true,
          warning,
          code: "INVALID_AUDIO_HEADER",
        };
      }

      const mimeType = plan.mimeType || (ext === ".ogg" ? "audio/ogg" : "audio/wav");
      const dataUrl = `data:${mimeType};base64,${bytes.toString("base64")}`;
      try {
        await triggerAudio(dataUrl, {
          epoch,
          generation,
          rule: plan.rule || null,
          mode: "custom",
          preset: "custom",
          filePath: plan.filePath,
          mimeType,
        });
        if (!isStillValid()) {
          return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
        }
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "audio",
          rule: plan.rule || null,
          mode: "custom",
          preset: "custom",
          filePath: plan.filePath,
          fallbackUsed: false,
          warning: "",
          code: "OK",
        };
      } catch {
        if (!isStillValid()) {
          return { played: false, silenced: true, silenceReason: "locked", fallbackUsed: false, warning: "", code: "ABORTED" };
        }
        const warning = `自定义提示音解码播放失败（${fileName}），已回退为系统默认提示音`;
        log(`[notification-sounds] custom audio playback failed rule=${plan.rule}`);
        diagnostics.record("notification.failed", { component: "notification", reason_code: "rejected" });
        await Promise.resolve(invokeSystemDefault());
        return {
          played: true,
          silenced: false,
          silenceReason: "",
          channel: "system-default",
          rule: plan.rule || null,
          mode: "system",
          preset: "custom",
          filePath: plan.filePath,
          fallbackUsed: true,
          warning,
          code: "PLAYBACK_FAILED",
        };
      }
    }

    return { played: false, silenced: false, silenceReason: "", fallbackUsed: false, warning: "", code: "UNKNOWN" };
  }

  async function previewRuleSound({ rule, sound = undefined, settings = {}, now = new Date() } = {}) {
    if (!isValidSoundRuleKey(rule)) {
      throw new RangeError(`不支持的通知音效规则：${String(rule)}`);
    }
    if (stopped || isLocked()) {
      throw new Error("应用已锁定，暂不能试听提醒音效");
    }
    const epoch = Number(getLockEpoch());
    const baseSounds = validateNotificationSoundsConfig(settings?.sounds, cloneDefaultNotificationSounds());
    const effectiveRuleConfig =
      sound !== undefined
        ? validateRuleSoundConfig(sound, rule, baseSounds[rule])
        : baseSounds[rule];
    const trialSettings = {
      ...settings,
      sounds: {
        ...baseSounds,
        [rule]: effectiveRuleConfig,
      },
    };

    const plan = prepareRuleSound(rule, trialSettings, { now, checkEnabled: false });
    if (plan.silenced) {
      let warning = "";
      let fallbackUsed = false;
      let code = "SILENCED";
      if (effectiveRuleConfig.preset === "custom") {
        const check = inspectLocalSoundFile(effectiveRuleConfig.filePath, { fsModule });
        if (!check.ok) {
          warning = check.warning;
          fallbackUsed = true;
          code = check.code;
        }
      }
      const silenceMessage =
        plan.silenceReason === "muted"
          ? "当前已开启静音，已保持静默未播放试听音效。"
          : plan.silenceReason === "quiet_hours"
            ? `当前处于免打扰时段（${trialSettings.quietHoursStart || ""}–${trialSettings.quietHoursEnd || ""}），已保持静默未播放试听音效。`
            : "当前处于静默状态，未播放试听音效。";
      return {
        played: false,
        silenced: true,
        silenceReason: plan.silenceReason,
        rule,
        mode: "silent",
        preset: effectiveRuleConfig.preset,
        filePath: effectiveRuleConfig.filePath,
        fallbackUsed,
        warning,
        message: silenceMessage,
        code,
      };
    }

    const result = await playPlan(plan, {
      nativeSoundActive: false,
      now,
      settings: trialSettings,
      checkEnabled: false,
    });
    if (stopped || isLocked() || Number(getLockEpoch()) !== epoch) {
      throw new Error("应用已锁定，提醒音效试听已中止");
    }
    return {
      ...result,
      rule,
      preset: effectiveRuleConfig.preset,
      filePath: effectiveRuleConfig.filePath,
      message: result.fallbackUsed && result.warning ? result.warning : "",
    };
  }

  function stopPlayback() {
    playbackGeneration += 1;
    destroyAudioWindow();
  }

  function stopIfSilenced(settings, { now = new Date(nowFn()), checkEnabled = true } = {}) {
    const silence = evaluateNotificationSilence({
      settings,
      isLocked: Boolean(isLocked?.()),
      now,
      checkEnabled,
    });
    if (silence.silenced) {
      stopPlayback();
      return true;
    }
    return false;
  }

  function onLockStateChange(locked) {
    if (locked) {
      stopPlayback();
    }
  }

  function stop() {
    stopped = true;
    stopPlayback();
  }

  return {
    prepareRuleSound,
    playPlan,
    previewRuleSound,
    stopPlayback,
    stopIfSilenced,
    onLockStateChange,
    stop,
  };
}

module.exports = {
  NOTIFICATION_SOUND_RULE_KEYS,
  NOTIFICATION_SOUND_RULE_META,
  BUILTIN_SOUND_PRESETS,
  VALID_NOTIFICATION_SOUND_PRESETS,
  VALID_CUSTOM_SOUND_EXTENSIONS,
  MAX_CUSTOM_SOUND_BYTES,
  DEFAULT_NOTIFICATION_SOUNDS,
  cloneDefaultNotificationSounds,
  parseMinutesFromHHMM,
  isWithinQuietHours,
  isValidSoundRuleKey,
  validateSoundFilePathSyntax,
  validateRuleSoundConfig,
  validateNotificationSoundsConfig,
  hasValidAudioHeader,
  inspectLocalSoundFile,
  assertValidLocalSoundFile,
  inspectNotificationSoundStatuses,
  evaluateNotificationSilence,
  buildPresetWavBuffer,
  chooseNotificationSoundFile,
  createNotificationSoundPlayer,
};
