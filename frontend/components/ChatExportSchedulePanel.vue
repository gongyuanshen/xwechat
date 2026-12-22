<template>
  <section class="export-schedules" aria-label="定时增量导出计划">
    <div class="export-schedules__toolbar">
      <p class="export-schedules__note">
        仅在桌面应用运行且已解锁时按本地时间执行；固定使用已确认会话名单，不会自动展开微信标签。删除计划不会删除已导出的文件。
      </p>
      <button
        type="button"
        class="app-export-secondary-button"
        :disabled="loading || pendingAction"
        @click="reload"
      >
        刷新计划
      </button>
    </div>

    <ErrorNotice v-if="readError" :message="visibleError(readError)" compact />
    <ErrorNotice v-if="actionError" :message="visibleError(actionError)" compact />
    <p v-if="actionNotice" class="export-schedules__notice" role="status">{{ actionNotice }}</p>

    <div
      v-if="completedNativeJobs.length"
      class="export-schedules__create"
      data-testid="schedule-create-from-job"
    >
      <div class="export-schedules__create-head">
        <strong>从已验证的增量导出创建定时计划</strong>
        <small>需先完成手动本地增量导出并确认基线</small>
      </div>
      <div class="export-schedules__create-row">
        <label class="export-schedules__create-field export-schedules__create-field--source">
          <span class="export-schedules__field-label">基线任务</span>
          <select
            v-model="selectedSourceJobId"
            class="export-schedules__source-select"
            :title="selectedSourceJobLabel"
            :disabled="pendingAction"
          >
            <option v-for="item in completedNativeJobs" :key="item.exportId" :value="item.exportId">
              {{ privacyMode ? `增量目录 (${item.exportId})` : (item.folderPath || item.folderName || item.exportId) }}
            </option>
          </select>
        </label>
        <label class="export-schedules__create-field">
          <span class="export-schedules__field-label">每日本地时间</span>
          <input v-model="newScheduleTime" type="time" aria-label="新建计划本地时间" :disabled="pendingAction" />
        </label>
        <button
          type="button"
          class="app-export-secondary-button"
          :disabled="pendingAction || !selectedSourceJobId"
          @click="createFromSelectedJob"
        >
          创建定时计划
        </button>
      </div>
    </div>

    <p v-if="loading" class="export-schedules__note" role="status">正在读取当前账号的定时增量计划…</p>
    <p v-else-if="!readError && !schedules.length" class="export-schedules__note">
      当前账号还没有定时增量导出计划。完成一次桌面增量目录导出后，可在此或导出结果中主动开启。
    </p>

    <div v-if="schedules.length" class="export-schedules__list" role="list" aria-label="定时增量导出计划列表">
      <article
        v-for="plan in schedules"
        :key="plan.planId"
        class="export-schedules__card"
        role="listitem"
        :data-plan-id="plan.planId"
      >
        <header class="export-schedules__card-head">
          <div class="export-schedules__card-title">
            <h4>{{ planTitle(plan) }}</h4>
            <div class="export-schedules__meta">
              <span>每日 {{ plan.scheduleTime }}</span>
              <span>固定 {{ plan.conversationCount }} 个会话</span>
              <span>版本 v{{ plan.revision }}</span>
              <span>格式 {{ formatLabel(plan.options?.format) }}</span>
            </div>
            <p v-if="!privacyMode && plan.targetPath" class="export-schedules__path">{{ plan.targetPath }}</p>
            <p v-else class="export-schedules__path">目标目录已按隐私模式隐藏</p>
          </div>
          <div class="export-schedules__badges">
            <span
              class="app-export-status"
              :data-status="plan.enabled ? 'enabled' : 'paused'"
              data-testid="schedule-plan-status"
            >
              {{ plan.enabled ? '已启用' : '已暂停' }}
            </span>
            <span
              v-if="plan.lastRun"
              class="app-export-status"
              :data-status="plan.lastRun.status"
              data-testid="schedule-last-status"
            >
              {{ runStatusLabel(plan.lastRun.status) }}
            </span>
          </div>
        </header>

        <div class="export-schedules__timing">
          <span>
            下次执行：
            <strong>{{ plan.enabled && plan.nextDueAt ? formatDate(plan.nextDueAt) : (plan.enabled ? '待计算' : '已暂停') }}</strong>
          </span>
          <span v-if="plan.lastRun">
            上次计划：{{ plan.lastRun.scheduledLocalSlot }} · {{ runStatusLabel(plan.lastRun.status) }}
          </span>
        </div>

        <p v-if="plan.hasUncertainTarget" class="export-schedules__warning" role="alert">
          该目标目录存在“结果未知”的运行记录，已阻止后续定时写入。请先核对提交回执或重新验证完整基线。
        </p>

        <div class="export-schedules__actions">
          <template v-if="editingPlanId === plan.planId">
            <label class="export-schedules__inline-edit">
              新时间
              <input v-model="editingTime" type="time" aria-label="修改定时时间" :disabled="pendingAction" />
            </label>
            <button
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="saveTimeEdit(plan)"
            >
              保存时间
            </button>
            <button
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="cancelTimeEdit"
            >
              取消
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="startTimeEdit(plan)"
            >
              修改时间
            </button>
            <button
              v-if="plan.enabled"
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="toggleEnabled(plan, false)"
            >
              暂停计划
            </button>
            <button
              v-else
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="toggleEnabled(plan, true)"
            >
              恢复计划
            </button>
            <button
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="reconcile(plan)"
            >
              核对状态
            </button>
            <button
              type="button"
              class="app-export-secondary-button"
              :disabled="pendingAction"
              @click="toggleRuns(plan)"
            >
              {{ expandedPlanId === plan.planId ? '收起运行历史' : '运行历史' }}
            </button>
            <button
              type="button"
              class="app-export-secondary-button export-schedules__danger"
              :disabled="pendingAction"
              title="仅删除定时计划，不删除任何已导出文件"
              @click="removePlan(plan)"
            >
              删除计划
            </button>
          </template>
        </div>

        <div
          v-if="expandedPlanId === plan.planId || plan.pendingMissedCount > 0 || plan.hasUncertainTarget"
          class="export-schedules__runs"
          data-testid="schedule-run-history"
        >
          <div class="export-schedules__runs-head">
            <strong>运行历史</strong>
            <span v-if="runsLoadingPlanId === plan.planId">正在读取…</span>
          </div>
          <p v-if="!runsForPlan(plan).length" class="export-schedules__note">暂无运行记录。</p>
          <div v-else class="export-schedules__run-list">
            <div
              v-for="run in runsForPlan(plan)"
              :key="run.runId"
              class="export-schedules__run-row"
              :data-run-status="run.status"
            >
              <div class="export-schedules__run-info">
                <span class="app-export-status" :data-status="run.status">{{ runStatusLabel(run.status) }}</span>
                <span>计划时点 {{ run.scheduledLocalSlot }}</span>
                <span>v{{ run.planRevision }}</span>
                <span v-if="run.jobId">任务 {{ run.jobId }}</span>
                <span v-if="run.missedResolution === 'skipped'">（已跳过）</span>
                <span v-else-if="run.missedResolution === 'run_now'">（手动补跑）</span>
                <p v-if="run.errorMessage" class="export-schedules__run-msg">
                  {{ visibleError(run.errorMessage) }}
                </p>
                <p v-else-if="run.reconcileNote" class="export-schedules__run-msg">
                  {{ run.reconcileNote }}
                </p>
              </div>
              <div class="export-schedules__run-actions">
                <template v-if="run.status === 'missed' && run.needsDecision">
                  <button
                    type="button"
                    class="app-export-secondary-button"
                    :disabled="pendingAction"
                    @click="resolveRun(plan, run, 'run_now')"
                  >
                    立即补跑
                  </button>
                  <button
                    type="button"
                    class="app-export-secondary-button"
                    :disabled="pendingAction"
                    @click="resolveRun(plan, run, 'skip')"
                  >
                    跳过本次
                  </button>
                </template>
                <template v-else-if="run.status === 'uncertain'">
                  <button
                    type="button"
                    class="app-export-secondary-button"
                    :disabled="pendingAction"
                    @click="resolveRun(plan, run, 'verify')"
                  >
                    核对提交回执
                  </button>
                  <button
                    type="button"
                    class="app-export-secondary-button"
                    :disabled="pendingAction"
                    @click="resolveRun(plan, run, 'rebind')"
                  >
                    按当前基线恢复
                  </button>
                </template>
              </div>
            </div>
          </div>
        </div>
      </article>
    </div>
  </section>
