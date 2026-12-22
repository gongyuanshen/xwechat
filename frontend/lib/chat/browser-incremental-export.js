export const CHAT_EXPORT_BASELINE_FILE = '.wechat-chat-export.json'
// A native picker can report either cancellation or refused access as AbortError.
export const NO_BROWSER_EXPORT_DIRECTORY = '未取得可用目录：选择已取消，或浏览器未授予访问权限。'
const PENDING_PREFIX = '.wechat-chat-export-pending-'
const OLD_PENDING_FILE = '.wechat-chat-export-pending.json'
const LOCK_NAME = 'xwechat-chat-export-browser-commit'
const HASH = /^[a-f0-9]{64}$/

export const supportsBackgroundFolderExport = () =>
  typeof window !== 'undefined' && !window.wechatDesktop?.chooseDirectory &&
  typeof window.showDirectoryPicker === 'function' && !!navigator.locks && !!globalThis.crypto?.subtle

export const sha256Bytes = async bytes => Array.from(
  new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256', bytes)),
  value => value.toString(16).padStart(2, '0'),
).join('')

export const withBrowserIncrementalLock = (operation, signal) => {
  if (!globalThis.navigator?.locks) {
    throw new Error('当前浏览器不支持安全地写入增量目录，请使用新版 Chromium 浏览器。')
  }
  return navigator.locks.request(LOCK_NAME, signal ? { signal } : {}, operation)
}

const readOptionalFile = async (root, name) => {
  try {
    return await (await root.getFileHandle(name)).getFile()
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error
    return null
  }
}

const pendingMarkers = async root => {
  const markers = []
  for await (const [name, handle] of root.entries()) {
    const lower = name.toLowerCase()
    if (lower === OLD_PENDING_FILE || lower.startsWith(PENDING_PREFIX)) markers.push({ name, handle })
  }
  return markers
}

export const assertNoPendingBrowserIncrement = async (root) => {
  if ((await pendingMarkers(root)).length) {
    throw new Error('目录还有未保存完的任务。请在原任务中继续保存；若任务已不存在，请选择新目录。')
  }
}

export const browserDirectoryHasEntries = async (root) => {
  for await (const _entry of root.values()) return true
  return false
}

export const resolveBrowserDirectory = async (root, parts, { create = true } = {}) => {
  let current = root
  for (const part of parts) current = await current.getDirectoryHandle(part, { create })
  return current
}

export const normalizeManagedPath = (value) => {
  const parts = String(value || '').replace(/\\/g, '/').split('/').filter(part => part && part !== '.')
  if (!parts.length || parts.includes('..')) return ''
  return parts.join('/')
}

export const writeResponseToBrowserFile = async (root, relative, response, { signal, onBytes } = {}) => {
  const path = normalizeManagedPath(relative)
  if (!path) throw new Error('增量文件路径无效。')
  const parts = path.split('/')
  signal?.throwIfAborted()
  const parent = await resolveBrowserDirectory(root, parts.slice(0, -1))
  signal?.throwIfAborted()
  const handle = await parent.getFileHandle(parts.at(-1), { create: true })
  const writable = await handle.createWritable()
  try {
    signal?.throwIfAborted()
    const write = async bytes => {
      signal?.throwIfAborted()
      await writable.write(bytes)
      signal?.throwIfAborted()
      onBytes?.(bytes.byteLength)
    }
    if (response.body) {
      const reader = response.body.getReader()
      try {
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          await write(value)
        }
      } finally {
        reader.releaseLock()
      }
    } else {
      await write(await response.arrayBuffer())
    }
    signal?.throwIfAborted()
    await writable.close()
  } catch (error) {
    try { await writable.abort() } catch { /* The stream may already be closed. */ }
    throw error
  }
}

const removeBrowserManagedFile = async (root, relativePath, signal) => {
  const path = normalizeManagedPath(relativePath)
  if (!path) throw new Error('增量文件路径无效。')
  const parts = path.split('/')
  try {
    const parent = await resolveBrowserDirectory(root, parts.slice(0, -1), { create: false })
    await parent.getFileHandle(parts.at(-1))
    signal?.throwIfAborted()
    await parent.removeEntry(parts.at(-1))
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error
  }
}

const DIRECTORY_LAYOUTS = new Set(['by-type', 'root-by-conversation', 'by-conversation'])

