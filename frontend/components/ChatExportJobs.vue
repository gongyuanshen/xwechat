<template>
  <div class="chat-export-jobs">
    <div class="chat-export-jobs__tabs" role="tablist" aria-label="导出任务视图">
      <button
        type="button"
        role="tab"
        class="app-export-secondary-button"
        :aria-selected="activeView === 'jobs'"
        @click="activeView = 'jobs'"
      >
        后台任务
      </button>
      <button
        type="button"
        role="tab"
        class="app-export-secondary-button"
        :aria-selected="activeView === 'schedules'"
        @click="activeView = 'schedules'"
      >
        定时增量计划
      </button>
    </div>

    <ChatExportSchedulePanel
      v-if="activeView === 'schedules'"
      :account="account"
      :completed-native-jobs="completedNativeJobs"
      @refresh-jobs="reload"
    />

    <template v-else>
    <div class="chat-export-jobs__toolbar">
      <label v-if="concurrency !== null">
        同时运行任务数
        <select
          :value="concurrency"
          :disabled="pendingAction || !!readError"
          @change="changeConcurrency"
        >
          <option v-for="level in 5" :key="level" :value="level">{{ level }}</option>
        </select>
      </label>
      <button type="button" class="app-export-secondary-button" :disabled="loading || pendingAction" @click="reload">
        刷新任务
      </button>
    </div>

    <ErrorNotice v-if="readError" :message="visibleError(readError)" compact />
    <ErrorNotice v-if="actionError" :message="visibleError(actionError)" compact />
    <form v-if="settingsInvalid" class="chat-export-jobs__toolbar" @submit.prevent="replaceInvalidConcurrency">
      <label>
        新的同时运行任务数
        <select v-model="replacementConcurrency" :disabled="loading || pendingAction">
          <option :value="null" disabled>请选择</option>
          <option v-for="level in 5" :key="level" :value="level">{{ level }}</option>
        </select>
      </label>
      <button type="submit" class="app-export-secondary-button"
        :disabled="loading || pendingAction || !validConcurrency(replacementConcurrency)">
        保存并恢复调度
      </button>
      <p class="chat-export-jobs__note">此设置影响本机所有账号，保存后可能启动已经入队的任务。</p>
    </form>
    <p v-if="loading" class="chat-export-jobs__note" role="status">正在读取当前账号的任务…</p>
    <p v-else-if="!readError && !jobs.length" class="chat-export-jobs__note">
      当前账号还没有后台导出任务。可在会话的「详情 → 导出所选聊天」中添加。
    </p>

    <ul v-if="jobs.length" class="chat-export-jobs__list" aria-label="当前账号的聊天导出任务">
      <li v-for="job in jobs" :key="job.exportId" class="chat-export-jobs__row">
        <div class="chat-export-jobs__body">
          <h4>{{ taskTitle(job) }}</h4>
          <p class="chat-export-jobs__note">{{ formatDate(job.createdAt) }}</p>
          <p v-if="activeStatuses.has(job.status) && job.progress?.conversationsTotal > 0" class="chat-export-jobs__note">
            已处理 {{ job.progress.conversationsDone }} / {{ job.progress.conversationsTotal }} 个会话
          </p>
          <p v-if="job.status === 'paused'" class="chat-export-jobs__note">
            {{ job.options?.outputMode === 'folder' ? '继续后将重新准备增量文件。' : '继续后将重新生成此归档。' }}
          </p>
          <p v-if="job.status === 'awaiting_save'" class="chat-export-jobs__note">
            {{ privacyMode && !job.options?.privacyMode
              ? '隐私模式已隐藏未脱敏目录的保存操作。'
              : browserFolderExportSupported ? '请选择原目录或其上一级目录，确认后才会写入文件。' : '请在支持目录读写的浏览器中保存。' }}
          </p>
          <ChatExportMissing v-if="!privacyMode && (job.missingDetailCount || writeFailures[job.exportId])"
            :job="job" :account="account" :write-failure="writeFailures[job.exportId]" return-source="jobs" @locate="emit('locate')" />
          <ErrorNotice v-if="job.status === 'error' && job.error" :message="visibleError(job.error)" compact />
          <p v-if="job.status === 'done' && job.options?.outputMode === 'folder' && job.folderReady === true" class="chat-export-jobs__note">
            增量目录已更新<span v-if="!privacyMode && job.folderPath">：{{ job.folderPath }}</span>
          </p>
          <p v-else-if="job.folderUnavailable === true" class="chat-export-jobs__note">任务已完成，原保存目录已不可用。</p>
          <p v-if="job.status === 'done' && job.options?.outputMode !== 'folder' && !job.zipReady" class="chat-export-jobs__note">归档文件已不可用。</p>
          <p v-else-if="job.status === 'done' && job.zipReady && privacyMode && !job.options?.privacyMode" class="chat-export-jobs__note">
            隐私模式已隐藏这份未脱敏的归档下载。
          </p>
        </div>
        <div class="chat-export-jobs__actions">
          <span class="app-export-status" :data-status="job.status" aria-live="polite">{{ statusLabels[job.status] }}</span>
          <button
            v-if="job.status === 'awaiting_save' && browserFolderExportSupported && (!privacyMode || job.options?.privacyMode)"
            type="button"
            class="app-export-secondary-button"
            :disabled="pendingAction || !!readError"
            @click="saveFolder(job)"
          >选择目录并保存</button>
          <button
            v-if="pausableStatuses.has(job.status)"
            type="button"
            class="app-export-secondary-button"
            :disabled="pendingAction || !!readError"
            @click="setPaused(job, true)"
          >暂停</button>
          <button
            v-if="job.status === 'paused'"
            type="button"
            class="app-export-secondary-button"
            :disabled="pendingAction || !!readError"
            @click="setPaused(job, false)"
          >继续</button>
          <button
            v-if="pausableStatuses.has(job.status) || job.status === 'paused'"
            type="button"
            class="app-export-secondary-button"
            :disabled="pendingAction || !!readError"
            @click="cancel(job)"
          >取消任务</button>
          <a
            v-if="job.status === 'done' && job.options?.outputMode !== 'folder' && job.zipReady && !readError && (!privacyMode || job.options?.privacyMode)"
            class="app-export-secondary-button"
            :href="api.chatExportDownloadUrl(job.exportId, account)"
            download
          >下载 ZIP</a>
        </div>
      </li>
    </ul>
    </template>
  </div>
