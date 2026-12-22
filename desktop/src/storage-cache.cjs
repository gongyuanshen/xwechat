const path = require("node:path");

const DESKTOP_BROWSER_CACHE_CATEGORY = "desktop_browser_cache";
const MAX_REQUEST_ID_LENGTH = 128;

function normalizeRequestId(raw) {
  if (raw === undefined || raw === null) return "";
  if (typeof raw !== "string") {
    throw new TypeError("桌面缓存清理请求标识必须为字符串");
  }
  const trimmed = raw.trim();
  if (trimmed.length > MAX_REQUEST_ID_LENGTH || /[\x00-\x1f\x7f]/.test(trimmed)) {
    throw new RangeError("桌面缓存清理请求标识无效");
  }
  return trimmed;
}

function parseCacheRequestOptions(options) {
  if (options === undefined || options === null) {
    return { requestId: "" };
  }
  if (typeof options !== "object" || Array.isArray(options)) {
    throw new TypeError("桌面缓存清理参数必须为对象");
  }
  for (const key of Object.keys(options)) {
    if (key !== "requestId") {
      throw new TypeError(`桌面缓存接口不接受参数：${key}`);
    }
  }
  return {
    requestId: normalizeRequestId(options.requestId),
  };
}

function resolveDesktopCacheLocations(ses, app, log = () => {}) {
  let baseDir = "";
  try {
    if (typeof ses?.getStoragePath === "function") {
      baseDir = String(ses.getStoragePath() || "").trim();
    }
  } catch (error) {
    log(`[storage-cache] session.getStoragePath failed: ${error?.message || error}`);
  }
  if (!baseDir) {
    try {
      if (typeof app?.getPath === "function") {
        baseDir = String(app.getPath("userData") || "").trim();
      }
    } catch (error) {
      log(`[storage-cache] app.getPath("userData") failed: ${error?.message || error}`);
    }
  }
  if (!baseDir) return [];
  return [{ path: path.join(baseDir, "Cache"), kind: "directory" }];
}

async function readCacheSize(ses) {
  if (!ses || typeof ses.getCacheSize !== "function") {
    throw new Error("当前桌面会话不可用，无法统计桌面界面缓存");
  }
  let size;
  try {
    size = await ses.getCacheSize();
  } catch (error) {
    throw new Error(`统计桌面界面缓存失败：${error?.message || error}`, { cause: error });
  }
  if (typeof size !== "number" || !Number.isSafeInteger(size) || size < 0) {
    throw new Error(`桌面界面缓存统计返回无效字节数：${String(size)}`);
  }
  return size;
}

function createDesktopStorageCacheController({
  session,
  app,
  isTrustedSender,
  isBlocked = () => false,
  getLockEpoch = () => 0,
  log = () => {},
  now = () => new Date(),
} = {}) {
  let activeCleanup = null;

  function assertAuthorized(event, expectedEpoch = null) {
    if (typeof isTrustedSender !== "function" || !isTrustedSender(event)) {
      throw new Error("桌面界面缓存接口只允许受信任的桌面主窗口调用");
    }
    if (isBlocked()) {
      throw new Error("应用已锁定或正在退出，暂不能操作桌面界面缓存");
    }
    if (expectedEpoch !== null && Number(getLockEpoch()) !== expectedEpoch) {
      throw new Error("应用锁状态已变更，桌面界面缓存操作已中止");
    }
  }

  function getDefaultSession() {
    const ses = typeof session === "function" ? session() : session?.defaultSession;
    if (!ses) {
      throw new Error("当前桌面会话不可用，无法访问桌面界面缓存");
    }
    return ses;
  }

  async function getDesktopCacheStats(event) {
    assertAuthorized(event);
    const epoch = Number(getLockEpoch());
    const ses = getDefaultSession();
    const bytes = await readCacheSize(ses);
    assertAuthorized(event, epoch);
    const measuredDate = typeof now === "function" ? now() : new Date();
    const measuredAt =
      measuredDate instanceof Date && !Number.isNaN(measuredDate.getTime())
        ? measuredDate.toISOString()
        : new Date().toISOString();
    return {
      supported: true,
      category: DESKTOP_BROWSER_CACHE_CATEGORY,
      bytes,
      locations: resolveDesktopCacheLocations(ses, app, log),
      measuredAt,
    };
  }

  async function clearDesktopCache(event, options = {}) {
    assertAuthorized(event);
    const { requestId } = parseCacheRequestOptions(options);
    if (activeCleanup) {
      throw new Error("桌面界面缓存清理正在进行中，请等待当前任务完成或取消后再试");
    }

    const epoch = Number(getLockEpoch());
    const ses = getDefaultSession();
    if (typeof ses.clearCache !== "function") {
      throw new Error("当前桌面会话不支持清理浏览器缓存");
    }

    const job = {
      requestId,
      senderFrame: event?.senderFrame || null,
      committed: false,
      cancelled: false,
    };
    activeCleanup = job;

    const cancelledResult = (beforeBytes) => ({
      status: "cancelled",
      category: DESKTOP_BROWSER_CACHE_CATEGORY,
      beforeBytes,
      afterBytes: beforeBytes,
      freedBytes: 0,
      cancelled: true,
      note: "已取消清理桌面界面缓存。",
    });

    try {
      if (job.cancelled) {
        return cancelledResult(0);
      }

      const beforeBytes = await readCacheSize(ses);
      assertAuthorized(event, epoch);
      if (job.cancelled) {
        return cancelledResult(beforeBytes);
      }

      job.committed = true;
      try {
        await ses.clearCache();
      } catch (error) {
        throw new Error(`清理桌面界面缓存失败：${error?.message || error}`, { cause: error });
      }
      assertAuthorized(event, epoch);

      const afterBytes = await readCacheSize(ses);
      assertAuthorized(event, epoch);

      const freedBytes = Math.max(0, beforeBytes - afterBytes);
      log(
        `[storage-cache] cleared desktop browser cache before=${beforeBytes} after=${afterBytes} freed=${freedBytes}`
      );
      return {
        status: "success",
        category: DESKTOP_BROWSER_CACHE_CATEGORY,
        beforeBytes,
        afterBytes,
        freedBytes,
        cancelled: false,
        note: "已清理桌面界面缓存（仅浏览器 HTTP/图片缓存），聊天记录、资料夹、事项与配置不受影响。",
      };
    } finally {
      if (activeCleanup === job) {
        activeCleanup = null;
      }
    }
  }

  function cancelDesktopCacheCleanup(event, options = {}) {
    assertAuthorized(event);
    const { requestId } = parseCacheRequestOptions(options);
    if (!requestId || !activeCleanup) {
      return { cancelled: false };
    }
    if (
      activeCleanup.committed ||
      activeCleanup.requestId !== requestId ||
      !event?.senderFrame ||
      activeCleanup.senderFrame !== event.senderFrame
    ) {
      return { cancelled: false };
    }
    activeCleanup.cancelled = true;
    return { cancelled: true };
  }

  return {
    getDesktopCacheStats,
    clearDesktopCache,
    cancelDesktopCacheCleanup,
    isCleanupInProgress: () => Boolean(activeCleanup),
  };
}

module.exports = {
  DESKTOP_BROWSER_CACHE_CATEGORY,
  normalizeRequestId,
  parseCacheRequestOptions,
  resolveDesktopCacheLocations,
  readCacheSize,
  createDesktopStorageCacheController,
};
