<template>
  <dialog
    v-if="open"
    ref="panel"
    class="schedule-send-popover glass-modal-panel theme-scope m-auto rounded-[20px]"
    aria-label="定时与连发消息"
    data-testid="schedule-send-popover"
    @cancel.prevent="$emit('close')"
    @keydown.stop
    @click.stop
  >
    <!-- Header & Tabs -->
    <div class="schedule-header flex items-center justify-between gap-2 px-4 py-3">
      <div class="schedule-tablist frosted-track flex items-center gap-1 rounded-full p-0.5" role="tablist" aria-label="定时连发视图">
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'compose'"
          class="schedule-tab rounded-full px-3 py-1 text-xs font-medium transition-colors"
          :class="activeTab === 'compose' ? 'key-glass key-glass-accent key-glass-btn schedule-tab--active' : ''"
          data-testid="schedule-tab-compose"
          @click="openComposer"
        >
          <span>定时 / 连发编排</span>
        </button>
        <button
          type="button"
          role="tab"
          :aria-selected="activeTab === 'jobs'"
          class="schedule-tab inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-colors"
          :class="activeTab === 'jobs' ? 'key-glass key-glass-accent key-glass-btn schedule-tab--active' : ''"
          data-testid="schedule-tab-jobs"
          @click="openJobsTab"
        >
          <span class="inline-flex items-center gap-1.5">
            <span>排程队列</span>
            <span
              v-if="attentionJobCount > 0"
              class="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-semibold text-white tabular-nums"
              data-testid="schedule-attention-badge"
            >{{ attentionJobCount }}</span>
            <span
              v-else-if="activeJobCount > 0"
              class="schedule-active-count rounded-full px-1.5 py-0.2 text-[10px] font-semibold tabular-nums"
            >{{ activeJobCount }}</span>
          </span>
        </button>
      </div>

      <button
        type="button"
        class="schedule-close-btn key-glass key-glass-btn flex h-7 w-7 items-center justify-center rounded-full text-sm"
        aria-label="关闭定时连发面板"
        data-testid="schedule-close-btn"
        @click="$emit('close')"
      >
        <span>×</span>
      </button>
    </div>

    <!-- Tab 1: Compose Schedule / Multi-send -->
    <div v-if="activeTab === 'compose'" class="p-4 space-y-3" data-testid="schedule-compose-panel">
      <p v-if="jobsError" class="schedule-error-text text-xs" role="alert">
        {{ jobsError }}。请在排程队列中刷新后再创建。
      </p>
      <!-- Preset buttons -->
      <div class="space-y-1.5">
        <div class="schedule-label text-xs font-medium">快捷时间</div>
        <div class="flex flex-wrap gap-1.5" data-testid="schedule-presets">
          <button
            v-for="preset in presets"
            :key="preset.id"
            type="button"
            class="schedule-chip rounded-full px-3 py-1 text-xs transition-colors"
            :class="selectedPresetId === preset.id ? 'key-glass key-glass-accent key-glass-btn schedule-chip--active' : 'bento-card'"
            :data-preset-id="preset.id"
            :aria-pressed="selectedPresetId === preset.id"
            :disabled="submitting"
            data-testid="schedule-preset-btn"
            @click="applyPreset(preset.id)"
          >
            <span>{{ preset.label }}</span>
          </button>
        </div>
      </div>

      <!-- Custom time & recurrence -->
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <label class="space-y-1 text-xs">
          <span class="schedule-label block font-medium">发送时间</span>
          <input
            v-model="customTimeInput"
            type="datetime-local"
            step="1"
            :disabled="submitting"
            class="schedule-field w-full rounded-[12px] px-2.5 py-1.5 text-xs outline-none"
            aria-label="自定义发送时间"
            data-testid="schedule-custom-time-input"
            @input="selectedPresetId = ''"
          >
        </label>

        <label class="space-y-1 text-xs">
          <span class="schedule-label block font-medium">重复规则</span>
          <select
            v-model="scheduleType"
            :disabled="submitting"
            @change="selectedPresetId = ''"
            class="schedule-field w-full rounded-[12px] px-2.5 py-1.5 text-xs outline-none"
            aria-label="重复规则"
            data-testid="schedule-recurrence-select"
          >
            <option v-for="opt in recurrenceOptions" :key="opt.value" :value="opt.value">
              {{ opt.label }}
            </option>
          </select>
        </label>
      </div>

      <!-- Weekly weekday picker -->
      <div v-if="scheduleType === 'weekly'" class="space-y-1.5" data-testid="schedule-weekdays-picker">
        <div class="schedule-label text-xs font-medium">每周执行日</div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="day in weekdayOptions"
            :key="day.value"
            type="button"
            class="schedule-chip rounded-full px-2.5 py-0.5 text-xs transition-colors"
            :class="selectedWeekdays.includes(day.value) ? 'key-glass key-glass-accent key-glass-btn schedule-chip--active' : 'bento-card'"
            :aria-pressed="selectedWeekdays.includes(day.value)"
            :disabled="submitting"
            @click="toggleWeekday(day.value)"
          >
            <span>{{ day.label }}</span>
          </button>
        </div>
      </div>

      <!-- Multi-bubble editor -->
      <MultiSendEditor
        v-model="bubbles"
        :is-group="isGroup"
        :privacy-mode="privacyMode"
        :disabled="submitting"
      />

      <section v-if="preview" data-testid="schedule-preview" aria-label="定时发送预览"
        class="schedule-preview-card bento-card rounded-[16px] p-3 text-xs space-y-1.5">
        <div class="flex justify-between gap-2">
          <strong>发送预览 · 未创建任务</strong>
          <button type="button" class="schedule-inline-link" @click="closePreview">关闭预览</button>
        </div>
        <p :class="{ 'privacy-blur': privacyMode }">目标：{{ displayName }} · {{ username }}</p>
        <p>本地时间 · {{ formatRecurrenceLabel(scheduleType) }}
          <span v-if="scheduleType === 'workdays'">（仅周一至周五，不识别法定节假日）</span>
        </p>
        <ol class="flex flex-wrap gap-x-3">
          <li v-for="time in preview.occurrences" :key="time">{{ formatScheduleTimestamp(time) }}</li>
        </ol>
        <ol :class="{ 'privacy-blur': privacyMode }" class="space-y-1">
          <li v-for="(segment, index) in preview.segments" :key="index" class="schedule-preview-seg rounded-[11px] p-2 break-words">
            <small>第 {{ index + 1 }} 条</small>
            <p v-if="segment.quote">引用 {{ segment.quote.display_name }}：{{ segment.quote.text }}</p>
            <p v-if="segment.mentions.length">提及：{{ segment.mentions.map(m => m.display_name).join('、') }}</p>
            <p class="whitespace-pre-wrap">{{ segment.content }}</p>
          </li>
        </ol>
      </section>

      <!-- Validation / submit error -->
      <div
        v-if="formError"
        class="rounded-[12px] border border-red-300/70 dark:border-red-800/80 bg-red-50/80 dark:bg-red-950/40 px-3 py-2 text-xs text-red-700 dark:text-red-300"
        role="alert"
        data-testid="schedule-form-error"
      >
        {{ formError }}
      </div>

      <div class="schedule-footer flex items-center justify-between gap-2 pt-2.5">
        <span class="schedule-muted min-w-0 truncate text-[11px]">
          目标：<strong class="schedule-strong" :class="{ 'privacy-blur': privacyMode }">{{ displayName || username }}</strong>
        </span>
        <div class="flex shrink-0 items-center gap-2">
          <button
            type="button"
            class="schedule-btn key-glass key-glass-btn rounded-full px-3 py-1.5 text-xs"
            @click="$emit('close')"
          >
            <span>取消</span>
          </button>
          <button type="button" class="schedule-btn key-glass key-glass-btn rounded-full px-3 py-1.5 text-xs disabled:opacity-45"
            :disabled="busy || createUnconfirmed || !!jobsError || !account || !username || previewing"
            data-testid="schedule-preview-btn" @click="showPreview">
            <span>{{ previewing ? '计算中…' : '预览' }}</span>
          </button>
          <button
            type="button"
            class="key-send rounded-full px-4 py-1.5 text-xs font-semibold text-white disabled:opacity-45"
            :disabled="busy || createUnconfirmed || !!jobsError || !account || !username"
            data-testid="schedule-submit-btn"
            @click="handleSubmit"
          >
            <span>{{ submitting ? '提交中…' : (bubbles.length > 1 ? `创建连发计划（${bubbles.length} 条）` : '创建定时发送') }}</span>
          </button>
        </div>
      </div>
    </div>

    <!-- Tab 2: Scheduled Jobs List -->
    <div v-else class="p-4 space-y-2.5" data-testid="schedule-jobs-panel">
      <div class="flex items-center justify-between gap-2 text-xs">
        <span class="schedule-muted min-w-0 truncate">
          <strong class="schedule-strong" :class="{ 'privacy-blur': privacyMode }">{{ displayName || username }}</strong>
          · {{ jobsError ? '队列读取失败' : `共 ${total} 项` }}
        </span>
        <div v-if="offset || total > pageSize" class="flex shrink-0 gap-2">
          <button type="button" class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-0.5 text-[11px]" :disabled="busy || !offset" @click="loadJobs(offset - pageSize)"><span>上一页</span></button>
          <button type="button" class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-0.5 text-[11px]" :disabled="busy || offset + jobs.length >= total" @click="loadJobs(offset + pageSize)"><span>下一页</span></button>
        </div>
        <button
          type="button"
          class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] disabled:opacity-45"
          :disabled="busy"
          data-testid="schedule-jobs-refresh-btn"
          @click="loadJobs()"
        >
          <span>{{ jobsLoading ? '刷新中…' : '刷新列表' }}</span>
        </button>
      </div>

      <p
        v-if="focusJobId && !offset && !jobsLoading && !jobsError && !jobs.some(job => job.job_id === focusJobId)"
        class="schedule-muted text-xs"
        role="status"
      >当前会话中已找不到这条通知对应的任务。</p>
      <div
        v-if="jobsError"
        class="rounded-[12px] border border-red-300/70 dark:border-red-800/80 bg-red-50/80 dark:bg-red-950/40 px-3 py-2 text-xs text-red-700 dark:text-red-300 space-y-1.5"
        role="alert"
        data-testid="schedule-jobs-error"
      >
        <p>{{ jobsError }}</p>
        <button
          type="button"
          class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-0.5 text-[11px]"
          @click="loadJobs()"
        >
          <span>重试加载</span>
        </button>
      </div>

      <div v-else-if="jobsLoading && jobs.length === 0" class="schedule-muted py-6 text-center text-xs">
        正在加载定时任务…
      </div>

      <div v-else-if="jobs.length === 0" class="schedule-muted py-6 text-center text-xs" data-testid="schedule-jobs-empty">
        当前会话暂无定时或连发任务
      </div>

      <fieldset v-else :disabled="busy" class="min-w-0 space-y-2">
        <article
          v-for="job in jobs"
          :key="job.job_id"
          class="scheduled-job-card bento-card rounded-[16px] p-3 text-xs space-y-2"
          :class="jobCardClass(job)"
          :tabindex="job.job_id === focusJobId ? -1 : undefined"
          :data-job-id="job.job_id"
          :data-job-status="stateMeta(job).key"
          data-testid="scheduled-job-card"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <span
                class="rounded-full px-2 py-0.5 text-[10px] font-semibold"
                :class="statusBadgeClass(stateMeta(job).tone)"
                data-testid="scheduled-job-status-badge"
              >
                {{ stateMeta(job).label }}
              </span>
              <span class="schedule-pill-meta rounded-full px-2 py-0.5 text-[10px]">
                {{ formatRecurrenceLabel(job.schedule_type) }}
              </span>
              <span class="schedule-muted tabular-nums text-[11px]">
                {{ formatScheduleTimestamp(job.next_run_at || job.scheduled_at) }}
              </span>
            </div>
            <span class="schedule-muted tabular-nums text-[11px]">
              {{ job.total_segments || job.segments?.length || 0 }} 条
              <template v-if="Number(job.last_sent_count || 0) > 0">
                （上次记录 {{ job.last_sent_count }} 条分段回执）
              </template>
            </span>
          </div>

          <!-- Segment previews -->
          <ol class="schedule-segments space-y-1 max-h-44 overflow-y-auto pl-5 list-decimal text-xs" :class="{ 'privacy-blur': privacyMode }">
            <li v-for="(seg, idx) in job.segments" :key="idx" class="break-words">
              <span v-if="seg.quote" class="block opacity-70">引用 {{ seg.quote.display_name }}：{{ seg.quote.text }}</span>
              <span class="whitespace-pre-wrap">{{ seg.content }}</span>
              <span v-if="job.segment_results?.[idx]" class="ml-1 text-[11px] font-medium">
                · {{ segmentLabel(job.segment_results[idx].status, job.review_resolution) }}
              </span>
            </li>
          </ol>

          <!-- Explicit alert/reason box for blocked / missed / needs_review / failed -->
          <div
            v-if="['blocked', 'missed', 'needs_review', 'failed', 'partial', 'invalid'].includes(stateMeta(job).key)"
            class="rounded-[12px] px-2.5 py-1.5 text-[11px] leading-relaxed"
            :class="stateMeta(job).key === 'needs_review' || stateMeta(job).key === 'missed'
              ? 'bg-amber-50/85 dark:bg-amber-950/40 text-amber-900 dark:text-amber-200 border border-amber-300/70 dark:border-amber-800/80'
              : 'bg-red-50/85 dark:bg-red-950/40 text-red-800 dark:text-red-200 border border-red-300/70 dark:border-red-800/80'"
            data-testid="scheduled-job-reason"
          >
            <span v-if="stateMeta(job).errorCode" class="mr-1 font-mono font-semibold">{{ stateMeta(job).errorCode }}</span>
            <span>{{ stateMeta(job).description }}</span>
            <p v-if="stateMeta(job).reason && stateMeta(job).reason !== stateMeta(job).description" class="mt-0.5 opacity-85">
              原因：<span :class="{ 'privacy-blur': privacyMode }">{{ stateMeta(job).reason }}</span>
            </p>
          </div>
          <p v-if="job.review_resolution && ['completed', 'cancelled'].includes(stateMeta(job).key)" class="schedule-muted text-[11px]">
            {{ stateMeta(job).description }}
          </p>

          <!-- Inline reschedule picker for missed / blocked jobs -->
          <div
            v-if="rescheduleJobId === job.job_id"
            class="schedule-reschedule-box frosted-track flex flex-wrap items-center gap-1.5 rounded-[12px] p-2"
            data-testid="scheduled-job-reschedule-box"
          >
            <input
              v-model="rescheduleTimeInput"
              type="datetime-local"
              step="1"
              class="schedule-field flex-1 min-w-[170px] rounded-[10px] px-2 py-1 text-[11px] outline-none"
              aria-label="重新排期时间"
              data-testid="scheduled-job-reschedule-input"
            >
            <button
              type="button"
              class="key-send rounded-full px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-45"
              data-testid="scheduled-job-reschedule-confirm"
              @click="confirmReschedule(job)"
            >
              <span>确认改期</span>
            </button>
            <button
              type="button"
              class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px]"
              @click="rescheduleJobId = ''"
            >
              <span>取消</span>
            </button>
          </div>

          <!-- Per-job action error -->
          <p v-if="jobErrors[job.job_id]" class="schedule-error-text text-[11px]" role="alert">
            {{ jobErrors[job.job_id] }}
          </p>

          <!-- Action buttons (strictly NO auto-resend; needs_review has manual review ONLY) -->
          <div class="flex flex-wrap items-center gap-1.5 pt-0.5">
            <!-- needs_review manual resolution -->
            <template v-if="stateMeta(job).canManualReview">
              <button
                type="button"
                class="key-send rounded-full px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-45"
                data-testid="job-review-observed-sent-btn"
                @click="reviewJob(job, 'observed_sent')"
              >
                <span>我已在微信看到发出</span>
              </button>
              <button
                type="button"
                class="schedule-btn schedule-btn--warn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] font-medium disabled:opacity-45"
                data-testid="job-review-confirmed-not-sent-btn"
                @click="reviewJob(job, 'confirmed_not_sent')"
              >
                <span>确认未发出</span>
              </button>
            </template>

            <!-- missed / blocked manual decision -->
            <template v-if="stateMeta(job).key === 'missed'">
              <button
                type="button"
                class="key-send rounded-full px-2.5 py-1 text-[11px] font-semibold text-white disabled:opacity-45"
                data-testid="job-missed-run-now-btn"
                @click="runJobNow(job)"
              >
                <span>手动立即补发</span>
              </button>
            </template>

            <button
              v-if="stateMeta(job).canManualReschedule"
              type="button"
              class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] disabled:opacity-45"
              :data-testid="`job-${job.status}-reschedule-btn`"
              @click="startReschedule(job)"
            >
              <span>{{ job.status === 'paused' ? '改期并恢复' : '改期重排' }}</span>
            </button>

            <button
              v-if="stateMeta(job).canPause"
              type="button"
              class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] disabled:opacity-45"
              data-testid="job-pause-btn"
              @click="pauseJob(job)"
            >
              <span>暂停</span>
            </button>

            <button
              v-if="stateMeta(job).canResume"
              type="button"
              class="schedule-btn schedule-btn--accent key-glass key-glass-accent key-glass-btn rounded-full px-2.5 py-1 text-[11px] font-semibold disabled:opacity-45"
              data-testid="job-resume-btn"
              @click="resumeJob(job)"
            >
              <span>恢复</span>
            </button>

            <button
              v-if="stateMeta(job).canManualRunNow && ['blocked', 'partial'].includes(stateMeta(job).key)"
              type="button"
              class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] disabled:opacity-45"
              data-testid="job-blocked-run-now-btn"
              @click="runJobNow(job)"
            >
              <span>{{ job.has_failed_run_receipts ? '手动续发剩余分段' : '立即手动尝试' }}</span>
            </button>

            <button
              v-if="stateMeta(job).canCancel"
              type="button"
              class="schedule-btn schedule-btn--danger key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] disabled:opacity-45"
              data-testid="job-cancel-btn"
              @click="cancelJob(job)"
            >
              <span>取消任务</span>
            </button>

            <button
              v-if="stateMeta(job).canDelete"
              type="button"
              class="schedule-btn key-glass key-glass-btn rounded-full px-2.5 py-1 text-[11px] opacity-80 hover:opacity-100 disabled:opacity-45"
              data-testid="job-delete-btn"
              @click="deleteJob(job)"
            >
              <span>删除记录</span>
            </button>
          </div>
        </article>
      </fieldset>
    </div>
  </dialog>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import MultiSendEditor from '~/components/chat/MultiSendEditor.vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import {
  computeSchedulePreset,
  createBubbleDraft,
  formatLocalDateTimeInput,
  formatRecurrenceLabel,
  formatScheduleTimestamp,
  getScheduledJobStateMeta,
  parseLocalDateTimeInput,
  SCHEDULE_PRESETS,
  SCHEDULE_RECURRENCE_OPTIONS,
  SCHEDULE_WEEKDAY_OPTIONS,
  validateScheduledBubbles
} from '~/utils/scheduledSend'