</template>

<script setup>
import { storeToRefs } from 'pinia'
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import { useApi } from '~/composables/useApi'
import { useApiBase } from '~/composables/useApiBase'
import { NO_BROWSER_EXPORT_DIRECTORY, saveQueuedBrowserIncrement, supportsBackgroundFolderExport } from '~/lib/chat/browser-incremental-export'
import { usePrivacyStore } from '~/stores/privacy'

const ChatExportSchedulePanel = defineNamedAsyncComponent('ChatExportSchedulePanel', () => import('./ChatExportSchedulePanel.vue'))
const ChatExportMissing = defineNamedAsyncComponent('ChatExportMissing', () => import('./chat/ChatExportMissing.vue'))

const props = defineProps({
  account: { type: String, required: true },
  initialView: { type: String, default: 'jobs' },
})

const api = useApi()
const apiBase = useApiBase()
const { privacyMode } = storeToRefs(usePrivacyStore())
const emit = defineEmits(['locate'])
const activeView = ref(props.initialView === 'schedules' ? 'schedules' : 'jobs')
const jobs = ref([])
const completedNativeJobs = computed(() =>
  jobs.value.filter(
    (job) =>
      job.status === 'done'
      && job.options?.outputMode === 'folder'
      && job.folderReady === true
      && !!job.folderPath
      && Array.isArray(job.options?.usernames)
      && job.options.usernames.length > 0
  )
)
const writeFailures = ref({})
const searchVisit = typeof useState === 'function' ? useState('search-visit', () => null) : ref(null)
const concurrency = ref(null)
const loading = ref(false)
const readError = ref('')
const actionError = ref('')
const settingsInvalid = ref(false)
const replacementConcurrency = ref(null)
const pendingAction = ref(false)
const browserFolderExportSupported = ref(false)
onMounted(() => { browserFolderExportSupported.value = supportsBackgroundFolderExport() })
const statusLabels = {
  queued: '排队中', running: '导出中', pausing: '正在暂停', paused: '已暂停', cancelling: '正在取消',
  finalizing: '正在保存', awaiting_save: '待保存', done: '已完成', error: '失败', cancelled: '已取消'
}
const pausableStatuses = new Set(['queued', 'running'])
const activeStatuses = new Set(['queued', 'running', 'pausing', 'cancelling', 'finalizing'])
const formatLabels = {
  html: 'HTML', json: 'JSON', txt: 'TXT', excel: 'Excel',
  weclone_csv: 'WeClone CSV', compact_json: '精简 JSON', chatlab_jsonl: 'JSONL（流式）',
}
const formatLabel = (format) => formatLabels[format] ?? '聊天记录'
const taskTitle = job => {
  const folder = job.options?.outputMode === 'folder'
  const name = folder ? job.folderName : job.fileName
  return !privacyMode.value && name ? name : `${formatLabel(job.options?.format)} ${folder ? '增量目录' : '导出'}`
}
const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' })
const formatDate = (epochSeconds) => dateFormat.format(epochSeconds * 1000)
const visibleError = (message) => privacyMode.value ? '操作失败。为避免显示账号或路径，隐私模式已隐藏详情。' : message
const validConcurrency = (value) => Number.isInteger(value) && value >= 1 && value <= 5

