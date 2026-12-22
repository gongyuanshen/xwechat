<template>
  <div class="task-calendar">
    <div>
      <MonthGrid label="事项月历" :month="month" :selected="day" :counts="counts"
        :loading="loading" :incomplete="!!errors.length" allow-empty @month="changeMonth" @select="day = $event" />
      <div class="calendar-layers" role="group" aria-label="月历图层">
        <button
          type="button"
          class="layer-toggle"
          data-testid="toggle-follow-windows"
          :aria-pressed="showFollowWindows"
          :disabled="suspended || privacyMode"
          @click="showFollowWindows = !showFollowWindows"
        >
          <span>{{ showFollowWindows ? '隐藏主动跟进窗口' : '叠加主动跟进窗口' }}</span>
          <span class="layer-tag">只读</span>
        </button>
        <span v-if="privacyMode" class="layer-note" data-testid="follow-window-privacy-note">隐私模式下已清空并停用主动跟进窗口图层。</span>
        <span v-else-if="showFollowWindows" class="layer-note">按联系人下次最早可跟进本地时间只读展示，不触发发送或模型调用。</span>
      </div>
      <p class="hint">提醒按到期日列出。定时消息每个任务只列一次，优先显示下一次执行时间，已停止的任务标出原定时间。开启主动跟进窗口图层后，将以独立文字标签叠加显示。</p>
    </div>
    <section aria-label="当天安排">
      <strong>{{ day }} · {{ errors.length ? '已确认 ' : '' }}{{ current.length }} 项</strong>
      <p v-if="currentBreakdown.length" class="kind-summary" data-testid="calendar-day-breakdown">
        <span v-for="part in currentBreakdown" :key="part.type" class="kind-chip" :data-kind="part.type">
          {{ part.kind }} {{ part.count }}
        </span>
      </p>
      <p v-if="suspended" role="status" data-testid="calendar-suspended-notice">桌面已锁定或服务正在切换，安排读取已暂停。</p>
      <template v-else>
        <p v-for="failure in errors" :key="failure" role="alert" :class="{ 'privacy-blur': privacyMode }">{{ failure }}</p>
        <p v-if="loading" role="status">正在读取安排…</p>
        <p v-else-if="!errors.length && !current.length" class="hint">当天没有安排。</p>
        <button
          v-for="entry in current"
          :key="entry.key"
          type="button"
          class="entry"
          :class="{ 'entry--followup': entry.entryType === 'followup' }"
          :data-entry-kind="entry.entryType"
          @click="openEntry(entry)"
        >
          <span>{{ entry.original ? '原定 ' : '' }}{{ entry.time }} · {{ entry.kind }} · {{ entry.status }}</span>
          <strong :class="{ 'privacy-blur': privacyMode }">{{ entry.title }}</strong>
        </button>
      </template>
    </section>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useAiApi } from '~/composables/useAiApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useMattersApi } from '~/composables/useMattersApi'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { localDate } from '~/composables/useTimeMachine'
import { getScheduledJobStateMeta } from '~/utils/scheduledSend'
import MonthGrid from './MonthGrid.vue'

