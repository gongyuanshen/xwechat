const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { createRequire } = require('node:module');

const mainPath = path.join(__dirname, '../src/main.cjs');
const mainSource = fs.readFileSync(mainPath, 'utf8');
const startupSource = mainSource.slice(0, mainSource.indexOf('if (!gotSingleInstanceLock)'));
const mainRequire = createRequire(mainPath);
const legacyName = 'wechat-data-analysis-desktop';

function fixture(t, isPackaged) {
  const appData = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-identity-'));
  t.after(() => fs.rmSync(appData, { recursive: true, force: true }));
  const paths = {};
  const calls = [];
  const app = {
    isPackaged,
    name: legacyName,
    commandLine: { appendSwitch() {} },
    disableHardwareAcceleration() {},
    getPath(name) {
      if (name === 'appData') return appData;
      return paths[name] || path.join(appData, this.name);
    },
    setPath(name, value) { paths[name] = value; calls.push(name); },
    setName(name) { this.name = name; calls.push('name'); },
    setAppUserModelId(id) { this.aumid = id; calls.push('aumid'); },
    requestSingleInstanceLock() { calls.push('lock'); return true; },
  };
  function state(profile, marker = 'desktop-settings.json', bytes = 'existing user state') {
    const directory = path.join(appData, profile);
    fs.mkdirSync(directory, { recursive: true });
    if (marker === 'Local Storage' || marker === 'output') {
      fs.mkdirSync(path.join(directory, marker));
      fs.writeFileSync(path.join(directory, marker, 'retained.bin'), bytes);
    } else fs.writeFileSync(path.join(directory, marker), bytes);
    return directory;
  }
  function start() {
    vm.runInNewContext(startupSource, {
      require: name => name === 'electron' ? { app } : mainRequire(name),
      process, __dirname: path.dirname(mainPath),
    });
  }
  function selected(expected) {
    assert.equal(app.getPath('userData'), path.join(appData, expected));
    assert.equal(app.getPath('sessionData'), path.join(appData, expected));
    assert.equal(app.name, 'xwechat');
    const windowsPackage = isPackaged && process.platform === 'win32';
    assert.equal(app.aumid, windowsPackage ? require('../electron-builder.json').appId : undefined);
    assert.deepEqual(calls, ['userData', 'sessionData', 'name', ...(windowsPackage ? ['aumid'] : []), 'lock']);
    assert.ok(fs.statSync(app.getPath('userData')).isDirectory());
  }
  return { appData, app, calls, state, start, selected };
}

test('development retains its original profile even when a packaged profile exists', t => {
  const f = fixture(t, false);
  const legacy = f.state(legacyName);
  const current = f.state('xwechat', 'desktop-settings.json', 'packaged state');
  f.start();
  f.selected(legacyName);
  assert.equal(fs.readFileSync(path.join(legacy, 'desktop-settings.json'), 'utf8'), 'existing user state');
  assert.equal(fs.readFileSync(path.join(current, 'desktop-settings.json'), 'utf8'), 'packaged state');
});

test('development creates only the original profile on a fresh machine', t => {
  const f = fixture(t, false);
  f.start();
  f.selected(legacyName);
  assert.equal(fs.existsSync(path.join(f.appData, 'xwechat')), false);
});

for (const marker of ['desktop-settings.json', 'Local Storage', 'output', 'ai-notifications.json']) {
  test(`packaged builds prefer existing xwechat state (${marker}) over legacy state`, t => {
    const f = fixture(t, true);
    f.state(legacyName);
    const current = f.state('xwechat', marker);
    f.start();
    f.selected('xwechat');
    const retained = path.join(current, marker, ...(['Local Storage', 'output'].includes(marker) ? ['retained.bin'] : []));
    assert.equal(fs.readFileSync(retained, 'utf8'), 'existing user state');
  });
  test(`packaged builds retain legacy-only state (${marker}) without creating a new profile`, t => {
    const f = fixture(t, true);
    const legacy = f.state(legacyName, marker);
    f.start();
    f.selected(legacyName);
    const retained = path.join(legacy, marker, ...(['Local Storage', 'output'].includes(marker) ? ['retained.bin'] : []));
    assert.equal(fs.readFileSync(retained, 'utf8'), 'existing user state');
    assert.equal(fs.existsSync(path.join(f.appData, 'xwechat')), false);
  });
}

test('an empty or cache-only current profile does not hide existing legacy settings', t => {
  const f = fixture(t, true);
  f.state('xwechat', 'Cache');
  const legacy = f.state(legacyName, 'desktop-settings.json', '{corrupt settings');
  f.start();
  f.selected(legacyName);
  assert.equal(fs.readFileSync(path.join(legacy, 'desktop-settings.json'), 'utf8'), '{corrupt settings');
});