const props = defineProps({
  open: { type: Boolean, default: false },
  account: { type: String, default: '' },
  username: { type: String, default: '' },
  displayName: { type: String, default: '' },
  isGroup: { type: Boolean, default: false },
  privacyMode: { type: Boolean, default: false },
  seedText: { type: String, default: '' },
  seedQuote: { type: Object, default: null },
  seedMentions: { type: Array, default: () => [] },
  reviewTexts: { type: Array, default: () => [] },
  focusJobId: { type: String, default: '' },
  api: { type: Object, required: true }
})

const emit = defineEmits(['close', 'scheduled', 'jobs-updated', 'reviewed'])
const panel = ref(null)
const suspended = useDesktopSuspended()
const pageSize = 100
const total = ref(0)
const offset = ref(0)
const segmentLabels = {
  server_accepted: '服务端已接收', local_outgoing_observed: '本地已发出',
  outcome_unknown: '结果待核实', blocked: '已阻塞', failed: '失败', rejected: '已拒绝', aborted: '未发送'
}
const segmentLabel = (status, resolution) => {
  if (status === 'outcome_unknown' && resolution === 'observed_sent') return '人工确认已发出'
  if (status === 'outcome_unknown' && resolution === 'confirmed_not_sent') return '人工确认未发出'
  return segmentLabels[status]
}

