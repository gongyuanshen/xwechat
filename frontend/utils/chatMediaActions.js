import { canSaveLibraryMessage } from '~/composables/chat/savedSearchCriteria'
import { MEDIA_HASH_CHUNK_SIZE, verifyFileBlobChunks } from '~/utils/chatMediaHash.worker'

const variants = { original: '原图', standard: '普通图', thumbnail: '缩略图', unknown: '画质未知' }
export const MAX_IPC_PREVIEW_BYTES = 8 * 1024 * 1024

export const imageQuality = variant => {
  if (!Object.hasOwn(variants, variant)) throw new Error('图片版本或格式无效')
  return variants[variant]
}

const canStreamPreviewFromBackend = (preview, blob) => (
  !!preview
  && typeof preview.apiUrl === 'string'
  && preview.apiUrl.startsWith('/api/')
  && typeof preview.variant === 'string'
  && Object.hasOwn(variants, preview.variant)
  && Number(blob?.size || 0) > MAX_IPC_PREVIEW_BYTES
)

const buildDesktopBlobPayload = async (url, preview, extraFields = {}) => {
  const blob = preview ? preview.blob : await fetchVerifiedBlob(url)
  preview?.signal.throwIfAborted()
  if (canStreamPreviewFromBackend(preview, blob)) {
    return {
      sourceUrl: preview.apiUrl,
      expectedImageVariant: preview.variant,
      ...extraFields,
      imageScope: { account: preview.account, username: preview.username },
    }
  }
  if (Number(blob?.size || 0) > MAX_IPC_PREVIEW_BYTES) {
    throw new Error(`内存预览图片超过跨进程传输上限（最大 ${Math.round(MAX_IPC_PREVIEW_BYTES / (1024 * 1024))} MB），请改用本机 /api/ 流式通道`)
  }
  const payload = { bytes: await blob.arrayBuffer(), ...extraFields }
  if (preview) {
    preview.signal.throwIfAborted()
    payload.imageScope = { account: preview.account, username: preview.username }
  }
  return payload
}

const cleanStr = (value) => String(value ?? '').trim()

const safeFileIdSegment = (message) => {
  const candidate = cleanStr(
    message?.serverIdStr
    || message?.serverId
    || message?.imageMd5
    || message?.videoMd5
    || message?.emojiMd5
    || message?.fileMd5
    || message?.localId
    || 'media'
  )
  return candidate.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 48) || 'media'
}

export const inferExtensionFromUrl = (url, fallbackExt = '') => {
  const text = cleanStr(url)
  if (!text) return fallbackExt
  try {
    const parsed = new URL(text, 'http://xwechat.local')
    const pathname = parsed.pathname || ''
    const match = pathname.match(/\.([a-zA-Z0-9]{2,5})$/)
    if (match) return match[1].toLowerCase()
  } catch {
    return fallbackExt
  }
  return fallbackExt
}

export const resolveMessageImageSource = (message, kind = '') => {
  if (!message || typeof message !== 'object') return ''
  const effectiveKind = cleanStr(kind || message.renderType).toLowerCase()
  if (effectiveKind === 'image' || message.renderType === 'image') {
    return cleanStr(message.imageUrl || message.quoteImageUrl)
  }
  if (effectiveKind === 'emoji' || message.renderType === 'emoji') {
    return cleanStr(message.emojiUrl || message.emojiLocalUrl || message.emojiRemoteUrl)
  }
  return ''
}

export const resolveMessageSaveTarget = (
  message,
  {
    kind = '',
    account = '',
    conversationUsername = '',
    apiBase = '/api',
  } = {}
) => {
  if (!message || typeof message !== 'object') return null
  const effectiveKind = cleanStr(kind || message.renderType).toLowerCase()
  const idSeg = safeFileIdSegment(message)

  if (effectiveKind === 'image' || message.renderType === 'image') {
    const url = cleanStr(message.imageUrl || message.quoteImageUrl)
    if (!url) return null
    const ext = inferExtensionFromUrl(url, 'png')
    return {
      kind: 'image',
      sourceUrl: url,
      defaultFileName: `wechat_image_${idSeg}.${ext}`,
    }
  }

  if (effectiveKind === 'emoji' || message.renderType === 'emoji') {
    const url = cleanStr(message.emojiUrl || message.emojiLocalUrl || message.emojiRemoteUrl)
    if (!url) return null
    const ext = inferExtensionFromUrl(url, 'gif')
    return {
      kind: 'emoji',
      sourceUrl: url,
      defaultFileName: `wechat_emoji_${idSeg}.${ext}`,
    }
  }

  if (effectiveKind === 'video' || effectiveKind === 'video_thumb' || message.renderType === 'video') {
    const isThumbOnly = effectiveKind === 'video_thumb'
    const url = cleanStr(isThumbOnly ? message.videoThumbUrl : message.videoUrl)
    if (!url) return null
    const ext = inferExtensionFromUrl(url, isThumbOnly ? 'jpg' : 'mp4')
    return {
      kind: isThumbOnly ? 'image' : 'video',
      sourceUrl: url,
      defaultFileName: `wechat_${isThumbOnly ? 'video_thumb' : 'video'}_${idSeg}.${ext}`,
    }
  }

  if (effectiveKind === 'file' || message.renderType === 'file') {
    const explicitUrl = cleanStr(message.fileUrl)
    const fileName = cleanStr(message.title) || `wechat_file_${idSeg}`
    if (explicitUrl) {
      return {
        kind: 'file',
        sourceUrl: explicitUrl,
        defaultFileName: fileName,
      }
    }
    const acc = cleanStr(account)
    const conv = cleanStr(conversationUsername)
    const anchor = cleanStr(message.id)
    if (acc && conv && anchor && canSaveLibraryMessage(message)) {
      const base = cleanStr(apiBase || '/api').replace(/\/$/, '')
      const query = new URLSearchParams({
        account: acc,
        username: conv,
        anchor,
        download: 'true',
      })
      return {
        kind: 'file',
        sourceUrl: `${base}/attachments/content?${query.toString()}`,
        defaultFileName: fileName,
      }
    }
    return null
  }

  return null
}

