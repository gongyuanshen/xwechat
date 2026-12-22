import { ref } from 'vue'

export const SOLITAIRE_COLLAPSE_LINE_THRESHOLD = 8
export const SOLITAIRE_PREVIEW_LINE_COUNT = 5

export const SOLITAIRE_THRESHOLD_STORAGE_KEY = 'ui.solitaire_line_threshold.v1'
export const solitaireLineThreshold = ref(SOLITAIRE_COLLAPSE_LINE_THRESHOLD)
export const solitaireThresholdError = ref('')

const parseThreshold = value => {
  const count = Number(value)
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(count) || count < 2) {
    throw new Error('接龙折叠行数必须是大于或等于 2 的整数')
  }
  return count
}

export const reloadSolitaireThreshold = () => {
  try {
    const raw = window.localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)
    solitaireLineThreshold.value = raw === null ? SOLITAIRE_COLLAPSE_LINE_THRESHOLD : parseThreshold(raw)
    solitaireThresholdError.value = ''
  } catch (error) {
    solitaireLineThreshold.value = null
    solitaireThresholdError.value = `读取接龙折叠行数失败：${error.message}。请在聊天与隐私中重新设置。`
  }
}

export const setSolitaireThreshold = value => {
  const count = parseThreshold(value)
  window.localStorage.setItem(SOLITAIRE_THRESHOLD_STORAGE_KEY, String(count))
  solitaireLineThreshold.value = count
  solitaireThresholdError.value = ''
}

if (typeof window !== 'undefined') {
  reloadSolitaireThreshold()
  window.addEventListener('storage', event => {
    if (event.key === null || event.key === SOLITAIRE_THRESHOLD_STORAGE_KEY) reloadSolitaireThreshold()
  })
}

const SOLITAIRE_HEADER_RE = /^#接龙(?:\s|$)/
const SOLITAIRE_NUMBERED_ITEM_RE = /^\s*\d+\s*[.、)）\s]/

const countTrimmedLines = (text) => {
  if (!text) return 0
  if (!text.includes('\n')) return text.trim().length > 0 ? 1 : 0
  let firstLineIdx = -1
  let lastLineIdx = -1
  let lineIdx = 0
  let pos = 0
  const len = text.length
  while (pos <= len) {
    const nl = text.indexOf('\n', pos)
    const end = nl < 0 ? len : nl
    if (text.slice(pos, end).trim().length > 0) {
      if (firstLineIdx < 0) firstLineIdx = lineIdx
      lastLineIdx = lineIdx
    }
    if (nl < 0) break
    pos = nl + 1
    lineIdx += 1
  }
  return firstLineIdx < 0 ? 0 : (lastLineIdx - firstLineIdx + 1)
}

export const parseSolitaireMessage = (
  content,
  {
    lineThreshold = SOLITAIRE_COLLAPSE_LINE_THRESHOLD,
    previewLineCount = SOLITAIRE_PREVIEW_LINE_COUNT,
  } = {}
) => {
  const raw = String(content ?? '')
  // O(1) fast path for single-line / non-#接龙 messages: preserve exact normalization & line count without regex/split.
  if (!raw.includes('#接龙')) {
    const normalized = raw.includes('\r') ? raw.replace(/\r\n?/g, '\n') : raw
    return {
      isSolitaire: false,
      shouldFold: false,
      totalLines: countTrimmedLines(normalized),
      itemCount: 0,
      previewText: normalized,
      hiddenLineCount: 0,
      fullText: normalized,
    }
  }

  const normalized = raw.replace(/\r\n?/g, '\n')
  const rawLines = normalized.split('\n')

  // Trim trailing empty lines so trailing newlines do not distort line counts.
  let end = rawLines.length
  while (end > 0 && !rawLines[end - 1].trim()) {
    end -= 1
  }
  const lines = rawLines.slice(0, end)

  const firstNonEmptyIndex = lines.findIndex((line) => line.trim().length > 0)
  if (firstNonEmptyIndex < 0) {
    return {
      isSolitaire: false,
      shouldFold: false,
      totalLines: 0,
      itemCount: 0,
      previewText: normalized,
      hiddenLineCount: 0,
      fullText: normalized,
    }
  }

  const trimmedLines = lines.slice(firstNonEmptyIndex)
  const isSolitaire = trimmedLines.length > 1 && SOLITAIRE_HEADER_RE.test(trimmedLines[0].trim())
  if (!isSolitaire) {
    return {
      isSolitaire: false,
      shouldFold: false,
      totalLines: trimmedLines.length,
      itemCount: 0,
      previewText: normalized,
      hiddenLineCount: 0,
      fullText: normalized,
    }
  }

  const bodyLines = trimmedLines.slice(1)
  const numberedItems = bodyLines.filter((line) => SOLITAIRE_NUMBERED_ITEM_RE.test(line))
  const nonEmptyBodyLines = bodyLines.filter((line) => line.trim().length > 0)
  const itemCount = numberedItems.length > 0 ? numberedItems.length : nonEmptyBodyLines.length

  const totalLines = trimmedLines.length
  const shouldFold = totalLines > lineThreshold

  if (!shouldFold) {
    return {
      isSolitaire: true,
      shouldFold: false,
      totalLines,
      itemCount,
      previewText: normalized,
      hiddenLineCount: 0,
      fullText: normalized,
    }
  }

  const visibleCount = Math.min(previewLineCount, lineThreshold)
  const previewText = trimmedLines.slice(0, visibleCount).join('\n')

  return {
    isSolitaire: true,
    shouldFold: true,
    totalLines,
    itemCount,
    previewText,
    hiddenLineCount: totalLines - visibleCount,
    fullText: normalized,
  }
}
