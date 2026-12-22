<template>
  <section
    ref="popoverRef"
    class="today-overview-popover glass-modal-panel theme-scope fixed z-[150] overflow-hidden rounded-[18px]"
    role="dialog"
    aria-label="今日概览"
    data-testid="today-overview-popover"
    :style="popoverStyle"
    @click.stop
  >
    <header class="overview-header">
      <div class="min-w-0">
        <div class="overview-title-row">
          <h3>今日概览</h3>
          <span class="overview-date" data-testid="overview-today-date">{{ todayLabel }}</span>
        </div>
        <p class="overview-subtitle">本地确定性统计 · 零模型调用 · 各模块独立计数</p>
      </div>
      <div class="overview-header-actions">
        <button
          type="button"
          class="overview-icon-btn key-glass key-glass-btn"
          data-testid="overview-refresh"
          :disabled="anyLoading || suspended || privacyMode"
          @click="loadAll"
        >
          <span class="overview-btn-content"><RefreshCw :size="13" aria-hidden="true" /><span>刷新</span></span>
        </button>
        <button
          type="button"
          class="overview-icon-btn key-glass key-glass-btn"
          aria-label="关闭今日概览"
          data-testid="overview-close"
          @click="emit('close')"
        >
          <span class="overview-btn-content"><X :size="15" aria-hidden="true" /></span>
        </button>
      </div>
    </header>

    <div class="overview-body">
      <p v-if="lockedMessage" class="overview-locked" role="alert" data-testid="overview-locked-alert">
        {{ lockedMessage }}
      </p>

      <template v-else>
        <!-- ① 私聊 / 群 @ 回顾（01） -->
        <article class="overview-card bento-card" data-testid="overview-section-review">
          <div class="overview-card-head">
            <h4>私聊 / 群 @ 回顾</h4>
            <button
              type="button"
              class="overview-jump key-glass key-glass-btn"
              data-testid="overview-jump-review"
              @click="jumpReview"
            >
              <span class="overview-btn-content"><span>消息回顾</span><ChevronRight :size="13" aria-hidden="true" /></span>
            </button>
          </div>
          <p v-if="review.loading" class="overview-status" role="status">正在读取今日消息回顾…</p>
          <template v-else>
            <dl class="overview-metrics">
              <div class="overview-metric-row">
                <dt>私聊来信（最后一条来自对方）</dt>
                <dd>
                  <span v-if="review.direct.error" class="overview-error" role="alert" data-testid="overview-review-direct-error">
                    私聊回顾读取失败：{{ review.direct.error }}
                  </span>
                  <strong v-else-if="review.direct.count !== null" data-testid="overview-review-direct-count">
                    {{ formatReviewCount(review.direct) }} 条
                  </strong>
                </dd>
              </div>
              <div class="overview-metric-row">
                <dt>群里直接 @ 我</dt>
                <dd>
                  <span v-if="review.mentions.error" class="overview-error" role="alert" data-testid="overview-review-mentions-error">
                    群 @ 回顾读取失败：{{ review.mentions.error }}
                  </span>
                  <strong v-else-if="review.mentions.count !== null" data-testid="overview-review-mentions-count">
                    {{ formatReviewCount(review.mentions) }} 条
                  </strong>
                </dd>
              </div>
            </dl>
            <p v-if="reviewTotalText !== null" class="overview-footnote" data-testid="overview-review-total">
              今日回顾小计：{{ reviewTotalText }} 条（仅本地快照事实，不代表未读）
            </p>
            <p v-if="reviewUnknownTotal > 0" class="overview-warning" role="status">
              另有 {{ reviewUnknownTotal }} 条无法确认收发方向或提及对象，未列入计数。
            </p>
            <button
              v-if="reviewHasError"
              type="button"
              class="overview-retry key-glass key-glass-btn"
              data-testid="overview-retry-review"
              @click="loadReview"
            >
              <span>重试消息回顾</span>
            </button>
          </template>
        </article>

        <!-- ② 自动回复待审批 / 待核对（03） -->
        <article class="overview-card bento-card" data-testid="overview-section-auto-reply">
          <div class="overview-card-head">
            <h4>自动回复待审批 / 待核对</h4>
            <button
              type="button"
              class="overview-jump key-glass key-glass-btn"
              data-testid="overview-jump-auto-reply"
              @click="jumpAutoReply"
            >
              <span class="overview-btn-content"><span>自动回复</span><ChevronRight :size="13" aria-hidden="true" /></span>
            </button>
          </div>
          <p v-if="autoReply.loading" class="overview-status" role="status">正在读取自动回复待办…</p>
          <template v-else-if="autoReply.error">
            <p class="overview-error" role="alert" data-testid="overview-auto-reply-error">
              自动回复读取失败：{{ autoReply.error }}
            </p>
            <button
              type="button"
              class="overview-retry key-glass key-glass-btn"
              data-testid="overview-retry-auto-reply"
              @click="loadAutoReply"
            >
              <span>重试自动回复</span>
            </button>
          </template>
          <dl v-else-if="autoReply.counts" class="overview-metrics">
            <div class="overview-metric-row">
              <dt>待审批</dt>
              <dd><strong data-testid="overview-approval-count">{{ autoReply.counts.awaiting_approval }} 项</strong></dd>
            </div>
            <div class="overview-metric-row">
              <dt>发送待核对</dt>
              <dd><strong data-testid="overview-needs-review-count">{{ autoReply.counts.needs_review }} 项</strong></dd>
            </div>
            <div class="overview-metric-row">
              <dt>暂停会话（另列）</dt>
              <dd><span data-testid="overview-paused-count">{{ autoReply.counts.paused }} 个</span></dd>
            </div>
          </dl>
        </article>

        <!-- ③ 今日到期提醒与定时消息（26） -->
        <article class="overview-card bento-card" data-testid="overview-section-schedule">
          <div class="overview-card-head">
            <h4>今日到期提醒与定时消息</h4>
            <button
              type="button"
              class="overview-jump key-glass key-glass-btn"
              data-testid="overview-jump-matters"
              @click="jumpMatters"
            >
              <span class="overview-btn-content"><span>事项与月历</span><ChevronRight :size="13" aria-hidden="true" /></span>
            </button>
          </div>
          <p v-if="schedule.loading" class="overview-status" role="status">正在读取今日提醒与排程…</p>
          <template v-else>
            <dl class="overview-metrics">
              <div class="overview-metric-row">
                <dt>今日到期提醒</dt>
                <dd>
                  <span v-if="schedule.reminders.error" class="overview-error" role="alert" data-testid="overview-reminders-error">
                    事项提醒读取失败：{{ schedule.reminders.error }}
                  </span>
                  <strong v-else-if="schedule.reminders.count !== null" data-testid="overview-reminders-count">
                    {{ schedule.reminders.count }} 项
                  </strong>
                </dd>
              </div>
              <div class="overview-metric-row">
                <dt>今日定时消息</dt>
                <dd>
                  <span v-if="schedule.jobs.error" class="overview-error" role="alert" data-testid="overview-scheduled-error">
                    定时消息读取失败：{{ schedule.jobs.error }}
                  </span>
                  <strong v-else-if="schedule.jobs.count !== null" data-testid="overview-scheduled-count">
                    {{ schedule.jobs.count }} 条
                  </strong>
                </dd>
              </div>
            </dl>
            <button
              v-if="scheduleHasError"
              type="button"
              class="overview-retry key-glass key-glass-btn"
              data-testid="overview-retry-schedule"
              @click="loadSchedule"
            >
              <span>重试提醒与排程</span>
            </button>
          </template>
        </article>
      </template>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ChevronRight, RefreshCw, X } from '@lucide/vue'
