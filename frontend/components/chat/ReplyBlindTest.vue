<template>
  <section class="space-y-3 rounded-lg border p-2.5 text-xs leading-5" aria-label="历史盲测" :aria-busy="!!busy">
    <div class="flex items-center justify-between gap-2">
      <h5 class="font-semibold">盲测本人历史回复与模型试写</h5>
      <div class="flex items-center gap-1.5">
        <button v-if="busy === 'run' || busy === 'reveal'" type="button" @click="cancelInFlight">取消</button>
        <button type="button" :disabled="!!busy" @click="loadPairs">刷新历史对</button>
      </div>
    </div>

    <p v-if="busy === 'pairs'" role="status">正在查找可核实的历史来信与本人回复…</p>
    <p v-if="error" role="alert" class="break-words text-red-600 dark:text-red-300">{{ error }}</p>

    <template v-if="activeProfiles">
      <fieldset :disabled="!!busy" class="space-y-2">
        <legend class="font-medium">1. 选择历史来信与本人回复锚点</legend>
        <div v-if="pairs.length" class="max-h-40 space-y-1.5 overflow-auto rounded border p-2" role="radiogroup" aria-label="历史问答对列表">
          <label v-for="item in pairs" :key="item.pair_id" class="flex cursor-pointer items-start gap-2 rounded p-1 hover:bg-black/5 dark:hover:bg-white/5">
            <input v-model="selectedPairId" type="radio" name="blind-pair" :value="item.pair_id" class="mt-0.5">
            <span class="min-w-0 flex-1 break-words">
              <span class="block opacity-70">对方来信 · {{ formatTime(item.prompt.time) }} · 锚点 {{ item.prompt.anchor }}</span>
              <span class="block">{{ item.prompt.text }}<template v-if="item.prompt.truncated">（已截短）</template></span>
              <span class="block opacity-65">本人后续回复：{{ formatTime(item.reply.time) }}（{{ item.reply.length }} 字，揭晓前隐藏原文） · 前序对话 {{ item.prior_context_count }} 条</span>
            </span>
          </label>
        </div>
        <p v-else-if="busy !== 'pairs'" class="opacity-70">当前私聊暂无可核实的「对方普通文字 → 本人后续普通文字」历史对。</p>

        <ReplyModelSelect v-model="profile" :profiles="activeProfiles" label="试写模型" />
        <AiPlanUsage v-if="planSelected" />
        <ReplySources v-model="sources" :conversations="activeConversations" :profiles="activeProfiles"
          :groups="groups" :owner="scope.owner" :username="scope.username" />

        <label class="flex items-center gap-1.5">
          <input v-model="useStyle" type="checkbox">
          <span>允许参考保存于来信之前的表达偏好（若偏好在来信后更新将拒绝调用）</span>
        </label>
        <label class="flex items-center gap-1.5">
          <input v-model="useMemory" type="checkbox">
          <span>允许检索来信之前的已入库记忆（仅限可证时间隔离的条目，须解锁）</span>
        </label>
      </fieldset>

      <div v-if="selectedPair" class="space-y-2 rounded border bg-black/[0.02] p-2 dark:bg-white/[0.03]" role="region" aria-label="盲测前确认范围">
        <p class="font-medium">2. 确认本次盲测模型与时间隔离边界</p>
        <p>已选模型：<strong>{{ selectedModelLabel }}</strong></p>
        <p class="break-all">严格截断边界：截至 <strong>{{ formatTime(selectedPair.prompt.time) }}</strong>（锚点 <code>{{ selectedPair.prompt.anchor }}</code>）</p>
        <p>上下文范围：仅使用严格早于该来信的至多 {{ selectedPair.prior_context_count }} 条当前私聊消息
          <template v-if="sources.sessions.length">、{{ sources.sessions.length }} 个关联会话在截断前的消息</template>
          <template v-if="sources.moments">、截断前 30 天朋友圈</template>
          <template v-if="useStyle">、截断前已保存表达偏好</template>
          <template v-if="useMemory">、截断前已核实记忆</template>
          。
        </p>
        <p class="opacity-75">已严格排除：本人真实回复、截断之后的全部对话与动态、画像/摘要/提炼风格及后续记忆。不接入微信发送。</p>
        <label class="flex items-center gap-1.5 font-medium">
          <input v-model="confirmedScope" type="checkbox">
          <span>我已确认上述模型与时间边界，开始盲测试写</span>
        </label>
        <button type="button" :disabled="!!busy || !confirmedScope" @click="startBlindTest">
          {{ busy === 'run' ? '正在隔离上下文并盲测…' : '开始盲测' }}
        </button>
      </div>

      <div v-if="trial && !reveal" class="space-y-2 rounded border p-2.5" role="region" aria-label="盲测 A/B 选择">
        <p class="font-medium">3. 请在揭晓前选择更像您本人回复的一项（顺序已由服务端随机打乱）</p>
        <p class="opacity-70">
          截断时间：{{ formatTime(trial.context_summary.cutoff_time) }} · 直接前文 {{ trial.context_summary.direct_context_count }} 条
          · 关联前文 {{ trial.context_summary.related_context_count }} 条 · 记忆 {{ trial.context_summary.memory_hits_count }} 条
        </p>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label class="grid cursor-pointer gap-1 rounded border p-2" :class="picked === 'A' ? 'border-emerald-500 bg-emerald-500/5' : ''">
            <span class="flex items-center gap-1.5 font-semibold">
              <input v-model="picked" type="radio" name="blind-choice" value="A">
              候选 A
            </span>
            <span class="whitespace-pre-wrap break-words">{{ trial.option_a }}</span>
          </label>
          <label class="grid cursor-pointer gap-1 rounded border p-2" :class="picked === 'B' ? 'border-emerald-500 bg-emerald-500/5' : ''">
            <span class="flex items-center gap-1.5 font-semibold">
              <input v-model="picked" type="radio" name="blind-choice" value="B">
              候选 B
            </span>
            <span class="whitespace-pre-wrap break-words">{{ trial.option_b }}</span>
          </label>
        </div>
        <label class="grid gap-1">评测备注（可选，仅保存在本次盲测记录）
          <input v-model="note" maxlength="300" aria-label="盲测备注"
            class="w-full rounded border bg-transparent px-2 py-1" placeholder="如：A 更符合我的语气">
        </label>
        <button type="button" :disabled="!!busy || !picked" @click="submitReveal">
          {{ busy === 'reveal' ? '揭晓中…' : '提交选择并揭晓' }}
        </button>
      </div>

      <div v-if="reveal" class="space-y-2 rounded border border-emerald-500/40 bg-emerald-500/5 p-2.5" role="region" aria-label="盲测揭晓结果">
        <p class="font-semibold" role="status">
          已揭晓：您选择了 候选 {{ reveal.picked }}（{{ reveal.picked_kind === 'real' ? '本人历史回复' : '模型试写草稿' }}）
        </p>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div class="rounded border p-2">
            <p class="font-medium">候选 A · {{ reveal.real_slot === 'A' ? '本人历史回复' : '模型试写草稿' }}</p>
            <p class="mt-1 whitespace-pre-wrap break-words">{{ reveal.option_a }}</p>
          </div>
          <div class="rounded border p-2">
            <p class="font-medium">候选 B · {{ reveal.real_slot === 'B' ? '本人历史回复' : '模型试写草稿' }}</p>
            <p class="mt-1 whitespace-pre-wrap break-words">{{ reveal.option_b }}</p>
          </div>
        </div>
        <p v-if="reveal.note" class="opacity-80">备注：{{ reveal.note }}</p>
        <p class="opacity-70">反馈仅记录在本次盲测结果中，不会修改表达偏好、联系人记忆或自动回复规则。</p>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AiPlanUsage from '../AiPlanUsage.vue'