const readFetchErrorDetail = async (response) => {
  try {
    const contentType = String(response.headers?.get?.('content-type') || '').toLowerCase()
    if (contentType.includes('application/json')) {
      const body = await response.json()
      const detail = body?.detail
      if (typeof detail === 'string' && detail.trim()) return detail.trim()
      if (detail && typeof detail === 'object' && typeof detail.message === 'string' && detail.message.trim()) {
        return detail.message.trim()
      }
      if (typeof body?.message === 'string' && body.message.trim()) return body.message.trim()
    } else {
      const text = cleanStr(await response.text())
      if (text) return text.slice(0, 200)
    }
  } catch (err) {
    return cleanStr(err?.message)
  }
  return ''
}

const fetchVerifiedBlob = async (sourceUrl) => readMediaBlob(await fetch(sourceUrl, { method: 'GET' }))

export const readMediaBlob = async (response) => {
  if (!response.ok) {
    const detail = await readFetchErrorDetail(response)
    throw new Error(detail ? `读取媒体失败（HTTP ${response.status}）：${detail}` : `读取媒体失败（HTTP ${response.status}）`)
  }
  const blob = await response.blob()
  if (!blob || blob.size <= 0) {
    throw new Error('读取到的媒体内容为空')
  }
  return blob
}

const convertBlobToPngIfPossible = async (blob) => {
  if (String(blob?.type || '').toLowerCase() === 'image/png') return blob
  if (typeof document === 'undefined' || typeof createImageBitmap !== 'function') return blob
  const bitmap = await createImageBitmap(blob)
  try {
    const canvas = document.createElement('canvas')
    canvas.width = bitmap.width
    canvas.height = bitmap.height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('浏览器不支持 Canvas 图像转换')
    ctx.drawImage(bitmap, 0, 0)
    const pngBlob = await new Promise((resolve, reject) => {
      canvas.toBlob((result) => {
        if (result) resolve(result)
        else reject(new Error('图片转换为 PNG 失败'))
      }, 'image/png')
    })
    return pngBlob
  } finally {
    bitmap.close?.()
  }
}

export const copyImageFromSource = async (sourceUrl, { preview } = {}) => {
  preview?.signal.throwIfAborted()
  if (preview && sourceUrl !== preview.url) throw new Error('预览已变化，请重新选择图片')
  const url = cleanStr(sourceUrl)
  if (!url) {
    throw new Error('图片地址为空，无法复制')
  }

  const desktop = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (desktop && typeof desktop.copyImageToClipboard === 'function') {
    let payload
    if (/^blob:/i.test(url)) {
      payload = await buildDesktopBlobPayload(url, preview)
    } else if (/^data:image\//i.test(url)) {
      payload = { dataUrl: url }
    } else {
      payload = { sourceUrl: url }
    }
    const receipt = await desktop.copyImageToClipboard(payload)
    if (receipt?.ok !== true) {
      throw new Error(receipt?.error || '桌面端未确认图片已写入剪贴板')
    }
    return receipt
  }

  if (
    typeof navigator === 'undefined'
    || typeof navigator.clipboard?.write !== 'function'
    || typeof ClipboardItem !== 'function'
  ) {
    throw new Error('当前浏览器环境不支持复制图片到剪贴板，请在桌面端使用或点击“另存为”')
  }

  const blob = preview ? preview.blob : await fetchVerifiedBlob(url)
  const pngBlob = await convertBlobToPngIfPossible(blob)
  const mime = cleanStr(pngBlob.type) || 'image/png'
  await navigator.clipboard.write([new ClipboardItem({ [mime]: pngBlob })])
  return { ok: true, bytes: pngBlob.size }
}

let nextVerifyWorkerRequestId = 1

function createAbortError(signal) {
  if (signal?.reason instanceof Error) return signal.reason
  if (typeof DOMException === 'function') {
    return new DOMException('文件核对已取消', 'AbortError')
  }
  const error = new Error('文件核对已取消')
  error.name = 'AbortError'
  return error
}