watch(panel, (element, _, clean) => {
  if (!element) return
  const opener = document.activeElement
  element.showModal()
  clean(() => {
    element.close()
    if (opener?.isConnected) opener.focus({ preventScroll: true })
  })
}, { flush: 'post' })

const presets = SCHEDULE_PRESETS
const recurrenceOptions = SCHEDULE_RECURRENCE_OPTIONS
const weekdayOptions = SCHEDULE_WEEKDAY_OPTIONS

const activeTab = ref('compose')
const selectedPresetId = ref('10m')
const customTimeInput = ref('')
const scheduleType = ref('once')
const selectedWeekdays = ref([1])
const bubbles = ref([createBubbleDraft()])
const formError = ref('')
const submitting = ref(false)
const createUnconfirmed = ref(false)

const jobs = ref([])
const jobsLoading = ref(false)
const jobsError = ref('')
const mutating = ref(false)
const busy = computed(() => jobsLoading.value || submitting.value || mutating.value)
const jobErrors = ref({})
const rescheduleJobId = ref('')
const rescheduleTimeInput = ref('')

let jobsController = null
let panelEpoch = 0
let submitted = false

const stateMeta = (job) => getScheduledJobStateMeta(job)

const activeJobCount = computed(() => {
  return jobs.value.filter((job) => ['pending', 'paused', 'running', 'blocked'].includes(stateMeta(job).key)).length
})

