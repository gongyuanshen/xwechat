import { getChatHistoryPreviewLines } from '~/lib/chat/formatters'
import { parseChatHistoryRecord } from '~/lib/chat/chat-history'

export const MAX_NESTED_CHAT_HISTORY_DEPTH = 12
export const PROVENANCE_DECLARATION = '合并转发子记录（不含顶层消息锚点）'
export const PROVENANCE_BOUNDARY_NOTE =
  '仅导出当前合并转发浮窗内可见的子记录文本，不包含也不伪造原会话顶层消息锚点、数据库位置或服务端消息 ID。'
export const PRIVACY_REDACTED_URL = '[隐私模式下已脱敏链接]'

const ALLOWED_RENDER_TYPES = new Set([
  'text',
  'chatHistory',
  'link',
  'image',
  'video',
  'voice',
  'emoji',
  'quote'
])

export const maskPrivacyName = (value) => {
  const text = String(value ?? '').trim()
  if (!text) return '***'
  return '*'.repeat(Math.max(3, Math.min([...text].length, 6)))
}

export const maskPrivacyText = (value) => {
  const text = String(value ?? '')
  if (!text) return ''
  return text.replace(/[^\s]/gu, '*')
}

export const getRecordSenderName = (record) => {
  if (!record || typeof record !== 'object') return ''
  return String(record.senderDisplayName || record.sourcename || '').trim()
}

export const getRecordTimeText = (record) => {
  if (!record || typeof record !== 'object') return ''
  return String(record.fullTime || record.sourcetime || '').trim()
}

export const normalizeRecordRenderType = (record) => {
  const raw = String(record?.renderType || 'text').trim()
  return ALLOWED_RENDER_TYPES.has(raw) ? raw : 'text'
}

const parseRecordItemXmlFallback = (xml) => {
  if (typeof DOMParser === 'undefined') return []
  const normalized = String(xml || '')
    .trim()
    .replace(/&#x20;/g, ' ')
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '')
    .replace(/&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[\da-fA-F]+;)/g, '&amp;')
  if (!normalized) return []
  let doc
  try {
    doc = new DOMParser().parseFromString(normalized, 'text/xml')
  } catch {
    return []
  }
  const parserErrors = doc.getElementsByTagName('parsererror')
  if (parserErrors && parserErrors.length) return []

  const sameTag = (el, tag) => String(el?.tagName || '').toLowerCase() === tag
  const getText = (node, tag) => {
    const els = Array.from(node?.getElementsByTagName?.(tag) || [])
    const direct = els.find((el) => el && el.parentNode === node)
    return String((direct || els[0])?.textContent || '').trim()
  }
  const getNestedXml = (node) => {
    for (const tag of ['recordxml', 'recorditem']) {
      const els = Array.from(node?.getElementsByTagName?.(tag) || [])
      const direct = els.find((el) => el && el.parentNode === node)
      const target = direct || els[0]
      if (!target) continue
      const raw = String(target.textContent || '').trim()
      if (raw.startsWith('<') && raw.endsWith('>')) return raw
      if (typeof XMLSerializer !== 'undefined') {
        try {
          return new XMLSerializer().serializeToString(target)
        } catch {}
      }
    }
    return ''
  }

  const root = doc?.documentElement
  const datalist = Array.from(doc.getElementsByTagName('datalist') || [])[0] || null
  const itemNodes = datalist
    ? Array.from(datalist.children || []).filter((el) => sameTag(el, 'dataitem'))
    : Array.from(root?.children || []).filter((el) => sameTag(el, 'dataitem'))

  return itemNodes.map((node, idx) => {
    const datatype = String(node.getAttribute('datatype') || getText(node, 'datatype') || '').trim()
    const dataid = String(node.getAttribute('dataid') || getText(node, 'dataid') || '').trim() || String(idx)
    const sourcename = getText(node, 'sourcename')
    const sourcetime = getText(node, 'sourcetime')
    const datatitle = getText(node, 'datatitle')
    const datadesc = getText(node, 'datadesc')
    const link = getText(node, 'link') || getText(node, 'dataurl') || getText(node, 'url')
    const duration = getText(node, 'duration')
    let renderType = 'text'
    if (datatype === '17') renderType = 'chatHistory'
    else if (datatype === '5' || link) renderType = 'link'
    else if (datatype === '4') renderType = 'video'
    else if (datatype === '3') renderType = 'voice'
    else if (datatype === '47' || datatype === '37') renderType = 'emoji'
    else if (datatype === '2') renderType = 'image'

    let content = datatitle || datadesc
    if (!content) {
      if (renderType === 'video') content = '[视频]'
      else if (renderType === 'image') content = '[图片]'
      else if (renderType === 'voice') content = '[语音]'
      else if (renderType === 'emoji') content = '[表情]'
      else content = '[消息]'
    }
    return {
      id: dataid,
      renderType,
      sourcename,
      senderDisplayName: sourcename,
      sourcetime,
      fullTime: sourcetime,
      title: renderType === 'chatHistory' ? (datatitle || content || '聊天记录') : (renderType === 'link' ? (datatitle || content) : ''),
      content: renderType === 'chatHistory' ? datadesc : (renderType === 'link' && datadesc === datatitle ? '' : content),
      url: renderType === 'link' ? link : '',
      duration,
      videoDuration: renderType === 'video' ? duration : '',
      voiceDuration: renderType === 'voice' ? duration : '',
      recordItem: renderType === 'chatHistory' ? getNestedXml(node) : ''
    }
  })
}

