const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const { EventEmitter } = require("node:events");

const {
  BUILTIN_SOUND_PRESETS,
  MAX_CUSTOM_SOUND_BYTES,
  buildPresetWavBuffer,
  inspectLocalSoundFile,
  assertValidLocalSoundFile,
  chooseNotificationSoundFile,
  createNotificationSoundPlayer,
} = require("../src/notification-sounds.cjs");
const {
  parseDesktopSettingsText,
  validateCloseBehavior,
  validateDesktopSettings,
  notificationSettingsForAccount,
  notificationSettingsView,
  updateNotificationSettings,
} = require("../src/desktop-settings.cjs");

test("built-in presets synthesize distinct valid PCM WAV buffers with non-silent samples", () => {
  const buffers = new Map();
  for (const preset of BUILTIN_SOUND_PRESETS) {
    const wav = buildPresetWavBuffer(preset);
    assert.ok(Buffer.isBuffer(wav));
    assert.equal(wav.toString("ascii", 0, 4), "RIFF");
    assert.equal(wav.toString("ascii", 8, 12), "WAVE");
    assert.equal(wav.toString("ascii", 12, 16), "fmt ");
    assert.equal(wav.toString("ascii", 36, 40), "data");
    const dataSize = wav.readUInt32LE(40);
    assert.equal(wav.length, 44 + dataSize);
    assert.equal(wav.readUInt32LE(4), 36 + dataSize);
    let maxAmplitude = 0;
    for (let offset = 44; offset < wav.length; offset += 2) {
      maxAmplitude = Math.max(maxAmplitude, Math.abs(wav.readInt16LE(offset)));
    }
    assert.ok(maxAmplitude > 1000, `${preset} must contain audible PCM samples`);
    buffers.set(preset, wav);
  }
  assert.notEqual(Buffer.compare(buffers.get("chime"), buffers.get("ping")), 0);
  assert.notEqual(Buffer.compare(buffers.get("ping"), buffers.get("urgent")), 0);
  assert.notEqual(Buffer.compare(buffers.get("chime"), buffers.get("urgent")), 0);
  assert.throws(() => buildPresetWavBuffer("unknown"), /不支持的内置提示音预设/);
});