const attentionJobCount = computed(() => {
  return jobs.value.filter((job) => ['blocked', 'missed', 'needs_review', 'partial', 'invalid'].includes(stateMeta(job).key)).length
})

const jobCardClass = (job) => {
  const key = stateMeta(job).key
  if (key === 'needs_review' || key === 'missed') {
    return 'scheduled-job-card--warn'
  }
  if (key === 'blocked' || key === 'failed') {
    return 'scheduled-job-card--danger'
  }
  return ''
}

const statusBadgeClass = (tone) => {
  if (tone === 'success') return 'schedule-badge--success'
  if (tone === 'warning') return 'schedule-badge--warning'
  if (tone === 'danger') return 'schedule-badge--danger'
  if (tone === 'info') return 'schedule-badge--info'
  return 'schedule-badge--neutral'
}

const extractErr = (error, fallback) => {
  const code = String(error?.code || error?.detail?.code || error?.data?.detail?.code || '').trim()
  const msg = String(error?.message || error?.detail?.message || error?.data?.detail?.message || fallback).trim()
  return code && !msg.includes(code) ? `${code}：${msg}` : msg
}

const getIsoWeekday = (ms) => {
  const day = new Date(ms).getDay()
  return day === 0 ? 7 : day
}

const applyPreset = (presetId) => {
  const calc = computeSchedulePreset(presetId, new Date())
  selectedPresetId.value = presetId
  customTimeInput.value = calc.localInputValue
  scheduleType.value = calc.recurrence
  selectedWeekdays.value = [getIsoWeekday(calc.runAtMs)]
  if (!createUnconfirmed.value) formError.value = ''
}

