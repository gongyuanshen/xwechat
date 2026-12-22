const { contextBridge, ipcRenderer, webUtils } = require("electron");

// A chat may mount after the renderer has already received a lock or maintenance signal.
function desktopStateSubscription(channel) {
  let current = false;
  const listeners = new Set();
  ipcRenderer.on(channel, (_event, active) => {
    if (typeof active !== "boolean") throw new TypeError(`Invalid ${channel} event`);
    current = active;
    const failures = [];
    for (const listener of [...listeners]) {
      try { listener(active); }
      catch (error) { failures.push(error); }
    }
    if (failures.length) throw new AggregateError(failures, `${channel} listener failed`);
  });
  return callback => {
    if (typeof callback !== "function") throw new TypeError(`Expected a ${channel} listener`);
    callback(current);
    listeners.add(callback);
    return () => listeners.delete(callback);
  };
}

function sendDebugLog(scope, message, details) {
  try {
    ipcRenderer.send("debug:log", {
      scope: String(scope || "renderer"),
      message: String(message || ""),
      details: details == null ? {} : details,
    });
  } catch {}
}

sendDebugLog("preload", "script-start", {
  userAgent: typeof navigator !== "undefined" ? String(navigator.userAgent || "") : "",
});

if (typeof document !== "undefined") {
  document.addEventListener("readystatechange", () => {
    sendDebugLog("preload", "document-readystate", {
      readyState: String(document.readyState || ""),
    });
  });
}

if (typeof window !== "undefined") {
  window.addEventListener("DOMContentLoaded", () => {
    sendDebugLog("preload", "dom-content-loaded");
  });

  window.addEventListener("load", () => {
    sendDebugLog("preload", "window-load");
  });

  window.addEventListener("error", (event) => {
    sendDebugLog("preload", "window-error", {
      message: String(event?.message || ""),
      filename: String(event?.filename || ""),
      lineno: Number(event?.lineno || 0),
      colno: Number(event?.colno || 0),
    });
  });

  window.addEventListener("unhandledrejection", (event) => {
    const reason = event?.reason;
    sendDebugLog("preload", "window-unhandledrejection", {
      reason:
        reason instanceof Error
          ? {
              name: String(reason.name || "Error"),
              message: String(reason.message || ""),
              stack: String(reason.stack || ""),
            }
          : String(reason || ""),
    });
  });

  window.setTimeout(() => {
    sendDebugLog("preload", "set-timeout-0");
  }, 0);
}

const isSoftwareCompositing = Array.isArray(process.argv) && process.argv.includes("--disable-gpu-compositing");