const managedOutput = (path, layout) => typeof path === 'string' && normalizeManagedPath(path) === path &&
  !/[<>:"|?*\x00-\x1f\x7f]/.test(path) && !path.split('/').some(part => /[. ]$/.test(part) ||
    /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)/i.test(part)) && (
    /^(?:assets|avatars|media|conversations|fonts|wxemoji)\/.+$/.test(path) ||
    (layout === 'by-type' && /^(?:texts\/[^/]+_[0-9a-f]{10}\.(?:html|json|txt|xlsx)|(?:images|emojis|videos|video_thumbs|files|voices|remote|misc)\/[^/]+)$/.test(path)) ||
    (layout === 'root-by-conversation' && /^chat-[^/]+_[0-9a-f]{10}\.(?:html|json|txt|xlsx)$/.test(path)) ||
    ['index.html', 'index.xlsx', 'manifest.json', 'report.json'].includes(path)
  )

const validEntry = entry => typeof entry?.fileId === 'string' && entry.fileId &&
  Number.isSafeInteger(entry.size) && entry.size >= 0 && HASH.test(entry.sha256)

const validateManifest = (manifest) => {
  if (!manifest || typeof manifest !== 'object') throw new Error('后台增量文件清单无效。')
  const { folderName, files, stale, state, previousBaselineSha256, resultBaselineSha256, directoryLayout } = manifest
  if (typeof folderName !== 'string' || !folderName || folderName === '..' || folderName === '.' ||
    /[\/\\:\0]/.test(folderName) ||
    !(previousBaselineSha256 === null || HASH.test(previousBaselineSha256)) || !HASH.test(resultBaselineSha256) ||
    (Object.hasOwn(manifest, 'directoryLayout') && !DIRECTORY_LAYOUTS.has(directoryLayout)) ||
    !Array.isArray(files) || !files.every(entry => validEntry(entry) && managedOutput(entry.path, directoryLayout)) ||
    !Array.isArray(stale) || !stale.every(path => managedOutput(path, directoryLayout)) ||
    !validEntry(state) || state.path !== CHAT_EXPORT_BASELINE_FILE || typeof state.unchanged !== 'boolean' ||
    (state.unchanged ? previousBaselineSha256 !== resultBaselineSha256 : state.sha256 !== resultBaselineSha256)) {
    throw new Error('后台增量文件清单无效。')
  }
  const paths = [...files.map(entry => entry.path), ...stale]
  if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length) {
    throw new Error('后台增量清单包含冲突的文件路径。')
  }
}

const queuedRootState = async (root) => {
  const baseline = await readOptionalFile(root, CHAT_EXPORT_BASELINE_FILE)
  return {
    baseline,
    digest: baseline ? await sha256Bytes(await baseline.arrayBuffer()) : null,
    markers: await pendingMarkers(root),
  }
}

const findQueuedRoot = async (selected, manifest, signal, confirmOnly) => {
  const { folderName, previousBaselineSha256, resultBaselineSha256 } = manifest
  const direct = await queuedRootState(selected)
  if (selected.name === folderName || direct.markers.length ||
    (direct.digest !== null && [previousBaselineSha256, resultBaselineSha256].includes(direct.digest))) {
    return { root: selected, ...direct }
  }
  let root
  try {
    root = await selected.getDirectoryHandle(folderName)
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error
    if (confirmOnly || previousBaselineSha256 !== null) throw new Error('未找到原来的增量目录。请选择原目录或其上一级目录。')
    signal.throwIfAborted()
    root = await selected.getDirectoryHandle(folderName, { create: true })
  }
  return { root, ...await queuedRootState(root) }
}

const readManagedFile = async (root, path) => {
  const parts = path.split('/')
  try {
    const parent = await resolveBrowserDirectory(root, parts.slice(0, -1), { create: false })
    return await readOptionalFile(parent, parts.at(-1))
  } catch (error) {
    if (error?.name !== 'NotFoundError') throw error
    return null
  }
}

const hasAppliedFolderDelta = async (root, files, stale, signal) => {
  for (const entry of files) {
    signal.throwIfAborted()
    const saved = await readManagedFile(root, entry.path)
    if (!saved || saved.size !== entry.size || await sha256Bytes(await saved.arrayBuffer()) !== entry.sha256) return false
  }
  for (const path of stale) {
    signal.throwIfAborted()
    if (await readManagedFile(root, path)) return false
  }
  return true
}

