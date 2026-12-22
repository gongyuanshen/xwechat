<template>
  <section class="space-y-3 rounded-lg border p-2.5 text-xs leading-5" aria-label="从指定会话提炼表达风格" :aria-busy="!!busy">
    <div class="flex items-center justify-between gap-2">
      <h5 class="font-semibold">从指定会话提炼个人表达风格</h5>
      <button v-if="busy && busy !== 'load'" type="button" @click="cancelInFlight">取消</button>
    </div>

    <p v-if="busy === 'load'" role="status">正在读取会话和模型配置…</p>
    <p v-if="error" role="alert" class="break-words text-red-600 dark:text-red-300">{{ error }}</p>
    <p v-if="notice" role="status" class="break-words text-emerald-700 dark:text-emerald-300">{{ notice }}</p>

    <template v-if="profiles">
      <fieldset :disabled="!!busy" class="space-y-2">
        <legend class="font-medium">1. 选择样本会话、日期范围与适用关系</legend>
        <div class="max-h-36 space-y-1 overflow-auto rounded border p-2" role="group" aria-label="样本会话列表">
          <label v-for="chat in selectableConversations" :key="chat.username" class="flex items-center gap-1.5 break-all">
            <input v-model="selectedSessions" type="checkbox" :value="chat.username">
            <span>{{ chat.label }}</span>
          </label>
          <p v-if="!selectableConversations.length" class="opacity-70">当前账号没有可选会话。</p>
        </div>

        <div class="grid grid-cols-2 gap-2">
          <label class="grid gap-1">开始日期（可选）
            <input v-model="startDate" type="date" aria-label="样本开始日期" class="rounded border bg-transparent px-1.5 py-1">
          </label>
          <label class="grid gap-1">结束日期（可选）
            <input v-model="endDate" type="date" aria-label="样本结束日期" class="rounded border bg-transparent px-1.5 py-1">
          </label>
        </div>

        <label class="flex items-center gap-2">
          <span class="shrink-0">适用关系</span>
          <input v-model="relationship" maxlength="120" aria-label="提炼适用关系"
            class="w-full min-w-0 rounded border bg-transparent px-2 py-1" placeholder="如：同事、客户、朋友">
        </label>

        <p class="opacity-70">仅收集所选会话中可确认由本人发出的普通文字，自动排除对方发言、引用、转发、空白与撤回消息；未选会话不会进入样本池。</p>

        <div class="flex flex-wrap items-center gap-2">
          <button type="button" :disabled="!selectedSessions.length" @click="previewSamples">
            {{ busy === 'preview' ? '统计中…' : '预览样本数' }}
          </button>
        </div>
      </fieldset>

      <div v-if="samplePreview" class="space-y-1.5 rounded border p-2" role="region" aria-label="样本预览结果">
        <p class="font-medium">有效本人文字样本：{{ samplePreview.total_samples }} 条（扫描 {{ samplePreview.total_scanned }} 条）</p>
        <ul class="space-y-0.5 opacity-80">
          <li v-for="row in samplePreview.per_session" :key="row.session" class="break-all">
            {{ sessionLabel(row.session) }}：有效 {{ row.eligible_count }} 条
            <template v-if="row.processed_count"> · 已提炼 {{ row.processed_count }} 条</template>
            <template v-if="row.new_count && row.processed_count"> · 新增 {{ row.new_count }} 条</template>
            <template v-if="row.revoked_or_removed_count"> · 已撤回/移除 {{ row.revoked_or_removed_count }} 条</template>
          </li>
        </ul>
        <p v-if="samplePreview.stats?.samples" class="opacity-75">
          平均 {{ samplePreview.stats.average_length }} 字 · 礼貌 {{ samplePreview.stats.polite }} 条 · 口语 {{ samplePreview.stats.casual }} 条
          <template v-if="samplePreview.stats.phrases?.length"> · 常说：{{ ranked(samplePreview.stats.phrases) }}</template>
        </p>
      </div>

      <fieldset :disabled="!!busy" class="space-y-2 border-t pt-2">
        <legend class="font-medium">2. 提炼候选风格（支持断点续做与增量更新）</legend>
        <ReplyModelSelect v-model="profile" :profiles="profiles" label="提炼模型" />
        <AiPlanUsage v-if="planSelected" />
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" :disabled="!selectedSessions.length" @click="runExtract('start')">
            {{ busy === 'extract' ? '提炼中…' : '提炼风格' }}
          </button>
          <button v-if="extraction && extraction.can_resume" type="button" @click="runExtract('resume')">
            继续提炼
          </button>
          <button v-if="extraction" type="button" @click="runExtract('update')">
            增量更新
          </button>
        </div>
      </fieldset>

      <div v-if="extraction" class="space-y-2 rounded border p-2" role="region" aria-label="候选风格结果">
        <div class="flex flex-wrap items-center justify-between gap-1">
          <span class="font-medium">状态：{{ statusLabel(extraction.status) }}</span>
          <span class="opacity-75 tabular-nums">已处理 {{ extraction.processed_samples }} 条<template v-if="extraction.evicted_samples"> · 已剔除 {{ extraction.evicted_samples }} 条</template></span>
        </div>

        <dl v-if="extraction.candidate" class="space-y-1">
          <div v-for="(label, key) in fields" :key="key" class="flex gap-2">
            <dt class="shrink-0 opacity-70">{{ label }}：</dt>
            <dd class="min-w-0 break-words">{{ extraction.candidate[key] || '（未提炼出明显偏好）' }}</dd>
          </div>
        </dl>

        <fieldset v-if="extraction.candidate" :disabled="!!busy" class="space-y-2 border-t pt-2">
          <legend class="font-medium">3. 同来信并排试写对比（不发消息、不开自动回复）</legend>
          <label class="grid gap-1">输入一条对方来信
            <textarea v-model="compareQuestion" rows="2" maxlength="1000" aria-label="对比试写来信"
              class="w-full resize-y rounded border bg-transparent px-2 py-1" placeholder="输入对方可能发来的消息，对比旧版与候选风格" />
          </label>
          <button type="button" :disabled="!compareQuestion.trim()" @click="runCompare">
            {{ busy === 'compare' ? '并排试写中…' : '并排试写对比' }}
          </button>

          <div v-if="comparison" class="grid grid-cols-1 gap-2 sm:grid-cols-2" role="region" aria-label="并排试写结果">
            <div class="rounded border p-2">
              <p class="font-medium opacity-75">当前已保存风格（v{{ comparison.current.version }}）</p>
              <p class="mt-1 whitespace-pre-wrap break-words">{{ comparison.current.draft }}</p>
            </div>
            <div class="rounded border border-emerald-500/40 bg-emerald-500/5 p-2">
              <p class="font-medium text-emerald-700 dark:text-emerald-300">候选提炼风格（未生效）</p>
              <p class="mt-1 whitespace-pre-wrap break-words">{{ comparison.candidate.draft }}</p>
            </div>
          </div>
        </fieldset>

        <fieldset v-if="extraction.candidate" :disabled="!!busy" class="space-y-2 border-t pt-2">
          <legend class="font-medium">4. 手动采用与回滚</legend>
          <div class="max-h-24 space-y-1 overflow-auto rounded border p-1.5" role="group" aria-label="采用生效范围">
            <label v-for="chat in adoptableTargets" :key="chat.username" class="flex items-center gap-1.5 break-all">
              <input v-model="adoptTargets" type="checkbox" :value="chat.username">
              <span>{{ chat.label }}</span>
            </label>
          </div>
          <p class="opacity-70">候选风格在点击「采用」并确认前不会生效；采用时保留上一版偏好以便一键回滚，不会开启自动回复。</p>
          <div class="flex flex-wrap items-center gap-2">
            <button type="button" :disabled="!adoptTargets.length" @click="adoptCandidate">
              {{ busy === 'adopt' ? '采用中…' : '采用' }}
            </button>
            <button v-if="canRollback" type="button" @click="rollbackAdopted">
              {{ busy === 'rollback' ? '回滚中…' : '回滚' }}
            </button>
          </div>
        </fieldset>
      </div>
    </template>
  </section>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AiPlanUsage from '../AiPlanUsage.vue'
