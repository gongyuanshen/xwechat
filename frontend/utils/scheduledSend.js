// Pure helpers for Phase B4 scheduled send presets, recurrence, multi-bubble editing, and job state rendering.
import { generateIntentId, validateSendGuard } from '~/utils/nativeSendHelpers'

export const SCHEDULE_PRESETS = Object.freeze([
  { id: '10s', label: '10秒', kind: 'relative', offsetSeconds: 10, recurrence: 'once' },
  { id: '1m', label: '1分钟', kind: 'relative', offsetSeconds: 60, recurrence: 'once' },
  { id: '10m', label: '10分钟', kind: 'relative', offsetSeconds: 600, recurrence: 'once' },
  { id: '1h', label: '1小时', kind: 'relative', offsetSeconds: 3600, recurrence: 'once' },
  { id: 'tonight_20', label: '今晚8点', kind: 'clock_today_or_tomorrow', hour: 20, minute: 0, recurrence: 'once' },
  { id: 'tomorrow_09', label: '明早9点', kind: 'clock_tomorrow', hour: 9, minute: 0, recurrence: 'once' },
  { id: 'daily_09', label: '每天9点', kind: 'clock_today_or_tomorrow', hour: 9, minute: 0, recurrence: 'daily' }
])

export const SCHEDULE_RECURRENCE_OPTIONS = Object.freeze([
  { value: 'once', label: '单次发送' },
  { value: 'daily', label: '每天重复' },
  { value: 'workdays', label: '工作日重复（周一至周五）' },
  { value: 'weekly', label: '每周重复' }
])

export const SCHEDULE_WEEKDAY_OPTIONS = Object.freeze([
  { value: 1, label: '周一' },
  { value: 2, label: '周二' },
  { value: 3, label: '周三' },
  { value: 4, label: '周四' },
  { value: 5, label: '周五' },
  { value: 6, label: '周六' },
  { value: 7, label: '周日' }
])

export const MAX_MULTI_SEND_BUBBLES = 20

const pad2 = (n) => String(Math.floor(Math.abs(Number(n) || 0))).padStart(2, '0')

export function computeSchedulePreset(presetId, nowInput = new Date()) {
  const preset = SCHEDULE_PRESETS.find((item) => item.id === presetId)
  if (!preset) {
    throw new Error(`未知的定时预设：${presetId}`)
  }
  const now = nowInput instanceof Date ? new Date(nowInput.getTime()) : new Date(Number(nowInput))
  if (Number.isNaN(now.getTime())) {
    throw new Error('无效的基准时间')
  }

  let target
  if (preset.kind === 'relative') {
    target = new Date(now.getTime() + preset.offsetSeconds * 1000)
  } else if (preset.kind === 'clock_tomorrow') {
    target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, preset.hour, preset.minute, 0, 0)
  } else {
    target = new Date(now.getFullYear(), now.getMonth(), now.getDate(), preset.hour, preset.minute, 0, 0)
    if (target.getTime() <= now.getTime()) {
      target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, preset.hour, preset.minute, 0, 0)
    }
  }

  const runAtMs = target.getTime()
  return {
    presetId: preset.id,
    label: preset.label,
    recurrence: preset.recurrence,
    runAtMs,
    runAtSeconds: Math.floor(runAtMs / 1000),
    runAtIso: target.toISOString(),
    localInputValue: formatLocalDateTimeInput(target)
  }
}

export function formatLocalDateTimeInput(dateOrMs) {
  const date = dateOrMs instanceof Date ? dateOrMs : new Date(Number(dateOrMs))
  if (Number.isNaN(date.getTime())) return ''
  const base = `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}T${pad2(date.getHours())}:${pad2(date.getMinutes())}`
  const seconds = date.getSeconds()
  return seconds > 0 ? `${base}:${pad2(seconds)}` : base
}

export function parseLocalDateTimeInput(rawValue) {
  const value = String(rawValue || '').trim()
  if (!value) return null
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(value)
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const hour = Number(match[4])
  const minute = Number(match[5])
  const second = match[6] != null ? Number(match[6]) : 0
  const date = new Date(year, month - 1, day, hour, minute, second, 0)
  if (
    Number.isNaN(date.getTime())
    || date.getFullYear() !== year
    || date.getMonth() !== month - 1
    || date.getDate() !== day
    || date.getHours() !== hour
    || date.getMinutes() !== minute
    || date.getSeconds() !== second
  ) {
    return null
  }
  return date.getTime()
}