test("inspectLocalSoundFile validates .wav and .ogg format, readability, size and rejects spoofing", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-sound-inspect-"));
  const wavPath = path.join(root, "ok.wav");
  const oggPath = path.join(root, "ok.ogg");
  const mp3Path = path.join(root, "bad.mp3");
  const emptyWav = path.join(root, "empty.wav");
  const fakeWav = path.join(root, "fake.wav");
  const fakeOgg = path.join(root, "fake.ogg");
  const dirWav = path.join(root, "dir.wav");

  try {
    fs.writeFileSync(wavPath, buildPresetWavBuffer("ping"));
    fs.writeFileSync(oggPath, Buffer.from("OggS\x00\x02synthetic-ogg", "binary"));
    fs.writeFileSync(mp3Path, Buffer.from("ID3synthetic-mp3", "binary"));
    fs.writeFileSync(emptyWav, Buffer.alloc(0));
    fs.writeFileSync(fakeWav, Buffer.from("NOT_A_WAV_HEADER_1234", "utf8"));
    fs.writeFileSync(fakeOgg, Buffer.from("RIFF1234WAVE", "utf8"));
    fs.mkdirSync(dirWav);

    const wavInfo = assertValidLocalSoundFile(wavPath);
    assert.equal(wavInfo.ok, true);
    assert.equal(wavInfo.mimeType, "audio/wav");
    assert.equal(wavInfo.ext, ".wav");

    const oggInfo = assertValidLocalSoundFile(oggPath);
    assert.equal(oggInfo.ok, true);
    assert.equal(oggInfo.mimeType, "audio/ogg");
    assert.equal(oggInfo.ext, ".ogg");

    assert.equal(inspectLocalSoundFile("relative/ok.wav").code, "INVALID_PATH");
    for (const uncPath of ["\\\\192.0.2.1\\share\\a.wav", "//192.0.2.1/share/a.wav", "\\\\?\\C:\\ok.wav"]) {
      const uncResult = inspectLocalSoundFile(uncPath, {
        fsModule: {
          statSync: () => assert.fail("UNC/device path must never touch filesystem"),
          openSync: () => assert.fail("UNC/device path must never touch filesystem"),
        },
      });
      assert.equal(uncResult.ok, false);
      assert.equal(uncResult.code, "INVALID_PATH");
    }
    assert.equal(inspectLocalSoundFile(mp3Path).code, "UNSUPPORTED_EXTENSION");
    assert.equal(inspectLocalSoundFile(path.join(root, "missing.wav")).code, "FILE_NOT_FOUND");
    assert.equal(inspectLocalSoundFile(dirWav).code, "NOT_A_FILE");
    assert.equal(inspectLocalSoundFile(emptyWav).code, "EMPTY_FILE");
    assert.equal(inspectLocalSoundFile(fakeWav).code, "INVALID_AUDIO_HEADER");
    assert.equal(inspectLocalSoundFile(fakeOgg).code, "INVALID_AUDIO_HEADER");

    // Oversized file check via injected fsModule
    const oversized = inspectLocalSoundFile(wavPath, {
      fsModule: {
        statSync: () => ({ isFile: () => true, size: MAX_CUSTOM_SOUND_BYTES + 1 }),
      },
    });
    assert.equal(oversized.ok, false);
    assert.equal(oversized.code, "FILE_TOO_LARGE");

    // Unreadable file check via injected fsModule
    const unreadable = inspectLocalSoundFile(wavPath, {
      fsModule: {
        statSync: () => ({ isFile: () => true, size: 100 }),
        openSync: () => {
          const err = new Error("permission denied");
          err.code = "EACCES";
          throw err;
        },
      },
    });
    assert.equal(unreadable.ok, false);
    assert.equal(unreadable.status, "unreadable");
    assert.equal(unreadable.code, "FILE_UNREADABLE");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("previewRuleSound plays presets/custom files, enforces 0 plays on mute/DND/lock, and falls back with explicit warning", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-sound-preview-"));
  const wavPath = path.join(root, "custom.wav");
  const oggPath = path.join(root, "custom.ogg");
  fs.writeFileSync(wavPath, buildPresetWavBuffer("chime"));
  fs.writeFileSync(oggPath, Buffer.from("OggS\x00\x02synthetic-ogg", "binary"));

  const playedAudio = [];
  let systemBeeps = 0;
  let locked = false;
  let lockEpoch = 1;
  const player = createNotificationSoundPlayer({
    isLocked: () => locked,
    getLockEpoch: () => lockEpoch,
    playAudioDataUrl: async (dataUrl, meta) => {
      playedAudio.push({ dataUrl, meta });
      return true;
    },
    playSystemDefault: () => {
      systemBeeps += 1;
      return true;
    },
  });

  try {
    const baseSettings = {
      enabled: true,
      muted: false,
      quietHoursEnabled: true,
      quietHoursStart: "23:00",
      quietHoursEnd: "08:00",
      sounds: {
        groupMention: { preset: "custom", filePath: wavPath },
        keywordMatch: { preset: "ping", filePath: "" },
        pendingApproval: { preset: "custom", filePath: oggPath },
      },
    };
    const daytime = new Date(2026, 0, 1, 14, 0);
    const quietNight = new Date(2026, 0, 1, 2, 0);

    // Normal daytime plays distinct audio for each rule
    const r1 = await player.previewRuleSound({ rule: "groupMention", settings: baseSettings, now: daytime });
    const r2 = await player.previewRuleSound({ rule: "keywordMatch", settings: baseSettings, now: daytime });
    const r3 = await player.previewRuleSound({ rule: "pendingApproval", settings: baseSettings, now: daytime });
    assert.equal(r1.played, true);
    assert.equal(r2.played, true);
    assert.equal(r3.played, true);
    assert.equal(playedAudio.length, 3);
    assert.ok(playedAudio[0].dataUrl.startsWith("data:audio/wav;base64,"));
    assert.equal(playedAudio[0].meta.filePath, wavPath);
    assert.equal(playedAudio[1].meta.preset, "ping");
    assert.ok(playedAudio[2].dataUrl.startsWith("data:audio/ogg;base64,"));
    assert.equal(playedAudio[2].meta.filePath, oggPath);
    assert.equal(systemBeeps, 0);

    // Muted => 0 plays
    const mutedRes = await player.previewRuleSound({
      rule: "keywordMatch",
      settings: { ...baseSettings, muted: true },
      now: daytime,
    });
    assert.equal(mutedRes.played, false);
    assert.equal(mutedRes.silenced, true);
    assert.equal(mutedRes.silenceReason, "muted");
    assert.equal(playedAudio.length, 3);
    assert.equal(systemBeeps, 0);

    // Quiet hours => 0 plays
    const dndRes = await player.previewRuleSound({
      rule: "pendingApproval",
      settings: baseSettings,
      now: quietNight,
    });
    assert.equal(dndRes.played, false);
    assert.equal(dndRes.silenced, true);
    assert.equal(dndRes.silenceReason, "quiet_hours");
    assert.equal(playedAudio.length, 3);
    assert.equal(systemBeeps, 0);

    // Locked => rejects with 0 plays
    locked = true;
    await assert.rejects(
      player.previewRuleSound({ rule: "groupMention", settings: baseSettings, now: daytime }),
      /已锁定/
    );
    assert.equal(playedAudio.length, 3);
    assert.equal(systemBeeps, 0);
    locked = false;

    // Deleted custom file => falls back cleanly to system default with explicit warning
    fs.unlinkSync(wavPath);
    const missingRes = await player.previewRuleSound({
      rule: "groupMention",
      settings: baseSettings,
      now: daytime,
    });
    assert.equal(missingRes.played, true);
    assert.equal(missingRes.fallbackUsed, true);
    assert.equal(missingRes.code, "FILE_NOT_FOUND");
    assert.match(missingRes.warning, /custom\.wav.*回退为系统默认/);
    assert.equal(systemBeeps, 1);
    assert.equal(playedAudio.length, 3);
  } finally {
    player.stop();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("onLockStateChange destroys active hidden audio window immediately", async () => {
  const destroyed = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.isGone = false;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = () => {};
      this.webContents.executeJavaScript = async () => true;
    }
    async loadURL() {}
    isDestroyed() {
      return this.isGone;
    }
    destroy() {
      this.isGone = true;
      destroyed.push(this);
      this.emit("closed");
    }
  }
  const player = createNotificationSoundPlayer({ BrowserWindow: FakeBrowserWindow });
  const result = await player.previewRuleSound({
    rule: "keywordMatch",
    sound: { preset: "ping", filePath: "" },
    settings: { enabled: true, muted: false, quietHoursEnabled: false },
  });
  assert.equal(result.played, true);
  assert.equal(destroyed.length, 0);
  player.onLockStateChange(true);
  assert.equal(destroyed.length, 1);
  assert.equal(destroyed[0].options.webPreferences.sandbox, true);
  assert.equal(destroyed[0].options.webPreferences.nodeIntegration, false);
  assert.equal(destroyed[0].options.webPreferences.contextIsolation, true);
  player.stop();
});

test("ensureAudioWindow cleans up after a transient loadURL failure so subsequent playback recovers", async () => {
  const created = [];
  const destroyed = [];
  let systemBeeps = 0;
  let executions = 0;
  class FlakyBrowserWindow extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.index = created.length;
      this.isGone = false;
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = () => {};
      this.webContents.executeJavaScript = async () => {
        executions += 1;
        return true;
      };
      created.push(this);
    }
    async loadURL() {
      if (this.index === 0) {
        throw new Error("transient loadURL failure");
      }
    }
    isDestroyed() {
      return this.isGone;
    }
    destroy() {
      this.isGone = true;
      destroyed.push(this);
      this.emit("closed");
    }
  }

  const player = createNotificationSoundPlayer({
    BrowserWindow: FlakyBrowserWindow,
    playSystemDefault: () => {
      systemBeeps += 1;
      return true;
    },
  });
  try {
    const first = await player.previewRuleSound({
      rule: "keywordMatch",
      sound: { preset: "ping", filePath: "" },
      settings: { enabled: true, muted: false, quietHoursEnabled: false },
    });
    assert.equal(first.played, true);
    assert.equal(first.fallbackUsed, true);
    assert.equal(first.code, "PLAYBACK_FAILED");
    assert.equal(systemBeeps, 1);
    assert.equal(created.length, 1);
    assert.equal(destroyed.length, 1);
    assert.equal(executions, 0);

    const second = await player.previewRuleSound({
      rule: "keywordMatch",
      sound: { preset: "ping", filePath: "" },
      settings: { enabled: true, muted: false, quietHoursEnabled: false },
    });
    assert.equal(second.played, true);
    assert.equal(second.fallbackUsed, false);
    assert.equal(second.code, "OK");
    assert.equal(created.length, 2);
    assert.equal(executions, 1);
  } finally {
    player.stop();
  }
});