import { approveModels, configuredTarget, usesPlan } from '~/lib/ai-routing'
import { useAiApi } from '~/composables/useAiApi'
import ReplyModelSelect from './ReplyModelSelect.vue'

const props = defineProps({
  scope: { type: Object, required: true },
  version: { type: Number, required: true },
  currentPreferences: { type: Object, required: true },
  canRollback: { type: Boolean, default: false },
})
const emit = defineEmits(['candidate', 'adopted', 'rolled-back'])
const api = useAiApi()
const fields = { tone: '语气句长', phrasing: '惯用说法', address: '对方称呼', avoid: '表达避讳', relationship: '关系标签' }

const profiles = ref(null), routing = ref(null), conversations = ref([])
const profile = ref(null)
const selectedSessions = ref([])
const startDate = ref(''), endDate = ref('')
const savedRange = ref({ startDate: '', endDate: '', start_time: null, end_time: null })
const relationship = ref('')
const samplePreview = ref(null)
const extraction = ref(null)
const compareQuestion = ref(''), comparison = ref(null)
const adoptTargets = ref([])
const busy = ref('load'), error = ref(''), notice = ref('')

let activeController = null
let requestSeq = 0

const scopeKey = () => JSON.stringify([props.scope.account, props.scope.owner, props.scope.username, props.scope.snapshotGeneration])
const ranked = items => items.map(([value, count]) => `${value} × ${count}`).join('、')
const statusLabel = s => ({ in_progress: '提炼中', interrupted: '已中断（可续做）', completed: '已完成' }[s] || s)