let session = null
let timer
const isCurrent = (context) => context !== null && session === context && props.account === context.account

const refresh = async (context) => {
  if (!isCurrent(context)) return
  clearTimeout(timer)
  context.read?.abort()
  const request = new AbortController()
  context.read = request
  const isCurrentRead = () => isCurrent(context) && context.read === request
  loading.value = concurrency.value === null
  try {
    const response = await api.listChatExports({ account: context.account, background: true, signal: request.signal })
    if (!isCurrentRead()) return
    if (!validConcurrency(response?.concurrency) || !Array.isArray(response.jobs)
      || response.jobs.some(job => job?.account !== context.account || job.background !== true
        || !job.exportId || !Object.hasOwn(statusLabels, job.status) || !Number.isFinite(job.createdAt))) {
      throw new Error('后台导出任务返回了无效数据或其他账号的记录。')
    }
    jobs.value = response.jobs
    concurrency.value = response.concurrency
    readError.value = ''
    settingsInvalid.value = false
    replacementConcurrency.value = null
    const trip = searchVisit.value
    if (trip?.returning && trip.view === 'export-missing' && trip.data?.source === 'jobs'
      && trip.account === context.account && !jobs.value.some(item => item.exportId === trip.data.exportId)) {
      trip.controller?.abort()
      searchVisit.value = null
    }
  } catch (error) {
    if (isCurrentRead()) {
      readError.value = error.message
      settingsInvalid.value = error.code === 'chat_export_queue_settings_invalid'
      if (settingsInvalid.value) concurrency.value = null
      else replacementConcurrency.value = null
    }
  } finally {
    if (isCurrentRead()) {
      context.read = null
      loading.value = false
      if (!readError.value && jobs.value.some(job => activeStatuses.has(job.status))) {
        timer = setTimeout(() => refresh(context), 1500)
      }
    }
  }
}

const reload = () => {
  actionError.value = ''
  return refresh(session)
}

const runAction = async (action, replaceInvalidSettings = false) => {
  const context = session
  if (!isCurrent(context) || pendingAction.value ||
    (readError.value && !(replaceInvalidSettings && settingsInvalid.value))) return
  clearTimeout(timer)
  context.read?.abort()
  context.read = null
  pendingAction.value = true
  actionError.value = ''
  try {
    await action({ account: context.account, signal: context.operations.signal })
  } catch (error) {
    if (isCurrent(context)) actionError.value = error.message
  } finally {
    if (isCurrent(context)) {
      await refresh(context)
      if (isCurrent(context)) pendingAction.value = false
    }
  }
}