const baselineFiles = (json, layout) => {
  const parsed = JSON.parse(json)
  const files = parsed?.files
  if (!files || typeof files !== 'object' || Array.isArray(files)) throw new Error('增量基线的文件记录无效。')
  if (parsed.config?.directoryLayout !== layout) throw new Error('增量基线的目录布局与任务不一致。')
  return files
}

const verifyUnchangedFiles = async (root, json, changed, signal, layout) => {
  const files = baselineFiles(json, layout)
  const touched = new Set(changed.map(entry => entry.path))
  for (const [path, entry] of Object.entries(files)) {
    if (!managedOutput(path, layout)) throw new Error('增量基线的文件路径无效。')
    if (touched.has(path)) continue
    signal.throwIfAborted()
    if (!Number.isSafeInteger(entry?.size) || entry.size < 0) {
      throw new Error('增量基线的文件记录无效。')
    }
    const file = await readManagedFile(root, path)
    if (!file || file.size !== entry.size) {
      throw new Error('有未重写的受管理文件缺失或大小已变更。请在原目录重新发起增量导出以修复。')
    }
  }
}

export const applyBrowserIncrement = async ({ manifest, exportId, selected, signal, readFile, confirm, onBytes, confirmOnly = false }) => {
  if (!/^[a-zA-Z0-9_-]{1,64}$/.test(exportId)) throw new Error('后台导出任务编号无效。')
  const markerName = PENDING_PREFIX + exportId
  validateManifest(manifest)

  await withBrowserIncrementalLock(async () => {
    signal.throwIfAborted()
    const { root, baseline, digest, markers } = await findQueuedRoot(selected, manifest, signal, confirmOnly)
    const { previousBaselineSha256, resultBaselineSha256, files, stale, state, directoryLayout } = manifest
    if (markers.some(({ name, handle }) => name !== markerName || handle.kind !== 'directory')) {
      throw new Error('此目录还有另一个未保存完的任务或未知标记，未覆盖现有文件。')
    }
    if (confirmOnly && markers.length) {
      throw new Error('此目录仍有未完成的写入标记，未重新确认或改写文件。')
    }
    let marker = markers[0]?.handle
    const intents = new Set()
    const knownIntents = new Set(files.map((_, index) => 'new-' + index))
    if (previousBaselineSha256 === null) knownIntents.add('state')
    if (marker) {
      for await (const [name, handle] of marker.entries()) {
        if (!knownIntents.has(name) || handle.kind !== 'directory' || await browserDirectoryHasEntries(handle)) {
          throw new Error('未完成任务标记包含未知内容，未覆盖现有文件。')
        }
        intents.add(name)
      }
    }
    const initialStatePlaceholder = previousBaselineSha256 === null && baseline?.size === 0 && intents.has('state')
    const recordIntent = async (name) => {
      if (intents.has(name)) return
      signal.throwIfAborted()
      await marker.getDirectoryHandle(name, { create: true })
      intents.add(name)
    }
    // A lost commit acknowledgement is recoverable without replaying an old delta.
    const alreadyApplied = digest === resultBaselineSha256 && await hasAppliedFolderDelta(root, files, stale, signal)
    if (!alreadyApplied) {
      if (confirmOnly) throw new Error('原目录的基线或已写入文件已变更，未重新确认或改写文件。')
      if (digest !== previousBaselineSha256 && !initialStatePlaceholder) {
        throw new Error(digest === resultBaselineSha256
          ? '已写入的增量文件不完整，未确认保存。'
          : '此目录的基线已变更或不属于本任务。未覆盖现有文件。')
      }
      if (!marker && digest === null && await browserDirectoryHasEntries(root)) {
        throw new Error('没有基线的增量目录必须为空。未覆盖现有文件。')
      }
      const ownedFiles = baseline && !initialStatePlaceholder ? baselineFiles(await baseline.text(), directoryLayout) : {}
      if (!stale.every(path => Object.hasOwn(ownedFiles, path))) {
        throw new Error('增量清单要求删除旧基线未记录的文件，未覆盖现有文件。')
      }
      const completed = new Set()
      for (const [index, entry] of files.entries()) {
        signal.throwIfAborted()
        const existing = await readManagedFile(root, entry.path)
        if (marker && existing && (intents.has('new-' + index) || Object.hasOwn(ownedFiles, entry.path)) &&
            existing.size === entry.size && await sha256Bytes(await existing.arrayBuffer()) === entry.sha256) {
          completed.add(entry.fileId)
          continue
        }
        if (existing && !Object.hasOwn(ownedFiles, entry.path) &&
          (!intents.has('new-' + index) || (existing.size !== 0 &&
            (existing.size !== entry.size || await sha256Bytes(await existing.arrayBuffer()) !== entry.sha256)))) {
          throw new Error('增量文件与目录内未受管理的现有文件冲突，未覆盖现有文件。')
        }
      }
      for (const path of stale) {
        signal.throwIfAborted()
        await readManagedFile(root, path)
      }
      const stateBytes = await readFile(state.fileId)
      if (stateBytes.byteLength !== state.size || await sha256Bytes(stateBytes) !== resultBaselineSha256) {
        throw new Error('后台增量基线校验失败。未覆盖现有文件。')
      }
      await verifyUnchangedFiles(root, new TextDecoder('utf-8', { fatal: true }).decode(stateBytes), files, signal, directoryLayout)
      if (!marker) {
        signal.throwIfAborted()
        marker = await root.getDirectoryHandle(markerName, { create: true })
      }
      for (const [index, entry] of files.entries()) {
        if (completed.has(entry.fileId)) continue
        const bytes = await readFile(entry.fileId)
        // shortcut: Web Crypto buffers one changed file at a time; revisit if single attachments exceed browser memory.
        if (entry.size !== bytes.byteLength || entry.sha256 !== await sha256Bytes(bytes)) {
          throw new Error('收到的增量文件校验失败，未完成保存。')
        }
        if (!Object.hasOwn(ownedFiles, entry.path)) await recordIntent('new-' + index)
        try {
          await writeResponseToBrowserFile(root, entry.path, new Response(bytes), { signal, onBytes })
        } catch (error) {
          signal.throwIfAborted()
          throw Object.assign(new Error(error.message, { cause: error }), {
            browserWrite: { fileId: entry.fileId, code: error.code || error.name, message: error.message }
          })
        }
      }
      if (completed.size && !(await hasAppliedFolderDelta(root, files, [], signal))) {
        throw new Error('重试期间已写文件发生变化，未提交基线。')
      }
      for (const path of stale) await removeBrowserManagedFile(root, path, signal)
      if (previousBaselineSha256 === null) await recordIntent('state')
      await writeResponseToBrowserFile(root, CHAT_EXPORT_BASELINE_FILE, new Response(stateBytes), { signal, onBytes })
    } else {
      await verifyUnchangedFiles(root, await baseline.text(), files, signal, directoryLayout)
    }
    const saved = await readOptionalFile(root, CHAT_EXPORT_BASELINE_FILE)
    if (!saved || await sha256Bytes(await saved.arrayBuffer()) !== resultBaselineSha256) {
      throw new Error('写入后无法确认增量基线，未确认保存。')
    }
    if (marker) {
      for (const name of intents) {
        signal.throwIfAborted()
        await marker.getDirectoryHandle(name)
        await marker.removeEntry(name)
      }
      signal.throwIfAborted()
      await root.getDirectoryHandle(markerName)
      await root.removeEntry(markerName)
    }
    signal.throwIfAborted()
    await confirm(resultBaselineSha256)
  }, signal)
}

export const verifyBrowserExportReceipt = async response => {
  if ((await response.json())?.status !== 'success') throw new Error('返回的保存回执无效')
}

export const saveQueuedBrowserIncrement = async ({ apiBase, account, exportId, selected, signal }) => {
  const base = apiBase + '/chat/exports/' + encodeURIComponent(exportId)
  const query = '?' + new URLSearchParams({ account })
  const load = async (path, options) => {
    const response = await fetch(base + path + query, { ...options, signal })
    if (!response.ok) throw new Error('后台增量保存请求失败（' + response.status + '）。请刷新任务，确认状态后重试。')
    return response
  }
  const { manifest } = await (await load('/files')).json()
  await applyBrowserIncrement({
    manifest, exportId, selected, signal,
    readFile: async id => (await load('/files/' + encodeURIComponent(id))).arrayBuffer(),
    confirm: async stateSha256 => {
      try {
        const response = await load('/commit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ state_sha256: stateSha256 }),
        })
        await verifyBrowserExportReceipt(response)
      } catch (error) {
        signal.throwIfAborted()
        throw new Error(`目录已核对，但保存确认未完成（${error.message}）。请先刷新任务核对状态。`, { cause: error })
      }
    },
  })
}