import { useAiApi } from '~/composables/useAiApi'
import { useApi } from '~/composables/useApi'
import { useMattersApi } from '~/composables/useMattersApi'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { localDate } from '~/composables/useTimeMachine'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal } from '~/utils/modal'

const props = defineProps({
  account: { type: String, required: true },
  privacyMode: { type: Boolean, default: false },
  suspended: { type: Boolean, default: false },
  anchorEl: { type: Object, default: null },
})

const emit = defineEmits(['close', 'locked', 'open-review', 'open-auto-reply', 'open-matters'])

const api = useApi()
const popoverRef = ref(null)
const popoverStyle = ref({})
const todayLabel = ref(localDate())
const lockedMessage = ref('')

const review = reactive({
  loading: false,
  direct: { count: null, hasMore: false, unknown: 0, error: '' },
  mentions: { count: null, hasMore: false, unknown: 0, error: '' },
})

const autoReply = reactive({
  loading: false,
  counts: null,
  error: '',
})

const schedule = reactive({
  loading: false,
  reminders: { count: null, error: '' },
  jobs: { count: null, error: '' },
})

let generation = 0
let reviewController = null
let autoReplyController = null
let scheduleController = null

const anyLoading = computed(() => review.loading || autoReply.loading || schedule.loading)
const reviewHasError = computed(() => Boolean(review.direct.error || review.mentions.error))
const reviewUnknownTotal = computed(() => (review.direct.unknown || 0) + (review.mentions.unknown || 0))
const reviewTotalText = computed(() => {
  if (reviewHasError.value || review.direct.count === null || review.mentions.count === null) return null
  const sum = review.direct.count + review.mentions.count
  return `${sum}${review.direct.hasMore || review.mentions.hasMore ? '+' : ''}`
})
const scheduleHasError = computed(() => Boolean(schedule.reminders.error || schedule.jobs.error))