const props = defineProps({ account: String, privacyMode: Boolean, revision: Number })
const emit = defineEmits(['open', 'open-followup'])
const matters = useMattersApi()
const api = useApi()
const suspended = useDesktopSuspended()
const day = ref(localDate())
const month = computed(() => day.value.slice(0, 7))
const baseRows = ref([]), baseLoading = ref(false), baseErrors = ref([])
const showFollowWindows = ref(false)
const followRows = ref([]), followLoading = ref(false), followError = ref('')
let baseController = null
let followController = null
const rows = computed(() => [...baseRows.value, ...followRows.value].sort((a, b) => a.seconds - b.seconds))
const errors = computed(() => [...baseErrors.value, ...(followError.value ? [followError.value] : [])])
const loading = computed(() => baseLoading.value || followLoading.value)
const current = computed(() => rows.value.filter(row => row.date === day.value))
const currentBreakdown = computed(() => {
  const order = [
    { type: 'matter', kind: '事项提醒' },
    { type: 'schedule', kind: '定时消息' },
    { type: 'followup', kind: '主动跟进窗口' },
  ]
  return order
    .map(item => ({ ...item, count: current.value.filter(row => row.entryType === item.type).length }))
    .filter(item => item.count > 0)
})
const counts = computed(() => {
  const result = {}
  for (const row of rows.value) result[row.date] = (result[row.date] || 0) + 1
  return result
})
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
function changeMonth(value) {
  const today = localDate()
  day.value = today.startsWith(value) ? today : value + '-01'
}
function stamp(seconds) {
  if (!Number.isFinite(seconds)) throw new Error('任务时间无效')
  const date = new Date(seconds * 1000)
  if (!Number.isFinite(date.getTime())) throw new Error('任务日期无效')
  return { seconds, date: localDate(date), time: date.toTimeString().slice(0, 5) }
}
async function readReminders(account, month, signal) {
  const items = await matters.list(account, { signal })
  return items.filter(item => item.reminder_enabled && item.status !== 'done').map(item => ({
    ...stamp(item.due_at), key: 'matter:' + item.id, entryType: 'matter', kind: '事项提醒', title: item.title,
    target: { account, matter_id: item.id },
    status: item.notified_revision === item.reminder_revision ? '已入队' : item.status === 'in_progress' ? '进行中' : '待办',
  })).filter(item => item.date.startsWith(month))
}
async function readSchedules(account, month, signal) {
  const [year, number] = month.split('-').map(Number)
  const result = await api.scheduledCalendar(account, year, number, signal)
  if (result?.account !== account || result.year !== year || result.month !== number || !Array.isArray(result.jobs)) {
    throw new Error('排程响应与当前账号或月份不一致')
  }
  return result.jobs.map(job => {
    const when = stamp(job.planned_at)
    if (job.account !== account || !job.job_id || !job.username || !when.date.startsWith(month)) {
      throw new Error('排程任务与当前账号或月份不一致')
    }
    return {
      ...when, key: 'schedule:' + job.job_id, entryType: 'schedule', kind: '定时消息', title: job.display_name || job.username,
      status: getScheduledJobStateMeta(job).label, original: job.original_time,
      target: { account, username: job.username, scheduled_job_id: job.job_id },
    }
  })
}
async function readFollowWindows(account, month, signal) {
  const [year, number] = month.split('-').map(Number)
  const aiApi = useAiApi()
  const result = await aiApi.request('/auto-reply/follow-windows', {
    query: { account, year, month: number },
    signal,
    retry: 0,
  })
  if (result?.account !== account || result.year !== year || result.month !== number || !Array.isArray(result.items)) {
    throw new Error('主动跟进窗口响应与当前账号或月份不一致')
  }
  return result.items.map(item => {
    const when = stamp(item.earliest_at)
    if (item.account !== account || !item.session_id || !item.target_name || !when.date.startsWith(month)
        || (typeof item.local_date === 'string' && item.local_date !== when.date)) {
      throw new Error('主动跟进窗口记录与当前账号或月份不一致')
    }
    const range = item.window_start && item.window_end ? `（${item.window_start}–${item.window_end}）` : ''
    return {
      ...when,
      key: 'followup:' + item.session_id,
      entryType: 'followup',
      kind: '主动跟进窗口',
      title: item.target_name,
      status: `${item.eligible_now ? '当前可跟进' : '最早可跟进'}${range}`,
      target: { account, session_id: item.session_id, follow_window: true },
    }
  })
}
function openEntry(entry) {
  if (suspended.value || entry.target?.account !== props.account) return
  if (entry.entryType === 'followup') {
    if (props.privacyMode) return
    emit('open-followup', entry.target)
    if (typeof useState === 'function') {
      useSettingsDialog().openDialog('auto-reply', {
        account: entry.target.account,
        reply_stage: 'paused',
        inbox: true,
        session_id: entry.target.session_id,
      })
    }
    return
  }
  emit('open', entry.target)
}
watch([() => props.privacyMode, suspended], ([isPrivate, isBlocked]) => {
  if (isPrivate || isBlocked) {
    showFollowWindows.value = false
    followRows.value = []
    followError.value = ''
    followLoading.value = false
  }
}, { immediate: true, flush: 'sync' })
watch([() => props.account, month, () => props.revision, suspended], async ([account, value, _revision, isBlocked], _, cleanup) => {
  const controller = baseController = new AbortController()
  const { signal } = controller
  cleanup(() => {
    controller.abort()
    if (baseController === controller) baseController = null
  })
  baseRows.value = []
  baseErrors.value = []
  baseLoading.value = false
  if (!account || isBlocked) return
  baseLoading.value = true
  const results = await Promise.allSettled([readReminders(account, value, signal), readSchedules(account, value, signal)])
  if (signal.aborted) return
  if (results.some(res => res.status === 'rejected' && isLockedError(res.reason))) {
    followController?.abort()
    baseRows.value = []
    followRows.value = []
    followLoading.value = false
    results.forEach((result, index) => {
      if (result.status === 'rejected') {
        baseErrors.value.push(`${index === 0 ? '事项提醒' : '定时消息'}读取失败：${result.reason.message}`)
      }
    })
    baseLoading.value = false
    return
  }
  const entries = []
  results.forEach((result, index) => {
    if (result.status === 'fulfilled') entries.push(...result.value)
    else baseErrors.value.push(`${index === 0 ? '事项提醒' : '定时消息'}读取失败：${result.reason.message}`)
  })
  baseRows.value = entries.sort((a, b) => a.seconds - b.seconds)
  baseLoading.value = false
}, { immediate: true, flush: 'sync' })
watch(
  [() => props.account, month, () => props.revision, showFollowWindows, () => props.privacyMode, suspended],
  async ([account, value, _revision, enabled, isPrivate, isBlocked], _, cleanup) => {
    const controller = followController = new AbortController()
    const { signal } = controller
    cleanup(() => {
      controller.abort()
      if (followController === controller) followController = null
    })
    followRows.value = []
    followError.value = ''
    followLoading.value = false
    if (!enabled || !account || isPrivate || isBlocked) return
    followLoading.value = true
    try {
      const entries = await readFollowWindows(account, value, signal)
      if (signal.aborted) return
      followRows.value = entries.sort((a, b) => a.seconds - b.seconds)
    } catch (cause) {
      if (signal.aborted) return
      followRows.value = []
      if (isLockedError(cause)) {
        baseController?.abort()
        baseRows.value = []
        baseLoading.value = false
      }
      followError.value = `主动跟进窗口读取失败：${cause?.message || '读取失败'}`
    } finally {
      if (!signal.aborted) followLoading.value = false
    }
  },
  { immediate: true, flush: 'sync' }
)
</script>