const selectableConversations = computed(() => {
  const map = new Map()
  map.set(props.scope.username, { username: props.scope.username, label: `当前私聊 · ${props.scope.username}` })
  for (const chat of conversations.value) {
    if (!chat?.username || chat.username === props.scope.owner) continue
    const prefix = chat.username.endsWith('@chatroom') ? '群 · ' : '私聊 · '
    map.set(chat.username, { username: chat.username, label: prefix + (chat.name || chat.username) })
  }
  return Array.from(map.values())
})

const adoptableTargets = computed(() => selectableConversations.value.filter(c => !c.username.endsWith('@chatroom')))

const planSelected = computed(() => profiles.value
  ? usesPlan(profiles.value, profile.value?.id || routing.value?.effective?.preview?.profile_id)
  : false)

function sessionLabel(id) {
  return selectableConversations.value.find(c => c.username === id)?.label || id
}

function formatLocalDate(ts) {
  if (!Number.isSafeInteger(ts) || ts < 0) return ''
  const d = new Date(ts * 1000)
  const y = String(d.getFullYear()).padStart(4, '0')
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function restoreSavedRange(ext) {
  const sd = formatLocalDate(ext?.start_time)
  const ed = formatLocalDate(ext?.end_time)
  startDate.value = sd
  endDate.value = ed
  savedRange.value = {
    startDate: sd,
    endDate: ed,
    start_time: Number.isSafeInteger(ext?.start_time) ? ext.start_time : null,
    end_time: Number.isSafeInteger(ext?.end_time) ? ext.end_time : null,
  }
}

function parseDateRange() {
  let start_time = null
  let end_time = null
  if (startDate.value) {
    if (startDate.value === savedRange.value.startDate && savedRange.value.start_time !== null) {
      start_time = savedRange.value.start_time
    } else {
      const ms = Date.parse(`${startDate.value}T00:00:00`)
      if (!Number.isFinite(ms)) throw new Error('开始日期格式无效')
      start_time = Math.floor(ms / 1000)
    }
  }
  if (endDate.value) {
    if (endDate.value === savedRange.value.endDate && savedRange.value.end_time !== null) {
      end_time = savedRange.value.end_time
    } else {
      const ms = Date.parse(`${endDate.value}T23:59:59`)
      if (!Number.isFinite(ms)) throw new Error('结束日期格式无效')
      end_time = Math.floor(ms / 1000)
    }
  }
  if (start_time !== null && end_time !== null && end_time < start_time) {
    throw new Error('结束日期不能早于开始日期')
  }
  return { start_time, end_time }
}

function selectionMatchesExtraction(sessions, range) {
  const ext = extraction.value
  if (!ext?.extraction_id || !Array.isArray(ext.sessions)) return false
  if (ext.sessions.length !== sessions.length || ext.sessions.some((s, i) => s !== sessions[i])) return false
  const extStart = Number.isSafeInteger(ext.start_time) ? ext.start_time : null
  const extEnd = Number.isSafeInteger(ext.end_time) ? ext.end_time : null
  return extStart === range.start_time && extEnd === range.end_time
}

function beginRequest(kind) {
  activeController?.abort()
  activeController = new AbortController()
  const seq = ++requestSeq
  const snapshot = scopeKey()
  const signal = activeController.signal
  busy.value = kind
  error.value = ''
  notice.value = ''
  const isCurrent = () => seq === requestSeq && !signal.aborted && snapshot === scopeKey()
  return { seq, signal, isCurrent }
}

function cancelInFlight() {
  requestSeq += 1
  activeController?.abort()
  activeController = null
  busy.value = ''
  notice.value = '已取消当前操作'
}

function resetState() {
  requestSeq += 1
  activeController?.abort()
  activeController = null
  selectedSessions.value = [props.scope.username]
  adoptTargets.value = [props.scope.username]
  relationship.value = props.currentPreferences?.relationship || ''
  startDate.value = ''
  endDate.value = ''
  savedRange.value = { startDate: '', endDate: '', start_time: null, end_time: null }
  samplePreview.value = null
  extraction.value = null
  comparison.value = null
  compareQuestion.value = ''
  error.value = ''
  notice.value = ''
  emit('candidate', null)
}

async function loadInitial() {
  resetState()
  const { signal, isCurrent } = beginRequest('load')
  try {
    const opts = { signal, retry: 0 }
    const [settings, chats, state] = await Promise.all([
      api.request('/settings', opts),
      api.request('/conversations?account=' + encodeURIComponent(props.scope.account), opts),
      api.request('/insights/reply-style/extract/state', { ...opts, method: 'POST', body: { ...props.scope } }),
    ])
    if (!isCurrent()) return
    if (!Array.isArray(settings?.profiles) || !settings.routing?.effective || !Array.isArray(chats)) {
      throw new Error('模型配置或会话列表格式无效')
    }
    profiles.value = settings.profiles
    routing.value = settings.routing
    conversations.value = chats
    if (state?.extraction) {
      extraction.value = state.extraction
      if (Array.isArray(state.extraction.sessions) && state.extraction.sessions.length) {
        selectedSessions.value = [...state.extraction.sessions]
      }
      restoreSavedRange(state.extraction)
      if (typeof state.extraction.relationship === 'string') {
        relationship.value = state.extraction.relationship
      }
      emit('candidate', state.extraction.candidate ? {
        extraction_id: state.extraction.extraction_id,
        preferences: state.extraction.candidate,
      } : null)
    }
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function previewSamples() {
  if (busy.value || !selectedSessions.value.length) return
  let range
  try {
    range = parseDateRange()
  } catch (err) {
    error.value = err.message
    return
  }
  const { signal, isCurrent } = beginRequest('preview')
  samplePreview.value = null
  try {
    const sessions = [...selectedSessions.value]
    const body = {
      ...props.scope,
      sessions,
      start_time: range.start_time,
      end_time: range.end_time,
      relationship: relationship.value,
      ...(selectionMatchesExtraction(sessions, range) ? { extraction_id: extraction.value.extraction_id } : {}),
    }
    const data = await api.request('/insights/reply-style/extract/preview', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || !Number.isSafeInteger(data?.total_samples)) {
      throw new Error('样本预览响应与当前范围不匹配')
    }
    samplePreview.value = data
    if (data.existing_extraction) {
      extraction.value = data.existing_extraction
      emit('candidate', data.existing_extraction.candidate ? {
        extraction_id: data.existing_extraction.extraction_id,
        preferences: data.existing_extraction.candidate,
      } : null)
    }
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function runExtract(mode) {
  if (busy.value || !selectedSessions.value.length) return
  let range
  try {
    range = parseDateRange()
  } catch (err) {
    error.value = err.message
    return
  }
  const { signal, isCurrent } = beginRequest('extract')
  comparison.value = null
  try {
    const settings = { profiles: profiles.value, routing: routing.value }
    const textTarget = configuredTarget(settings, 'preview', profile.value, '风格提炼')
    if (!await approveModels(api.request, props.scope.account, 'preview', [textTarget], isCurrent)) return
    const body = {
      ...props.scope,
      sessions: [...selectedSessions.value],
      start_time: range.start_time,
      end_time: range.end_time,
      relationship: relationship.value,
      mode,
      profile: profile.value,
      routing_version: routing.value.version,
      ...((mode === 'resume' || mode === 'update') && extraction.value?.extraction_id
        ? { extraction_id: extraction.value.extraction_id } : {}),
    }
    const data = await api.request('/insights/reply-style/extract', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || !data?.extraction_id) {
      throw new Error('风格提炼响应与当前范围不匹配')
    }
    extraction.value = data
    restoreSavedRange(data)
    emit('candidate', data.candidate ? { extraction_id: data.extraction_id, preferences: data.candidate } : null)
    notice.value = mode === 'update'
      ? `增量更新完成（已处理 ${data.processed_samples} 条，新剔除 ${data.newly_evicted || 0} 条）`
      : '候选风格提炼完成；请先并排试写对比，确认后再手动采用。'
  } catch (err) {
    if (isCurrent()) {
      error.value = err.message
      // Refresh saved partial progress so the user can resume without losing work.
      try {
        const state = await api.request('/insights/reply-style/extract/state', {
          method: 'POST', body: { ...props.scope }, signal, retry: 0,
        })
        if (isCurrent() && state?.extraction) {
          extraction.value = state.extraction
          restoreSavedRange(state.extraction)
        }
      } catch (refreshErr) {
        console.warn('[reply-style] 恢复已保存提炼进度失败:', refreshErr)
      }
    }
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function runCompare() {
  if (busy.value || !extraction.value?.candidate || !compareQuestion.value.trim()) return
  const { signal, isCurrent } = beginRequest('compare')
  comparison.value = null
  try {
    const settings = { profiles: profiles.value, routing: routing.value }
    const textTarget = configuredTarget(settings, 'preview', profile.value, '试写')
    if (!await approveModels(api.request, props.scope.account, 'preview', [textTarget], isCurrent)) return
    const body = {
      ...props.scope,
      version: props.version,
      routing_version: routing.value.version,
      profile: profile.value,
      sources: { sessions: [], moments: false, images: 'off', vision: null },
      question: compareQuestion.value,
      use_memory: false,
      candidate: extraction.value.candidate,
      extraction_id: extraction.value.extraction_id,
    }
    const data = await api.request('/insights/reply-style/compare-preview', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k])
        || typeof data?.current?.draft !== 'string' || typeof data?.candidate?.draft !== 'string') {
      throw new Error('并排试写响应格式无效')
    }
    comparison.value = data
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

let confirmingStyleAction = false
let extractorUnmounted = false

async function adoptCandidate() {
  if (busy.value || confirmingStyleAction || extractorUnmounted || !extraction.value?.candidate || !adoptTargets.value.length) return
  const currentAccount = props.scope.account
  const currentUsername = props.scope.username
  confirmingStyleAction = true
  let ok = false
  try {
    ok = await appConfirm(`确认将候选风格采用到已选的 ${adoptTargets.value.length} 个联系人？上一版偏好会保留以便回滚，不会开启自动回复。`)
  } finally {
    confirmingStyleAction = false
  }
  if (!ok || extractorUnmounted || busy.value || !extraction.value?.candidate || !adoptTargets.value.length || props.scope.account !== currentAccount || props.scope.username !== currentUsername) return
  const { signal, isCurrent } = beginRequest('adopt')
  try {
    const body = {
      ...props.scope,
      version: props.version,
      preferences: extraction.value.candidate,
      extraction_id: extraction.value.extraction_id,
      target_usernames: [...adoptTargets.value],
      confirmed: true,
    }
    const data = await api.request('/insights/reply-style/adopt', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || !Number.isSafeInteger(data?.version)) {
      throw new Error('采用风格回执不匹配')
    }
    emit('adopted', data)
    notice.value = '已采用候选风格（保留上一版以便回滚，未开启自动回复，未发送消息）。'
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function rollbackAdopted() {
  if (busy.value || confirmingStyleAction || extractorUnmounted || !props.canRollback) return
  const currentAccount = props.scope.account
  const currentUsername = props.scope.username
  confirmingStyleAction = true
  let ok = false
  try {
    ok = await appConfirm('确认回滚到采用前的表达偏好？')
  } finally {
    confirmingStyleAction = false
  }
  if (!ok || extractorUnmounted || busy.value || !props.canRollback || props.scope.account !== currentAccount || props.scope.username !== currentUsername) return
  const { signal, isCurrent } = beginRequest('rollback')
  try {
    const body = { ...props.scope, version: props.version, confirmed: true }
    const data = await api.request('/insights/reply-style/rollback', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || !Number.isSafeInteger(data?.version)) {
      throw new Error('回滚表达偏好回执不匹配')
    }
    emit('rolled-back', data)
    notice.value = '已回滚到采用前的表达偏好。'
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

watch(() => [props.scope.account, props.scope.owner, props.scope.username, props.scope.snapshotGeneration], () => {
  loadInitial()
}, { flush: 'sync' })

onMounted(loadInitial)
onBeforeUnmount(() => {
  extractorUnmounted = true
  requestSeq += 1
  activeController?.abort()
})
</script>

<style scoped>
button { border: 1px solid var(--app-border, #e5e7eb); border-radius: 0.5rem; padding: 0.2rem 0.55rem; }
button:enabled:hover { color: #07c160; border-color: currentColor; }
button:disabled { opacity: 0.45; }
</style>
