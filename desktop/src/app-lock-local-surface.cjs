'use strict';

const path = require('node:path');
const { pathToFileURL } = require('node:url');

const root = path.join(__dirname, 'app-lock-ui');
const asset = name => pathToFileURL(path.join(root, name)).href;

function createAppLockLocalSurface({ BrowserWindow, session, page, script, preload, name, getIcon, applyTaskbarIdentity = null }) {
  const documentUrl = asset(page);
  const allowed = new Set([documentUrl, asset(script), asset('unlock.css')]);
  const partition = session.fromPartition(name, { cache: false });
  partition.setPermissionRequestHandler((_contents, _permission, done) => done(false));
  partition.setPermissionCheckHandler(() => false);
  partition.webRequest.onBeforeRequest((request, done) => done({ cancel: !allowed.has(request.url) }));

  function create(options) {
    const icon = getIcon() || undefined;
    const win = new BrowserWindow({
      icon, show: false, maximizable: false, autoHideMenuBar: true, backgroundColor: '#f4f5f7',
      ...options,
      webPreferences: {
        session: partition, preload: path.join(root, preload),
        sandbox: true, contextIsolation: true, nodeIntegration: false, devTools: false,
      },
    });
    if (typeof applyTaskbarIdentity === 'function') applyTaskbarIdentity(win, icon);
    win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    for (const name of ['will-frame-navigate', 'will-redirect', 'will-attach-webview']) {
      win.webContents.on(name, event => event.preventDefault());
    }
    return win;
  }

  function isTrusted(event, win) {
    const contents = win?.webContents;
    return Boolean(contents && event.sender === contents && contents.session === partition &&
      event.senderFrame && event.senderFrame === contents.mainFrame && event.senderFrame.url === documentUrl);
  }

  return { create, isTrusted, load: win => win.loadURL(documentUrl) };
}

module.exports = { createAppLockLocalSurface };