export const extractNestedChatHistoryRecords = (record) => {
  if (!record || typeof record !== 'object') return []
  if (Array.isArray(record.children) && record.children.length > 0) return record.children
  if (Array.isArray(record.records) && record.records.length > 0) return record.records
  const xml = String(record.recordItem || '').trim()
  if (!xml) return []
  const parsed = parseChatHistoryRecord(xml)
  if (Array.isArray(parsed?.items) && parsed.items.length > 0) {
    return parsed.items.map((item) => ({
      ...item,
      senderDisplayName: String(item.senderDisplayName || item.sourcename || '').trim(),
      fullTime: String(item.fullTime || item.sourcetime || '').trim()
    }))
  }
  return parseRecordItemXmlFallback(xml)
}

export const buildChatHistoryNodes = (records, depth = 0, parentPath = '', parentDisplayNumber = '') => {
  const list = Array.isArray(records) ? records : []
  const nodes = []
  for (let i = 0; i < list.length; i += 1) {
    const rec = list[i]
    if (!rec || typeof rec !== 'object') continue
    const path = parentPath ? `${parentPath}.${i}` : String(i)
    const displayNumber = parentDisplayNumber ? `${parentDisplayNumber}.${i + 1}` : String(i + 1)
    const renderType = normalizeRecordRenderType(rec)
    const sender = getRecordSenderName(rec)
    const time = getRecordTimeText(rec)
    const title = String(rec.title || '').trim()
    const content = String(rec.content || '').trim()
    const from = String(rec.from || '').trim()
    const url = String(rec.url || '').trim()
    const voiceTranscript = String(rec.voiceTranscript || '').trim()
    const quoteLabel = String(rec.quote?.label || '').trim()
    const previewLines = renderType === 'chatHistory'
      ? (Array.isArray(rec.previewLines) ? rec.previewLines.map((line) => String(line || '').trim()).filter(Boolean) : getChatHistoryPreviewLines(rec))
      : []

    let children = []
    if (renderType === 'chatHistory' && depth < MAX_NESTED_CHAT_HISTORY_DEPTH) {
      const nestedRaw = extractNestedChatHistoryRecords(rec)
      if (nestedRaw.length > 0) {
        children = buildChatHistoryNodes(nestedRaw, depth + 1, path, displayNumber)
      }
    }

    nodes.push({
      record: rec,
      path,
      displayNumber,
      depth,
      sender,
      time,
      renderType,
      title,
      content,
      from,
      url,
      voiceTranscript,
      quoteLabel,
      previewLines,
      children
    })
  }
  return nodes
}

const getNodeSearchableText = (node) => {
  const parts = [node.sender, node.title]
  if (node.renderType === 'chatHistory') {
    if (node.children.length === 0) {
      parts.push(node.content, ...node.previewLines)
    }
  } else {
    parts.push(node.content, node.from, node.url, node.voiceTranscript, node.quoteLabel)
  }
  return parts.filter(Boolean).join('\n')
}

export const collectChatHistorySenders = (records) => {
  const nodes = buildChatHistoryNodes(records)
  const counts = new Map()
  const walk = (list) => {
    for (const node of list) {
      if (node.sender) {
        counts.set(node.sender, (counts.get(node.sender) || 0) + 1)
      }
      if (node.children.length > 0) walk(node.children)
    }
  }
  walk(nodes)
  return Array.from(counts.entries()).map(([name, count]) => ({ name, count }))
}