const toggleWeekday = (day) => {
  if (selectedWeekdays.value.includes(day)) {
    if (selectedWeekdays.value.length <= 1) return
    selectedWeekdays.value = selectedWeekdays.value.filter((d) => d !== day)
  } else {
    selectedWeekdays.value = [...selectedWeekdays.value, day].sort((a, b) => a - b)
  }
}

const resetComposeFromSeed = () => {
  applyPreset('10m')
  bubbles.value = [createBubbleDraft({
    content: props.seedText || '',
    quote: props.isGroup ? null : (props.seedQuote || null),
    mentions: props.isGroup && Array.isArray(props.seedMentions) ? props.seedMentions : []
  })]
  formError.value = ''
}

const checkJob = (job, account, username) => {
  if (job?.account !== account || job.username !== username || typeof job.job_id !== 'string' || !job.job_id.trim()) {
    throw new Error('排程任务不属于当前账号或会话，或缺少任务标识')
  }
  if (typeof job.has_failed_run_receipts !== 'boolean') {
    throw new Error('排程任务缺少有效的上次执行回执状态')
  }
  if (!Number.isSafeInteger(job.run_count) || job.run_count < 0 || !Number.isFinite(job.updated_at) ||
      !Array.isArray(job.segments) || !job.segments.length || job.total_segments !== job.segments.length ||
      !job.segments.every(seg => typeof seg?.content === 'string' && seg.content.trim())) {
    throw new Error('排程任务版本或分段内容无效')
  }
}

