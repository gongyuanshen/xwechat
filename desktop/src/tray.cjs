const { createUnreadBadgeBitmap } = require("./chat-notifications.cjs");

function createTrayManager({
  Tray,
  Menu,
  nativeImage = null,
  getIconPath,
  getMainWindow,
  isMainWindowVisible,
  showMainWindow,
  toggleMainWindow,
  openSettings,
  getMuted,
  setMuted,
  getUnreadCount,
  isAppLockEnabled = () => false,
  isAppLocked = () => false,
  lockAppNow = () => {},
  safeQuit,
  logMain = () => {},
  reportError = () => {},
} = {}) {
  let tray = null;

  function buildMenuTemplate() {
    const unread = Math.max(0, Math.floor(Number(getUnreadCount?.() || 0)));
    const visible = Boolean(isMainWindowVisible?.());
    const muted = Boolean(getMuted?.());
    const lockEnabled = Boolean(isAppLockEnabled?.());
    const locked = Boolean(isAppLocked?.());

    const template = [
      {
        label: unread > 0 ? `未读消息：${unread} 条` : "xwechat · 暂无未读消息",
        enabled: false,
      },
      { type: "separator" },
      {
        label: visible ? "隐藏主窗口" : "显示主窗口",
        click: () => toggleMainWindow?.("tray-menu"),
      },
      {
        label: "静音通知",
        type: "checkbox",
        checked: muted,
        click: (menuItem) => {
          try {
            setMuted?.(Boolean(menuItem.checked));
          } catch (err) {
            logMain(`[tray] toggle mute failed: ${err?.message || err}`);
            reportError(err);
          }
          refresh();
        },
      },
      {
        label: "打开设置",
        click: () => openSettings?.(),
      },
    ];

    if (lockEnabled && !locked) {
      template.push({
        label: "立即锁定",
        click: () => {
          try {
            lockAppNow?.();
          } catch (err) {
            logMain(`[tray] lockAppNow failed: ${err?.message || err}`);
          }
        },
      });
    }

    template.push(
      { type: "separator" },
      {
        label: "安全退出",
        click: () => safeQuit?.(),
      }
    );
    return template;
  }

  function updateOverlayIcon() {
    const win = getMainWindow?.();
    if (!win || win.isDestroyed?.() || typeof win.setOverlayIcon !== "function") return;
    const unread = Math.max(0, Math.floor(Number(getUnreadCount?.() || 0)));
    try {
      if (unread <= 0) {
        win.setOverlayIcon(null, "");
        return;
      }
      if (!nativeImage || typeof nativeImage.createFromBitmap !== "function") return;
      const bitmap = createUnreadBadgeBitmap(unread);
      if (!bitmap) {
        win.setOverlayIcon(null, "");
        return;
      }
      const img = nativeImage.createFromBitmap(bitmap.buffer, {
        width: bitmap.width,
        height: bitmap.height,
      });
      win.setOverlayIcon(img, `${unread} 条未读消息`);
    } catch (err) {
      logMain(`[tray] setOverlayIcon failed: ${err?.message || err}`);
    }
  }

  function refresh() {
    updateOverlayIcon();
    if (!tray) return;
    const unread = Math.max(0, Math.floor(Number(getUnreadCount?.() || 0)));
    const muted = Boolean(getMuted?.());
    const parts = ["xwechat"];
    if (unread > 0) parts.push(`${unread} 条未读`);
    if (muted) parts.push("已静音");
    try {
      tray.setToolTip(parts.join(" · "));
    } catch (err) {
      logMain(`[tray] setToolTip failed: ${err.message}`);
    }
    try {
      tray.setContextMenu(Menu.buildFromTemplate(buildMenuTemplate()));
    } catch (err) {
      logMain(`[tray] setContextMenu failed: ${err?.message || err}`);
    }
  }

  function ensure() {
    if (tray) {
      refresh();
      return tray;
    }
    const iconPath = getIconPath?.();
    if (!iconPath) {
      logMain("[tray] icon not found; cannot create tray");
      return null;
    }
    try {
      tray = new Tray(iconPath);
      tray.on("click", () => showMainWindow?.("tray-click"));
      tray.on("double-click", () => showMainWindow?.("tray-double-click"));
    } catch (err) {
      tray?.destroy();
      tray = null;
      logMain(`[tray] failed to create tray: ${err?.message || err}`);
      return null;
    }

    refresh();
    return tray;
  }

  function displayBalloon(title, content) {
    if (!tray || typeof tray.displayBalloon !== "function") return;
    try {
      tray.displayBalloon({ title, content });
    } catch {}
  }

  function destroy() {
    if (!tray) return;
    try {
      tray.destroy();
    } catch {}
    tray = null;
  }

  return {
    ensure,
    refresh,
    displayBalloon,
    destroy,
    getTray: () => tray,
    buildMenuTemplate,
  };
}

module.exports = {
  createTrayManager,
};