</template>

<script setup>
import { storeToRefs } from 'pinia'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useApi } from '~/composables/useApi'
import { usePrivacyStore } from '~/stores/privacy'

const props = defineProps({
  account: { type: String, required: true },
  completedNativeJobs: { type: Array, default: () => [] },
})

const emit = defineEmits(['refresh-jobs'])

const api = useApi()
const { privacyMode } = storeToRefs(usePrivacyStore())

const schedules = ref([])
const runsByPlan = ref({})
const loading = ref(false)
const runsLoadingPlanId = ref('')
const readError = ref('')
const actionError = ref('')
const actionNotice = ref('')
const pendingAction = ref(false)
const expandedPlanId = ref('')
const editingPlanId = ref('')
const editingTime = ref('09:00')
const selectedSourceJobId = ref('')
const newScheduleTime = ref('09:00')
const selectedSourceJobLabel = computed(() => {
  const job = props.completedNativeJobs.find((item) => item.exportId === selectedSourceJobId.value)
  if (!job) return ''
  return privacyMode.value ? `增量目录 (${job.exportId})` : String(job.folderPath || job.folderName || job.exportId || '')
})

const RUN_STATUS_LABELS = {
  queued: '排队中',
  running: '运行中',
  verified_change: '已验证有变更',
  unchanged: '无变更',
  missed: '已错过',
  failed: '失败',
  uncertain: '结果未知',
}
const FORMAT_LABELS = {
  html: 'HTML',
  json: 'JSON',
  txt: 'TXT',
  excel: 'Excel',
}
const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
const formatDate = (epochSeconds) => {
  const num = Number(epochSeconds)
  if (!Number.isFinite(num) || num <= 0) return '—'
  return dateFormat.format(num * 1000)
}
const formatLabel = (fmt) => FORMAT_LABELS[String(fmt || '').toLowerCase()] || String(fmt || 'JSON').toUpperCase()
const runStatusLabel = (status) => RUN_STATUS_LABELS[status] || String(status || '未知')
const planTitle = (plan) => {
  const name = String(plan?.options?.folderName || '').trim()
  return !privacyMode.value && name ? name : `${formatLabel(plan?.options?.format)} 定时增量导出`
}
const visibleError = (message) =>
  privacyMode.value ? '操作失败或需要核对。为避免泄露账号或目录路径，隐私模式已隐藏详情。' : String(message || '')