import { approveModels, configuredTarget, usesPlan } from '~/lib/ai-routing'
import { useAiApi } from '~/composables/useAiApi'
import ReplyModelSelect from './ReplyModelSelect.vue'
import ReplySources from './ReplySources.vue'

const props = defineProps({
  scope: { type: Object, required: true },
  version: { type: Number, default: 0 },
  groups: { type: Array, default: () => [] },
  profiles: { type: Array, default: null },
  routing: { type: Object, default: null },
  conversations: { type: Array, default: null },
})
const api = useAiApi()

const localProfiles = ref(null), localRouting = ref(null), localConversations = ref([])
const activeProfiles = computed(() => props.profiles || localProfiles.value)
const activeRouting = computed(() => props.routing || localRouting.value)
const activeConversations = computed(() => props.conversations || localConversations.value)

const pairs = ref([])
const selectedPairId = ref('')
const profile = ref(null)
const sources = ref({ sessions: [], moments: false, images: 'off', vision: null })
const useMemory = ref(false)
const useStyle = ref(false)
const confirmedScope = ref(false)
const trial = ref(null)
const picked = ref('')
const note = ref('')
const reveal = ref(null)
const busy = ref('')
const error = ref('')

let activeController = null
let requestSeq = 0

const scopeKey = () => JSON.stringify([props.scope.account, props.scope.owner, props.scope.username, props.scope.snapshotGeneration])
const selectedPair = computed(() => pairs.value.find(p => p.pair_id === selectedPairId.value) || null)
const formatTime = ts => Number.isFinite(ts) ? new Date(ts * 1000).toLocaleString('zh-CN') : '—'

const planSelected = computed(() => activeProfiles.value
  ? usesPlan(activeProfiles.value,
      profile.value?.id || activeRouting.value?.effective?.preview?.profile_id,
      sources.value.images === 'vision' && (sources.value.vision?.id || activeRouting.value?.effective?.['preview.vision']?.profile_id))
  : false)

const selectedModelLabel = computed(() => {
  if (!activeProfiles.value || !activeRouting.value) return '未配置'
  try {
    const target = configuredTarget({ profiles: activeProfiles.value, routing: activeRouting.value }, 'preview', profile.value, '试写')
    const found = activeProfiles.value.find(p => p.id === target.profile_id)
    return `${found?.name || target.profile_id} · ${target.model_id}`
  } catch (err) {
    return err.message
  }
})

