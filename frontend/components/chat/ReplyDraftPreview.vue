<template>
  <div class="space-y-2" aria-label="试写回复" :aria-busy="!!busy">
    <div class="flex flex-wrap items-center gap-2" role="tablist" aria-label="试写模式">
      <button type="button" role="tab" :aria-selected="mode === 'single'"
        class="rounded border px-2 py-0.5" :class="mode === 'single' ? 'border-emerald-500 text-emerald-700 dark:text-emerald-300' : ''"
        @click="mode = 'single'">单条试写</button>
      <button type="button" role="tab" :aria-selected="mode === 'blind'"
        class="rounded border px-2 py-0.5" :class="mode === 'blind' ? 'border-emerald-500 text-emerald-700 dark:text-emerald-300' : ''"
        @click="mode = 'blind'">历史盲测</button>
    </div>

    <p v-if="error" role="alert" class="break-words text-red-600 dark:text-red-300">{{ error }}</p>
    <p v-if="busy === 'load'" role="status">正在读取模型和会话…</p>

    <ReplyBlindTest v-if="mode === 'blind'" :scope="scope" :version="version" :groups="groups"
      :profiles="profiles" :routing="routing" :conversations="conversations" />

    <template v-else-if="profiles">
      <fieldset :disabled="!!busy" class="grid min-w-0 gap-2">
        <ReplyModelSelect v-model="profile" :profiles="profiles" label="草稿服务" />
        <AiPlanUsage v-if="planSelected" />
        <ReplyGuidance v-model="guidance" :account="scope.account" :api="api" preview />
        <label class="flex items-center gap-1"><input v-model="useMemory" type="checkbox">检索已入库记忆（须解锁，命中内容会发送到草稿服务）</label>
        <ReplySources v-model="sources" :conversations="conversations" :profiles="profiles"
          :groups="groups" :owner="scope.owner" :username="scope.username" />
        <label class="grid gap-1">假设对方发来
          <textarea v-model="question" rows="2" maxlength="1000" class="w-full resize-y rounded border bg-transparent px-2 py-1" />
        </label>
        <p class="opacity-75">点击生成，将把试写内容、已保存的表达偏好、近期私聊及勾选的背景发给所选模型服务。合计至多 320 条资料，不发送微信消息。</p>
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="rounded border px-2 py-1 disabled:opacity-50" :disabled="!ready" @click="generate">
            {{ busy === 'preview' ? '正在试写…' : '生成草稿' }}
          </button>
          <button v-if="candidate?.preferences" type="button" class="rounded border px-2 py-1 disabled:opacity-50" :disabled="!ready" @click="generateCompare">
            {{ busy === 'compare' ? '正在并排试写…' : '并排试写对比候选风格' }}
          </button>
        </div>
      </fieldset>
      <div v-if="comparison" class="space-y-2" role="region" aria-label="风格并排对比结果">
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div class="rounded-lg border p-2">
            <p class="font-medium opacity-75">当前已保存风格（v{{ comparison.current.version }}）</p>
            <p class="mt-1 whitespace-pre-wrap break-words">{{ comparison.current.draft }}</p>
          </div>
          <div class="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-2">
            <p class="font-medium text-emerald-700 dark:text-emerald-300">候选风格（未生效）</p>
            <p class="mt-1 whitespace-pre-wrap break-words">{{ comparison.candidate.draft }}</p>
          </div>
        </div>
      </div>
      <div v-if="result" class="space-y-2">
        <p role="status" class="whitespace-pre-wrap break-words rounded-lg bg-emerald-500/10 p-2">{{ result.draft }}</p>
        <p v-if="result.knowledge">知识包版本 {{ result.knowledge.revision }} · {{ result.knowledge.titles.join('、') || '未命中策略卡' }}</p>
        <p v-if="result.writing.same_relationship">同关系参考：我的 {{ result.writing.same_relationship.samples }} 条发言，平均 {{ result.writing.same_relationship.average_length ?? '—' }} 字。</p>
        <details>
          <summary class="cursor-pointer">模型背景 · {{ result.evidence.length }} 条{{ result.truncated ? '（已按范围或预算截取）' : '' }}</summary>
          <ol class="max-h-64 space-y-1.5 overflow-auto pt-2">
            <li v-for="m in result.evidence" :key="m.source" class="break-words">
              <span class="block opacity-70">{{ m.kind }} · {{ m.sender }} · {{ new Date(m.time * 1000).toLocaleString('zh-CN') }}</span>
              {{ m.text }}{{ m.truncated ? '（已截短）' : '' }}
            </li>
          </ol>
        </details>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AiPlanUsage from '../AiPlanUsage.vue'
import { approveModels, configuredTarget, usesPlan } from '~/lib/ai-routing'
import { useAiApi } from '~/composables/useAiApi'
import ReplyModelSelect from './ReplyModelSelect.vue'
import ReplyGuidance from './ReplyGuidance.vue'
import ReplySources from './ReplySources.vue'
import ReplyBlindTest from './ReplyBlindTest.vue'