for (const marker of ['Local Storage', 'output']) {
  test(`empty current ${marker} does not hide existing legacy settings`, t => {
    const f = fixture(t, true);
    const empty = path.join(f.appData, 'xwechat', marker);
    fs.mkdirSync(empty, { recursive: true });
    const legacy = f.state(legacyName);
    f.start();
    f.selected(legacyName);
    assert.deepEqual(fs.readdirSync(empty), []);
    assert.equal(fs.readFileSync(path.join(legacy, 'desktop-settings.json'), 'utf8'), 'existing user state');
  });

  test(`empty legacy ${marker} is not persistent state for a fresh packaged installation`, t => {
    const f = fixture(t, true);
    const empty = path.join(f.appData, legacyName, marker);
    fs.mkdirSync(empty, { recursive: true });
    f.start();
    f.selected('xwechat');
    assert.deepEqual(fs.readdirSync(empty), []);
  });

  for (const profile of ['xwechat', legacyName]) {
    test(`unreadable ${profile} ${marker} throws without changing profiles`, t => {
      const f = fixture(t, true);
      const directory = f.state(profile, marker);
      const original = fs.readdirSync;
      const denied = Object.assign(new Error('persistent directory access denied'), { code: 'EACCES' });
      t.mock.method(fs, 'readdirSync', function (target, ...args) {
        if (target === path.join(directory, marker)) throw denied;
        return original.call(this, target, ...args);
      });
      assert.throws(f.start, error => error === denied);
      assert.deepEqual(f.calls, []);
    });
  }
}

test('a fresh packaged installation creates xwechat without creating or moving a legacy directory', t => {
  const f = fixture(t, true);
  f.start();
  f.selected('xwechat');
  assert.equal(fs.existsSync(path.join(f.appData, legacyName)), false);
});

test('unreadable profile metadata throws instead of selecting a different profile', t => {
  const f = fixture(t, true);
  f.state(legacyName);
  const original = fs.readdirSync;
  const denied = Object.assign(new Error('profile access denied'), { code: 'EACCES' });
  t.mock.method(fs, 'readdirSync', function (directory, ...args) {
    if (directory === path.join(f.appData, 'xwechat')) throw denied;
    return original.call(this, directory, ...args);
  });
  assert.throws(f.start, error => error === denied);
  assert.deepEqual(f.calls, []);
});

test('a profile path that is a file throws instead of silently using another profile', t => {
  const f = fixture(t, true);
  f.state(legacyName);
  fs.writeFileSync(path.join(f.appData, 'xwechat'), 'invalid profile directory');
  assert.throws(f.start, error => error.code === 'ENOTDIR');
  assert.deepEqual(f.calls, []);
});

test('desktop package and lock metadata use the same current brand', () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '../package.json'), 'utf8'));
  const lock = JSON.parse(fs.readFileSync(path.join(__dirname, '../package-lock.json'), 'utf8'));
  assert.equal(pkg.name, 'xwechat');
  assert.equal(lock.name, pkg.name);
  assert.equal(lock.packages[''].name, pkg.name);
});

test('the existing desktop IPC bridge stays available with its current brand marker', () => {
  const exposed = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../src/preload.cjs'), 'utf8'), {
    process,
    require: () => ({
      contextBridge: { exposeInMainWorld(name, api) { exposed.push({ name, api }); } },
      ipcRenderer: { send() {}, on() {} }, webUtils: {},
    }),
  });
  assert.equal(exposed.length, 1);
  assert.equal(exposed[0].name, 'wechatDesktop');
  assert.equal(exposed[0].api.__brand, 'xwechat');
  for (const method of ['minimize', 'close', 'getBackendPort', 'setBackendPort']) {
    assert.equal(typeof exposed[0].api[method], 'function');
  }
});