function beginRequest(kind) {
  activeController?.abort()
  activeController = new AbortController()
  const seq = ++requestSeq
  const snapshot = scopeKey()
  const signal = activeController.signal
  busy.value = kind
  error.value = ''
  const isCurrent = () => seq === requestSeq && !signal.aborted && snapshot === scopeKey()
  return { seq, signal, isCurrent }
}

function cancelInFlight() {
  requestSeq += 1
  activeController?.abort()
  activeController = null
  busy.value = ''
  error.value = ''
}

function resetAll() {
  requestSeq += 1
  activeController?.abort()
  activeController = null
  pairs.value = []
  selectedPairId.value = ''
  confirmedScope.value = false
  trial.value = null
  picked.value = ''
  note.value = ''
  reveal.value = null
  busy.value = ''
  error.value = ''
}

async function loadPairs() {
  const { signal, isCurrent } = beginRequest('pairs')
  trial.value = null
  reveal.value = null
  picked.value = ''
  note.value = ''
  confirmedScope.value = false
  try {
    const opts = { signal, retry: 0 }
    if (!props.profiles || !props.routing || !props.conversations) {
      const [settings, chats] = await Promise.all([
        api.request('/settings', opts),
        api.request('/conversations?account=' + encodeURIComponent(props.scope.account), opts),
      ])
      if (!isCurrent()) return
      if (!Array.isArray(settings?.profiles) || !settings.routing?.effective || !Array.isArray(chats)) {
        throw new Error('模型配置或会话列表格式无效')
      }
      localProfiles.value = settings.profiles
      localRouting.value = settings.routing
      localConversations.value = chats
    }
    const data = await api.request('/insights/reply-style/blind-test/pairs', {
      ...opts, method: 'POST', body: { ...props.scope, limit: 30 },
    })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || !Array.isArray(data?.pairs)) {
      throw new Error('历史对列表与当前范围不匹配')
    }
    pairs.value = data.pairs
    selectedPairId.value = data.pairs[0]?.pair_id || ''
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function startBlindTest() {
  if (busy.value || !selectedPair.value || !confirmedScope.value) return
  const pair = selectedPair.value
  const { signal, isCurrent } = beginRequest('run')
  trial.value = null
  reveal.value = null
  picked.value = ''
  note.value = ''
  try {
    const settings = { profiles: activeProfiles.value, routing: activeRouting.value }
    const text = configuredTarget(settings, 'preview', profile.value, '试写')
    const roles = [text]
    if (sources.value.images === 'vision') {
      roles.push(configuredTarget(settings, 'preview.vision', sources.value.vision, '视觉', text))
    }
    if (!await approveModels(api.request, props.scope.account, 'preview', roles, isCurrent)) return
    const body = {
      ...props.scope,
      prompt_anchor: pair.prompt.anchor,
      reply_anchor: pair.reply.anchor,
      confirmed: true,
      profile: profile.value,
      routing_version: activeRouting.value.version,
      sources: sources.value,
      use_memory: useMemory.value,
      use_style: useStyle.value,
    }
    const data = await api.request('/insights/reply-style/blind-test', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k])
        || !data?.test_id || typeof data.option_a !== 'string' || typeof data.option_b !== 'string'
        || !data.context_summary) {
      throw new Error('盲测响应无效或与当前范围不匹配')
    }
    trial.value = data
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

async function submitReveal() {
  if (busy.value || !trial.value || !picked.value) return
  const currentTrial = trial.value
  const { signal, isCurrent } = beginRequest('reveal')
  try {
    const body = {
      ...props.scope,
      test_id: currentTrial.test_id,
      picked: picked.value,
      note: note.value,
    }
    const data = await api.request('/insights/reply-style/blind-test/reveal', { method: 'POST', body, signal, retry: 0 })
    if (!isCurrent()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k])
        || data?.test_id !== currentTrial.test_id
        || !['A', 'B'].includes(data?.real_slot) || !['A', 'B'].includes(data?.generated_slot)) {
      throw new Error('盲测揭晓响应与当前测试不匹配')
    }
    reveal.value = data
  } catch (err) {
    if (isCurrent()) error.value = err.message
  } finally {
    if (isCurrent()) busy.value = ''
  }
}

watch([selectedPairId, profile, sources, useMemory, useStyle], () => {
  confirmedScope.value = false
  trial.value = null
  reveal.value = null
  picked.value = ''
  note.value = ''
}, { deep: true })

watch(() => [props.scope.account, props.scope.owner, props.scope.username, props.scope.snapshotGeneration], () => {
  resetAll()
  loadPairs()
}, { flush: 'sync' })

onMounted(loadPairs)
onBeforeUnmount(() => {
  requestSeq += 1
  activeController?.abort()
})
</script>

<style scoped>
button { border: 1px solid var(--app-border, #e5e7eb); border-radius: 0.5rem; padding: 0.2rem 0.55rem; }
button:enabled:hover { color: #07c160; border-color: currentColor; }
button:disabled { opacity: 0.45; }
</style>