function formatReviewCount(part) {
  return `${part.count}${part.hasMore ? '+' : ''}`
}

function isLockedError(cause) {
  return Boolean(
    cause && (
      cause.status === 423
      || cause.statusCode === 423
      || cause.response?.status === 423
      || cause.code === 'APP_LOCK_LOCKED'
      || cause.data?.code === 'APP_LOCK_LOCKED'
    )
  )
}

function errorDetail(cause, fallback) {
  if (typeof cause?.data?.detail === 'string' && cause.data.detail.trim()) return cause.data.detail.trim()
  if (typeof cause?.message === 'string' && cause.message.trim()) return cause.message.trim()
  return fallback
}

function stampDate(seconds) {
  if (!Number.isFinite(seconds)) throw new Error('任务时间无效')
  const date = new Date(seconds * 1000)
  if (!Number.isFinite(date.getTime())) throw new Error('任务日期无效')
  return localDate(date)
}

function abortAll() {
  reviewController?.abort()
  reviewController = null
  autoReplyController?.abort()
  autoReplyController = null
  scheduleController?.abort()
  scheduleController = null
}

function resetData() {
  review.loading = false
  review.direct = { count: null, hasMore: false, unknown: 0, error: '' }
  review.mentions = { count: null, hasMore: false, unknown: 0, error: '' }
  autoReply.loading = false
  autoReply.counts = null
  autoReply.error = ''
  schedule.loading = false
  schedule.reminders = { count: null, error: '' }
  schedule.jobs = { count: null, error: '' }
}

function handleLockedResponse(cause) {
  generation++
  abortAll()
  resetData()
  lockedMessage.value = errorDetail(cause, '应用已锁定，今日概览内容已清空，请解锁后重试。')
  emit('locked')
}

function isCurrentScope(token, account, signal) {
  return (
    token === generation
    && !signal.aborted
    && props.account === account
    && !props.privacyMode
    && !props.suspended
    && !lockedMessage.value
  )
}

async function readReviewView(account, view, signal) {
  const data = await api.reviewChatMessages({ account, view, days: 1, signal })
  if (data?.account !== account || data.days !== 1 || data.view !== view) {
    throw new Error('回顾结果与当前账号或筛选条件不一致')
  }
  if (data.status !== 'success') {
    throw new Error(data.message || '消息回顾索引不可用')
  }
  if (!Array.isArray(data.items)) {
    throw new Error('消息回顾响应格式无效')
  }
  return {
    count: data.items.length,
    hasMore: Boolean(data.nextCursor),
    unknown: Number.isSafeInteger(data.coverage?.unknown) && data.coverage.unknown > 0 ? data.coverage.unknown : 0,
    error: '',
  }
}

async function loadReview() {
  const account = props.account
  if (!account || props.privacyMode || props.suspended) return
  reviewController?.abort()
  const controller = reviewController = new AbortController()
  const { signal } = controller
  const token = generation
  lockedMessage.value = ''
  review.loading = true
  review.direct = { count: null, hasMore: false, unknown: 0, error: '' }
  review.mentions = { count: null, hasMore: false, unknown: 0, error: '' }

  const results = await Promise.allSettled([
    readReviewView(account, 'direct', signal),
    readReviewView(account, 'mentions', signal),
  ])
  if (!isCurrentScope(token, account, signal)) return
  const locked = results.find(res => res.status === 'rejected' && isLockedError(res.reason))
  if (locked) {
    handleLockedResponse(locked.reason)
    return
  }
  const [directRes, mentionsRes] = results
  review.direct = directRes.status === 'fulfilled'
    ? directRes.value
    : { count: null, hasMore: false, unknown: 0, error: errorDetail(directRes.reason, '读取失败') }
  review.mentions = mentionsRes.status === 'fulfilled'
    ? mentionsRes.value
    : { count: null, hasMore: false, unknown: 0, error: errorDetail(mentionsRes.reason, '读取失败') }
  review.loading = false
}