export const filterChatHistoryRecords = (records, { keyword = '', sender = '' } = {}) => {
  const nodes = buildChatHistoryNodes(records)
  const normalizedKeyword = String(keyword || '').trim().toLowerCase()
  const normalizedSender = String(sender || '').trim()
  const hasFilter = Boolean(normalizedKeyword || normalizedSender)

  let totalCount = 0
  let nestedCount = 0
  const countAll = (list) => {
    for (const node of list) {
      totalCount += 1
      if (node.depth > 0) nestedCount += 1
      if (node.children.length > 0) countAll(node.children)
    }
  }
  countAll(nodes)

  if (!hasFilter) {
    return {
      hasFilter: false,
      keyword: '',
      sender: '',
      totalCount,
      nestedCount,
      matchedCount: 0,
      matches: [],
      items: nodes.map((node) => ({
        ...node,
        directMatch: false,
        matchIndex: -1,
        matchedChildren: []
      }))
    }
  }

  const matches = []
  const walkFilter = (list) => {
    const out = []
    for (const node of list) {
      const senderOk = !normalizedSender || node.sender === normalizedSender
      const keywordOk = !normalizedKeyword || getNodeSearchableText(node).toLowerCase().includes(normalizedKeyword)
      const directMatch = senderOk && keywordOk

      let matchIndex = -1
      if (directMatch) {
        matchIndex = matches.length
        matches.push({
          matchIndex,
          path: node.path,
          displayNumber: node.displayNumber,
          depth: node.depth,
          sender: node.sender
        })
      }

      const matchedChildren = node.children.length > 0 ? walkFilter(node.children) : []
      if (directMatch || matchedChildren.length > 0) {
        out.push({
          ...node,
          directMatch,
          matchIndex,
          matchedChildren
        })
      }
    }
    return out
  }

  const items = walkFilter(nodes)
  return {
    hasFilter: true,
    keyword: String(keyword || '').trim(),
    sender: normalizedSender,
    totalCount,
    nestedCount,
    matchedCount: matches.length,
    matches,
    items
  }
}

export const splitHighlightSegments = (text, keyword) => {
  const source = String(text ?? '')
  const query = String(keyword || '').trim()
  if (!source) return []
  if (!query) return [{ text: source, highlight: false }]

  const lowerSource = source.toLowerCase()
  const lowerQuery = query.toLowerCase()
  const parts = []
  let cursor = 0
  let index = lowerSource.indexOf(lowerQuery, cursor)
  while (index !== -1) {
    if (index > cursor) {
      parts.push({ text: source.slice(cursor, index), highlight: false })
    }
    parts.push({ text: source.slice(index, index + query.length), highlight: true })
    cursor = index + query.length
    index = lowerSource.indexOf(lowerQuery, cursor)
  }
  if (cursor < source.length) {
    parts.push({ text: source.slice(cursor), highlight: false })
  }
  return parts
}