const props = defineProps({
  scope: { type: Object, required: true },
  version: { type: Number, required: true },
  groups: { type: Array, required: true },
  candidate: { type: Object, default: null },
})
const api = useAiApi()
const controller = new AbortController()
const options = { signal: controller.signal, retry: 0 }
const mode = ref('single')
const profiles = ref(null), conversations = ref([]), busy = ref('load'), error = ref('')
const profile = ref(null), question = ref(''), result = ref(null), comparison = ref(null)
const useMemory = ref(false), guidance = ref()
const sources = ref({ sessions: [], moments: false, images: 'off', vision: null })
const routing = ref(null)
const planSelected = computed(() => profiles.value ? usesPlan(profiles.value,
  profile.value?.id || routing.value?.effective.preview?.profile_id,
  sources.value.images === 'vision' && (sources.value.vision?.id || routing.value?.effective['preview.vision']?.profile_id)) : false)
const ready = computed(() => !!question.value.trim())
watch([profile, question, sources, useMemory, guidance], () => { result.value = null; comparison.value = null }, { deep: true })
onMounted(async () => {
  try {
    const [settings, chats] = await Promise.all([
      api.request('/settings', options), api.request('/conversations?account=' + encodeURIComponent(props.scope.account), options)
    ])
    if (controller.signal.aborted) return
    if (!Array.isArray(settings?.profiles) || !settings.routing?.effective || !settings.routing.errors || !Array.isArray(chats)) throw new Error('模型、选项或会话列表格式无效')
    profiles.value = settings.profiles
    routing.value = settings.routing
    conversations.value = chats
  } catch (err) {
    if (!controller.signal.aborted) error.value = err.message
  } finally { busy.value = '' }
})
async function generate() {
  if (!ready.value || busy.value) return
  busy.value = 'preview'
  result.value = null
  comparison.value = null
  error.value = ''
  try {
    const settings = { profiles: profiles.value, routing: routing.value }
    const text = configuredTarget(settings, 'preview', profile.value, '试写')
    const roles = [text]
    if (sources.value.images === 'vision') roles.push(configuredTarget(settings, 'preview.vision', sources.value.vision, '视觉', text))
    const body = { ...props.scope, version: props.version, routing_version: routing.value.version, sources: sources.value, profile: profile.value,
      question: question.value, use_memory: useMemory.value, ...(guidance.value && { guidance: guidance.value }) }
    const current = () => !controller.signal.aborted && body.account === props.scope.account && body.username === props.scope.username && body.version === props.version
    if (!await approveModels(api.request, body.account, 'preview', roles, current)) return
    const data = await api.request('/insights/reply-style/preview', { ...options, method: 'POST', body })
    if (!current()) return
    if (guidance.value?.pack_ids.length && (!Number.isSafeInteger(data?.knowledge?.revision) ||
        !Array.isArray(data.knowledge.titles) || !data.knowledge.titles.every(t => typeof t === 'string'))) {
      throw new Error('试写知识包响应无效')
    }
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k]) || data.writing?.version !== props.version ||
        !Array.isArray(data.evidence) || !data.evidence.every(m => m?.source && typeof m.text === 'string' && Number.isSafeInteger(m.time)) ||
        typeof data.draft !== 'string' || !data.draft.trim()) throw new Error('草稿来源、版本或内容不匹配')
    result.value = data
  } catch (err) {
    if (!controller.signal.aborted) error.value = err.message
  } finally { busy.value = '' }
}
async function generateCompare() {
  if (!ready.value || busy.value || !props.candidate?.preferences) return
  busy.value = 'compare'
  result.value = null
  comparison.value = null
  error.value = ''
  try {
    const settings = { profiles: profiles.value, routing: routing.value }
    const text = configuredTarget(settings, 'preview', profile.value, '试写')
    const roles = [text]
    if (sources.value.images === 'vision') roles.push(configuredTarget(settings, 'preview.vision', sources.value.vision, '视觉', text))
    const body = {
      ...props.scope, version: props.version, routing_version: routing.value.version, sources: sources.value, profile: profile.value,
      question: question.value, use_memory: useMemory.value, ...(guidance.value && { guidance: guidance.value }),
      candidate: props.candidate.preferences,
      ...(props.candidate.extraction_id ? { extraction_id: props.candidate.extraction_id } : {}),
    }
    const current = () => !controller.signal.aborted && body.account === props.scope.account && body.username === props.scope.username && body.version === props.version
    if (!await approveModels(api.request, body.account, 'preview', roles, current)) return
    const data = await api.request('/insights/reply-style/compare-preview', { ...options, method: 'POST', body })
    if (!current()) return
    if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k])
        || typeof data?.current?.draft !== 'string' || typeof data?.candidate?.draft !== 'string') {
      throw new Error('并排试写来源、版本或内容不匹配')
    }
    comparison.value = data
  } catch (err) {
    if (!controller.signal.aborted) error.value = err.message
  } finally { busy.value = '' }
}
onBeforeUnmount(() => controller.abort())
</script>