test('applyDevTaskbarIdentity sets Windows taskbar AUMID and relaunch icon in unpackaged dev mode only', () => {
  const { applyDevTaskbarIdentity, DEV_WINDOWS_APP_USER_MODEL_ID } = require('../src/desktop-identity.cjs');
  const iconPath = path.join(__dirname, '../src/icon.ico');
  const calls = [];
  const win = { setAppDetails(details) { calls.push(details); } };

  const applied = applyDevTaskbarIdentity(win, iconPath, {
    app: { isPackaged: false },
    platform: 'win32',
    execPath: 'C:\\electron\\electron.exe',
    appDir: 'G:\\xwechat\\desktop',
  });
  assert.equal(applied, true);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], {
    appId: DEV_WINDOWS_APP_USER_MODEL_ID,
    appIconPath: path.resolve(iconPath),
    appIconIndex: 0,
    relaunchCommand: `"C:\\electron\\electron.exe" "${path.resolve('G:\\xwechat\\desktop')}"`,
    relaunchDisplayName: 'xwechat',
  });

  // Packaged builds, non-Windows, missing icons, and asar-embedded paths must be skipped.
  assert.equal(applyDevTaskbarIdentity(win, iconPath, { app: { isPackaged: true }, platform: 'win32' }), false);
  assert.equal(applyDevTaskbarIdentity(win, iconPath, { app: { isPackaged: false }, platform: 'darwin' }), false);
  assert.equal(applyDevTaskbarIdentity(win, '', { app: { isPackaged: false }, platform: 'win32' }), false);
  assert.equal(applyDevTaskbarIdentity(win, path.join(__dirname, '../src/nonexistent.ico'), { app: { isPackaged: false }, platform: 'win32' }), false);
  assert.equal(applyDevTaskbarIdentity(win, 'C:\\app\\resources\\app.asar\\src\\icon.ico', { app: { isPackaged: false }, platform: 'win32' }), false);
  assert.equal(applyDevTaskbarIdentity({}, iconPath, { app: { isPackaged: false }, platform: 'win32' }), false);
  assert.equal(
    applyDevTaskbarIdentity(
      { isDestroyed: () => true, setAppDetails(details) { calls.push(details); } },
      iconPath,
      { app: { isPackaged: false }, platform: 'win32' }
    ),
    false
  );
  assert.equal(calls.length, 1);
});

test('preload exposes isSoftwareCompositing across all window roles from renderer argv', () => {
  const preloadSource = fs.readFileSync(path.join(__dirname, '../src/preload.cjs'), 'utf8');
  const load = (argv) => {
    let api = null;
    vm.runInNewContext(preloadSource, {
      process: { platform: 'win32', argv },
      require: () => ({
        contextBridge: { exposeInMainWorld(_name, exposed) { api = exposed; } },
        ipcRenderer: { send() {}, on() {}, invoke: () => Promise.resolve(null), removeListener() {} },
        webUtils: { getPathForFile: () => '' },
      }),
    });
    return api;
  };
  for (const roleArg of [[], ['--xwechat-session-window'], ['--xwechat-forward-window'], ['--xwechat-media-preview-window']]) {
    assert.equal(load(['electron', '--disable-gpu-compositing', ...roleArg]).isSoftwareCompositing, true);
    assert.equal(load(['electron', ...roleArg]).isSoftwareCompositing, false);
  }
});

test('setupChildWindowBranding hides unpackaged win32 popups until dev taskbar identity is applied, then shows them', () => {
  const { EventEmitter } = require('node:events');
  const brandingStart = mainSource.indexOf('function setupChildWindowBranding(');
  const brandingEnd = mainSource.indexOf('function createMainWindow()', brandingStart);
  assert.ok(brandingStart >= 0 && brandingEnd > brandingStart);

  class FakeWin extends EventEmitter {
    constructor(name) {
      super();
      this.name = name;
      this.title = 'xwechat';
      this.webContents = new EventEmitter();
      this.webContents.setWindowOpenHandler = (fn) => { this.openHandler = fn; };
    }
    setTitle(t) { this.title = t; }
    isDestroyed() { return false; }
    show() { this.events.push('show'); }
  }

  const runCase = ({ isPackaged, platform }) => {
    const events = [];
    const context = {
      URL,
      appLock: null,
      auxiliaryWindows: new Set(),
      app: { isPackaged },
      process: { platform },
      applyDevTaskbarIdentity(win) { events.push(`identity:${win.name}`); },
    };
    vm.createContext(context);
    vm.runInContext(mainSource.slice(brandingStart, brandingEnd), context);

    const parent = new FakeWin('parent');
    parent.events = events;
    context.setupChildWindowBranding(parent, 'C:\\xwechat\\icon.ico');
    const decision = parent.openHandler({ url: 'https://example.com/' });
    const child = new FakeWin('child');
    child.events = events;
    parent.webContents.emit('did-create-window', child, { url: 'https://example.com/' });
    return { decision, events };
  };

  const devWin = runCase({ isPackaged: false, platform: 'win32' });
  assert.equal(devWin.decision.action, 'allow');
  assert.equal(devWin.decision.overrideBrowserWindowOptions.show, false);
  assert.deepEqual(devWin.events, ['identity:parent', 'identity:child', 'show']);

  const pkgWin = runCase({ isPackaged: true, platform: 'win32' });
  assert.equal('show' in pkgWin.decision.overrideBrowserWindowOptions, false);
  assert.deepEqual(pkgWin.events, ['identity:parent', 'identity:child']);
});