async function loadAutoReply() {
  const account = props.account
  if (!account || props.privacyMode || props.suspended) return
  autoReplyController?.abort()
  const controller = autoReplyController = new AbortController()
  const { signal } = controller
  const token = generation
  lockedMessage.value = ''
  autoReply.loading = true
  autoReply.counts = null
  autoReply.error = ''

  try {
    const aiApi = useAiApi()
    const result = await aiApi.request('/auto-reply/inbox', {
      query: { account },
      signal,
      retry: 0,
    })
    if (!isCurrentScope(token, account, signal)) return
    const keys = ['awaiting_approval', 'needs_review', 'paused']
    if (result?.account !== account
        || keys.some(key => !Number.isSafeInteger(result.counts?.[key]) || result.counts[key] < 0)) {
      throw new Error('收件箱计数与当前账号不匹配')
    }
    autoReply.counts = {
      awaiting_approval: result.counts.awaiting_approval,
      needs_review: result.counts.needs_review,
      paused: result.counts.paused,
    }
  } catch (cause) {
    if (!isCurrentScope(token, account, signal)) return
    if (isLockedError(cause)) {
      handleLockedResponse(cause)
      return
    }
    autoReply.counts = null
    autoReply.error = errorDetail(cause, '读取失败')
  } finally {
    if (token === generation && !signal.aborted && !lockedMessage.value) autoReply.loading = false
  }
}

async function readTodayReminders(account, today, signal) {
  const matters = useMattersApi()
  const items = await matters.list(account, { signal })
  let count = 0
  for (const item of items) {
    if (!item.reminder_enabled || item.status === 'done') continue
    if (stampDate(item.due_at) === today) count += 1
  }
  return count
}

async function readTodayScheduled(account, today, signal) {
  const monthPrefix = today.slice(0, 7)
  const [year, month] = monthPrefix.split('-').map(Number)
  const result = await api.scheduledCalendar(account, year, month, signal)
  if (result?.account !== account || result.year !== year || result.month !== month || !Array.isArray(result.jobs)) {
    throw new Error('排程响应与当前账号或月份不一致')
  }
  let count = 0
  for (const job of result.jobs) {
    const jobDate = stampDate(job.planned_at)
    if (job.account !== account || !job.job_id || !job.username || !jobDate.startsWith(monthPrefix)) {
      throw new Error('排程任务与当前账号或月份不一致')
    }
    if (jobDate === today) count += 1
  }
  return count
}

async function loadSchedule() {
  const account = props.account
  if (!account || props.privacyMode || props.suspended) return
  scheduleController?.abort()
  const controller = scheduleController = new AbortController()
  const { signal } = controller
  const token = generation
  const today = todayLabel.value = localDate()
  lockedMessage.value = ''
  schedule.loading = true
  schedule.reminders = { count: null, error: '' }
  schedule.jobs = { count: null, error: '' }

  const results = await Promise.allSettled([
    readTodayReminders(account, today, signal),
    readTodayScheduled(account, today, signal),
  ])
  if (!isCurrentScope(token, account, signal)) return
  const locked = results.find(res => res.status === 'rejected' && isLockedError(res.reason))
  if (locked) {
    handleLockedResponse(locked.reason)
    return
  }
  const [reminderRes, jobRes] = results
  schedule.reminders = reminderRes.status === 'fulfilled'
    ? { count: reminderRes.value, error: '' }
    : { count: null, error: errorDetail(reminderRes.reason, '读取失败') }
  schedule.jobs = jobRes.status === 'fulfilled'
    ? { count: jobRes.value, error: '' }
    : { count: null, error: errorDetail(jobRes.reason, '读取失败') }
  schedule.loading = false
}

function loadAll() {
  if (!props.account || props.privacyMode || props.suspended) return
  todayLabel.value = localDate()
  lockedMessage.value = ''
  void loadReview()
  void loadAutoReply()
  void loadSchedule()
}

function jumpReview() {
  if (props.privacyMode || props.suspended || !props.account) return
  emit('open-review')
  emit('close')
}

function jumpAutoReply() {
  if (props.privacyMode || props.suspended || !props.account) return
  const counts = autoReply.counts
  const target = counts?.awaiting_approval > 0
    ? { account: props.account, reply_stage: 'approval', reply_id: '' }
    : counts?.needs_review > 0
      ? { account: props.account, reply_stage: 'needs_review', reply_id: '' }
      : null
  emit('open-auto-reply', target)
  if (typeof useState === 'function') {
    useSettingsDialog().openDialog('auto-reply', target)
  }
  emit('close')
}

function jumpMatters() {
  if (props.privacyMode || props.suspended || !props.account) return
  emit('open-matters', { account: props.account })
  emit('close')
  if (typeof navigateTo === 'function') {
    void navigateTo('/matters')
  }
}