const loadJobs = async (start = offset.value) => {
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!props.open || suspended.value || !reqAccount || !reqUsername) return
  jobsController?.abort()
  const ctrl = new AbortController()
  jobsController = ctrl
  jobsLoading.value = true
  jobsError.value = ''
  try {
    const resp = await props.api.listScheduledSends({
      account: reqAccount,
      username: reqUsername,
      limit: pageSize,
      offset: start,
      focusJobId: props.focusJobId || undefined,
      signal: ctrl.signal
    })
    if (ctrl.signal.aborted) return
    if (!Array.isArray(resp?.jobs) || !Number.isSafeInteger(resp.total) || resp.total < resp.jobs.length) {
      throw new Error('排程任务列表响应格式无效')
    }
    for (const job of resp.jobs) checkJob(job, reqAccount, reqUsername)
    if (createUnconfirmed.value) {
      createUnconfirmed.value = false
      formError.value = ''
    }
    jobs.value = resp.jobs
    total.value = resp.total
    offset.value = start
    emit('jobs-updated', { jobs: resp.jobs, counts: resp.counts })
  } catch (error) {
    if (ctrl.signal.aborted) return
    jobs.value = []
    jobsError.value = extractErr(error, '加载定时任务失败')
  } finally {
    if (jobsController === ctrl) {
      jobsController = null
      jobsLoading.value = false
    }
  }
}

const openComposer = () => {
  if (submitted) {
    resetComposeFromSeed()
    submitted = false
  }
  activeTab.value = 'compose'
}

const openJobsTab = () => {
  activeTab.value = 'jobs'
  if (!busy.value) void loadJobs()
}

// Match the native wire format: the mention picker also carries a UI-only avatar.
const wireSegment = ({ content, quote, mentions }) => ({
  content, quote: quote ?? null,
  mentions: mentions.map(({ member_id, display_name }) => ({ member_id, display_name }))
})
const seedSegment = () => wireSegment({ content: props.seedText, quote: props.seedQuote, mentions: props.seedMentions })

const composePayload = () => {
  if (!props.open || suspended.value || busy.value || createUnconfirmed.value || jobsError.value) return
  formError.value = ''
  const reqAccount = String(props.account || '').trim()
  const reqUsername = String(props.username || '').trim()
  if (!reqAccount || !reqUsername) {
    formError.value = '请先选择账号和目标会话'
    return
  }

  const runAtMs = parseLocalDateTimeInput(customTimeInput.value)
  if (runAtMs === null) {
    formError.value = '请选择有效的发送时间'
    return
  }
  if (runAtMs <= Date.now()) {
    formError.value = '定时发送时间必须晚于当前时间'
    return
  }

  const validation = validateScheduledBubbles({ bubbles: bubbles.value, isGroup: props.isGroup })
  if (!validation.ok) {
    formError.value = validation.message
    return
  }
  const unresolved = new Set(props.reviewTexts.map(text => text.trim()))
  for (const job of jobs.value) {
    if (stateMeta(job).key === 'needs_review') {
      for (const segment of job.segments) unresolved.add(segment.content.trim())
    }
  }
  if (bubbles.value.some(bubble => unresolved.has(bubble.content.trim()))) {
    formError.value = '相同消息的发送结果尚未核实，请先核对原任务。'
    return
  }

  const payload = {
    account: reqAccount,
    username: reqUsername,
    display_name: props.displayName || undefined,
    schedule_type: scheduleType.value,
    scheduled_at: Math.floor(runAtMs / 1000),
    segments: bubbles.value.map(wireSegment)
  }
  if (scheduleType.value === 'weekly') {
    payload.weekdays = [...selectedWeekdays.value]
  } else if (scheduleType.value === 'workdays') {
    payload.weekdays = [1, 2, 3, 4, 5]
  }

  return payload
}

const preview = ref(null)
const previewing = ref(false)
let previewController
function closePreview() {
  previewController?.abort()
  preview.value = null
  previewing.value = false
}
watch([bubbles, customTimeInput, scheduleType, selectedWeekdays, activeTab, suspended,
  () => props.open, () => props.username, () => props.displayName, () => props.account,
  () => props.seedText, () => props.seedMentions, () => props.seedQuote, () => props.privacyMode],
closePreview, { deep: true, flush: 'sync' })
onBeforeUnmount(closePreview)