const formatExportTimestamp = (dateInput) => {
  const date = dateInput instanceof Date ? dateInput : new Date(dateInput || Date.now())
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

const sanitizeExportFilename = (title, ext, privacyMode) => {
  if (privacyMode) return `merged-forward-redacted.${ext}`
  const cleaned = String(title || '聊天记录')
    .trim()
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    .replace(/\.+$/g, '')
    .slice(0, 80)
  return `${cleaned || '聊天记录'}-合并转发子记录.${ext}`
}

const formatNodeBodyText = (node, privacyMode) => {
  const redact = (value) => (privacyMode ? maskPrivacyText(value) : String(value ?? ''))

  if (node.renderType === 'chatHistory') {
    const nestedTitle = redact(node.title || '聊天记录')
    return `[嵌套合并转发] ${nestedTitle}`
  }
  if (node.renderType === 'link') {
    const heading = redact(node.title || node.content || '链接')
    const desc = node.content && node.content !== node.title ? redact(node.content) : ''
    const urlText = node.url ? (privacyMode ? PRIVACY_REDACTED_URL : node.url) : ''
    const fromText = node.from ? redact(node.from) : ''
    const parts = [`[链接] ${heading}`]
    if (desc) parts.push(`摘要：${desc}`)
    if (fromText) parts.push(`来源：${fromText}`)
    if (urlText) parts.push(`地址：${urlText}`)
    return parts.join('\n')
  }
  if (node.renderType === 'voice') {
    const duration = String(node.record?.voiceDuration || node.record?.duration || '').trim()
    const base = duration ? `[语音 ${duration}秒]` : '[语音]'
    if (node.voiceTranscript) {
      return `${base}\n转写：${redact(node.voiceTranscript)}`
    }
    return base
  }
  if (node.renderType === 'image') {
    const extra = node.content && node.content !== '[图片]' ? ` ${redact(node.content)}` : ''
    return `[图片]${extra}`
  }
  if (node.renderType === 'video') {
    const duration = String(node.record?.videoDuration || node.record?.duration || '').trim()
    return duration ? `[视频 ${duration}秒]` : '[视频]'
  }
  if (node.renderType === 'emoji') {
    return '[表情]'
  }
  if (node.renderType === 'quote') {
    const quoteKind = node.record?.quote?.kind === 'video'
      ? '[视频]'
      : (node.record?.quote?.kind === 'image' ? '[图片]' : '[表情]')
    const label = node.quoteLabel ? redact(node.quoteLabel) : quoteKind
    const reply = redact(node.content || '')
    return `[引用] ${label}${reply ? `\n${reply}` : ''}`
  }
  return redact(node.content || '[空消息]')
}

export const buildChatHistoryExport = ({
  title = '聊天记录',
  records = [],
  format = 'markdown',
  privacyMode = false,
  exportedAt = new Date()
} = {}) => {
  const normalizedFormat = String(format || '').trim().toLowerCase()
  if (normalizedFormat !== 'markdown' && normalizedFormat !== 'txt') {
    throw new Error(`不支持的合并转发导出格式：${format}`)
  }

  const isMarkdown = normalizedFormat === 'markdown'
  const isPrivacy = Boolean(privacyMode)
  const nodes = buildChatHistoryNodes(records)
  let totalCount = 0
  let nestedCount = 0
  const countAll = (list) => {
    for (const node of list) {
      totalCount += 1
      if (node.depth > 0) nestedCount += 1
      if (node.children.length > 0) countAll(node.children)
    }
  }
  countAll(nodes)

  const displayTitle = isPrivacy
    ? maskPrivacyText(String(title || '聊天记录').trim() || '聊天记录')
    : (String(title || '聊天记录').trim() || '聊天记录')
  const exportTimeText = formatExportTimestamp(exportedAt)
  const privacySummary = isPrivacy ? '已开启（发言人、标题与正文内容已脱敏）' : '未开启'
  const countSummary = nestedCount > 0
    ? `${totalCount} 条（含嵌套合并转发子记录 ${nestedCount} 条）`
    : `${totalCount} 条`

  const lines = []
  if (isMarkdown) {
    lines.push(`# ${displayTitle}`)
    lines.push('')
    lines.push(`> 来源声明：${PROVENANCE_DECLARATION}`)
    lines.push(`> 溯源边界：${PROVENANCE_BOUNDARY_NOTE}`)
    lines.push(`> 隐私模式：${privacySummary}`)
    lines.push(`> 子记录数量：${countSummary}`)
    lines.push(`> 导出时间：${exportTimeText}`)
    lines.push('')
    lines.push('---')
    lines.push('')
  } else {
    lines.push(`标题：${displayTitle}`)
    lines.push(`来源声明：${PROVENANCE_DECLARATION}`)
    lines.push(`溯源边界：${PROVENANCE_BOUNDARY_NOTE}`)
    lines.push(`隐私模式：${privacySummary}`)
    lines.push(`子记录数量：${countSummary}`)
    lines.push(`导出时间：${exportTimeText}`)
    lines.push('========================================')
    lines.push('')
  }

  const appendNodes = (list) => {
    for (const node of list) {
      const senderDisplay = node.sender
        ? (isPrivacy ? maskPrivacyName(node.sender) : node.sender)
        : '未知发言人'
      const timeDisplay = node.time ? ` (${node.time})` : ''
      const bodyText = formatNodeBodyText(node, isPrivacy)
      const indent = '  '.repeat(node.depth)
      const quotePrefix = node.depth > 0 ? `${'> '.repeat(Math.min(node.depth, 6))}` : ''

      if (isMarkdown) {
        lines.push(`${quotePrefix}### ${node.displayNumber}. ${senderDisplay}${timeDisplay}`)
        lines.push(quotePrefix ? quotePrefix.trimEnd() : '')
        for (const bodyLine of bodyText.split('\n')) {
          lines.push(`${quotePrefix}${bodyLine}`)
        }
        if (node.renderType === 'chatHistory' && node.children.length === 0 && node.previewLines.length > 0) {
          lines.push(`${quotePrefix}（未展开完整嵌套内容，仅含以下预览摘要）`)
          for (const previewLine of node.previewLines) {
            lines.push(`${quotePrefix}- ${isPrivacy ? maskPrivacyText(previewLine) : previewLine}`)
          }
        }
        lines.push('')
      } else {
        lines.push(`${indent}[${node.displayNumber}] ${senderDisplay}${timeDisplay}`)
        for (const bodyLine of bodyText.split('\n')) {
          lines.push(`${indent}  ${bodyLine}`)
        }
        if (node.renderType === 'chatHistory' && node.children.length === 0 && node.previewLines.length > 0) {
          lines.push(`${indent}  （未展开完整嵌套内容，仅含以下预览摘要）`)
          for (const previewLine of node.previewLines) {
            lines.push(`${indent}  - ${isPrivacy ? maskPrivacyText(previewLine) : previewLine}`)
          }
        }
        lines.push('')
      }

      if (node.children.length > 0) {
        appendNodes(node.children)
      }
    }
  }

  if (nodes.length === 0) {
    lines.push('（没有可导出的合并转发子记录）')
    lines.push('')
  } else {
    appendNodes(nodes)
  }

  const ext = isMarkdown ? 'md' : 'txt'
  const mimeType = isMarkdown ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8'
  const filename = sanitizeExportFilename(title, ext, isPrivacy)
  return {
    format: normalizedFormat,
    filename,
    mimeType,
    totalCount,
    nestedCount,
    content: lines.join('\n')
  }
}

export const downloadChatHistoryExport = (options) => {
  const result = buildChatHistoryExport(options)
  if (typeof Blob === 'undefined' || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function' || typeof document === 'undefined') {
    throw new Error('当前环境不支持触发文件导出下载')
  }
  const blob = new Blob([result.content], { type: result.mimeType })
  const objectUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = result.filename
    link.style.display = 'none'
    document.body?.appendChild?.(link)
    link.click()
    link.remove?.()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
  return result
}

const sanitizeRelativeApiUrl = (value) => {
  const raw = String(value || '').trim()
  if (!raw) return ''
  if (raw.startsWith('/api/') && !raw.startsWith('//')) return raw
  return ''
}

const sanitizeExternalHttpUrl = (value) => {
  const raw = String(value || '').trim()
  if (!raw) return ''
  if (/^https?:\/\//i.test(raw)) return raw
  return ''
}

const serializeNodeForForwardViewer = (node) => {
  const rec = node.record || {}
  const serialized = {
    id: String(rec.id || node.path || '').slice(0, 128),
    renderType: node.renderType,
    senderDisplayName: node.sender.slice(0, 256),
    sourcename: String(rec.sourcename || node.sender || '').trim().slice(0, 256),
    fullTime: node.time.slice(0, 128),
    sourcetime: String(rec.sourcetime || node.time || '').trim().slice(0, 128),
    content: String(rec.content || '').slice(0, 65536),
    title: node.title.slice(0, 512),
    from: node.from.slice(0, 256),
    url: sanitizeExternalHttpUrl(node.url).slice(0, 2048),
    linkType: String(rec.linkType || '').trim().slice(0, 64),
    voiceTranscript: node.voiceTranscript.slice(0, 65536),
    voiceDuration: String(rec.voiceDuration || (node.renderType === 'voice' ? rec.duration : '') || '').trim().slice(0, 32),
    videoDuration: String(rec.videoDuration || (node.renderType === 'video' ? rec.duration : '') || '').trim().slice(0, 32),
    senderAvatar: sanitizeRelativeApiUrl(rec.senderAvatar),
    imageUrl: sanitizeRelativeApiUrl(rec.imageUrl),
    emojiUrl: sanitizeRelativeApiUrl(rec.emojiUrl),
    videoThumbUrl: sanitizeRelativeApiUrl(rec.videoThumbUrl),
    videoUrl: sanitizeRelativeApiUrl(rec.videoUrl),
    preview: sanitizeRelativeApiUrl(rec.preview)
  }
  if (node.renderType === 'quote' && rec.quote && typeof rec.quote === 'object') {
    serialized.quote = {
      kind: String(rec.quote.kind || '').trim().slice(0, 32),
      label: String(rec.quote.label || '').trim().slice(0, 512),
      duration: String(rec.quote.duration || '').trim().slice(0, 32),
      thumbUrl: sanitizeRelativeApiUrl(rec.quote.thumbUrl)
    }
  }
  if (node.renderType === 'chatHistory') {
    serialized.previewLines = node.previewLines.slice(0, 20).map((line) => String(line || '').slice(0, 512))
    serialized.children = node.children.map(serializeNodeForForwardViewer)
  }
  return serialized
}

export const serializeForwardViewerPayload = ({
  account = '',
  title = '聊天记录',
  info = null,
  records = [],
  privacyMode = false
} = {}) => {
  const nodes = buildChatHistoryNodes(records)
  return {
    account: String(account || '').trim(),
    title: String(title || '聊天记录').trim().slice(0, 256) || '聊天记录',
    isChatRoom: Boolean(info?.isChatRoom),
    privacyMode: Boolean(privacyMode),
    records: nodes.map(serializeNodeForForwardViewer)
  }
}
