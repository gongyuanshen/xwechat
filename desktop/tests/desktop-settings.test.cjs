const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  parseDesktopSettingsText,
  notificationSettingsForAccount,
  notificationSettingsView,
  updateNotificationSettings,
  validateDesktopSettings,
  validateWindowBaseSurface,
  writeDesktopSettingsFileAtomic,
} = require("../src/desktop-settings.cjs");

test("parseDesktopSettingsText accepts installer JSON with a UTF-8 BOM", () => {
  assert.deepEqual(parseDesktopSettingsText('\uFEFF{"pendingOutputDir":"E:\\\\chat\\\\out"}'), {
    pendingOutputDir: "E:\\chat\\out",
  });
});

test("parseDesktopSettingsText rejects malformed or non-object settings", () => {
  for (const text of ["null", "[]", "1", '"text"', "", "{broken"]) {
    assert.throws(() => parseDesktopSettingsText(text));
  }
  assert.deepEqual(parseDesktopSettingsText("{}"), {});
});

test("notification filters persist per account; unowned legacy lists stay effective but private until import", () => {
  const prior = validateDesktopSettings({
    notifications: { mode: "blacklist", blacklist: ["old-peer"], whitelist: ["other-private-peer"] },
  });
  const inherited = notificationSettingsView(prior, "a");
  assert.equal(inherited.usesLegacyFilter, true);
  assert.equal(inherited.mode, "blacklist");
  assert.deepEqual(inherited.blacklist, []);
  assert.deepEqual(inherited.whitelist, []);
  assert.doesNotMatch(JSON.stringify(notificationSettingsView(prior, "")), /peer/);
  const changed = updateNotificationSettings(prior, "a", { style: "popup" });
  assert.deepEqual(changed.notificationFilters, {});
  assert.deepEqual(notificationSettingsForAccount(changed, "a").blacklist, ["old-peer"]);
  assert.throws(() => updateNotificationSettings(changed, "a", { blacklist: [] }), /导入/);
  const imported = updateNotificationSettings(changed, "a", { importLegacyFilter: true });
  assert.equal(notificationSettingsView(imported, "a").usesLegacyFilter, false);
  assert.deepEqual(notificationSettingsView(imported, "a").blacklist, ["old-peer"]);
  assert.deepEqual(notificationSettingsView(imported, "a").whitelist, ["other-private-peer"]);
  assert.throws(() => updateNotificationSettings(imported, "a", { importLegacyFilter: true }), /旧名单/);
  const edited = updateNotificationSettings(imported, "a", { blacklist: ["a-peer"] });
  const independent = updateNotificationSettings(edited, "b", { mode: "whitelist" });
  const restored = validateDesktopSettings(JSON.parse(JSON.stringify(independent)));
  assert.deepEqual(notificationSettingsView(restored, "a").blacklist, ["a-peer"]);
  assert.deepEqual(notificationSettingsView(restored, "b").whitelist, []);
  assert.deepEqual(notificationSettingsView(restored, "b").blacklist, []);
  assert.equal(notificationSettingsView(restored, "b").mode, "whitelist");
  assert.equal(notificationSettingsForAccount(restored, "c").style, "popup");
  assert.deepEqual(notificationSettingsForAccount(restored, "c").blacklist, ["old-peer"]);
  assert.doesNotMatch(JSON.stringify(notificationSettingsView(restored, "c")), /peer/);
  assert.deepEqual(prior.notifications.blacklist, ["old-peer"]);
});