test("chooseNotificationSoundFile enforces trusted sender, lock epoch, and audio format validation", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-sound-picker-"));
  const wavPath = path.join(root, "valid.wav");
  const mp3Path = path.join(root, "invalid.mp3");
  fs.writeFileSync(wavPath, buildPresetWavBuffer("urgent"));
  fs.writeFileSync(mp3Path, Buffer.from("ID3mp3"));

  const webContents = {};
  const parentWindow = { webContents };
  const trustedEvent = { sender: webContents, trusted: true };
  let locked = false;
  let lockEpoch = 0;
  let dialogImpl = async () => ({ canceled: false, filePaths: [wavPath] });

  const invoke = (event = trustedEvent) =>
    chooseNotificationSoundFile({
      event,
      parentWindow,
      dialog: { showOpenDialog: (...args) => dialogImpl(...args) },
      isTrustedSender: e => Boolean(e?.trusted),
      isLocked: () => locked,
      getLockEpoch: () => lockEpoch,
    });

  try {
    // Untrusted sender rejected
    await assert.rejects(invoke({ sender: webContents, trusted: false }), /主窗口/);
    await assert.rejects(invoke({ sender: {}, trusted: true }), /主窗口/);

    // Locked rejected before dialog
    locked = true;
    await assert.rejects(invoke(), /已锁定/);
    locked = false;

    // Valid WAV accepted
    const picked = await invoke();
    assert.equal(picked.canceled, false);
    assert.equal(picked.filePath, wavPath);
    assert.equal(picked.ext, ".wav");

    // Cancel returns { canceled: true }
    dialogImpl = async () => ({ canceled: true, filePaths: [] });
    assert.deepEqual(await invoke(), { canceled: true });

    // Invalid extension rejected
    dialogImpl = async () => ({ canceled: false, filePaths: [mp3Path] });
    await assert.rejects(invoke(), /仅支持 \.wav \/ \.ogg/);

    // Lock epoch advancing while dialog is open aborts cleanly
    dialogImpl = async () => {
      lockEpoch += 1;
      return { canceled: false, filePaths: [wavPath] };
    };
    await assert.rejects(invoke(), /已锁定.*中止/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("main.cjs sound IPC handlers enforce trusted main window, account scope, lock epoch, and preload isolation", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-sound-ipc-"));
  const wavPath = path.join(root, "ipc.wav");
  fs.writeFileSync(wavPath, buildPresetWavBuffer("chime"));

  const mainSource = fs.readFileSync(path.join(__dirname, "../src/main.cjs"), "utf8");
  const section = (start, end) => {
    const first = mainSource.indexOf(start);
    const last = mainSource.indexOf(end, first);
    assert.ok(first >= 0 && last > first);
    return mainSource.slice(first, last);
  };

  const handlers = new Map();
  const mainFrame = { url: "http://127.0.0.1:10392/chat/a" };
  const webContents = { mainFrame, send() {} };
  const popupFrame = { url: "http://127.0.0.1:10392/chat/a?popout=1" };
  const popup = { webContents: { mainFrame: popupFrame }, __sessionAccount: "a", __sessionUsername: "peer" };

  let played = 0;
  let now = new Date(2026, 0, 1, 2, 0); // Inside default 23:00-08:00 quiet hours
  let stopPlaybackCount = 0;
  const rawSoundPlayer = createNotificationSoundPlayer({
    isLocked: () => context.screenLocked,
    getLockEpoch: () => context.desktopLockEpoch,
    nowFn: () => now.getTime(),
    playAudioDataUrl: async () => {
      played += 1;
      return true;
    },
    playSystemDefault: () => true,
  });
  const trackedSoundPlayer = {
    ...rawSoundPlayer,
    stopPlayback: () => {
      stopPlaybackCount += 1;
      return rawSoundPlayer.stopPlayback();
    },
    stopIfSilenced: (settings, opts) => {
      const stopped = rawSoundPlayer.stopIfSilenced(settings, opts);
      if (stopped) stopPlaybackCount += 1;
      return stopped;
    },
  };
  const context = {
    desktopSettings: null,
    DEFAULT_BACKEND_PORT: 10392,
    getDesktopSettingsPath: () => "/isolated/settings.json",
    fs: { existsSync: () => true, readFileSync: () => "{}" },
    parseDesktopSettingsText,
    validateCloseBehavior,
    validateDesktopSettings,
    notificationSettingsForAccount,
    notificationSettingsView,
    updateNotificationSettings,
    normalizeDirectoryPath: value => value,
    normalizePendingOutputDirValue: value => value,
    logMain() {},
    writeDesktopSettingsFileAtomic() {},
    URL,
    mainWindow: { webContents },
    chatMinutesScopeEpoch: 0,
    desktopLockEpoch: 1,
    backendChange: null,
    isQuitting: false,
    screenLocked: false,
    appLock: null,
    dialog: { showOpenDialog: async () => ({ canceled: false, filePaths: [wavPath] }) },
    chooseNotificationSoundFile,
    notificationSoundPlayer: trackedSoundPlayer,
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) },
    getDesktopUiUrl: () => "http://127.0.0.1:10392/",
    chatNotifications: {
      invalidatePresentation() {},
      getActiveAccount: () => "a",
      takeTarget: () => null,
      getActiveChat: () => ({ account: "a", username: "" }),
      setActiveChat() {},
    },
    aiNotifications: { takeTarget: () => null },
    trayManager: { refresh() {} },
    windowManager: { getPopoutWindows: () => [popup], openSessionChatWindow: t => t },
    validateSessionTarget: t => t,
  };

  try {
    vm.createContext(context);
    vm.runInContext(section("function loadDesktopSettings()", "async function applyOutputDirChange("), context);
    context.loadDesktopSettings();
    vm.runInContext(section("function isTrustedDesktopFrame(", "function registerWindowIpc()"), context);
    context.registerChatNotificationIpc();

    const trusted = { sender: webContents, senderFrame: mainFrame };
    const untrustedPopup = { sender: popup.webContents, senderFrame: popupFrame };
    const chooseSound = handlers.get("notifications:chooseSoundFile");
    const previewSound = handlers.get("notifications:previewSound");
    const setSettings = handlers.get("notifications:setSettings");

    // Untrusted windows rejected
    assert.throws(() => chooseSound(untrustedPopup), /只允许桌面主窗口/);
    assert.throws(() => previewSound(untrustedPopup, { account: "a", rule: "groupMention" }), /只允许桌面主窗口/);

    // Trusted main window picks valid WAV and saves it
    const picked = await chooseSound(trusted);
    assert.equal(picked.canceled, false);
    assert.equal(picked.filePath, wavPath);
    const saved = setSettings(trusted, {
      account: "a",
      patch: { sounds: { groupMention: { preset: "custom", filePath: wavPath } } },
    });
    assert.equal(saved.sounds.groupMention.filePath, wavPath);
    assert.equal(saved.soundStatuses.groupMention.status, "ok");

    // Trusted preview plays once; account mismatch rejected
    const previewRes = await previewSound(trusted, { account: "a", rule: "groupMention" });
    assert.equal(previewRes.played, true);
    assert.equal(played, 1);
    await assert.rejects(previewSound(trusted, { account: "b", rule: "groupMention" }), /账号/);

    // Entering DND, disabling notifications, or muting via notifications:setSettings stops active playback immediately
    assert.equal(stopPlaybackCount, 0);
    setSettings(trusted, { account: "a", patch: { quietHoursEnabled: true } });
    assert.equal(stopPlaybackCount, 1);
    setSettings(trusted, { account: "a", patch: { quietHoursEnabled: false } });
    assert.equal(stopPlaybackCount, 1);
    setSettings(trusted, { account: "a", patch: { enabled: false } });
    assert.equal(stopPlaybackCount, 2);
    setSettings(trusted, { account: "a", patch: { enabled: true } });
    assert.equal(stopPlaybackCount, 2);
    setSettings(trusted, { account: "a", patch: { muted: true } });
    assert.equal(stopPlaybackCount, 3);
    setSettings(trusted, { account: "a", patch: { muted: false } });
    assert.equal(stopPlaybackCount, 3);

    // Lock screen rejects both IPCs with 0 plays
    context.screenLocked = true;
    assert.throws(() => chooseSound(trusted), /已锁定/);
    assert.throws(() => previewSound(trusted, { account: "a", rule: "groupMention" }), /已锁定/);
    assert.equal(played, 1);
    context.screenLocked = false;

    // Preload exposes sound methods ONLY on main window, never on auxiliary/session windows
    const preloadSource = fs.readFileSync(path.join(__dirname, "../src/preload.cjs"), "utf8");
    const loadPreload = (argv = []) => {
      let exposed;
      vm.runInNewContext(preloadSource, {
        process: { platform: "win32", argv },
        require: () => ({
          contextBridge: { exposeInMainWorld: (_name, api) => { exposed = api; } },
          ipcRenderer: { on() {}, removeListener() {}, send() {}, invoke: async () => ({}) },
          webUtils: { getPathForFile: () => "" },
        }),
      });
      return exposed;
    };
    const mainApi = loadPreload([]);
    assert.equal(typeof mainApi.chooseNotificationSoundFile, "function");
    assert.equal(typeof mainApi.previewNotificationSound, "function");
    assert.equal(typeof mainApi.onNotificationSoundWarning, "function");
    for (const flag of ["--xwechat-session-window", "--xwechat-forward-window", "--xwechat-media-preview-window"]) {
      const auxApi = loadPreload([flag]);
      assert.equal(auxApi.chooseNotificationSoundFile, undefined, flag);
      assert.equal(auxApi.previewNotificationSound, undefined, flag);
      assert.equal(auxApi.onNotificationSoundWarning, undefined, flag);
    }
  } finally {
    context.notificationSoundPlayer.stop();
    fs.rmSync(root, { recursive: true, force: true });
  }
});
