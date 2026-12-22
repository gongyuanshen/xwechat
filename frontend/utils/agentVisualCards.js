// 白名单结构化视觉卡片校验与安全降级：与后端 agent_references.py 保持同一 Schema 与引用绑定口径。

export const VISUAL_CARD_TYPES = Object.freeze(['metrics', 'comparison_table', 'breakdown', 'timeline'])
export const VISUAL_CARD_FENCE_TAGS = Object.freeze(['xwechat-card', 'visual-card'])
export const MAX_VISUAL_CARDS = 12
export const MAX_VISUAL_CARD_JSON_CHARS = 32768

const SOURCE_ID_RE = /^[a-f0-9]{24}$/i
const STRICT_SOURCE_MARKER_RE = /^\[\[source:([a-f0-9]{24})\]\]$/i
const ANY_SOURCE_MARKER_RE = /\[\[(?:source:)?[a-f0-9]{24}\]\]/gi
const BIDI_AND_CONTROL_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069\ufeff]/
const HTML_TAG_RE = /<\s*\/?\s*[a-z!/?]/i
const ENCODED_DANGEROUS_TAG_RE = /&lt;\s*\/?\s*(?:script|style|iframe|noscript|svg|object|embed|img|a|link|meta|form)\b|&#(?:x0*3c|0*60);/i
const UNSAFE_PROTOCOL_RE = /(?:javascript|vbscript)\s*:|data\s*:\s*(?:text\/html|image\/svg\+xml)/i
const INLINE_EVENT_HANDLER_RE = /\bon[a-z]{2,}\s*=/i
const FORBIDDEN_KEYS = new Set(['__proto__', 'constructor', 'prototype'])
const METRIC_TRENDS = new Set(['up', 'down', 'neutral'])
const TIMELINE_STATUSES = new Set(['confirmed', 'pending', 'changed', 'cancelled', 'info'])
const FENCE_OPEN_RE = /^ {0,3}(`{3,}|~{3,})([^\r\n]*)$/

const isPlainObject = value =>
  value !== null && typeof value === 'object' && !Array.isArray(value) && Object.getPrototypeOf(value) === Object.prototype

function parseStrictJson(text) {
  let pos = 0
  const len = text.length
  const skipWs = () => {
    while (pos < len && (text[pos] === ' ' || text[pos] === '\t' || text[pos] === '\n' || text[pos] === '\r')) pos++
  }
  const parseString = () => {
    const start = pos
    if (text[pos] !== '"') throw new Error('JSON 字符串格式无效')
    pos++
    while (pos < len) {
      const ch = text[pos]
      if (ch === '\\') {
        pos += 2
        if (pos > len) throw new Error('JSON 字符串转义未闭合')
        continue
      }
      if (ch === '"') {
        pos++
        return JSON.parse(text.slice(start, pos))
      }
      if (ch.charCodeAt(0) < 0x20) throw new Error('JSON 字符串包含非法控制字符')
      pos++
    }
    throw new Error('JSON 字符串未闭合')
  }
  const parseValue = depth => {
    if (depth > 16) throw new Error('JSON 嵌套层级过深')
    skipWs()
    if (pos >= len) throw new Error('JSON 内容意外结束')
    const ch = text[pos]
    if (ch === '{') {
      pos++
      skipWs()
      const obj = {}
      const seen = new Set()
      if (text[pos] === '}') { pos++; return obj }
      while (true) {
        skipWs()
        if (text[pos] !== '"') throw new Error('JSON 对象键必须为字符串')
        const key = parseString()
        if (FORBIDDEN_KEYS.has(key) || seen.has(key)) throw new Error(`JSON 对象包含非法或重复字段：${key}`)
        seen.add(key)
        skipWs()
        if (text[pos] !== ':') throw new Error('JSON 对象缺少冒号')
        pos++
        obj[key] = parseValue(depth + 1)
        skipWs()
        if (text[pos] === '}') { pos++; return obj }
        if (text[pos] !== ',') throw new Error('JSON 对象缺少逗号或闭合括号')
        pos++
      }
    }
    if (ch === '[') {
      pos++
      skipWs()
      const arr = []
      if (text[pos] === ']') { pos++; return arr }
      while (true) {
        arr.push(parseValue(depth + 1))
        skipWs()
        if (text[pos] === ']') { pos++; return arr }
        if (text[pos] !== ',') throw new Error('JSON 数组缺少逗号或闭合括号')
        pos++
      }
    }
    if (ch === '"') return parseString()
    if (text.startsWith('true', pos)) { pos += 4; return true }
    if (text.startsWith('false', pos)) { pos += 5; return false }
    if (text.startsWith('null', pos)) { pos += 4; return null }
    const numMatch = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/.exec(text.slice(pos))
    if (numMatch) {
      pos += numMatch[0].length
      const num = Number(numMatch[0])
      if (!Number.isFinite(num)) throw new Error('JSON 数值超出有限范围')
      return num
    }
    throw new Error('JSON 语法无效')
  }
  const value = parseValue(0)
  skipWs()
  if (pos !== len) throw new Error('JSON 存在多余尾部内容')
  return value
}

export function normalizeVerifiedSources(citations) {
  const ids = new Set()
  if (!citations) return ids
  if (citations instanceof Set) {
    for (const item of citations) {
      if (typeof item === 'string' && SOURCE_ID_RE.test(item.trim())) ids.add(item.trim().toLowerCase())
    }
    return ids
  }
  if (Array.isArray(citations)) {
    for (const item of citations) {
      if (typeof item === 'string') {
        const cleaned = item.trim()
        if (SOURCE_ID_RE.test(cleaned)) ids.add(cleaned.toLowerCase())
      } else if (item && typeof item === 'object') {
        if (item.kind === 'public_web') continue
        const src = typeof item.source === 'string' ? item.source.trim() : ''
        if (SOURCE_ID_RE.test(src)) ids.add(src.toLowerCase())
      }
    }
    return ids
  }
  if (typeof citations === 'object') {
    for (const [key, value] of Object.entries(citations)) {
      if (value && typeof value === 'object' && value.kind === 'public_web') continue
      if (SOURCE_ID_RE.test(key.trim())) ids.add(key.trim().toLowerCase())
      else if (value && typeof value === 'object' && typeof value.source === 'string' && SOURCE_ID_RE.test(value.source.trim())) {
        ids.add(value.source.trim().toLowerCase())
      }
    }
  }
  return ids
}

export function parseSourceCitationToken(token) {
  if (typeof token !== 'string') throw new Error('来源引用必须为字符串')
  const match = STRICT_SOURCE_MARKER_RE.exec(token.trim())
  if (!match) throw new Error('来源引用格式必须为 [[source:<24位十六进制>]]')
  return match[1].toLowerCase()
}

export function validateVisualCardText(value, { maxLength, allowEmpty = false, allowNewlines = false }) {
  if (value === null || value === undefined) {
    if (allowEmpty) return ''
    throw new Error('必填文本字段不能为空')
  }
  if (typeof value !== 'string') throw new Error('文本字段必须为字符串')
  if (BIDI_AND_CONTROL_RE.test(value)) throw new Error('文本字段包含非法控制或方向覆盖字符')
  if (!allowNewlines && (value.includes('\n') || value.includes('\r'))) throw new Error('单行文本字段不允许换行')
  if (
    HTML_TAG_RE.test(value)
    || ENCODED_DANGEROUS_TAG_RE.test(value)
    || UNSAFE_PROTOCOL_RE.test(value)
    || INLINE_EVENT_HANDLER_RE.test(value)
  ) {
    throw new Error('文本字段包含不安全的 HTML、脚本或危险协议内容')
  }
  if (value.includes('[[') || value.includes(']]')) {
    throw new Error('文本字段不允许直接嵌入协议引用标记，请通过 sources 字段绑定')
  }
  let normalized = value.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  if (allowNewlines) {
    normalized = normalized.split('\n').map(line => line.replace(/[ \t]+/g, ' ').trim()).join('\n').trim()
  } else {
    normalized = normalized.replace(/[ \t]+/g, ' ').trim()
  }
  if (!normalized) {
    if (allowEmpty) return ''
    throw new Error('必填文本字段不能为空')
  }
  if (normalized.length > maxLength) throw new Error(`文本字段超出长度上限（最多 ${maxLength} 字符）`)
  return normalized
}

function validateCardScalar(value, { maxLength, allowEmpty = false }) {
  if (typeof value === 'boolean') throw new Error('字段不允许布尔值')
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error('数值字段必须为有限数')
    const text = String(value)
    if (text.length > maxLength) throw new Error(`数值字段超出长度上限（最多 ${maxLength} 字符）`)
    return text
  }
  return validateVisualCardText(value, { maxLength, allowEmpty })
}

function validateFiniteNumber(value, { min, max, fieldName }) {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error(`${fieldName} 必须为有限数值`)
  if (value < min || value > max) throw new Error(`${fieldName} 超出允许范围 [${min}, ${max}]`)
  return value
}

function checkObjectKeys(obj, allowedKeys, contextName) {
  if (!isPlainObject(obj)) throw new Error(`${contextName} 必须为对象`)
  for (const key of Object.keys(obj)) {
    if (FORBIDDEN_KEYS.has(key) || !allowedKeys.has(key)) {
      throw new Error(`${contextName} 包含未授权字段：${key}`)
    }
  }
}

function validateItemSources(item, verifiedIds, contextName) {
  const hasSources = Object.prototype.hasOwnProperty.call(item, 'sources')
  const hasSource = Object.prototype.hasOwnProperty.call(item, 'source')
  if (hasSources && hasSource) throw new Error(`${contextName} 不能同时包含 source 与 sources`)
  let rawSources
  if (hasSources) {
    rawSources = item.sources
    if (!Array.isArray(rawSources) || rawSources.length < 1 || rawSources.length > 10) {
      throw new Error(`${contextName} 必须绑定 1 至 10 条来源引用`)
    }
  } else if (hasSource) {
    rawSources = [item.source]
  } else {
    throw new Error(`${contextName} 缺少必填来源引用`)
  }
  const bound = []
  for (const token of rawSources) {
    const sourceId = parseSourceCitationToken(token)
    if (!verifiedIds.has(sourceId)) throw new Error(`${contextName} 引用了未核验的来源：${sourceId}`)
    if (!bound.includes(sourceId)) bound.push(sourceId)
  }
  return bound
}

function validateConclusions(rawConclusions, verifiedIds) {
  if (rawConclusions === null || rawConclusions === undefined) return []
  if (!Array.isArray(rawConclusions) || rawConclusions.length < 1 || rawConclusions.length > 6) {
    throw new Error('conclusions 必须为包含 1 至 6 条结论点的数组')
  }
  const allowed = new Set(['text', 'sources', 'source'])
  return rawConclusions.map((entry, idx) => {
    const ctx = `结论点[${idx}]`
    checkObjectKeys(entry, allowed, ctx)
    const text = validateVisualCardText(entry.text, { maxLength: 200 })
    const sources = validateItemSources(entry, verifiedIds, ctx)
    return { text, sources }
  })
}

export function validateVisualCard(payload, verifiedSources) {
  if (!isPlainObject(payload)) throw new Error('视觉卡片必须为 JSON 对象')
  const cardType = payload.type
  if (typeof cardType !== 'string' || !VISUAL_CARD_TYPES.includes(cardType)) {
    throw new Error('不支持的视觉卡片类型')
  }
  const verifiedIds = normalizeVerifiedSources(verifiedSources)
  if (!verifiedIds.size) throw new Error('缺少已核验的来源引用，无法渲染结构化卡片')

  const title = validateVisualCardText(payload.title, { maxLength: 80 })
  const subtitle = validateVisualCardText(payload.subtitle, { maxLength: 140, allowEmpty: true })
  const conclusions = validateConclusions(payload.conclusions, verifiedIds)

  if (cardType === 'metrics') {
    checkObjectKeys(payload, new Set(['type', 'title', 'subtitle', 'items', 'conclusions']), 'metrics 卡片')
    const rawItems = payload.items
    if (!Array.isArray(rawItems) || rawItems.length < 1 || rawItems.length > 12) {
      throw new Error('metrics 卡片 items 必须包含 1 至 12 项')
    }
    const itemKeys = new Set(['label', 'value', 'unit', 'delta', 'trend', 'note', 'sources', 'source'])
    const items = rawItems.map((entry, idx) => {
      const ctx = `指标项[${idx}]`
      checkObjectKeys(entry, itemKeys, ctx)
      const label = validateVisualCardText(entry.label, { maxLength: 40 })
      const value = validateCardScalar(entry.value, { maxLength: 40 })
      const unit = validateVisualCardText(entry.unit, { maxLength: 16, allowEmpty: true })
      const delta = validateVisualCardText(entry.delta, { maxLength: 32, allowEmpty: true })
      let trend = ''
      if (entry.trend !== null && entry.trend !== undefined) {
        if (typeof entry.trend !== 'string' || !METRIC_TRENDS.has(entry.trend)) {
          throw new Error(`${ctx} trend 仅允许 up / down / neutral`)
        }
        trend = entry.trend
      }
      const note = validateVisualCardText(entry.note, { maxLength: 120, allowEmpty: true })
      const sources = validateItemSources(entry, verifiedIds, ctx)
      return { label, value, unit, delta, trend, note, sources }
    })
    return { type: 'metrics', title, subtitle, items, conclusions }
  }

  if (cardType === 'comparison_table') {
    checkObjectKeys(payload, new Set(['type', 'title', 'subtitle', 'columns', 'rows', 'conclusions']), 'comparison_table 卡片')
    const rawColumns = payload.columns
    if (!Array.isArray(rawColumns) || rawColumns.length < 2 || rawColumns.length > 6) {
      throw new Error('comparison_table 卡片 columns 必须包含 2 至 6 列')
    }
    const columns = rawColumns.map(col => validateVisualCardText(col, { maxLength: 32 }))
    const rawRows = payload.rows
    if (!Array.isArray(rawRows) || rawRows.length < 1 || rawRows.length > 20) {
      throw new Error('comparison_table 卡片 rows 必须包含 1 至 20 行')
    }
    const rowKeys = new Set(['cells', 'sources', 'source'])
    const rows = rawRows.map((entry, idx) => {
      const ctx = `对比行[${idx}]`
      checkObjectKeys(entry, rowKeys, ctx)
      if (!Array.isArray(entry.cells) || entry.cells.length !== columns.length) {
        throw new Error(`${ctx} cells 数量必须与列数一致`)
      }
      const cells = entry.cells.map(cell => validateCardScalar(cell, { maxLength: 120, allowEmpty: true }))
      if (!cells.some(Boolean)) throw new Error(`${ctx} 至少包含一个非空单元格`)
      const sources = validateItemSources(entry, verifiedIds, ctx)
      return { cells, sources }
    })
    return { type: 'comparison_table', title, subtitle, columns, rows, conclusions }
  }

  if (cardType === 'breakdown') {
    checkObjectKeys(
      payload,
      new Set(['type', 'title', 'subtitle', 'unit', 'total_label', 'items', 'conclusions']),
      'breakdown 卡片',
    )
    const unit = validateVisualCardText(payload.unit, { maxLength: 16, allowEmpty: true })
    const totalLabel = validateVisualCardText(payload.total_label, { maxLength: 40, allowEmpty: true })
    const rawItems = payload.items
    if (!Array.isArray(rawItems) || rawItems.length < 1 || rawItems.length > 12) {
      throw new Error('breakdown 卡片 items 必须包含 1 至 12 项')
    }
    const itemKeys = new Set(['label', 'value', 'percent', 'display_value', 'note', 'sources', 'source'])
    const parsedItems = rawItems.map((entry, idx) => {
      const ctx = `占比项[${idx}]`
      checkObjectKeys(entry, itemKeys, ctx)
      const label = validateVisualCardText(entry.label, { maxLength: 40 })
      const hasValue = entry.value !== null && entry.value !== undefined
      const hasPercent = entry.percent !== null && entry.percent !== undefined
      if (!hasValue && !hasPercent) throw new Error(`${ctx} 必须提供 value 或 percent`)
      const value = hasValue ? validateFiniteNumber(entry.value, { min: 0, max: 1e12, fieldName: `${ctx}.value` }) : null
      const percent = hasPercent ? validateFiniteNumber(entry.percent, { min: 0, max: 100, fieldName: `${ctx}.percent` }) : null
      const displayValue = validateVisualCardText(entry.display_value, { maxLength: 32, allowEmpty: true })
      const note = validateVisualCardText(entry.note, { maxLength: 120, allowEmpty: true })
      const sources = validateItemSources(entry, verifiedIds, ctx)
      return { label, value, percent, displayValue, note, sources }
    })
    const allHavePercent = parsedItems.every(item => item.percent !== null)
    const allHaveValue = parsedItems.every(item => item.value !== null)
    if (!allHavePercent && !allHaveValue) throw new Error('breakdown 卡片各项必须统一提供 percent 或 value')
    if (allHavePercent) {
      const totalPct = parsedItems.reduce((sum, item) => sum + item.percent, 0)
      if (totalPct > 100.5) throw new Error('breakdown 卡片 percent 总和超出 100%')
    }
    const totalValue = allHaveValue ? parsedItems.reduce((sum, item) => sum + item.value, 0) : 0
    if (!allHavePercent && totalValue <= 0) throw new Error('breakdown 卡片缺少 percent 时 value 总和必须大于 0')
    const items = parsedItems.map(item => {
      const rawPct = item.percent !== null ? item.percent : (item.value / totalValue) * 100
      const pct = Math.max(0, Math.min(100, Math.round(rawPct * 10) / 10))
      const shown = item.displayValue
        || (item.value !== null ? `${item.value}${unit ? ` ${unit}` : ''}` : `${pct}%`)
      return {
        label: item.label,
        value: item.value,
        percent: pct,
        display_value: shown,
        note: item.note,
        sources: item.sources,
      }
    })
    return { type: 'breakdown', title, subtitle, unit, total_label: totalLabel, items, conclusions }
  }

  // timeline
  checkObjectKeys(payload, new Set(['type', 'title', 'subtitle', 'events', 'conclusions']), 'timeline 卡片')
  const rawEvents = payload.events
  if (!Array.isArray(rawEvents) || rawEvents.length < 1 || rawEvents.length > 20) {
    throw new Error('timeline 卡片 events 必须包含 1 至 20 项')
  }
  const eventKeys = new Set(['time', 'title', 'detail', 'actor', 'status', 'sources', 'source'])
  const events = rawEvents.map((entry, idx) => {
    const ctx = `时间轴节点[${idx}]`
    checkObjectKeys(entry, eventKeys, ctx)
    const time = validateVisualCardText(entry.time, { maxLength: 40 })
    const eventTitle = validateVisualCardText(entry.title, { maxLength: 80 })
    const detail = validateVisualCardText(entry.detail, { maxLength: 240, allowEmpty: true })
    const actor = validateVisualCardText(entry.actor, { maxLength: 40, allowEmpty: true })
    let status = ''
    if (entry.status !== null && entry.status !== undefined) {
      if (typeof entry.status !== 'string' || !TIMELINE_STATUSES.has(entry.status)) {
        throw new Error(`${ctx} status 仅允许 confirmed / pending / changed / cancelled / info`)
      }
      status = entry.status
    }
    const sources = validateItemSources(entry, verifiedIds, ctx)
    return { time, title: eventTitle, detail, actor, status, sources }
  })
  return { type: 'timeline', title, subtitle, events, conclusions }
}

function safeFallbackInline(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return ''
  return String(value)
    .replace(BIDI_AND_CONTROL_RE, ' ')
    .replace(/`/g, "'")
    .replace(/\r\n|\r|\n/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function fallbackSourcesSuffix(item) {
  if (!item || typeof item !== 'object') return ''
  const tokens = []
  if (Array.isArray(item.sources)) {
    for (const token of item.sources) if (typeof token === 'string') tokens.push(token)
  }
  if (typeof item.source === 'string') tokens.push(item.source)
  const cleaned = tokens.map(safeFallbackInline).filter(Boolean)
  return cleaned.length ? ` ${cleaned.join(' ')}` : ''
}

function collectFallbackTextLines(value, lines, depth = 0) {
  if (depth > 4 || lines.length >= 40) return
  if (typeof value === 'string' || (typeof value === 'number' && Number.isFinite(value))) {
    const text = safeFallbackInline(value)
    if (text) lines.push(`- ${text}`)
    return
  }
  if (Array.isArray(value)) {
    for (const entry of value) {
      if (lines.length >= 40) break
      collectFallbackTextLines(entry, lines, depth + 1)
    }
    return
  }
  if (value && typeof value === 'object') {
    const scalars = []
    const nested = []
    for (const [k, v] of Object.entries(value)) {
      if (k === 'source' || k === 'sources' || k === 'type') continue
      if (typeof v === 'string' || (typeof v === 'number' && Number.isFinite(v))) {
        const cleaned = safeFallbackInline(v)
        if (cleaned) scalars.push(cleaned)
      } else if (v && typeof v === 'object') {
        nested.push(v)
      }
    }
    const suffix = fallbackSourcesSuffix(value)
    if (scalars.length || suffix) lines.push(`- ${scalars.join(' · ')}${suffix}`.trimEnd())
    for (const child of nested) {
      if (lines.length >= 40) break
      collectFallbackTextLines(child, lines, depth + 1)
    }
  }
}

function appendMissingSourceMarkers(lines, rawBody) {
  const rendered = lines.join('\n')
  const emitted = new Set([...rendered.matchAll(ANY_SOURCE_MARKER_RE)].map(m => m[0].toLowerCase()))
  const missing = []
  for (const match of String(rawBody || '').matchAll(ANY_SOURCE_MARKER_RE)) {
    const low = match[0].toLowerCase()
    if (!emitted.has(low)) {
      emitted.add(low)
      missing.push(match[0])
    }
  }
  if (missing.length) lines.push(missing.join(' '))
  return lines.join('\n')
}

export function degradeVisualCardToMarkdown(rawBody, parsedPayload = null) {
  if (parsedPayload && typeof parsedPayload === 'object' && !Array.isArray(parsedPayload)) {
    const lines = []
    const title = safeFallbackInline(parsedPayload.title)
    const subtitle = safeFallbackInline(parsedPayload.subtitle)
    if (title) lines.push(`**${title}**`)
    if (subtitle) lines.push(subtitle)
    let bodyEmitted = false
    if (Array.isArray(parsedPayload.items)) {
      for (const entry of parsedPayload.items) {
        if (!entry || typeof entry !== 'object') {
          const val = safeFallbackInline(entry)
          if (val) { lines.push(`- ${val}`); bodyEmitted = true }
          continue
        }
        const valuePart = entry.display_value !== null && entry.display_value !== undefined && entry.display_value !== ''
          ? entry.display_value
          : entry.value
        const parts = [
          safeFallbackInline(entry.label),
          safeFallbackInline(valuePart),
          safeFallbackInline(entry.unit),
          typeof entry.percent === 'number' && Number.isFinite(entry.percent) ? `${entry.percent}%` : '',
          safeFallbackInline(entry.delta),
          safeFallbackInline(entry.note),
        ].filter(Boolean)
        const suffix = fallbackSourcesSuffix(entry)
        if (parts.length || suffix) {
          lines.push(`- ${parts.join(' · ')}${suffix}`.trimEnd())
          bodyEmitted = true
        }
      }
    }
    if (Array.isArray(parsedPayload.rows)) {
      if (Array.isArray(parsedPayload.columns)) {
        const header = parsedPayload.columns.map(safeFallbackInline).filter(Boolean).join(' | ')
        if (header) lines.push(header)
      }
      for (const row of parsedPayload.rows) {
        if (row && typeof row === 'object' && Array.isArray(row.cells)) {
          const rowText = row.cells.map(safeFallbackInline).join(' | ')
          const suffix = fallbackSourcesSuffix(row)
          if (rowText || suffix) {
            lines.push(`- ${rowText}${suffix}`.trimEnd())
            bodyEmitted = true
          }
        }
      }
    }
    if (Array.isArray(parsedPayload.events)) {
      for (const ev of parsedPayload.events) {
        if (!ev || typeof ev !== 'object') continue
        const parts = [
          safeFallbackInline(ev.time),
          safeFallbackInline(ev.title),
          safeFallbackInline(ev.actor),
          safeFallbackInline(ev.detail),
        ].filter(Boolean)
        const suffix = fallbackSourcesSuffix(ev)
        if (parts.length || suffix) {
          lines.push(`- ${parts.join(' · ')}${suffix}`.trimEnd())
          bodyEmitted = true
        }
      }
    }
    if (Array.isArray(parsedPayload.conclusions)) {
      for (const point of parsedPayload.conclusions) {
        if (!point || typeof point !== 'object') continue
        const pointText = safeFallbackInline(point.text)
        const suffix = fallbackSourcesSuffix(point)
        if (pointText || suffix) {
          lines.push(`- ${pointText}${suffix}`.trimEnd())
          bodyEmitted = true
        }
      }
    }
    if (!bodyEmitted) {
      for (const [key, val] of Object.entries(parsedPayload)) {
        if (['type', 'title', 'subtitle', 'items', 'rows', 'columns', 'events', 'conclusions'].includes(key)) continue
        collectFallbackTextLines(val, lines)
      }
    }
    if (lines.length) return appendMissingSourceMarkers(lines, rawBody)
  }

  const safeLines = []
  for (const rawLine of String(rawBody || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')) {
    const cleaned = safeFallbackInline(rawLine).replace(/^[`~]{3,}/, '').trim()
    if (cleaned) safeLines.push(cleaned)
  }
  return appendMissingSourceMarkers(safeLines, rawBody)
}

function splitLinesKeepEnds(text) {
  const result = []
  const re = /[^\r\n]*(?:\r\n|\r|\n|$)/g
  let match
  while ((match = re.exec(text)) !== null) {
    if (match[0] === '') break
    result.push(match[0])
  }
  return result
}

export function parseVisualCardSegments(text, citations = [], { streaming = false } = {}) {
  if (!text) return []
  const verifiedIds = normalizeVerifiedSources(citations)
  const lines = splitLinesKeepEnds(String(text))
  const segments = []
  let mdBuffer = []

  const flushMarkdown = (extra = '', fallback = false, reason = '') => {
    if (extra) {
      if (mdBuffer.length) {
        segments.push({ kind: 'markdown', text: mdBuffer.join('') })
        mdBuffer = []
      }
      segments.push({ kind: 'markdown', text: extra, fallback, reason })
    } else if (mdBuffer.length) {
      segments.push({ kind: 'markdown', text: mdBuffer.join('') })
      mdBuffer = []
    }
  }

  let outerFenceChar = ''
  let outerFenceLen = 0
  let cardCount = 0
  let index = 0

  while (index < lines.length) {
    const line = lines[index]
    const stripped = line.replace(/\r?\n$/, '')
    const match = FENCE_OPEN_RE.exec(stripped)

    if (outerFenceChar) {
      mdBuffer.push(line)
      if (match && match[1][0] === outerFenceChar && match[1].length >= outerFenceLen && !match[2].trim()) {
        outerFenceChar = ''
        outerFenceLen = 0
      }
      index++
      continue
    }

    if (match) {
      const fence = match[1]
      const info = match[2].trim().toLowerCase()
      if (fence[0] === '`' && VISUAL_CARD_FENCE_TAGS.includes(info)) {
        const fenceLen = fence.length
        const bodyLines = []
        let closed = false
        let cursor = index + 1
        while (cursor < lines.length) {
          const candidate = lines[cursor].replace(/\r?\n$/, '')
          const closeMatch = FENCE_OPEN_RE.exec(candidate)
          if (closeMatch && closeMatch[1][0] === '`' && closeMatch[1].length >= fenceLen && !closeMatch[2].trim()) {
            closed = true
            cursor++
            break
          }
          bodyLines.push(lines[cursor])
          cursor++
        }

        const rawBody = bodyLines.join('')
        if (!closed && streaming) {
          flushMarkdown()
          segments.push({ kind: 'streaming_card' })
          index = cursor
          continue
        }
        if (!closed) {
          flushMarkdown(degradeVisualCardToMarkdown(rawBody), true, 'unclosed_card_fence')
          index = cursor
          continue
        }
        if (cardCount >= MAX_VISUAL_CARDS) {
          flushMarkdown(degradeVisualCardToMarkdown(rawBody), true, 'card_limit_exceeded')
          index = cursor
          continue
        }
        if (rawBody.length > MAX_VISUAL_CARD_JSON_CHARS) {
          flushMarkdown(degradeVisualCardToMarkdown(rawBody), true, 'card_payload_too_large')
          index = cursor
          continue
        }

        let parsed = null
        try {
          parsed = parseStrictJson(rawBody)
          const card = validateVisualCard(parsed, verifiedIds)
          flushMarkdown()
          segments.push({ kind: 'card', card })
          cardCount++
        } catch (err) {
          if (parsed === null) {
            try { parsed = JSON.parse(rawBody) } catch { parsed = null }
          }
          flushMarkdown(degradeVisualCardToMarkdown(rawBody, parsed), true, err?.message || 'invalid_card')
        }
        index = cursor
        continue
      }

      outerFenceChar = fence[0]
      outerFenceLen = fence.length
      mdBuffer.push(line)
      index++
      continue
    }

    mdBuffer.push(line)
    index++
  }

  flushMarkdown()
  return segments
}

export function formatVisualCardAsMarkdown(card) {
  const lines = [card.title]
  if (card.subtitle) lines.push(card.subtitle)
  const cite = sources => sources.map(id => `[[source:${id}]]`).join(' ')
  if (card.type === 'metrics') {
    for (const item of card.items) {
      const valueText = `${item.value}${item.unit ? ` ${item.unit}` : ''}`
      const extras = [item.delta, item.note].filter(Boolean).join(' · ')
      lines.push(`- ${item.label}：${valueText}${extras ? `（${extras}）` : ''} ${cite(item.sources)}`)
    }
  } else if (card.type === 'comparison_table') {
    lines.push(card.columns.join(' | '))
    for (const row of card.rows) {
      lines.push(`- ${row.cells.join(' | ')} ${cite(row.sources)}`)
    }
  } else if (card.type === 'breakdown') {
    for (const item of card.items) {
      const note = item.note ? `（${item.note}）` : ''
      lines.push(`- ${item.label}：${item.display_value}（${item.percent}%）${note} ${cite(item.sources)}`)
    }
  } else if (card.type === 'timeline') {
    for (const ev of card.events) {
      const parts = [ev.time, ev.title, ev.actor, ev.detail].filter(Boolean).join(' · ')
      lines.push(`- ${parts} ${cite(ev.sources)}`)
    }
  }
  for (const point of (card.conclusions || [])) {
    lines.push(`- ${point.text} ${cite(point.sources)}`)
  }
  return lines.join('\n')
}