test("notification settings reject invalid scopes, corrupt records, and equal quiet-hour endpoints", () => {
  const settings = validateDesktopSettings({});
  for (const notificationFilters of [null, [], { a: null }, { a: {} }, { a: { mode: "all", whitelist: false, blacklist: [] } },
    { "a/b": { mode: "all", whitelist: [], blacklist: [] } }]) {
    assert.throws(() => validateDesktopSettings({ notificationFilters }));
  }
  assert.throws(() => validateDesktopSettings({ notifications: { quietHoursEnd: "23:00" } }), /不能相同/);
  assert.throws(() => updateNotificationSettings(settings, "", { mode: "all" }), /账号/);
  assert.throws(() => updateNotificationSettings(settings, "a", { importLegacyFilter: true }), /旧名单/);
  assert.throws(() => updateNotificationSettings(settings, "a", { importLegacyFilter: false }), /导入/);
  assert.throws(() => updateNotificationSettings(settings, "a", { quietHoursStart: "08:00" }), /不能相同/);
  assert.throws(() => updateNotificationSettings(settings, "a", null));
  const updated = updateNotificationSettings(settings, "__proto__", { mode: "whitelist", whitelist: ["a"] });
  assert.deepEqual(notificationSettingsForAccount(updated, "__proto__").whitelist, ["a"]);
  assert.deepEqual(notificationSettingsForAccount(updated, "constructor").whitelist, []);
});