<style scoped>
.task-calendar { display:grid; grid-template-columns:minmax(280px,440px) minmax(250px,1fr); align-items:start; gap:28px; padding:24px; overflow:auto; }
.calendar-layers { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-top:14px; }
.layer-toggle { display:inline-flex; align-items:center; gap:6px; padding:5px 10px; border:1px solid var(--app-border); border-radius:999px; background:var(--app-surface-bg); color:inherit; font-size:12px; cursor:pointer; }
.layer-toggle[aria-pressed="true"] { border-color:var(--app-accent); background:rgba(7,193,96,.1); color:var(--app-accent); font-weight:600; }
.layer-toggle:disabled { opacity:.55; cursor:default; }
.layer-tag { font-size:10px; padding:1px 5px; border-radius:999px; border:1px solid currentColor; opacity:.85; }
.layer-note { color:var(--app-text-secondary); font-size:12px; }
.hint { color:var(--app-text-secondary); font-size:13px; margin-top:16px; }
.kind-summary { display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }
.kind-chip { font-size:11px; padding:2px 8px; border-radius:999px; background:var(--app-surface-muted); color:var(--app-text-secondary); }
.kind-chip[data-kind="followup"] { border:1px solid rgba(7,193,96,.35); color:var(--app-accent); }
.entry { display:grid; text-align:left; gap:4px; width:100%; padding:12px; margin-top:10px; color:inherit; background:var(--app-surface-bg); border:1px solid var(--app-border); border-radius:8px; cursor:pointer; overflow-wrap:anywhere; }
.entry--followup { border-style:dashed; }
.entry span { font-size:12px; color:var(--app-text-secondary); }
.entry:hover,.entry:focus-visible { border-color:var(--app-accent); }
[role=alert] { color:var(--danger-color,#b91c1c); }
@container matters (max-width:660px) { .task-calendar { grid-template-columns:1fr; padding:14px; } }
</style>