const runsForPlan = (plan) => {
  const loaded = runsByPlan.value[plan.planId]
  if (Array.isArray(loaded)) return loaded
  return Array.isArray(plan.recentRuns) ? plan.recentRuns : []
}

let session = null
const isCurrent = (ctx) => ctx !== null && session === ctx && props.account === ctx.account

const closeSession = () => {
  session?.read?.abort()
  session?.ops?.abort()
  session = null
}

const refresh = async (ctx = session) => {
  if (!isCurrent(ctx)) return
  ctx.read?.abort()
  const controller = new AbortController()
  ctx.read = controller
  const isCurrentRead = () => isCurrent(ctx) && ctx.read === controller
  loading.value = schedules.value.length === 0
  try {
    const resp = await api.listChatExportSchedules({
      account: ctx.account,
      signal: controller.signal,
    })
    if (!isCurrentRead()) return
    const list = Array.isArray(resp?.schedules) ? resp.schedules : null
    if (!list || list.some((item) => item?.account !== ctx.account || !item?.planId)) {
      throw new Error('定时增量计划返回了无效数据或其他账号的记录。')
    }
    schedules.value = list
    readError.value = ''
  } catch (error) {
    if (isCurrentRead()) {
      readError.value = error?.message || '读取定时增量计划失败。'
    }
  } finally {
    if (isCurrentRead()) {
      ctx.read = null
      loading.value = false
    }
  }
}

const reload = () => {
  actionError.value = ''
  actionNotice.value = ''
  return refresh(session)
}

const loadPlanRuns = async (plan) => {
  const ctx = session
  if (!isCurrent(ctx)) return
  runsLoadingPlanId.value = plan.planId
  try {
    const resp = await api.listChatExportScheduleRuns(plan.planId, {
      account: ctx.account,
      limit: 50,
      offset: 0,
      signal: ctx.ops.signal,
    })
    if (!isCurrent(ctx)) return
    runsByPlan.value = {
      ...runsByPlan.value,
      [plan.planId]: Array.isArray(resp?.runs) ? resp.runs : [],
    }
  } catch (error) {
    if (isCurrent(ctx)) actionError.value = error?.message || '读取运行历史失败。'
  } finally {
    if (isCurrent(ctx) && runsLoadingPlanId.value === plan.planId) {
      runsLoadingPlanId.value = ''
    }
  }
}

const toggleRuns = async (plan) => {
  if (expandedPlanId.value === plan.planId) {
    expandedPlanId.value = ''
    return
  }
  expandedPlanId.value = plan.planId
  await loadPlanRuns(plan)
}

