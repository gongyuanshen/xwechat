const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createWindowManager } = require("../src/window-manager.cjs");

function extractReservedWindowHotkeys() {
  const source = fs.readFileSync(path.join(__dirname, "../src/main.cjs"), "utf8");
  const match = source.match(/const RESERVED_WINDOW_HOTKEYS\s*=\s*(\[[\s\S]*?\]);/);
  assert.ok(match, "RESERVED_WINDOW_HOTKEYS declaration must exist in desktop/src/main.cjs");
  return Function(`"use strict"; return (${match[1]});`)();
}

function makeWindowManagerRig() {
  const settings = { closeBehavior: "tray", globalShowHideHotkey: "" };
  const registered = new Map();
  const globalShortcut = {
    register(accelerator, callback) {
      if (registered.has(accelerator)) return false;
      registered.set(accelerator, callback);
      return true;
    },
    unregister(accelerator) {
      registered.delete(accelerator);
    },
  };
  const manager = createWindowManager({
    BrowserWindow: class {},
    dialog: { showMessageBoxSync: () => 0 },
    globalShortcut,
    getMainWindow: () => null,
    getBaseUrl: () => "http://127.0.0.1:10392",
    getSettings: () => ({ ...settings }),
    updateSettings: (patch) => Object.assign(settings, patch),
    onSettingsChanged: () => {},
    ensureTray: () => true,
    requestQuit: () => {},
    toggleMainWindow: () => {},
    logMain: () => {},
  });
  return { manager, settings, registered };
}

test("desktop main.cjs reserves Ctrl+Shift+F and Cmd/Meta+Shift+F alongside Ctrl+K without breaking other hotkeys", () => {
  const reserved = extractReservedWindowHotkeys();
  for (const key of ["F12", "CommandOrControl+Shift+I", "Control+K", "Meta+K", "Control+Shift+F", "Meta+Shift+F"]) {
    assert.ok(reserved.includes(key), `expected ${key} in RESERVED_WINDOW_HOTKEYS`);
  }

  const rig = makeWindowManagerRig();
  for (const conflict of ["Ctrl+Shift+F", "Shift+Control+F", "CommandOrControl+Shift+F", "Meta+Shift+F", "Ctrl+K"]) {
    assert.throws(
      () => rig.manager.applyGlobalHotkey(conflict, { reservedAccelerators: reserved }),
      /与应用内置/,
      `expected ${conflict} to be rejected as reserved`,
    );
  }

  const ok = rig.manager.applyGlobalHotkey("Alt+Shift+S", { reservedAccelerators: reserved });
  assert.equal(ok.registered, true);
  assert.equal(ok.hotkey, "Alt+Shift+S");
});