const setPaused = (job, paused) => runAction(options => api.setChatExportPaused(job.exportId, paused, options))
const cancel = (job) => runAction(options => api.cancelChatExport(job.exportId, options))
const saveFolder = (job) => {
  const context = session
  return runAction(async ({ account, signal }) => {
    context.unredactedWrite = !job.options?.privacyMode
    try {
      let selected
      try {
        selected = await window.showDirectoryPicker({ mode: 'readwrite' })
      } catch (error) {
        if (error?.name === 'AbortError') throw new Error(NO_BROWSER_EXPORT_DIRECTORY, { cause: error })
        throw error
      }
      signal.throwIfAborted()
      if (privacyMode.value && context.unredactedWrite) throw new Error('隐私模式下不能保存未脱敏的目录。')
      await saveQueuedBrowserIncrement({ apiBase, account, exportId: job.exportId, selected, signal })
      if (isCurrent(context)) delete writeFailures.value[job.exportId]
    } catch (error) {
      if (isCurrent(context) && error.browserWrite) writeFailures.value[job.exportId] = error.browserWrite
      throw error
    } finally {
      context.unredactedWrite = false
    }
  })
}
const changeConcurrency = (event) => {
  const value = Number(event.target.value)
  event.target.value = String(concurrency.value)
  return runAction(options => api.setChatExportConcurrency(value, options))
}

const replaceInvalidConcurrency = () => {
  const value = replacementConcurrency.value
  if (!settingsInvalid.value || loading.value || !validConcurrency(value)) return
  return runAction(options => api.setChatExportConcurrency(value, options), true)
}

const closeSession = () => {
  clearTimeout(timer)
  session?.read?.abort()
  session?.operations.abort()
  session = null
}

watch(() => props.account, (account) => {
  closeSession()
  jobs.value = []
  const trip = searchVisit.value
  writeFailures.value = trip?.returning && trip.view === 'export-missing' && trip.account === account
    && trip.data?.writeFailure && trip.data.exportId
    ? { [trip.data.exportId]: trip.data.writeFailure }
    : {}
  concurrency.value = null
  readError.value = ''
  actionError.value = ''
  settingsInvalid.value = false
  replacementConcurrency.value = null
  pendingAction.value = false
  session = { account, operations: new AbortController(), read: null }
  refresh(session)
}, { immediate: true, flush: 'sync' })
watch(privacyMode, enabled => {
  if (enabled && session?.unredactedWrite) {
    session.operations.abort()
    session.operations = new AbortController()
  }
}, { flush: 'sync' })
onScopeDispose(closeSession)
</script>

<style scoped>
.chat-export-jobs {
  margin-top: 12px;
}
.chat-export-jobs__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}
.chat-export-jobs__tabs button[aria-selected="true"] {
  border-color: var(--app-accent);
  color: var(--app-accent);
  font-weight: 600;
}
.chat-export-jobs__toolbar,
.chat-export-jobs__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.chat-export-jobs__toolbar {
  justify-content: space-between;
}
.chat-export-jobs__toolbar label,
.chat-export-jobs__note {
  color: var(--app-text-secondary);
  font-size: 13px;
}
.chat-export-jobs__toolbar select {
  margin-left: 6px;
  border: 1px solid var(--app-border);
  border-radius: 5px;
  padding: 4px 6px;
  background: var(--app-surface-bg);
  color: var(--app-text-primary);
}
.chat-export-jobs__list {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.chat-export-jobs__row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 16px;
  border-top: 1px solid var(--app-border);
  padding: 10px 0;
  content-visibility: auto;
  contain-intrinsic-size: auto 76px;
}
.chat-export-jobs__body {
  min-width: 125px;
  flex: 1 1 125px;
}
.chat-export-jobs__body h4 {
  margin: 0;
  color: var(--app-text-primary);
  font-size: 14px;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.chat-export-jobs__note {
  margin: 4px 0;
  overflow-wrap: anywhere;
}
</style>