const runAction = async (fn, { notice = '', refreshJobs = false, reloadRunsPlan = null } = {}) => {
  const ctx = session
  if (!isCurrent(ctx) || pendingAction.value) return
  pendingAction.value = true
  actionError.value = ''
  actionNotice.value = ''
  try {
    await fn({ account: ctx.account, signal: ctx.ops.signal })
    if (!isCurrent(ctx)) return
    if (notice) actionNotice.value = notice
    if (refreshJobs) emit('refresh-jobs')
  } catch (error) {
    if (isCurrent(ctx)) actionError.value = error?.message || '操作失败。'
  } finally {
    if (isCurrent(ctx)) {
      await refresh(ctx)
      if (isCurrent(ctx) && reloadRunsPlan) {
        await loadPlanRuns(reloadRunsPlan)
      }
      if (isCurrent(ctx)) pendingAction.value = false
    }
  }
}

const startTimeEdit = (plan) => {
  editingPlanId.value = plan.planId
  editingTime.value = plan.scheduleTime || '09:00'
}

const cancelTimeEdit = () => {
  editingPlanId.value = ''
}

const saveTimeEdit = (plan) =>
  runAction(async ({ account, signal }) => {
    await api.updateChatExportSchedule(
      plan.planId,
      { account, schedule_time: editingTime.value },
      { signal }
    )
    editingPlanId.value = ''
  }, { notice: '已更新定时执行时间。' })

const toggleEnabled = (plan, enabled) =>
  runAction(
    ({ account, signal }) =>
      enabled
        ? api.resumeChatExportSchedule(plan.planId, { account, signal })
        : api.pauseChatExportSchedule(plan.planId, { account, signal }),
    { notice: enabled ? '定时增量计划已恢复。' : '定时增量计划已暂停。' }
  )

const removePlan = (plan) =>
  runAction(
    ({ account, signal }) => api.deleteChatExportSchedule(plan.planId, { account, signal }),
    { notice: '已删除定时计划，已导出的目录与文件保持不变。' }
  )

const reconcile = (plan) =>
  runAction(
    ({ account, signal }) => api.reconcileChatExportSchedule(plan.planId, { account }, { signal }),
    { notice: '已完成状态对账。', reloadRunsPlan: expandedPlanId.value === plan.planId ? plan : null }
  )

const resolveRun = (plan, run, action) =>
  runAction(
    ({ account, signal }) =>
      api.resolveChatExportScheduleRun(plan.planId, run.runId, { account, action }, { signal }),
    {
      notice: {
        run_now: '已按原固定名单加入后台补跑队列。',
        skip: '已跳过本次错过的计划时点。',
        verify: '已核对提交回执并更新运行结果。',
        rebind: '已按当前磁盘完整基线解除阻塞。',
      }[action] || '已处理。',
      refreshJobs: action === 'run_now',
      reloadRunsPlan: plan,
    }
  )

const createFromSelectedJob = () => {
  const job = props.completedNativeJobs.find((item) => item.exportId === selectedSourceJobId.value)
  if (!job) return
  const usernames = Array.isArray(job.options?.usernames) ? job.options.usernames.filter(Boolean) : []
  return runAction(
    ({ account, signal }) =>
      api.createChatExportSchedule(
        {
          account,
          source_export_id: job.exportId,
          output_dir: job.folderPath,
          folder_name: job.folderName || job.options?.folderName || null,
          usernames,
          format: job.options?.format || 'json',
          start_time: job.options?.startTime ?? null,
          end_time: job.options?.endTime ?? null,
          include_hidden: job.options?.includeHidden !== false,
          include_official: !!job.options?.includeOfficial,
          include_media: job.options?.includeMedia !== false,
          media_kinds: Array.isArray(job.options?.mediaKinds) ? job.options.mediaKinds : [],
          message_types: Array.isArray(job.options?.messageTypes) ? job.options.messageTypes : [],
          html_page_size: Number(job.options?.htmlPageSize ?? 1000),
          privacy_mode: !!job.options?.privacyMode,
          directory_layout: job.options?.directoryLayout ?? null,
          schedule_time: newScheduleTime.value,
          enabled: true,
        },
        { signal }
      ),
    { notice: `已创建每日 ${newScheduleTime.value} 定时增量导出计划。` }
  )
}

watch(
  () => props.completedNativeJobs,
  (list) => {
    const items = Array.isArray(list) ? list : []
    if (!items.some((item) => item.exportId === selectedSourceJobId.value)) {
      selectedSourceJobId.value = items[0]?.exportId || ''
    }
  },
  { immediate: true }
)

