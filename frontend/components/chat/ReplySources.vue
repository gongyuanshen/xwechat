<template>
  <div v-if="draft" class="grid min-w-0 gap-2">
    <button type="button" class="justify-self-start" :aria-expanded="expanded" :disabled="loading || actionLoading" @click="toggle">
      {{ expanded ? '收起依据' : '查看依据' }}
    </button>
    <template v-if="expanded">
      <p v-if="error" class="ar-warning" role="alert">{{ error }}</p>
      <p v-if="loading" role="status">核对资料权限与版本…</p>
      <template v-if="report">
        <p class="opacity-75">以下列出草稿请求中的补充资料。点击可用条目可核对原文。</p>
        <div class="source-columns">
          <section v-for="(title, key) in sections" :key="key">
            <h5>{{ title }} · {{ groupsByState[key].length }}</h5>
            <div v-for="row in groupsByState[key]" :key="row.kind + row.id" class="my-1 break-words">
              <button v-if="row.available" type="button" class="text-left" :disabled="busy"
                @click="read(row)">{{ types[row.kind] }} · {{ row.label }}</button>
              <span v-else>{{ types[row.kind] }} · {{ row.label }}</span>
            </div>
          </section>
        </div>
        <p v-if="actionLoading" role="status">正在停用这条记忆…</p>
        <p v-else-if="detailLoading" role="status">正在读取原资料…</p>
        <div v-if="report.detail" class="rounded border p-2" role="region" aria-label="原资料">
          <strong>{{ report.detail.label }}</strong>
          <p class="my-1 whitespace-pre-wrap break-words">{{ report.detail.text }}</p>
          <button v-if="report.detail.kind === 'memory'" type="button" :disabled="busy"
            @click="read(report.detail, true)">停用这条记忆</button>
        </div>
      </template>
    </template>
  </div>
  <div v-else class="grid min-w-0 gap-2">
    <label class="grid gap-1">补充背景（最多 4 个会话）
      <select :value="''" class="w-full min-w-0 rounded border bg-transparent px-2 py-1"
        :disabled="sources.sessions.length >= 4" @change="add">
        <option value="">选择私聊或共同群</option>
        <option v-for="[id, label] in options" :key="id" :value="id" :disabled="sources.sessions.includes(id)">{{ label }}</option>
      </select>
    </label>
    <div v-if="sources.sessions.length" class="flex flex-wrap gap-1">
      <button v-for="(id, i) in sources.sessions" :key="id" type="button" class="max-w-full break-words rounded border px-2 py-1"
        :aria-label="'移除' + (options.get(id) || id)" @click="sources.sessions.splice(i, 1)">{{ i + 1 }}. {{ options.get(id) || id }} ×</button>
    </div>
    <p class="opacity-70">每个关联私聊取最近 28 条文本，关系标签相同时另统计我的习惯。共同群只取对方发言。</p>
    <label class="flex items-center gap-1"><input v-model="sources.moments" type="checkbox">对方近 30 天朋友圈摘要（最多 6 条）</label>
    <label class="grid gap-1">当前私聊最近 2 张图片
      <select v-model="sources.images" class="w-full rounded border bg-transparent px-2 py-1" @change="sources.vision = null">
        <option value="off">不使用图片</option>
        <option value="ocr">使用本机已索引的 OCR 文字</option>
        <option value="vision">将图片交给视觉模型描述</option>
      </select>
    </label>
    <ReplyModelSelect v-if="sources.images === 'vision'" v-model="sources.vision" :profiles="profiles" label="图片理解服务" vision />
  </div>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import ReplyModelSelect from './ReplyModelSelect.vue'