const desktop = {
  // Marker used by the frontend to distinguish the Electron desktop shell from the pure web build.
  __brand: "xwechat",
  platform: process.platform,
  isSoftwareCompositing,
  takeAiNavigation: () => ipcRenderer.invoke('ai:takeNavigation'),
  aiDiagnosticFallback: (entries) => ipcRenderer.invoke('ai:diagnosticFallback', entries),
  onAiNavigate: (callback) => {
    const listener = () => callback();
    ipcRenderer.on('ai:navigate', listener);
    return () => ipcRenderer.removeListener('ai:navigate', listener);
  },
  windowControlsMode: "overlay",
  minimize: () => ipcRenderer.invoke("window:minimize"),
  toggleMaximize: () => ipcRenderer.invoke("window:toggleMaximize"),
  close: () => ipcRenderer.invoke("window:close"),
  isMaximized: () => ipcRenderer.invoke("window:isMaximized"),
  setTitleBarTheme: (theme) => ipcRenderer.invoke("window:setTitleBarTheme", String(theme || "")),
  getWindowMaterialStatus: () => ipcRenderer.invoke("window:getMaterialStatus"),
  setWindowBaseSurface: (surface) => ipcRenderer.invoke("window:setBaseSurface", surface),
  isDebugEnabled: () => ipcRenderer.invoke("app:isDebugEnabled"),
  logDebug: (scope, message, details = {}) => sendDebugLog(scope, message, details),

  getAutoLaunch: () => ipcRenderer.invoke("app:getAutoLaunch"),
  setAutoLaunch: (enabled) => ipcRenderer.invoke("app:setAutoLaunch", !!enabled),

  getCloseBehavior: () => ipcRenderer.invoke("app:getCloseBehavior"),
  setCloseBehavior: (behavior) => ipcRenderer.invoke("app:setCloseBehavior", String(behavior || "")),

  // B1: Desktop chat notifications & runtime context sync
  getNotificationSettings: account => ipcRenderer.invoke("notifications:getSettings", account),
  setNotificationSettings: (account, patch) => ipcRenderer.invoke("notifications:setSettings", { account, patch }),
  previewNotificationKeywords: payload => ipcRenderer.invoke("notifications:previewKeywords", payload),
  sendTestNotification: account => ipcRenderer.invoke("notifications:sendTest", account),
  chooseNotificationSoundFile: () => ipcRenderer.invoke("notifications:chooseSoundFile"),
  previewNotificationSound: payload => ipcRenderer.invoke("notifications:previewSound", payload),
  onNotificationSoundWarning: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("notifications:soundWarning", listener);
    return () => ipcRenderer.removeListener("notifications:soundWarning", listener);
  },
  setActiveAccount: (account) => ipcRenderer.invoke("chat:setActiveAccount", String(account ?? "")),
  setActiveChat: (payload) => ipcRenderer.invoke("chat:setActiveChat", payload || {}),
  setPrivacyMode: (enabled) => ipcRenderer.invoke("app:setPrivacyMode", !!enabled),
  takeChatNavigation: () => ipcRenderer.invoke("chat:takeNavigation"),
  onChatNavigate: (callback) => {
    const listener = (_event, target) => callback(target);
    ipcRenderer.on("chat:navigate", listener);
    return () => ipcRenderer.removeListener("chat:navigate", listener);
  },
  onChatNotificationError: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("chat:notificationError", listener);
    return () => ipcRenderer.removeListener("chat:notificationError", listener);
  },
  onSettingsChanged: (callback) => {
    const listener = (_event, patch) => callback(patch);
    ipcRenderer.on("desktop:settingsChanged", listener);
    return () => ipcRenderer.removeListener("desktop:settingsChanged", listener);
  },

  // B2: Tray, silent start, global hotkey, pop-out session windows
  getSilentStart: () => ipcRenderer.invoke("app:getSilentStart"),
  setSilentStart: (enabled) => ipcRenderer.invoke("app:setSilentStart", !!enabled),
  getPowerSaveStatus: () => ipcRenderer.invoke("app:getPowerSaveStatus"),
  setPreventSleepDuringActiveTasks: (enabled) =>
    ipcRenderer.invoke("app:setPreventSleepDuringActiveTasks", enabled),
  onPowerSaveStatusChanged: (callback) => {
    const listener = (_event, status) => callback(status);
    ipcRenderer.on("app:powerSaveStatusChanged", listener);
    return () => ipcRenderer.removeListener("app:powerSaveStatusChanged", listener);
  },
  getGlobalHotkey: () => ipcRenderer.invoke("app:getGlobalHotkey"),
  setGlobalHotkey: accelerator => ipcRenderer.invoke("app:setGlobalHotkey", accelerator),
  openSessionChatWindow: (payload) => ipcRenderer.invoke("window:openSessionChatWindow", payload || {}),
  openForwardViewerWindow: (payload) => ipcRenderer.invoke("window:openForwardViewerWindow", payload || {}),
  openMediaPreviewWindow: (payload) => ipcRenderer.invoke("window:openMediaPreviewWindow", payload || {}),
  takeMediaPreviewLocateMessage: () => ipcRenderer.invoke("media-preview:takeLocateMessage"),
  onMediaPreviewLocateMessage: (callback) => {
    const listener = (_event, target) => callback(target);
    ipcRenderer.on("media-preview:locate-message", listener);
    return () => ipcRenderer.removeListener("media-preview:locate-message", listener);
  },
  onOpenSettings: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("app:openSettings", listener);
    return () => ipcRenderer.removeListener("app:openSettings", listener);
  },

  // B5: Redacted diagnostics export & toggleable performance sampler
  exportDiagnostics: () => ipcRenderer.invoke("diagnostics:export"),
  getPerfSamplerStatus: () => ipcRenderer.invoke("perf:getStatus"),
  setPerfSamplerEnabled: (enabled) => ipcRenderer.invoke("perf:setEnabled", enabled),
  recordRendererLongFrame: (durationMs) => ipcRenderer.send("perf:recordLongFrame", durationMs),
  exportPerfReport: () => ipcRenderer.invoke("perf:exportReport"),

  openAppLockSettings: () => ipcRenderer.invoke("app:openAppLockSettings"),
  onBackendChanging: desktopStateSubscription("app:backend-changing"),
  onAppLockChanged: desktopStateSubscription("app:lock-changed"),

  getBackendPort: () => ipcRenderer.invoke("backend:getPort"),
  setBackendPort: (port) => ipcRenderer.invoke("backend:setPort", Number(port)),
  getMcpLanAccess: () => ipcRenderer.invoke("backend:getMcpLanAccess"),
  setMcpLanAccess: (enabled) => ipcRenderer.invoke("backend:setMcpLanAccess", !!enabled),

  chooseDirectory: (options = {}) => ipcRenderer.invoke("dialog:chooseDirectory", options),
  chooseArchive: (options = {}) => ipcRenderer.invoke("dialog:chooseArchive", options),
  chooseImage: () => ipcRenderer.invoke("dialog:chooseImage"),
  chooseFile: () => ipcRenderer.invoke("dialog:chooseFile"),
  importChatAttachments: async (files) => {
    const entries = await Promise.all(files.map(async (file) => {
      const filePath = webUtils.getPathForFile(file);
      return filePath ? { path: filePath } : { name: file.name, bytes: await file.arrayBuffer() };
    }));
    return ipcRenderer.invoke('chat:importAttachments', entries);
  },
  copyImageToClipboard: (options = {}) => ipcRenderer.invoke("media:copyImage", options),
  saveMediaAs: (options = {}) => ipcRenderer.invoke("media:saveAs", options),
  renderChatMinutesPdf: (payload) => ipcRenderer.invoke("chat:renderMinutesPdf", payload),
  cancelChatMinutesPdf: (payload) => ipcRenderer.invoke("chat:cancelMinutesPdf", payload),
  openChatMinutes: (payload) => ipcRenderer.invoke("chat:openMinutes", payload),
  exportReportPdf: (payload) => ipcRenderer.invoke("library:exportReportPdf", payload),
  onChatMinutesAccessRevoked: (callback) => {
    const listener = () => callback();
    ipcRenderer.on("chat:minutes-access-revoked", listener);
    return () => ipcRenderer.removeListener("chat:minutes-access-revoked", listener);
  },

  // Data/output folder helpers
  getOutputDirInfo: () => ipcRenderer.invoke("app:getOutputDirInfo"),
  getOutputDir: () => ipcRenderer.invoke("app:getOutputDir"),
  getOutputDirChangeProgress: () => ipcRenderer.invoke("app:getOutputDirChangeProgress"),
  setOutputDir: (dir) => ipcRenderer.invoke("app:setOutputDir", String(dir ?? "")),
  openOutputDir: () => ipcRenderer.invoke("app:openOutputDir"),

  // F7: Desktop Chromium HTTP/image cache stats and safe cleanup (main window only)
  getDesktopCacheStats: () => ipcRenderer.invoke("storage:getDesktopCacheStats"),
  clearDesktopCache: (options = {}) =>
    ipcRenderer.invoke("storage:clearDesktopCache", { requestId: String(options?.requestId ?? "") }),
  cancelDesktopCacheCleanup: (options = {}) =>
    ipcRenderer.invoke("storage:cancelDesktopCacheCleanup", { requestId: String(options?.requestId ?? "") }),

  // 年度总结分享出图：按屏幕矩形 + 目标倍率截取当前画面，存进 output/年度总结/
  captureRegion: (options = {}) =>
    ipcRenderer.invoke("app:captureRegion", {
      account: options.account,
      exclusionVersion: options.exclusionVersion,
      x: Number(options?.x) || 0,
      y: Number(options?.y) || 0,
      width: Number(options?.width) || 0,
      height: Number(options?.height) || 0,
      scale: Number(options?.scale) || 1,
      outWidth: Number(options?.outWidth) || 0,
      outHeight: Number(options?.outHeight) || 0,
      name: String(options?.name ?? ""),
    }),
  // 年度总结批量导出：begin 建临时目录 → 逐页 capture 进去 → finish 打成 zip 存到
  // output/年度总结/。中途报错或用户取消要调 abort 把临时目录清掉。
  wrappedBatchBegin: (options = {}) =>
    ipcRenderer.invoke("app:wrappedBatchBegin", {
      account: options.account,
      exclusionVersion: options.exclusionVersion,
      label: String(options?.label ?? ""),
    }),
  wrappedBatchCapture: (options = {}) =>
    ipcRenderer.invoke("app:wrappedBatchCapture", {
      batchId: String(options?.batchId ?? ""),
      index: Number(options?.index) || 0,
      name: String(options?.name ?? ""),
      x: Number(options?.x) || 0,
      y: Number(options?.y) || 0,
      width: Number(options?.width) || 0,
      height: Number(options?.height) || 0,
      scale: Number(options?.scale) || 1,
      outWidth: Number(options?.outWidth) || 0,
      outHeight: Number(options?.outHeight) || 0,
    }),
  wrappedBatchFinish: (options = {}) =>
    ipcRenderer.invoke("app:wrappedBatchFinish", {
      batchId: String(options?.batchId ?? ""),
      zipName: String(options?.zipName ?? ""),
    }),
  wrappedBatchAbort: (options = {}) =>
    ipcRenderer.invoke("app:wrappedBatchAbort", {
      batchId: String(options?.batchId ?? ""),
    }),

  openExternalUrl: (url) => ipcRenderer.invoke("app:openExternalUrl", String(url ?? "")),
  onOutputDirChangeProgress: (callback) => {
    const handler = (_event, progress) => callback(progress);
    ipcRenderer.on("app:outputDirChangeProgress", handler);
    return () => ipcRenderer.removeListener("app:outputDirChangeProgress", handler);
  },

  getVersion: () => ipcRenderer.invoke("app:getVersion"),
};