export function formatScheduleTimestamp(value) {
  if (value === null || value === undefined || value === '') return '—'
  let ms
  if (typeof value === 'number') {
    ms = value < 1e12 ? value * 1000 : value
  } else if (typeof value === 'string') {
    const num = Number(value)
    if (Number.isFinite(num) && value.trim() !== '') {
      ms = num < 1e12 ? num * 1000 : num
    } else {
      ms = Date.parse(value)
    }
  } else if (value instanceof Date) {
    ms = value.getTime()
  }
  if (!Number.isFinite(ms)) return '—'
  const date = new Date(ms)
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`
}

export function createBubbleDraft(initial = {}) {
  return {
    id: String(initial.id || generateIntentId()),
    content: String(initial.content ?? ''),
    quote: initial.quote || null,
    mentions: Array.isArray(initial.mentions) ? initial.mentions.map((m) => ({ ...m })) : []
  }
}

export function reorderBubbles(list, fromIndex, toIndex) {
  const items = Array.isArray(list) ? [...list] : []
  if (
    !Number.isInteger(fromIndex)
    || !Number.isInteger(toIndex)
    || fromIndex < 0
    || toIndex < 0
    || fromIndex >= items.length
    || toIndex >= items.length
    || fromIndex === toIndex
  ) {
    return items
  }
  const [moved] = items.splice(fromIndex, 1)
  items.splice(toIndex, 0, moved)
  return items
}

export function moveBubbleByOffset(list, index, delta) {
  return reorderBubbles(list, index, index + delta)
}

export function validateScheduledBubbles({ bubbles, isGroup = false }) {
  const list = Array.isArray(bubbles) ? bubbles : []
  if (list.length === 0) {
    return { ok: false, code: 'SCHEDULE_EMPTY_SEGMENTS', message: '请至少添加一条待发送消息' }
  }
  if (list.length > MAX_MULTI_SEND_BUBBLES) {
    return {
      ok: false,
      code: 'SCHEDULE_TOO_MANY_SEGMENTS',
      message: `单次连发最多支持 ${MAX_MULTI_SEND_BUBBLES} 条气泡`
    }
  }

  for (let i = 0; i < list.length; i += 1) {
    const seg = list[i] || {}
    if (typeof seg.content !== 'string' || !seg.content.trim()) {
      return { ok: false, code: 'SCHEDULE_EMPTY_CONTENT', message: `请输入第 ${i + 1} 条消息内容`, index: i }
    }
    const guard = validateSendGuard({
      text: seg.content,
      quote: seg.quote || null,
      mentions: Array.isArray(seg.mentions) ? seg.mentions : [],
      isGroup
    })
    if (!guard.ok) {
      return {
        ok: false,
        code: guard.code,
        message: `第 ${i + 1} 条消息校验失败：${guard.message}`,
        index: i
      }
    }
  }
  return { ok: true, code: '', message: '' }
}

const RECURRENCE_LABELS = Object.freeze({
  once: '单次',
  daily: '每天',
  workdays: '工作日',
  weekly: '每周'
})

export function formatRecurrenceLabel(recurrence) {
  const key = String(recurrence || 'once').trim().toLowerCase()
  return RECURRENCE_LABELS[key] || key || '单次'
}

export function getScheduledJobStateMeta(job = {}) {
  const raw = job?.status
  const isNeedsReview = raw === 'needs_review' || raw === 'outcome_unknown' || job?.needs_review === true
  const reason = String(
    job?.block_reason
    || job?.blocked_reason
    || job?.blockedReason
    || job?.missed_reason
    || job?.last_error_detail
    || job?.error_message
    || job?.errorMessage
    || job?.last_error
    || ''
  ).trim()
  const errorCode = String(
    job?.block_code
    || job?.last_error_code
    || job?.error_code
    || job?.errorCode
    || ''
  ).trim()

  if (isNeedsReview) {
    return {
      key: 'needs_review',
      label: '结果待核实',
      tone: 'warning',
      description: '发送结果未明，已中止后续分段并严禁自动重发，请先在微信客户端确认后人工核销。',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: false,
      canManualRunNow: false,
      canManualReview: true,
      canManualReschedule: false,
      canDelete: false,
      allowAutoResend: false
    }
  }
  if (job?.has_failed_run_receipts === true && ['pending', 'paused', 'blocked', 'missed', 'failed'].includes(raw)) {
    return {
      key: 'partial',
      label: '上次执行未完整结束',
      tone: 'warning',
      description: '上次执行已有分段回执，不会恢复或重新排程整批。',
      reason,
      errorCode,
      canPause: raw === 'pending',
      canResume: false,
      canCancel: raw !== 'failed',
      canManualRunNow: raw === 'blocked' && Number.isInteger(job.last_sent_count) && Number.isInteger(job.total_segments)
        && job.last_sent_count > 0 && job.last_sent_count < job.total_segments,
      canManualReview: false,
      canManualReschedule: false,
      canDelete: raw === 'failed',
      allowAutoResend: false
    }
  }
  if (raw === 'missed') {
    return {
      key: 'missed',
      label: '已错过（待决定）',
      tone: 'warning',
      description: '已错过计划时间，不会自动补发。请选择补发、改期或取消。',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: true,
      canManualRunNow: true,
      canManualReview: false,
      canManualReschedule: true,
      canDelete: false,
      allowAutoResend: false
    }
  }
  if (raw === 'blocked') {
    return {
      key: 'blocked',
      label: '已阻塞',
      tone: 'danger',
      description: '任务已保留，不会自动重试。请核对原因后再处理。',
      reason,
      errorCode,
      canPause: true,
      canResume: job.schedule_type !== 'once',
      canCancel: true,
      canManualRunNow: true,
      canManualReview: false,
      canManualReschedule: true,
      canDelete: false,
      allowAutoResend: false
    }
  }
  if (raw === 'paused') {
    return {
      key: 'paused',
      label: '已暂停',
      tone: 'muted',
      description: '任务已暂停，不会按时触发。已过期的单次任务需要改期后恢复。',
      reason,
      errorCode,
      canPause: false,
      canResume: true,
      canCancel: true,
      canManualRunNow: false,
      canManualReview: false,
      canManualReschedule: !job.has_failed_run_receipts,
      canDelete: false,
      allowAutoResend: false
    }
  }
  if (raw === 'running') {
    return {
      key: 'running',
      label: '发送中',
      tone: 'info',
      description: '正在通过原生发送队列依次投递…',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: false,
      canManualRunNow: false,
      canManualReview: false,
      canManualReschedule: false,
      canDelete: false,
      allowAutoResend: false
    }
  }
  if (raw === 'completed') {
    return {
      key: 'completed',
      label: '已完成',
      tone: 'success',
      description: job?.review_resolution === 'observed_sent' ? '已人工核对发出，旧任务已结束。' : '任务已完成，请以实际回执为准。',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: false,
      canManualRunNow: false,
      canManualReview: false,
      canManualReschedule: false,
      canDelete: true,
      allowAutoResend: false
    }
  }
  if (raw === 'cancelled') {
    return {
      key: 'cancelled',
      label: '已取消',
      tone: 'muted',
      description: job?.review_resolution === 'confirmed_not_sent' ? '已人工核对未发出，旧任务已结束。' : '任务已由用户取消。',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: false,
      canManualRunNow: false,
      canManualReview: false,
      canManualReschedule: false,
      canDelete: true,
      allowAutoResend: false
    }
  }
  if (raw === 'failed') {
    return {
      key: 'failed',
      label: '发送失败',
      tone: 'danger',
      description: '发送被拒绝或失败，未自动重发。',
      reason,
      errorCode,
      canPause: false,
      canResume: false,
      canCancel: false,
      canManualRunNow: false,
      canManualReview: false,
      canManualReschedule: true,
      canDelete: true,
      allowAutoResend: false
    }
  }
  if (raw === 'pending') return {
    key: 'pending',
    label: '待发送',
    tone: 'info',
    description: '已加入本地排程队列，到期时将通过原生发送通道依次发送。',
    reason,
    errorCode,
    canPause: true,
    canResume: false,
    canCancel: true,
    canManualRunNow: false,
    canManualReview: false,
    canManualReschedule: true,
    canDelete: false,
    allowAutoResend: false
  }
  return {
    key: 'invalid',
    label: '任务状态无效',
    tone: 'danger',
    description: '无法识别任务状态，不能对这条记录执行操作。',
    reason: '',
    errorCode: '',
    canPause: false,
    canResume: false,
    canCancel: false,
    canManualRunNow: false,
    canManualReview: false,
    canManualReschedule: false,
    canDelete: false,
    allowAutoResend: false
  }
}