test("writeDesktopSettingsFileAtomic replaces settings without leaving a temp file", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-settings-"));
  const settingsPath = path.join(root, "desktop-settings.json");

  try {
    fs.writeFileSync(settingsPath, '{"outputDir":"old"}', "utf8");
    writeDesktopSettingsFileAtomic(settingsPath, {
      outputDir: "E:\\聊天记录\\out",
      pendingOutputDir: null,
    });

    assert.deepEqual(JSON.parse(fs.readFileSync(settingsPath, "utf8")), {
      outputDir: "E:\\聊天记录\\out",
      pendingOutputDir: null,
    });
    assert.deepEqual(fs.readdirSync(root), ["desktop-settings.json"]);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("writeDesktopSettingsFileAtomic preserves the old file when replacement fails", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-settings-"));
  const settingsPath = path.join(root, "desktop-settings.json");
  const originalRenameSync = fs.renameSync;

  try {
    fs.writeFileSync(settingsPath, '{"outputDir":"old"}', "utf8");
    fs.renameSync = (sourcePath, targetPath) => {
      if (path.resolve(targetPath) === path.resolve(settingsPath)) {
        const error = new Error("simulated replacement failure");
        error.code = "EACCES";
        throw error;
      }
      return originalRenameSync(sourcePath, targetPath);
    };

    assert.throws(
      () => writeDesktopSettingsFileAtomic(settingsPath, { outputDir: "new" }),
      /simulated replacement failure/
    );
    assert.deepEqual(JSON.parse(fs.readFileSync(settingsPath, "utf8")), { outputDir: "old" });
    assert.deepEqual(fs.readdirSync(root), ["desktop-settings.json"]);
  } finally {
    fs.renameSync = originalRenameSync;
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('keyword lists belong to one account, validate strictly and survive other filter edits', () => {
  const prior = validateDesktopSettings({ notificationFilters: { a: { whitelist: [], blacklist: [], mode: 'all' } } });
  const rule = { username: 'peer', keywords: ['甲', '乙'] };
  const settings = updateNotificationSettings(prior, 'a', { keywordRules: [rule] });
  const saved = validateDesktopSettings(JSON.parse(JSON.stringify(updateNotificationSettings(settings, 'a', { mode: 'blacklist' }))));
  assert.deepEqual(notificationSettingsForAccount(saved, 'a').keywordRules, [rule]);
  assert.deepEqual(notificationSettingsForAccount(saved, 'b').keywordRules, []);
  for (const keywordRules of [null, {}, [rule, rule], [{ ...rule, keywords: [''] }], [{ ...rule, keywords: ['甲', '甲'] }]]) {
    assert.throws(() => updateNotificationSettings(saved, 'a', { keywordRules }));
  }
  assert.throws(() => updateNotificationSettings(saved, '', { keywordRules: [rule] }));
  assert.throws(() => validateDesktopSettings({ notifications: { keywordRules: [rule] } }));
});

test('keyword rules collapse internal consecutive whitespace to match notification text and reject post-collapse duplicates', () => {
  const { shouldNotifyMessage } = require('../src/chat-notifications.cjs');
  const prior = validateDesktopSettings({ notificationFilters: { a: { whitelist: [], blacklist: [], mode: 'all' } } });
  const updated = updateNotificationSettings(prior, 'a', {
    keywordRules: [{ username: 'peer', keywords: ['项目  交付', '急件\u3000\u3000确认'] }],
  });
  const effective = notificationSettingsForAccount(updated, 'a');
  assert.deepEqual(effective.keywordRules, [{ username: 'peer', keywords: ['项目 交付', '急件 确认'] }]);
  assert.deepEqual(
    shouldNotifyMessage({ account: 'a', username: 'peer', preview: '请尽快 项目  交付 审核' }, effective),
    { allow: true, reason: 'important', matches: ['项目 交付'] },
  );
  assert.deepEqual(
    shouldNotifyMessage({ account: 'a', username: 'peer', preview: '请尽快 项目 交付 审核' }, effective),
    { allow: true, reason: 'important', matches: ['项目 交付'] },
  );
  assert.throws(() => updateNotificationSettings(updated, 'a', {
    keywordRules: [{ username: 'peer', keywords: ['项目  交付', '项目 交付'] }],
  }), /不能重复/);
});

test("preventSleepDuringActiveTasks defaults to false, persists boolean values, and rejects invalid types", () => {
  const defaults = validateDesktopSettings({});
  assert.equal(defaults.preventSleepDuringActiveTasks, false);

  const enabled = validateDesktopSettings({ preventSleepDuringActiveTasks: true });
  assert.equal(enabled.preventSleepDuringActiveTasks, true);

  for (const invalid of ["true", "false", 1, 0, null, {}, []]) {
    assert.throws(
      () => validateDesktopSettings({ preventSleepDuringActiveTasks: invalid }),
      /preventSleepDuringActiveTasks 必须为布尔值/
    );
  }
});

test("notification sounds default to system per rule, validate extensions/paths strictly, and report deleted files via view", () => {
  const { buildPresetWavBuffer } = require("../src/notification-sounds.cjs");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-sound-settings-"));
  const wavPath = path.join(root, "mention.wav");
  const oggPath = path.join(root, "approval.ogg");
  const badExtPath = path.join(root, "song.mp3");
  const corruptWavPath = path.join(root, "corrupt.wav");

  try {
    fs.writeFileSync(wavPath, buildPresetWavBuffer("chime"));
    fs.writeFileSync(oggPath, Buffer.from("OggS\x00\x02fake-ogg-payload", "binary"));
    fs.writeFileSync(badExtPath, Buffer.from("ID3fake-mp3"));
    fs.writeFileSync(corruptWavPath, Buffer.from("not a real wav file", "utf8"));

    const defaults = validateDesktopSettings({});
    assert.deepEqual(defaults.notifications.sounds, {
      groupMention: { preset: "system", filePath: "" },
      keywordMatch: { preset: "system", filePath: "" },
      pendingApproval: { preset: "system", filePath: "" },
    });

    const configured = updateNotificationSettings(
      defaults,
      "a",
      {
        sounds: {
          groupMention: { preset: "custom", filePath: wavPath },
          keywordMatch: { preset: "ping", filePath: "" },
          pendingApproval: { preset: "custom", filePath: oggPath },
        },
      },
      { validateCustomSoundFiles: true }
    );

    const restored = validateDesktopSettings(JSON.parse(JSON.stringify(configured)));
    assert.deepEqual(restored.notifications.sounds, {
      groupMention: { preset: "custom", filePath: wavPath },
      keywordMatch: { preset: "ping", filePath: "" },
      pendingApproval: { preset: "custom", filePath: oggPath },
    });
    const okView = notificationSettingsView(restored, "a");
    assert.equal(okView.soundStatuses.groupMention.status, "ok");
    assert.equal(okView.soundStatuses.keywordMatch.status, "ok");
    assert.equal(okView.soundStatuses.pendingApproval.status, "ok");

    // Reject invalid extensions, relative paths, bad presets, unknown rules, and non-custom filePath.
    for (const invalidSounds of [
      null,
      [],
      { unknownRule: { preset: "ping", filePath: "" } },
      { groupMention: { preset: "invalid", filePath: "" } },
      { groupMention: { preset: "ping", filePath: wavPath } },
      { groupMention: { preset: "custom", filePath: "" } },
      { groupMention: { preset: "custom", filePath: "relative/sound.wav" } },
      { groupMention: { preset: "custom", filePath: badExtPath } },
      { groupMention: { preset: "custom", filePath: "\\\\?\\C:\\alert.wav" } },
      { groupMention: { preset: "custom", filePath: "\\\\192.0.2.1\\share\\a.wav" } },
      { groupMention: { preset: "custom", filePath: "//192.0.2.1/share/a.wav" } },
    ]) {
      assert.throws(() => validateDesktopSettings({ notifications: { sounds: invalidSounds } }));
    }

    // Save-time disk validation rejects missing or corrupt custom files.
    assert.throws(
      () =>
        updateNotificationSettings(
          restored,
          "a",
          { sounds: { keywordMatch: { preset: "custom", filePath: path.join(root, "missing.wav") } } },
          { validateCustomSoundFiles: true }
        ),
      /不存在|删除/
    );
    assert.throws(
      () =>
        updateNotificationSettings(
          restored,
          "a",
          { sounds: { keywordMatch: { preset: "custom", filePath: corruptWavPath } } },
          { validateCustomSoundFiles: true }
        ),
      /格式无效|损坏/
    );

    // Deleting an already-saved custom file does not break startup validation, surfaces a clear warning,
    // and still allows editing another rule cleanly.
    fs.unlinkSync(wavPath);
    const reloaded = validateDesktopSettings(JSON.parse(JSON.stringify(restored)));
    const brokenView = notificationSettingsView(reloaded, "a");
    assert.equal(brokenView.soundStatuses.groupMention.status, "missing");
    assert.equal(brokenView.soundStatuses.groupMention.fallbackToSystem, true);
    assert.match(brokenView.soundStatuses.groupMention.warning, /mention\.wav.*回退为系统默认/);
    assert.equal(brokenView.soundStatuses.pendingApproval.status, "ok");

    const editedOtherRule = updateNotificationSettings(
      reloaded,
      "a",
      { sounds: { keywordMatch: { preset: "urgent", filePath: "" } } },
      { validateCustomSoundFiles: true }
    );
    assert.equal(editedOtherRule.notifications.sounds.keywordMatch.preset, "urgent");
    assert.equal(editedOtherRule.notifications.sounds.groupMention.filePath, wavPath);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("windowBaseSurface defaults to clear, strictly validates clear/solid without silent coercion, and persists atomically", () => {
  const defaults = validateDesktopSettings({});
  assert.equal(defaults.windowBaseSurface, "clear");
  assert.equal(validateWindowBaseSurface(undefined), "clear");
  assert.equal(validateWindowBaseSurface(undefined, "solid"), "solid");
  assert.equal(validateWindowBaseSurface("clear"), "clear");
  assert.equal(validateWindowBaseSurface("solid"), "solid");
  assert.equal(validateDesktopSettings({ windowBaseSurface: "solid" }).windowBaseSurface, "solid");

  for (const invalidType of [null, 0, 1, true, false, {}, []]) {
    assert.throws(() => validateWindowBaseSurface(invalidType), TypeError);
    assert.throws(() => validateDesktopSettings({ windowBaseSurface: invalidType }), TypeError);
  }
  for (const invalidValue of ["", " ", "frosted", "mica", "glass", "CLEAR", "Solid", " clear "]) {
    assert.throws(() => validateWindowBaseSurface(invalidValue), RangeError);
    assert.throws(() => validateDesktopSettings({ windowBaseSurface: invalidValue }), RangeError);
  }

  const root = fs.mkdtempSync(path.join(os.tmpdir(), "wda-surface-settings-"));
  const settingsPath = path.join(root, "desktop-settings.json");
  try {
    const saved = validateDesktopSettings({ windowBaseSurface: "solid" });
    writeDesktopSettingsFileAtomic(settingsPath, saved);
    const parsed = parseDesktopSettingsText(fs.readFileSync(settingsPath, "utf8"));
    const restored = validateDesktopSettings(parsed);
    assert.equal(restored.windowBaseSurface, "solid");
    assert.deepEqual(fs.readdirSync(root), ["desktop-settings.json"]);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