const sources = defineModel({ type: Object })
const props = defineProps({
  profiles: Array, conversations: Array, groups: Array, username: String, owner: String,
  draft: Object, api: Object,
})
const emit = defineEmits(['disabled', 'unknown', 'busy'])
const sections = { used: '本次使用', unused: '已允许但未使用', pending: '待核实' }
const types = { memory: '记忆', session: '会话', knowledge: '知识条目', specialist: '专员', post: '动态', image: '图片' }
const expanded = ref(false), report = ref(null), loading = ref(false), detailLoading = ref(false), actionLoading = ref(false), error = ref('')
const busy = computed(() => loading.value || detailLoading.value || actionLoading.value)
const groupsByState = computed(() => Object.fromEntries(Object.keys(sections).map(k => [k, report.value.rows.filter(r => r.state === k)])))
let controller
function clear() {
  controller?.abort()
  const wasAction = actionLoading.value
  expanded.value = false
  report.value = null
  error.value = ''
  loading.value = false
  detailLoading.value = false
  actionLoading.value = false
  if (wasAction) emit('busy', false)
}
function toggle() {
  if (expanded.value) return clear()
  expanded.value = true
  read()
}
let confirmingDisable = false
let unmounted = false
async function read(row, disable = false) {
  if (busy.value || (disable && confirmingDisable) || unmounted) return
  const { account, id, session_id, draft_digest } = props.draft
  if (disable) {
    confirmingDisable = true
    let ok = false
    try {
      ok = await appConfirm(`停用记忆「${row.label}」？当前草稿将失效，需重新生成。`, { danger: true })
    } finally {
      confirmingDisable = false
    }
    if (!ok) return
  }
  if (unmounted || busy.value || !props.draft || props.draft.account !== account || props.draft.id !== id || props.draft.draft_digest !== draft_digest) return
  controller = new AbortController()
  const { signal } = controller
  if (disable) {
    actionLoading.value = true
    emit('busy', true)
  } else if (row) {
    detailLoading.value = true
  } else {
    loading.value = true
    report.value = null
  }
  error.value = ''
  try {
    const response = await props.api.request('/auto-reply/draft-sources', {
      method: 'POST', retry: 0, signal, body: { account, attempt_id: id, session_id, draft_digest,
        ...(row && { kind: row.kind, source_id: row.id }), ...(disable && { disable: true }) },
    })
    if (signal.aborted) return
    if (response?.account !== account || response.id !== id || response.draft_digest !== draft_digest) {
      throw new Error('资料与当前账号或草稿版本不匹配')
    }
    if (disable) {
      if (response.disabled !== row.id) throw new Error('停用结果与选中的记忆不符')
      clear()
      emit('disabled')
      return
    }
    if (!Array.isArray(response.rows) || response.rows.some(r => !Object.hasOwn(sections, r.state)
      || !Object.hasOwn(types, r.kind) || !r.id || !r.label || typeof r.available !== 'boolean')
      || (row ? response.detail?.kind !== row.kind || response.detail?.id !== row.id || !response.detail.text : response.detail !== null)) {
      throw new Error('原资料与选择不匹配')
    }
    report.value = response
  } catch (cause) {
    if (signal.aborted) return
    error.value = cause.message
    if (disable) emit('unknown', cause.message)
  } finally {
    if (!signal.aborted) {
      if (disable) {
        const wasAction = actionLoading.value
        actionLoading.value = false
        if (wasAction) emit('busy', false)
      } else if (row) {
        detailLoading.value = false
      } else {
        loading.value = false
      }
    }
  }
}
watch(['account', 'session_id', 'id', 'draft_digest'].map(key => () => props.draft?.[key]), clear, { flush: 'sync' })
onBeforeUnmount(() => {
  unmounted = true
  clear()
})
const options = computed(() => {
  const result = new Map()
  for (const c of props.conversations) {
    if (![props.username, props.owner].includes(c.username) && !c.username.endsWith('@chatroom')) {
      result.set(c.username, '私聊 · ' + (c.name || c.username))
    }
  }
  for (const g of props.groups) result.set(g.username, '群 · ' + (g.displayName || g.name || g.username))
  return result
})
function add(event) {
  if (event.target.value) sources.value.sessions.push(event.target.value)
  event.target.value = ''
}
</script>

<style scoped>
.source-columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(145px, 100%), 1fr)); gap: 8px; }
.source-columns section { min-width: 0; max-height: 14rem; overflow: auto; padding: 9px; border-radius: 8px; background: var(--ais-bg); }
.source-columns h5 { font-weight: 600; }
.source-columns button { color: var(--ais-green); text-decoration: underline; text-underline-offset: 3px; overflow-wrap: anywhere; }
</style>