// A session window can use normal chat tools, not administer the desktop or another account.
if (process.argv.includes("--xwechat-session-window")) {
  const chatMethods = [
    "__brand", "platform", "isSoftwareCompositing", "windowControlsMode", "minimize", "close", "toggleMaximize", "isMaximized",
    "setTitleBarTheme", "getWindowMaterialStatus", "onSettingsChanged", "isDebugEnabled", "getBackendPort",
    "chooseImage", "chooseFile", "importChatAttachments", "copyImageToClipboard", "saveMediaAs",
    "openExternalUrl", "openForwardViewerWindow", "openMediaPreviewWindow", "onAppLockChanged", "onBackendChanging",
  ];
  contextBridge.exposeInMainWorld("wechatDesktop", {
    ...Object.fromEntries(chatMethods.map(name => [name, desktop[name]])),
    isSessionWindow: true,
    getSessionWindowContext: () => ipcRenderer.invoke("window:getSessionContext"),
  });
} else if (process.argv.includes("--xwechat-forward-window")) {
  const forwardMethods = [
    "__brand", "platform", "isSoftwareCompositing", "windowControlsMode", "minimize", "close", "toggleMaximize", "isMaximized",
    "setTitleBarTheme", "getWindowMaterialStatus", "onSettingsChanged", "isDebugEnabled", "openExternalUrl",
    "onAppLockChanged", "onBackendChanging",
  ];
  contextBridge.exposeInMainWorld("wechatDesktop", {
    ...Object.fromEntries(forwardMethods.map(name => [name, desktop[name]])),
    isForwardWindow: true,
    getForwardViewerContext: () => ipcRenderer.invoke("window:getForwardViewerContext"),
    onForwardViewerClear: (callback) => {
      const listener = (_event, payload) => callback(payload);
      ipcRenderer.on("forward-viewer:clear", listener);
      return () => ipcRenderer.removeListener("forward-viewer:clear", listener);
    },
    onForwardViewerPrivacyChanged: (callback) => {
      const listener = (_event, enabled) => callback(Boolean(enabled));
      ipcRenderer.on("forward-viewer:privacy-changed", listener);
      return () => ipcRenderer.removeListener("forward-viewer:privacy-changed", listener);
    },
  });
} else if (process.argv.includes("--xwechat-media-preview-window")) {
  const mediaPreviewMethods = [
    "__brand", "platform", "isSoftwareCompositing", "windowControlsMode", "minimize", "close", "toggleMaximize", "isMaximized",
    "setTitleBarTheme", "isDebugEnabled", "copyImageToClipboard", "saveMediaAs",
    "onAppLockChanged", "onBackendChanging",
  ];
  contextBridge.exposeInMainWorld("wechatDesktop", {
    ...Object.fromEntries(mediaPreviewMethods.map(name => [name, desktop[name]])),
    isMediaPreviewWindow: true,
    getMediaPreviewContext: () => ipcRenderer.invoke("window:getMediaPreviewContext"),
    locateMediaPreviewMessage: (payload) => ipcRenderer.invoke("media-preview:locateMessage", payload || {}),
    onMediaPreviewContext: (callback) => {
      const listener = (_event, context) => callback(context);
      ipcRenderer.on("media-preview:context", listener);
      return () => ipcRenderer.removeListener("media-preview:context", listener);
    },
    onMediaPreviewClear: (callback) => {
      const listener = (_event, payload) => callback(payload);
      ipcRenderer.on("media-preview:clear", listener);
      return () => ipcRenderer.removeListener("media-preview:clear", listener);
    },
  });
} else {
  contextBridge.exposeInMainWorld("wechatDesktop", desktop);
}