function verifyBlobInWorker(candidate, proof, signal, options = {}) {
  signal?.throwIfAborted?.()
  let worker
  try {
    worker = typeof options.createWorker === 'function'
      ? options.createWorker()
      : new Worker(new URL('./chatMediaHash.worker.js', import.meta.url), { type: 'module' })
  } catch (err) {
    throw new Error(`无法启动文件校验后台线程：${err?.message || 'Worker 初始化失败'}`)
  }

  const requestId = nextVerifyWorkerRequestId++
  return new Promise((resolve, reject) => {
    let settled = false
    const finish = (fn, value) => {
      if (settled) return
      settled = true
      if (signal && typeof signal.removeEventListener === 'function') {
        signal.removeEventListener('abort', onAbort)
      }
      worker.onmessage = null
      worker.onerror = null
      worker.onmessageerror = null
      try {
        worker.terminate?.()
      } catch {
        // Worker already terminated.
      }
      fn(value)
    }

    const onAbort = () => finish(reject, createAbortError(signal))
    if (signal?.aborted) {
      onAbort()
      return
    }
    if (signal && typeof signal.addEventListener === 'function') {
      signal.addEventListener('abort', onAbort, { once: true })
    }

    worker.onmessage = (event) => {
      const data = event?.data
      if (data?.id !== requestId) return
      if (data?.ok === true && data.blob && typeof data.blob.arrayBuffer === 'function') {
        finish(resolve, data.blob)
        return
      }
      const err = new Error(data?.error || '文件校验后台线程返回无效结果，已停止保存')
      if (data?.name) err.name = data.name
      finish(reject, err)
    }

    worker.onerror = (event) => {
      const detail = cleanStr(event?.message || event?.error?.message)
      finish(reject, new Error(detail ? `文件校验后台线程异常：${detail}` : '文件校验后台线程异常，已停止保存'))
    }

    worker.onmessageerror = () => {
      finish(reject, new Error('文件校验后台线程消息解析失败，已停止保存'))
    }

    try {
      worker.postMessage({
        id: requestId,
        candidate,
        proof: { digest: proof.digest, size: proof.size },
        chunkSize: options.chunkSize || MEDIA_HASH_CHUNK_SIZE,
      })
    } catch (err) {
      finish(reject, new Error(`文件校验后台线程通信失败：${err?.message || '发送任务失败'}`))
    }
  })
}

// MD5 here is the checksum recorded in the file message, not a signature.
export async function verifiedDownloadBlob(candidate, proof, signal, options = {}) {
  signal?.throwIfAborted?.()
  if (!proof || !/^[0-9a-f]{32}$/.test(String(proof.digest || ''))) {
    throw new Error('缺少可信摘要，无法核实原件')
  }
  if (!candidate || typeof candidate.size !== 'number' || typeof candidate.slice !== 'function') {
    throw new Error('待核对的文件内容无效，已停止保存')
  }
  if (proof.size !== null && proof.size !== undefined && candidate.size !== proof.size) {
    throw new Error('文件大小与原消息不符，已停止保存')
  }

  const useWorker = typeof options.createWorker === 'function' || typeof Worker === 'function'
  if (useWorker) {
    return await verifyBlobInWorker(candidate, proof, signal, options)
  }
  // Explicitly handle runtimes without Web Worker (e.g. Node/Vitest) with the
  // exact same chunked MD5 and byte-snapshot verification—never skip checks.
  return await verifyFileBlobChunks(candidate, proof, signal, {
    chunkSize: options.chunkSize || MEDIA_HASH_CHUNK_SIZE,
  })
}

export const saveMediaFromSource = async ({ sourceUrl, kind = 'media', defaultFileName = '', preview }) => {
  preview?.signal.throwIfAborted()
  if (preview && (sourceUrl !== preview.url || kind !== 'image')) throw new Error('预览已变化，请重新选择图片')
  const url = cleanStr(sourceUrl)
  if (!url) {
    throw new Error('媒体地址为空，无法另存为')
  }

  const desktop = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (desktop && typeof desktop.saveMediaAs === 'function') {
    let payload
    if (/^blob:/i.test(url)) {
      payload = await buildDesktopBlobPayload(url, preview, { kind, defaultFileName })
    } else if (/^data:image\//i.test(url)) {
      payload = { dataUrl: url, kind, defaultFileName }
    } else {
      payload = { sourceUrl: url, kind, defaultFileName }
    }
    const receipt = await desktop.saveMediaAs(payload)
    if (receipt?.canceled) {
      return { ok: false, canceled: true }
    }
    if (receipt?.ok !== true) {
      throw new Error(receipt?.error || '另存为失败：桌面端未返回成功结果')
    }
    return receipt
  }

  if (typeof document === 'undefined' || typeof URL?.createObjectURL !== 'function') {
    throw new Error('当前环境不支持保存文件')
  }

  const blob = preview ? preview.blob : await fetchVerifiedBlob(url)
  const objectUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = cleanStr(defaultFileName) || 'wechat_media'
    link.rel = 'noopener'
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
  return { ok: true, canceled: false, browserDownload: true, bytes: blob.size }
}
