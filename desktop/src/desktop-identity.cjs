const fs = require('node:fs');
const path = require('node:path');

const DEV_WINDOWS_APP_USER_MODEL_ID = 'com.xwechat.app.dev';

function hasProfileState(directory) {
  let names;
  try {
    names = fs.readdirSync(directory);
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
  if (names.includes('desktop-settings.json') || names.includes('ai-notifications.json')) return true;
  return ['Local Storage', 'output'].some(name =>
    names.includes(name) && fs.readdirSync(path.join(directory, name)).length > 0
  );
}

function configureDesktopIdentity(app) {
  const appData = app.getPath('appData');
  // Historical storage identity is retained to preserve existing accounts and settings.
  const legacyProfile = path.join(appData, 'wechat-data-analysis-desktop');
  const currentProfile = path.join(appData, 'xwechat');
  let profile = legacyProfile;
  if (app.isPackaged) {
    profile = hasProfileState(currentProfile) || !hasProfileState(legacyProfile)
      ? currentProfile
      : legacyProfile;
  }
  fs.mkdirSync(profile, { recursive: true });
  app.setPath('userData', profile);
  app.setPath('sessionData', profile);
  app.setName('xwechat');
  // Match the NSIS shortcut before Windows creates the notification presenter.
  if (app.isPackaged && process.platform === 'win32') app.setAppUserModelId('com.xwechat.app');
}

// In unpackaged dev runs on Windows, Explorer falls back to electron.exe's embedded atom icon on the
// taskbar unless each top-level HWND declares its own AUMID and relaunch icon before win.show().
function applyDevTaskbarIdentity(
  win,
  iconPath,
  {
    app = null,
    platform = process.platform,
    execPath = process.execPath,
    appDir = path.resolve(__dirname, '..'),
  } = {}
) {
  if (platform !== 'win32' || app?.isPackaged || win?.isDestroyed?.() || typeof win?.setAppDetails !== 'function') {
    return false;
  }
  if (typeof iconPath !== 'string' || !iconPath.trim()) {
    return false;
  }
  const resolvedIcon = path.resolve(iconPath.trim());
  if (/(?:^|[\\/])[^\\/]+\.asar(?:$|[\\/])/i.test(resolvedIcon) || !fs.existsSync(resolvedIcon)) {
    return false;
  }
  win.setAppDetails({
    appId: DEV_WINDOWS_APP_USER_MODEL_ID,
    appIconPath: resolvedIcon,
    appIconIndex: 0,
    relaunchCommand: `"${execPath}" "${path.resolve(appDir)}"`,
    relaunchDisplayName: 'xwechat',
  });
  return true;
}

module.exports = {
  configureDesktopIdentity,
  applyDevTaskbarIdentity,
  DEV_WINDOWS_APP_USER_MODEL_ID,
};