async function showPreview() {
  closePreview()
  const payload = composePayload()
  if (!payload) return
  previewController = new AbortController()
  const { signal } = previewController
  previewing.value = true
  try {
    const result = await props.api.previewScheduledSend(payload, signal)
    if (signal.aborted) return
    const times = result?.occurrences
    if (result?.account !== payload.account || result.username !== payload.username || !Array.isArray(times) ||
        times.length !== (payload.schedule_type === 'once' ? 1 : 3) ||
        times.some((time, i) => !Number.isFinite(time) || time < payload.scheduled_at || (i && time <= times[i - 1]))) {
      throw new Error('预览时间或目标会话与当前草稿不符')
    }
    preview.value = { occurrences: times, segments: payload.segments }
  } catch (error) {
    if (!signal.aborted) formError.value = extractErr(error, '无法预览定时发送')
  } finally {
    if (!signal.aborted) previewing.value = false
  }
}

const handleSubmit = async () => {
  closePreview()
  const payload = composePayload()
  if (!payload) return
  const { account: reqAccount, username: reqUsername } = payload
  const epoch = panelEpoch
  const seed = JSON.stringify(seedSegment())
  submitting.value = true
  try {
    const receipt = await props.api.createScheduledSend(payload)
    if (epoch !== panelEpoch) return
    const job = receipt?.job
    checkJob(job, reqAccount, reqUsername)
    if (job.status !== 'pending' || job.has_failed_run_receipts || job.needs_review !== false ||
        job.run_count !== 0 || job.schedule_type !== payload.schedule_type || job.scheduled_at !== payload.scheduled_at ||
        jobs.value.some(existing => existing.job_id === job.job_id) ||
        JSON.stringify(job.segments.map(wireSegment)) !== JSON.stringify(payload.segments)) {
      throw new Error('新任务的回执状态无效')
    }
    submitted = true
    // The paragraph splitter can consume the draft without retaining it as one bubble.
    const joined = { ...payload.segments[0], content: payload.segments.map(segment => segment.content).join('\n\n') }
    emit('scheduled', {
      job,
      consumedSeed: !!props.seedText && seed === JSON.stringify(seedSegment()) &&
        (JSON.stringify(joined) === seed || payload.segments.some(segment => JSON.stringify(segment) === seed))
    })
    activeTab.value = 'jobs'
    await loadJobs(0)
  } catch (error) {
    if (epoch !== panelEpoch) return
    createUnconfirmed.value = true
    formError.value = '创建结果未确认，请先打开排程队列核对。' + extractErr(error, '创建定时发送任务失败')
  } finally {
    if (epoch === panelEpoch) submitting.value = false
  }
}

const runJobMutation = async (job, method, extra = {}) => {
  if (!props.open || suspended.value || busy.value || !jobs.value.includes(job)) return
  const epoch = panelEpoch
  mutating.value = true
  jobErrors.value = { ...jobErrors.value, [job.job_id]: '' }
  try {
    const { account, username, status, run_count, updated_at } = job
    const result = await props.api[method](job.job_id, { account, username, status, run_count, updated_at, ...extra })
    if (epoch !== panelEpoch) return
    const deleting = method === 'deleteScheduledSend'
    if (!deleting) checkJob(result?.job, account, username)
    if ((deleting ? result?.deleted : result.job.job_id) !== job.job_id) throw new Error('排程操作回执不匹配')
    if (method === 'reviewScheduledSend') {
      if (result.job.review_resolution !== extra.resolution || result.job.needs_review !== false) {
        throw new Error('核销回执不匹配')
      }
      emit('reviewed', result.job)
    }
    rescheduleJobId.value = ''
    await loadJobs(deleting && jobs.value.length === 1 && offset.value ? offset.value - pageSize : offset.value)
  } catch (error) {
    if (epoch !== panelEpoch) return
    jobs.value = []
    jobsError.value = '操作结果未确认，请先刷新列表核对。' + extractErr(error, '排程操作失败')
  } finally {
    if (epoch === panelEpoch) mutating.value = false
  }
}

const pauseJob = job => runJobMutation(job, 'pauseScheduledSend')
const resumeJob = job => runJobMutation(job, 'resumeScheduledSend')
const runJobNow = job => runJobMutation(job, 'runScheduledSendNow', { resume_remaining: job.has_failed_run_receipts })
const reviewJob = (job, resolution) => runJobMutation(job, 'reviewScheduledSend', { resolution })
const cancelJob = job => runJobMutation(job, 'cancelScheduledSend')
const deleteJob = job => runJobMutation(job, 'deleteScheduledSend')

const startReschedule = (job) => {
  const calc = computeSchedulePreset('10m', new Date())
  rescheduleJobId.value = job.job_id
  rescheduleTimeInput.value = calc.localInputValue
  jobErrors.value = { ...jobErrors.value, [job.job_id]: '' }
}

const confirmReschedule = (job) => {
  const ms = parseLocalDateTimeInput(rescheduleTimeInput.value)
  if (ms === null || ms <= Date.now()) {
    jobErrors.value = { ...jobErrors.value, [job.job_id]: '改期时间必须晚于当前时间' }
    return
  }
  void runJobMutation(job, 'resumeScheduledSend', { scheduled_at: Math.floor(ms / 1000) })
}