function updatePosition() {
  if (typeof window === 'undefined') return
  const viewportWidth = Math.max(window.innerWidth || 0, 320)
  const margin = 12
  const width = Math.min(360, Math.max(260, viewportWidth - margin * 2))
  const anchor = props.anchorEl
  if (anchor && typeof anchor.getBoundingClientRect === 'function') {
    const rect = anchor.getBoundingClientRect()
    let left = rect.left
    const maxLeft = viewportWidth - margin - width
    if (left > maxLeft) left = Math.max(margin, maxLeft)
    popoverStyle.value = {
      left: `${Math.round(Math.max(margin, left))}px`,
      top: `${Math.round(Math.max(margin, rect.bottom + 8))}px`,
      width: `${Math.round(width)}px`,
    }
    return
  }
  popoverStyle.value = {
    left: `${margin}px`,
    top: '64px',
    width: `${Math.round(width)}px`,
  }
}

function onOutsideClick(event) {
  const target = event?.target
  if (!target) return
  if (popoverRef.value?.contains(target)) return
  if (props.anchorEl?.contains?.(target)) return
  emit('close')
}

function onKeydown(event) {
  if (event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal()) return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}

watch(
  [() => props.account, () => props.privacyMode, () => props.suspended],
  ([account, isPrivate, isBlocked]) => {
    generation++
    abortAll()
    resetData()
    lockedMessage.value = ''
    if (!account || isPrivate || isBlocked) {
      if (isPrivate || isBlocked) emit('close')
      return
    }
    loadAll()
  },
  { immediate: true, flush: 'sync' }
)

onMounted(() => {
  void nextTick(updatePosition)
  if (typeof window !== 'undefined') {
    window.addEventListener('resize', updatePosition)
    document.addEventListener('click', onOutsideClick)
    document.addEventListener('keydown', onKeydown)
  }
})

onBeforeUnmount(() => {
  generation++
  abortAll()
  resetData()
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', updatePosition)
    document.removeEventListener('click', onOutsideClick)
    document.removeEventListener('keydown', onKeydown)
  }
})
</script>

<style scoped>
.today-overview-popover {
  color: var(--txt-1, #132921);
  border-radius: 18px;
  max-height: min(82vh, 560px);
  display: flex;
  flex-direction: column;
}
.overview-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px 10px;
  border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}
.overview-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}
.overview-title-row h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  color: var(--txt-1, #132921);
}
.overview-date {
  font-size: 11px;
  color: var(--txt-3, #69837a);
  font-variant-numeric: tabular-nums;
}
.overview-subtitle {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--txt-3, #69837a);
}
.overview-header-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.overview-btn-content {
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.overview-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 4px 9px;
  border-radius: 999px;
  color: var(--txt-1, #132921);
  font-size: 12px;
  cursor: pointer;
}
.overview-icon-btn:disabled {
  opacity: 0.48;
  cursor: default;
}
.overview-body {
  padding: 10px 12px 12px;
  display: grid;
  gap: 10px;
  overflow-y: auto;
}
.overview-locked {
  margin: 0;
  padding: 12px;
  border-radius: 12px;
  background: rgba(185, 28, 28, 0.1);
  color: var(--danger-color, #dc2626);
  font-size: 13px;
}
.overview-card {
  border-radius: 15px;
  padding: 10px 12px;
  display: grid;
  gap: 6px;
}
.overview-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.overview-card-head h4 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--txt-1, #132921);
}
.overview-jump {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  color: var(--accent, #0e8254);
  padding: 3px 8px;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}
.overview-jump:focus-visible,
.overview-icon-btn:focus-visible,
.overview-retry:focus-visible {
  outline: 2px solid var(--accent, #0e8254);
  outline-offset: 2px;
}
.overview-metrics {
  margin: 0;
  display: grid;
  gap: 4px;
}
.overview-metric-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}
.overview-metric-row dt {
  color: var(--txt-2, #466359);
}
.overview-metric-row dd {
  margin: 0;
  text-align: right;
  font-variant-numeric: tabular-nums;
  color: var(--txt-1, #132921);
}
.overview-status,
.overview-footnote {
  margin: 0;
  font-size: 11px;
  color: var(--txt-3, #69837a);
}
.overview-warning {
  margin: 0;
  font-size: 11px;
  color: var(--ai-accent, #b5611a);
}
.overview-error {
  margin: 0;
  font-size: 12px;
  color: var(--danger-color, #dc2626);
  overflow-wrap: anywhere;
}
.overview-retry {
  justify-self: start;
  padding: 4px 10px;
  border-radius: 999px;
  color: var(--txt-1, #132921);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.overview-retry:hover {
  color: var(--accent, #0e8254);
}
</style>