watch(
  () => props.account,
  (account) => {
    closeSession()
    schedules.value = []
    runsByPlan.value = {}
    readError.value = ''
    actionError.value = ''
    actionNotice.value = ''
    editingPlanId.value = ''
    expandedPlanId.value = ''
    pendingAction.value = false
    session = { account, ops: new AbortController(), read: null }
    if (account) refresh(session)
  },
  { immediate: true, flush: 'sync' }
)

onScopeDispose(closeSession)
</script>

<style scoped>
.export-schedules {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.export-schedules__note {
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
}
.export-schedules__notice {
  margin: 0;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 12px;
  background: var(--export-accent-soft, #edf9f2);
  color: var(--export-accent-text, #087a41);
}
.export-schedules__warning {
  margin: 6px 0 0;
  padding: 6px 10px;
  border: 1px solid var(--export-danger-border, #f1c0bc);
  border-radius: 6px;
  font-size: 12px;
  background: var(--export-danger-soft, #fff2f1);
  color: var(--export-danger-text, #b42318);
}
.export-schedules__create {
  padding: 10px 12px;
  border: 1px solid var(--app-border);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
.export-schedules__create-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.export-schedules__create-head small {
  color: var(--app-text-secondary);
}
.export-schedules__create-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__create-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__create-field--source {
  flex: 1 1 260px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__field-label {
  flex: 0 0 auto;
  white-space: nowrap;
}
.export-schedules__create-row select,
.export-schedules__create-row input,
.export-schedules__inline-edit input {
  border: 1px solid var(--app-border);
  border-radius: 5px;
  padding: 4px 6px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
.export-schedules__source-select {
  flex: 1 1 0;
  width: 100%;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}
.export-schedules__inline-edit input {
  margin-left: 6px;
}
.export-schedules__list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__card {
  border: 1px solid var(--app-border);
  border-radius: 8px;
  padding: 10px 12px;
  background: var(--app-surface-bg);
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
.export-schedules__card-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}
.export-schedules__card-title {
  flex: 1 1 220px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules .app-export-status[data-status='enabled'],
.export-schedules .app-export-status[data-status='verified_change'] {
  border-color: var(--export-accent-border, #bce7cc);
  background: var(--export-accent-soft, #edf9f2);
  color: var(--export-accent-text, #087a41);
}
.export-schedules .app-export-status[data-status='paused'],
.export-schedules .app-export-status[data-status='unchanged'] {
  border-color: var(--app-border, #d8dde3);
  background: var(--app-surface-muted, #f3f4f6);
  color: var(--app-text-secondary, #5c6672);
}
.export-schedules .app-export-status[data-status='queued'],
.export-schedules .app-export-status[data-status='running'],
.export-schedules .app-export-status[data-status='reserved'],
.export-schedules .app-export-status[data-status='missed'] {
  border-color: var(--export-warning-border, #f2d79a);
  background: var(--export-warning-soft, #fff8e8);
  color: var(--export-warning-text, #8a5a00);
}
.export-schedules .app-export-status[data-status='failed'],
.export-schedules .app-export-status[data-status='uncertain'] {
  border-color: var(--export-danger-border, #f1c0bc);
  background: var(--export-danger-soft, #fff2f1);
  color: var(--export-danger-text, #b42318);
}
.export-schedules__card-title h4 {
  margin: 0;
  font-size: 14px;
  color: var(--app-text-primary);
}
.export-schedules__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--app-text-secondary);
}
.export-schedules__path {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--app-text-secondary);
  overflow-wrap: anywhere;
}
.export-schedules__badges {
  align-self: flex-start;
  flex: 0 0 auto;
}
.export-schedules__badges,
.export-schedules__actions,
.export-schedules__run-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.export-schedules__timing {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12px;
  color: var(--app-text-secondary);
}
.export-schedules__actions {
  margin-top: 8px;
}
.export-schedules__danger {
  color: #b42318;
}
.export-schedules__runs {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--app-border);
}
.export-schedules__runs-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 6px;
}
.export-schedules__run-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.export-schedules__run-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--app-shell-bg, rgba(0, 0, 0, 0.02));
  font-size: 12px;
}
.export-schedules__run-info {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  flex: 1 1 200px;
  min-width: 0;
  max-width: 100%;
}
.export-schedules__run-msg {
  width: 100%;
  margin: 2px 0 0;
  color: var(--app-text-secondary);
  overflow-wrap: anywhere;
}
</style>
