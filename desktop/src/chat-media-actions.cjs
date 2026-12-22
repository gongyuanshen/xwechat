const crypto = require('node:crypto');
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const { Readable } = require('node:stream');
const { pipeline } = require('node:stream/promises');

const MAX_CLIPBOARD_IMAGE_BYTES = 50 * 1024 * 1024;
const MAX_IPC_PREVIEW_BYTES = 8 * 1024 * 1024;
const ALLOWED_IMAGE_VARIANTS = new Set(['original', 'standard', 'thumbnail', 'unknown']);
const COPY_FETCH_TIMEOUT_MS = 30 * 1000;
const SAVE_FETCH_TIMEOUT_MS = 120 * 1000;

function formatLimitMb(maxBytes) {
  return `${Math.round(maxBytes / (1024 * 1024))} MB`;
}

function normalizeExpectedImageVariant(rawVariant) {
  if (rawVariant === undefined || rawVariant === null) {
    return '';
  }
  if (typeof rawVariant !== 'string') {
    throw new TypeError('图片版本校验参数必须为字符串');
  }
  const trimmed = rawVariant.trim();
  if (!trimmed || !ALLOWED_IMAGE_VARIANTS.has(trimmed)) {
    throw new Error(`图片版本校验参数无效：${trimmed || 'empty'}`);
  }
  return trimmed;
}

function readResponseHeader(response, headerName) {
  const headers = response?.headers;
  if (!headers || typeof headers.get !== 'function') return '';
  const lower = headerName.toLowerCase();
  const direct = headers.get(headerName);
  if (direct != null && String(direct).trim() !== '') return String(direct).trim();
  const lowerVal = headers.get(lower);
  if (lowerVal != null && String(lowerVal).trim() !== '') return String(lowerVal).trim();
  if (typeof headers.entries === 'function') {
    for (const [key, value] of headers.entries()) {
      if (String(key || '').toLowerCase() === lower && value != null) {
        return String(value).trim();
      }
    }
  }
  return '';
}

function discardResponseBody(response) {
  const body = response?.body;
  if (!body) return;
  if (typeof body.cancel === 'function') {
    body.cancel().catch(() => {});
  } else if (typeof body.destroy === 'function') {
    body.destroy();
  }
}

function assertExpectedImageVariant(response, expectedImageVariant) {
  if (!expectedImageVariant) return;
  const actual = readResponseHeader(response, 'X-Image-Variant');
  if (!actual || !ALLOWED_IMAGE_VARIANTS.has(actual)) {
    discardResponseBody(response);
    throw new Error('图片版本元数据缺失或无效，已中止操作');
  }
  if (actual !== expectedImageVariant) {
    discardResponseBody(response);
    throw new Error(`图片版本已变化（预期 ${expectedImageVariant}，实际 ${actual}），请重新预览后再操作`);
  }
}