watch(
  [() => props.open, () => props.account, () => props.username, () => props.api, () => props.focusJobId, suspended],
  (_, previous, onCleanup) => {
    // A response from the previous opening must not consume a new draft, even after A → B → A.
    onCleanup(() => {
      panelEpoch++
      jobsController?.abort()
      jobsController = null
    })
    submitting.value = false
    submitted = false
    createUnconfirmed.value = false
    mutating.value = false
    jobsLoading.value = false
    jobs.value = []
    total.value = offset.value = 0
    jobsError.value = ''
    jobErrors.value = {}
    rescheduleJobId.value = ''
    if (suspended.value) {
      emit('close')
    } else if (props.open) {
      resetComposeFromSeed()
      if (props.focusJobId) activeTab.value = 'jobs'
      else if (!previous?.[0]) activeTab.value = 'compose'
      const epoch = panelEpoch
      void loadJobs().then(async () => {
        if (!props.focusJobId || epoch !== panelEpoch) return
        await nextTick()
        if (epoch === panelEpoch) panel.value?.querySelector('.scheduled-job-card[tabindex]')?.focus()
      })
      const timer = setInterval(() => {
        if (activeTab.value !== 'jobs' || busy.value || jobsError.value || rescheduleJobId.value) return
        if (jobs.value.some(job => job.status === 'running' ||
            (job.status === 'pending' && job.next_run_at > 0 && job.next_run_at * 1000 <= Date.now()))) {
          void loadJobs()
        }
      }, 2000)
      onCleanup(() => clearInterval(timer))
    }
  },
  { immediate: true }
)

defineExpose({
  activeTab,
  selectedPresetId,
  customTimeInput,
  scheduleType,
  bubbles,
  jobs,
  jobsError,
  formError,
  applyPreset,
  loadJobs,
  handleSubmit
})
</script>

<style scoped>
.schedule-send-popover {
  width: min(34rem, calc(100vw - 2rem));
  max-height: calc(100dvh - 2rem);
  padding: 0;
  overflow: auto;
  border-radius: 20px;
  color: var(--txt-1, #132921);
}
.schedule-send-popover::backdrop {
  background: var(--modal-backdrop, rgba(12, 30, 24, 0.34));
}
.schedule-header {
  border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}
.schedule-footer {
  border-top: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}
.schedule-tab {
  color: var(--txt-2, #466359);
}
.schedule-tab:hover:not(.schedule-tab--active) {
  color: var(--txt-1, #132921);
  background: rgba(255, 255, 255, 0.28);
}
html[data-theme='dark'] .schedule-tab:hover:not(.schedule-tab--active) {
  background: rgba(255, 255, 255, 0.08);
}
.schedule-tab--active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}
.schedule-active-count {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.schedule-close-btn {
  color: var(--txt-2, #466359);
}
.schedule-close-btn:hover {
  color: var(--txt-1, #132921);
}
.schedule-label,
.schedule-strong,
.schedule-segments {
  color: var(--txt-1, #132921);
}
.schedule-muted {
  color: var(--txt-3, #69837a);
}
.schedule-error-text {
  color: var(--danger-color, #dc2626);
}
.schedule-chip {
  color: var(--txt-2, #466359);
}
.schedule-chip--active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}
.schedule-field {
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  border: 1px solid var(--bento-border, rgba(255, 255, 255, 0.92));
  color: var(--txt-1, #132921);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.schedule-field:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}
.schedule-preview-seg {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  border: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}
.schedule-inline-link {
  color: var(--accent, #0e8254);
  font-weight: 500;
}
.schedule-pill-meta {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
}
.schedule-btn {
  color: var(--txt-1, #132921);
}
.schedule-btn:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}
.schedule-btn--accent {
  color: var(--accent, #0e8254);
}
.schedule-btn--warn {
  color: var(--ai-accent, #b5611a);
}
.schedule-btn--danger {
  color: var(--danger-color, #dc2626);
}
.scheduled-job-card--warn {
  border-color: color-mix(in srgb, var(--ai-accent, #b5611a) 45%, transparent);
}
.scheduled-job-card--danger {
  border-color: color-mix(in srgb, var(--danger-color, #dc2626) 45%, transparent);
}
.schedule-badge--success,
.schedule-badge--info {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}
.schedule-badge--warning {
  background: color-mix(in srgb, var(--ai-accent, #b5611a) 16%, transparent);
  color: var(--ai-accent, #b5611a);
}
.schedule-badge--danger {
  background: color-mix(in srgb, var(--danger-color, #dc2626) 15%, transparent);
  color: var(--danger-color, #dc2626);
}
.schedule-badge--neutral {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
}
.schedule-send-popover button:not(:disabled) { cursor: pointer; }
.schedule-send-popover button:disabled { opacity: .48; }
.schedule-send-popover :focus-visible, .scheduled-job-card:focus { outline: 2px solid var(--accent, #0e8254); outline-offset: 2px; }
</style>