const MEDIA_KIND_CONFIG = Object.freeze({
  image: {
    title: '图片另存为',
    defaultName: 'wechat_image.png',
    filters: [
      { name: '图片', extensions: ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'] },
      { name: '所有文件', extensions: ['*'] },
    ],
  },
  emoji: {
    title: '表情另存为',
    defaultName: 'wechat_emoji.gif',
    filters: [
      { name: '表情图片', extensions: ['gif', 'png', 'webp', 'jpg', 'jpeg'] },
      { name: '所有文件', extensions: ['*'] },
    ],
  },
  video: {
    title: '视频另存为',
    defaultName: 'wechat_video.mp4',
    filters: [
      { name: '视频', extensions: ['mp4', 'mov', 'm4v', 'mkv', 'avi'] },
      { name: '所有文件', extensions: ['*'] },
    ],
  },
  voice: {
    title: '语音另存为',
    defaultName: 'wechat_voice.mp3',
    filters: [
      { name: '音频', extensions: ['mp3', 'wav', 'silk', 'amr', 'm4a'] },
      { name: '所有文件', extensions: ['*'] },
    ],
  },
  file: {
    title: '文件另存为',
    defaultName: 'wechat_file',
    filters: [
      { name: '所有文件', extensions: ['*'] },
    ],
  },
  media: {
    title: '另存为',
    defaultName: 'wechat_media',
    filters: [
      { name: '所有文件', extensions: ['*'] },
    ],
  },
});

function assertAuthorizedWindowSender(event, parentWindow, actionLabel) {
  if (
    !parentWindow ||
    parentWindow.isDestroyed?.() ||
    !parentWindow.webContents ||
    !event ||
    event.sender !== parentWindow.webContents
  ) {
    throw new Error(`${actionLabel}请求来源不是合法的桌面聊天窗口`);
  }
}

function isPathInsideOrEqualReal(parentPath, targetPath) {
  const compareParent = process.platform === 'win32' ? parentPath.toLowerCase() : parentPath;
  const compareTarget = process.platform === 'win32' ? targetPath.toLowerCase() : targetPath;
  const relative = path.relative(compareParent, compareTarget);
  return relative === '' || (!relative.startsWith('..') && !path.isAbsolute(relative));
}

function sanitizeDownloadFileName(rawName, fallbackName = 'wechat_media') {
  const base = path.basename(String(rawName || '').trim());
  const cleaned = base
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
    .replace(/[. ]+$/g, '')
    .trim()
    .slice(0, 180);
  if (!cleaned || cleaned === '.' || cleaned === '..') {
    return fallbackName;
  }
  return cleaned;
}

function resolveValidatedMediaUrl(rawUrl, backendOrigin) {
  if (typeof rawUrl !== 'string' || !rawUrl.trim()) {
    throw new TypeError('媒体 URL 不能为空');
  }
  const trimmed = rawUrl.trim();
  let parsed;
  if (trimmed.startsWith('/')) {
    if (!trimmed.startsWith('/api/')) {
      throw new Error('仅允许读取 /api/ 开头的本机媒体路径');
    }
    const origin = String(backendOrigin || '').trim();
    if (!origin) {
      throw new Error('无法解析本机后端地址');
    }
    try {
      parsed = new URL(trimmed, origin);
    } catch {
      throw new Error('本机媒体 URL 格式无效');
    }
    if (!parsed.pathname.startsWith('/api/')) {
      throw new Error('仅允许读取 /api/ 开头的本机媒体路径');
    }
  } else {
    try {
      parsed = new URL(trimmed);
    } catch {
      throw new Error('媒体 URL 格式无效');
    }
  }

  const protocol = String(parsed.protocol || '').toLowerCase();
  if (protocol !== 'http:' && protocol !== 'https:') {
    throw new Error(`不支持的媒体 URL 协议：${protocol || 'unknown'}`);
  }
  return parsed.toString();
}

function decodeImageDataUrl(rawDataUrl, maxBytes = MAX_IPC_PREVIEW_BYTES) {
  if (typeof rawDataUrl !== 'string' || !rawDataUrl.trim()) {
    throw new TypeError('图片 Data URL 不能为空');
  }
  const match = rawDataUrl.trim().match(/^data:image\/([a-z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$/i);
  if (!match) {
    throw new Error('无效的图片 Data URL 格式');
  }
  const compactBase64 = match[2].replace(/\s+/g, '');
  if (!compactBase64) {
    throw new Error('图片数据为空');
  }
  const padding = compactBase64.endsWith('==') ? 2 : compactBase64.endsWith('=') ? 1 : 0;
  const estimatedBytes = Math.floor((compactBase64.length * 3) / 4) - padding;
  if (maxBytes != null && estimatedBytes > maxBytes) {
    throw new Error(`内存预览图片数据超过跨进程传输上限（最大 ${formatLimitMb(maxBytes)}），请改用本机 /api/ 流式通道`);
  }
  const buffer = Buffer.from(compactBase64, 'base64');
  if (buffer.length === 0) {
    throw new Error('图片数据为空');
  }
  if (maxBytes != null && buffer.length > maxBytes) {
    throw new Error(`内存预览图片数据超过跨进程传输上限（最大 ${formatLimitMb(maxBytes)}），请改用本机 /api/ 流式通道`);
  }
  return buffer;
}

function extractValidatedBytes(rawBytes, maxBytes = MAX_IPC_PREVIEW_BYTES) {
  let byteLength = 0;
  if (Buffer.isBuffer(rawBytes)) {
    byteLength = rawBytes.length;
  } else if (rawBytes instanceof ArrayBuffer) {
    byteLength = rawBytes.byteLength;
  } else if (ArrayBuffer.isView(rawBytes)) {
    byteLength = rawBytes.byteLength;
  } else {
    throw new TypeError('媒体字节数据必须为 ArrayBuffer 或 TypedArray');
  }
  if (byteLength === 0) {
    throw new Error('媒体字节数据为空');
  }
  if (maxBytes != null && byteLength > maxBytes) {
    throw new Error(`内存预览字节数据超过跨进程传输上限（最大 ${formatLimitMb(maxBytes)}），请改用本机 /api/ 流式通道`);
  }
  if (Buffer.isBuffer(rawBytes)) {
    return rawBytes;
  }
  if (rawBytes instanceof ArrayBuffer) {
    return Buffer.from(rawBytes);
  }
  return Buffer.from(rawBytes.buffer, rawBytes.byteOffset, rawBytes.byteLength);
}

async function resolveValidatedSourcePath(rawSourcePath, allowedRoots = []) {
  if (typeof rawSourcePath !== 'string' || !rawSourcePath.trim()) {
    throw new TypeError('本地文件路径不能为空');
  }
  const sourcePath = rawSourcePath.trim();
  if (sourcePath.includes('\0')) {
    throw new Error('本地文件路径包含非法字符');
  }
  if (!path.isAbsolute(sourcePath)) {
    throw new Error(`本地文件路径必须为绝对路径：${sourcePath}`);
  }
  const realTarget = await fsp.realpath(sourcePath);
  const stat = await fsp.stat(realTarget);
  if (!stat.isFile()) {
    throw new Error(`源路径不是普通文件：${sourcePath}`);
  }

  if (Array.isArray(allowedRoots) && allowedRoots.length > 0) {
    const resolvedRoots = [];
    for (const root of allowedRoots) {
      if (typeof root !== 'string' || !root.trim()) continue;
      try {
        resolvedRoots.push(await fsp.realpath(root));
      } catch {
        resolvedRoots.push(path.resolve(root));
      }
    }
    const allowed = resolvedRoots.some((root) => isPathInsideOrEqualReal(root, realTarget));
    if (!allowed) {
      throw new Error('本地文件路径超出允许的媒体目录范围');
    }
  }

  return { realPath: realTarget, stat };
}

function normalizeMediaSource(options) {
  if (!options || typeof options !== 'object' || Array.isArray(options)) {
    throw new TypeError('媒体参数必须为对象');
  }
  const candidates = [];
  if (options.verifiedFile != null) candidates.push('verifiedFile');
  if (options.sourceUrl !== undefined && options.sourceUrl !== null && String(options.sourceUrl).trim() !== '') {
    candidates.push('sourceUrl');
  }
  if (options.sourcePath !== undefined && options.sourcePath !== null && String(options.sourcePath).trim() !== '') {
    candidates.push('sourcePath');
  }
  if (options.bytes !== undefined && options.bytes !== null) {
    candidates.push('bytes');
  }
  if (options.dataUrl !== undefined && options.dataUrl !== null && String(options.dataUrl).trim() !== '') {
    candidates.push('dataUrl');
  }
  if (candidates.length === 0) {
    throw new TypeError('必须提供 sourceUrl、sourcePath、bytes 或 dataUrl 之一');
  }
  if (candidates.length > 1) {
    throw new TypeError('媒体来源参数冲突：只能提供一种来源');
  }
  return candidates[0];
}

async function readHttpErrorDetail(response) {
  try {
    const contentType = String(response.headers?.get?.('content-type') || '').toLowerCase();
    if (contentType.includes('application/json') && typeof response.json === 'function') {
      const data = await response.json();
      const detail = data?.detail;
      if (typeof detail === 'string' && detail.trim()) return detail.trim();
      if (detail && typeof detail === 'object' && typeof detail.message === 'string' && detail.message.trim()) {
        return detail.message.trim();
      }
      if (typeof data?.message === 'string' && data.message.trim()) return data.message.trim();
    } else if (typeof response.text === 'function') {
      const text = String(await response.text() || '').trim();
      if (text) return text.slice(0, 240);
    }
  } catch (parseErr) {
    return parseErr?.message ? `响应体解析失败：${parseErr.message}` : '';
  }
  return '';
}

async function fetchMediaResponse(
  urlString,
  { fetchImpl = globalThis.fetch, timeoutMs, redirect = 'follow', cache = undefined, validateFinalUrl = null }
) {
  if (typeof fetchImpl !== 'function') {
    throw new Error('当前运行时缺少 fetch 实现，无法读取媒体 URL');
  }
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = controller && timeoutMs > 0
    ? setTimeout(() => controller.abort(), timeoutMs)
    : null;
  const cleanup = () => {
    if (timer) clearTimeout(timer);
  };

  let response;
  try {
    response = await fetchImpl(urlString, {
      method: 'GET',
      redirect,
      ...(cache ? { cache } : {}),
      ...(controller ? { signal: controller.signal } : {}),
    });
  } catch (error) {
    cleanup();
    if (error?.name === 'AbortError') {
      throw new Error('读取媒体超时，请重试');
    }
    throw new Error(`读取媒体失败：${error?.message || error}`);
  }

  if (response?.url) {
    try {
      const finalProtocol = new URL(response.url).protocol.toLowerCase();
      if (finalProtocol !== 'http:' && finalProtocol !== 'https:') {
        cleanup();
        throw new Error(`媒体重定向到了不受支持的协议：${finalProtocol}`);
      }
      if (typeof validateFinalUrl === 'function') {
        validateFinalUrl(response.url);
      }
    } catch (err) {
      cleanup();
      throw err;
    }
  }

  if (!response || !response.ok) {
    const status = Number(response?.status || 0);
    const detail = response ? await readHttpErrorDetail(response) : '';
    cleanup();
    throw new Error(detail ? `读取媒体失败（HTTP ${status}）：${detail}` : `读取媒体失败（HTTP ${status || 'unknown'}）`);
  }

  return { response, cleanup };
}

async function readResponseBufferWithLimit(response, maxBytes) {
  const contentLengthHeader = Number(response.headers?.get?.('content-length') || 0);
  if (Number.isFinite(contentLengthHeader) && contentLengthHeader > maxBytes) {
    throw new Error(`图片数据超过大小限制（最大 ${Math.round(maxBytes / (1024 * 1024))} MB）`);
  }

  if (response.body && typeof response.body.getReader === 'function') {
    const reader = response.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        const chunk = Buffer.from(value);
        total += chunk.length;
        if (total > maxBytes) {
          await reader.cancel().catch(() => {});
          throw new Error(`图片数据超过大小限制（最大 ${formatLimitMb(maxBytes)}）`);
        }
        chunks.push(chunk);
      }
    } finally {
      reader.releaseLock?.();
    }
    const buffer = Buffer.concat(chunks, total);
    if (buffer.length === 0) throw new Error('图片响应内容为空');
    return buffer;
  }

  if (response.body && typeof response.body[Symbol.asyncIterator] === 'function') {
    const chunks = [];
    let total = 0;
    for await (const value of response.body) {
      const chunk = Buffer.isBuffer(value) ? value : Buffer.from(value);
      total += chunk.length;
      if (total > maxBytes) {
        response.body.destroy?.();
        throw new Error(`图片数据超过大小限制（最大 ${formatLimitMb(maxBytes)}）`);
      }
      chunks.push(chunk);
    }
    const buffer = Buffer.concat(chunks, total);
    if (buffer.length === 0) throw new Error('图片响应内容为空');
    return buffer;
  }

  const ab = await response.arrayBuffer();
  const buffer = Buffer.from(ab);
  if (buffer.length === 0) throw new Error('图片响应内容为空');
  if (buffer.length > maxBytes) {
    throw new Error(`图片数据超过大小限制（最大 ${formatLimitMb(maxBytes)}）`);
  }
  return buffer;
}

async function readFileBufferWithLimit(realPath, maxBytes) {
  const stream = fs.createReadStream(realPath);
  const chunks = [];
  let total = 0;
  for await (const value of stream) {
    const chunk = Buffer.isBuffer(value) ? value : Buffer.from(value);
    total += chunk.length;
    if (total > maxBytes) {
      stream.destroy();
      throw new Error(`图片文件超过大小限制（最大 ${formatLimitMb(maxBytes)}）`);
    }
    chunks.push(chunk);
  }
  const buffer = Buffer.concat(chunks, total);
  if (buffer.length === 0) {
    throw new Error(`图片文件为空：${realPath}`);
  }
  return buffer;
}

async function copyImageToClipboard({
  event,
  parentWindow,
  options,
  nativeImage,
  clipboard,
  backendOrigin,
  allowedRoots = [],
  fetchImpl = globalThis.fetch,
  authorizeCommit = () => {},
  validateFinalUrl = null,
}) {
  assertAuthorizedWindowSender(event, parentWindow, '复制图片');
  const sourceKind = normalizeMediaSource(options);
  const expectedImageVariant = normalizeExpectedImageVariant(options.expectedImageVariant);
  if (expectedImageVariant && sourceKind !== 'sourceUrl') {
    throw new TypeError('expectedImageVariant 仅适用于 URL 流式读取');
  }

  if (sourceKind === 'verifiedFile') throw new Error('文件核对仅用于另存');
  let buffer;
  if (sourceKind === 'bytes') {
    buffer = extractValidatedBytes(options.bytes, MAX_IPC_PREVIEW_BYTES);
  } else if (sourceKind === 'dataUrl') {
    buffer = decodeImageDataUrl(options.dataUrl, MAX_IPC_PREVIEW_BYTES);
  } else if (sourceKind === 'sourcePath') {
    const { realPath, stat } = await resolveValidatedSourcePath(options.sourcePath, allowedRoots);
    if (stat.size <= 0) throw new Error(`图片文件为空：${options.sourcePath}`);
    if (stat.size > MAX_CLIPBOARD_IMAGE_BYTES) {
      throw new Error(`图片文件超过大小限制（最大 ${formatLimitMb(MAX_CLIPBOARD_IMAGE_BYTES)}）`);
    }
    buffer = await readFileBufferWithLimit(realPath, MAX_CLIPBOARD_IMAGE_BYTES);
  } else {
    const url = resolveValidatedMediaUrl(options.sourceUrl, backendOrigin);
    const { response, cleanup } = await fetchMediaResponse(url, {
      fetchImpl,
      timeoutMs: COPY_FETCH_TIMEOUT_MS,
      redirect: expectedImageVariant ? 'error' : 'follow',
      cache: expectedImageVariant ? 'no-store' : undefined,
      validateFinalUrl,
    });
    try {
      assertExpectedImageVariant(response, expectedImageVariant);
      buffer = await readResponseBufferWithLimit(response, MAX_CLIPBOARD_IMAGE_BYTES);
    } finally {
      cleanup();
    }
  }

  const image = nativeImage.createFromBuffer(buffer);
  if (!image || typeof image.isEmpty !== 'function' || image.isEmpty()) {
    throw new Error('图片解码失败，无法写入剪贴板（格式不受支持或文件已损坏）');
  }

  authorizeCommit();
  clipboard.writeImage(image);
  const size = typeof image.getSize === 'function' ? image.getSize() : { width: 0, height: 0 };
  return {
    ok: true,
    width: Number(size?.width || 0),
    height: Number(size?.height || 0),
    bytes: buffer.length,
  };
}

async function writeResponseToFile(response, tempPath) {
  if (response.body) {
    const nodeStream = typeof response.body.pipe === 'function'
      ? response.body
      : typeof response.body.getReader === 'function'
        ? Readable.fromWeb(response.body)
        : Readable.from(response.body);
    await pipeline(nodeStream, fs.createWriteStream(tempPath, { flags: 'wx' }));
  } else {
    const ab = await response.arrayBuffer();
    const buffer = Buffer.from(ab);
    if (buffer.length === 0) throw new Error('媒体响应内容为空');
    await fsp.writeFile(tempPath, buffer, { flag: 'wx' });
  }
  const stat = await fsp.stat(tempPath);
  if (!stat.isFile() || stat.size <= 0) {
    throw new Error('保存失败：媒体内容为空');
  }
  return stat.size;
}

async function originalFileProof(ref, origin, fetchImpl) {
  const { account, username, anchor, version } = ref;
  if (![account, username, anchor, version].every(value => typeof value === 'string' && value.trim())) {
    throw new Error('文件核对缺少账号或原消息标识');
  }
  const url = new URL('/api/attachments/file-check', origin);
  url.search = new URLSearchParams({ account, username, anchor });
  const response = await fetchImpl(url.href, { redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(30000) });
  if (!response.ok) throw new Error(await readHttpErrorDetail(response) || '无法读取原消息的附件信息');
  const proof = await response.json();
  if (proof.account !== account || proof.username !== username || proof.anchor !== anchor || proof.version !== version) {
    throw new Error('原消息或文件已变化，请重新核对');
  }
  if (typeof proof.local !== 'boolean' || typeof proof.digest !== 'string' || !/^[0-9a-f]{32}$/.test(proof.digest) || (proof.size !== null && (!Number.isSafeInteger(proof.size) || proof.size < 0))) {
    throw new Error('无法核实原件：缺少可信摘要或文件大小无效');
  }
  return proof;
}

async function verifyWrittenFile(tempPath, size, proof, picked) {
  if (proof.size !== null && proof.size !== size) throw new Error('文件大小与原消息不符，已停止保存');
  const md5 = crypto.createHash('md5');
  for await (const chunk of fs.createReadStream(tempPath)) md5.update(chunk);
  if (md5.digest('hex') !== proof.digest) throw new Error('文件摘要与原消息不符，已停止保存');
  if (picked) {
    const after = await fsp.stat(picked.realPath);
    if (['dev', 'ino', 'size', 'mtimeMs', 'ctimeMs'].some(key => picked.stat[key] !== after[key])) {
      throw new Error('核对期间所选文件已变化，已停止保存');
    }
  }
}

async function saveMediaAs({
  event,
  parentWindow,
  options,
  dialog,
  backendOrigin,
  allowedRoots = [],
  fetchImpl = globalThis.fetch,
  authorizeCommit = () => {},
  validateFinalUrl = null,
}) {
  assertAuthorizedWindowSender(event, parentWindow, '另存为');
  const sourceKind = normalizeMediaSource(options);
  const expectedImageVariant = normalizeExpectedImageVariant(options.expectedImageVariant);
  if (expectedImageVariant && sourceKind !== 'sourceUrl') {
    throw new TypeError('expectedImageVariant 仅适用于 URL 流式读取');
  }

  let validatedUrl = '';
  let validatedFile = null;
  let validatedBuffer = null;
  let proof;

  if (sourceKind === 'verifiedFile') {
    authorizeCommit();
    proof = await originalFileProof(options.verifiedFile, backendOrigin, fetchImpl);
    authorizeCommit();
    if (proof.local) {
      const { account, username, anchor } = proof;
      const url = new URL('/api/attachments/content', backendOrigin);
      url.search = new URLSearchParams({ account, username, anchor });
      validatedUrl = url.href;
    } else {
      const picked = await dialog.showOpenDialog(parentWindow, { title: '选择已下载的副本进行核对', properties: ['openFile'] });
      authorizeCommit();
      if (picked.canceled) return { ok: false, canceled: true };
      // Only the trusted native picker grants access outside managed media roots.
      validatedFile = await resolveValidatedSourcePath(picked.filePaths[0]);
    }
  } else if (sourceKind === 'sourceUrl') {
    validatedUrl = resolveValidatedMediaUrl(options.sourceUrl, backendOrigin);
  } else if (sourceKind === 'sourcePath') {
    validatedFile = await resolveValidatedSourcePath(options.sourcePath, allowedRoots);
  } else if (sourceKind === 'bytes') {
    validatedBuffer = extractValidatedBytes(options.bytes, MAX_IPC_PREVIEW_BYTES);
  } else if (sourceKind === 'dataUrl') {
    validatedBuffer = decodeImageDataUrl(options.dataUrl, MAX_IPC_PREVIEW_BYTES);
  }

  const kindKey = String(options.kind || 'media').trim().toLowerCase();
  const kindConfig = MEDIA_KIND_CONFIG[kindKey] || MEDIA_KIND_CONFIG.media;
  const fallbackName = validatedFile
    ? path.basename(validatedFile.realPath)
    : kindConfig.defaultName;
  const defaultFileName = sanitizeDownloadFileName(proof ? proof.name : options.defaultFileName, fallbackName);
  const dialogTitle = String(options.title || kindConfig.title).trim() || kindConfig.title;

  const dialogResult = await dialog.showSaveDialog(parentWindow, {
    title: dialogTitle,
    defaultPath: defaultFileName,
    filters: kindConfig.filters,
  });
  authorizeCommit();

  if (dialogResult?.canceled) {
    return { ok: false, canceled: true };
  }

  const targetPath = String(dialogResult?.filePath || '').trim();
  if (!targetPath || !path.isAbsolute(targetPath)) {
    throw new Error('保存目标路径无效');
  }

  if (validatedFile) {
    const resolvedTarget = path.resolve(targetPath);
    const sameFile = process.platform === 'win32'
      ? resolvedTarget.toLowerCase() === validatedFile.realPath.toLowerCase()
      : resolvedTarget === validatedFile.realPath;
    if (sameFile) {
      if (proof) throw new Error("请选择与核对来源不同的保存位置");
      return { ok: true, canceled: false, path: targetPath, bytes: validatedFile.stat.size };
    }
  }

  const tempPath = path.join(
    path.dirname(targetPath),
    `.xwechat-save-${process.pid}-${crypto.randomBytes(6).toString('hex')}.tmp`
  );

  let writtenBytes = 0;
  try {
    if (validatedFile) {
      await pipeline(
        fs.createReadStream(validatedFile.realPath),
        fs.createWriteStream(tempPath, { flags: 'wx' })
      );
      const outStat = await fsp.stat(tempPath);
      writtenBytes = outStat.size;
    } else if (validatedBuffer) {
      await fsp.writeFile(tempPath, validatedBuffer, { flag: 'wx' });
      writtenBytes = validatedBuffer.length;
    } else {
      const { response, cleanup } = await fetchMediaResponse(validatedUrl, {
        fetchImpl,
        timeoutMs: SAVE_FETCH_TIMEOUT_MS,
        redirect: proof || expectedImageVariant ? 'error' : 'follow',
        cache: expectedImageVariant ? 'no-store' : undefined,
        validateFinalUrl,
      });
      try {
        assertExpectedImageVariant(response, expectedImageVariant);
        writtenBytes = await writeResponseToFile(response, tempPath);
      } finally {
        cleanup();
      }
    }

    if (proof) {
      // Verify the staged bytes, never reopen the candidate to produce the final file.
      await verifyWrittenFile(tempPath, writtenBytes, proof, validatedFile);
      await originalFileProof(options.verifiedFile, backendOrigin, fetchImpl);
    }
    authorizeCommit();
    await fsp.rename(tempPath, targetPath);
    return {
      ok: true,
      canceled: false,
      path: targetPath,
      bytes: writtenBytes,
      ...(proof ? { verified: true } : {}),
    };
  } catch (error) {
    try {
      await fsp.unlink(tempPath);
    } catch (cleanupError) {
      if (cleanupError?.code !== 'ENOENT') {
        throw new AggregateError(
          [error, cleanupError],
          `另存为失败且临时文件清理失败：${error?.message || error}；${cleanupError?.message || cleanupError}`
        );
      }
    }
    throw error;
  }
}

module.exports = {
  MAX_CLIPBOARD_IMAGE_BYTES,
  MAX_IPC_PREVIEW_BYTES,
  MEDIA_KIND_CONFIG,
  sanitizeDownloadFileName,
  resolveValidatedMediaUrl,
  decodeImageDataUrl,
  copyImageToClipboard,
  saveMediaAs,
};
