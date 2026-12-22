<template>
  <section class="session-detail-card bento-card reply-style-panel space-y-3 rounded-[16px] p-3.5 text-xs leading-5" aria-label="我的表达画像" :aria-busy="!!busy">
    <div class="flex items-center justify-between gap-2">
      <h4 class="font-semibold">我和对方聊天时</h4>
      <button type="button" class="key-glass key-glass-btn" :disabled="!!busy" @click="run('read')"><span>重新读取</span></button>
    </div>
    <p v-if="busy === 'read'" role="status">正在本机统计…</p>
    <p v-if="error" role="alert" class="break-words text-red-600 dark:text-red-300">{{ error }}</p>
    <template v-if="stats">
      <div>
        <p class="opacity-70">最近至多 {{ stats.window }} 条文本中，我发了 {{ stats.samples }} 条普通文字。仅本机统计，不调用模型或发送消息。</p>
        <template v-if="stats.samples">
          <p class="mt-1 tabular-nums">平均 {{ stats.average_length }} 字 · 换行 {{ stats.multiline }} 条 · 带表情 {{ stats.with_emoji }} 条</p>
          <p>语气线索：礼貌用语 {{ stats.polite }} 条 · 口语词 {{ stats.casual }} 条</p>
          <p v-if="stats.punctuation.length">常用标点：{{ ranked(stats.punctuation) }}</p>
          <p class="break-words">常说：{{ stats.phrases.length ? ranked(stats.phrases) : '没有重复短句' }}</p>
        </template>
        <p v-else>暂无本人文字样本，仍可手动填写偏好。</p>
      </div>
      <fieldset :disabled="!!busy || needsRead" class="reply-style-divider min-w-0 space-y-2 border-t pt-2">
        <legend class="font-medium">微调表达偏好</legend>
        <label v-for="(label, key) in fields" :key="key" class="flex items-center gap-2">
          <span class="shrink-0">{{ label }}</span>
          <input v-model="draft[key]" class="frosted-track w-full min-w-0 rounded-[10px] px-2.5 py-1 outline-none" maxlength="120" @input="saved = false">
        </label>
        <p class="opacity-70">手填偏好以明文保存在本机。仅在试写或为此联系人主动开启拟人回复时使用。请勿填写私密记忆。</p>
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="key-glass key-glass-btn" :disabled="!dirty" @click="run('save')"><span>{{ busy === 'save' ? '保存中…' : '保存偏好' }}</span></button>
          <button v-if="canRollback" type="button" class="key-glass key-glass-btn" :disabled="!!busy || needsRead" @click="rollbackSaved">
            <span>{{ busy === 'rollback' ? '回滚中…' : '回滚上一版' }}</span>
          </button>
          <span v-if="saved" role="status">已保存到本机</span>
          <span v-if="rollbackNotice" role="status">{{ rollbackNotice }}</span>
        </div>
      </fieldset>
      <div class="reply-style-divider space-y-2 border-t pt-2">
        <div class="flex flex-wrap items-center gap-2">
          <button type="button" class="key-glass key-glass-btn" :class="{ 'key-glass-accent': extractOpen }" :disabled="dirty || !!busy || needsRead" :aria-expanded="extractOpen" @click="extractOpen = !extractOpen">
            <span>{{ extractOpen ? '收起样本提炼' : '选择样本提炼风格' }}</span>
          </button>
          <button type="button" class="key-glass key-glass-btn" :class="{ 'key-glass-accent': preview }" :disabled="dirty || !!busy || needsRead" :aria-expanded="preview" @click="preview = !preview">
            <span>{{ preview ? '收起试写' : '试写回复' }}</span>
          </button>
          <span v-if="dirty" class="opacity-70">保存后可试写或提炼</span>
        </div>
        <ReplyStyleExtractor v-if="extractOpen && !dirty && !needsRead" :scope="scope" :version="version"
          :current-preferences="original" :can-rollback="canRollback"
          @candidate="candidate = $event" @adopted="onAdopted" @rolled-back="onRolledBack" />
        <ReplyDraftPreview v-if="preview && !dirty && !needsRead" :key="version" :scope="scope" :version="version"
          :groups="groups" :candidate="candidate" />
      </div>
      <div v-if="groups.length" class="reply-style-divider space-y-2 border-t pt-2">
        <label class="block font-medium">对方在共同群的发言
          <select v-model="group" :disabled="!!busy || needsRead" class="frosted-track mt-1 block w-full rounded-[10px] px-2 py-1 outline-none">
            <option value="">选择一个共同群</option>
            <option v-for="item in groups" :key="item.username" :value="item.username">{{ item.displayName || item.username }}</option>
          </select>
        </label>
        <button type="button" class="key-glass key-glass-btn" :disabled="!group || !!busy || needsRead" @click="run('context')"><span>{{ busy === 'context' ? '读取中…' : '查看近期发言' }}</span></button>
        <template v-if="context">
          <p class="opacity-70">仅查最近至多 {{ context.window }} 条文本，不计入我的画像。{{ context.has_more ? '仅展示近期片段。' : '' }}</p>
          <p v-if="!context.messages.length">本次范围内没有对方的普通文字。</p>
          <ol v-else class="space-y-1.5">
            <li v-for="(item, index) in context.messages" :key="index" class="break-words">
              <time class="block text-[11px] opacity-60">{{ new Date(item.time * 1000).toLocaleString('zh-CN') }}</time>
              {{ item.text }}<span v-if="item.truncated" class="opacity-60">（已截短）</span>
            </li>
          </ol>
        </template>
      </div>
    </template>
  </section>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAiApi } from '~/composables/useAiApi'
import ReplyDraftPreview from './ReplyDraftPreview.vue'
import ReplyStyleExtractor from './ReplyStyleExtractor.vue'

const props = defineProps({
  account: { type: String, required: true },
  owner: { type: String, required: true },
  username: { type: String, required: true },
  generation: { type: String, required: true },
  groups: { type: Array, required: true }
})
const api = useAiApi()
const fields = { tone: '语气句长', phrasing: '惯用说法', address: '对方称呼', avoid: '表达避讳', relationship: '关系标签' }
const scope = computed(() => ({ account: props.account, owner: props.owner, username: props.username, snapshotGeneration: props.generation }))
const preview = ref(false), extractOpen = ref(false), candidate = ref(null)
const stats = ref(null), version = ref(0), draft = ref({}), original = ref({})
const canRollback = ref(false), rollbackNotice = ref('')
const group = ref(''), context = ref(null), busy = ref(''), error = ref('')
const needsRead = ref(false), saved = ref(false)
const dirty = computed(() => Object.keys(fields).some(key => draft.value[key] !== original.value[key]))
const ranked = items => items.map(([value, count]) => value + ' × ' + count).join('、')
const count = n => Number.isSafeInteger(n) && n >= 0
const ranking = items => Array.isArray(items) && items.every(pair =>
  Array.isArray(pair) && typeof pair[0] === 'string' && count(pair[1]))
const validStats = s => s && count(s.window) && count(s.samples) && s.samples <= s.window &&
  count(s.multiline) && count(s.with_emoji) && count(s.polite) && count(s.casual) && ranking(s.phrases) && ranking(s.punctuation) &&
  (s.samples ? Number.isFinite(s.average_length) : s.average_length === null)
let lifetime = new AbortController()

function onAdopted(data) {
  if (!count(data?.version) || Object.keys(fields).some(key => typeof data.preferences?.[key] !== 'string')) return
  version.value = data.version
  original.value = data.preferences
  draft.value = { ...data.preferences }
  canRollback.value = !!data.can_rollback
  saved.value = true
  rollbackNotice.value = ''
}

function onRolledBack(data) {
  if (!count(data?.version) || Object.keys(fields).some(key => typeof data.preferences?.[key] !== 'string')) return
  version.value = data.version
  original.value = data.preferences
  draft.value = { ...data.preferences }
  canRollback.value = !!data.can_rollback
  saved.value = false
  rollbackNotice.value = '已回滚到上一版表达偏好'
}

let confirmingAction = false

async function rollbackSaved() {
  if (busy.value || confirmingAction || !canRollback.value || needsRead.value) return
  const signal = lifetime.signal
  confirmingAction = true
  let ok = false
  try {
    ok = await appConfirm('确认回滚到采用前的表达偏好？')
  } finally {
    confirmingAction = false
  }
  if (!ok || signal.aborted || busy.value || !canRollback.value || needsRead.value) return
  busy.value = 'rollback'
  error.value = ''
  saved.value = false
  rollbackNotice.value = ''
  try {
    const body = { ...scope.value, version: version.value, confirmed: true }
    const data = await api.request('/insights/reply-style/rollback', { method: 'POST', body, signal, retry: 0 })
    if (signal.aborted) return
    if (Object.keys(scope.value).some(key => data?.[key] !== scope.value[key])
        || !count(data.version) || Object.keys(fields).some(key => typeof data.preferences?.[key] !== 'string')) {
      throw new Error('回滚表达偏好回执无效')
    }
    onRolledBack(data)
  } catch (err) {
    if (signal.aborted) return
    needsRead.value = true
    error.value = '回滚未确认，请重新读取后核对。' + err.message
  } finally {
    if (!signal.aborted) busy.value = ''
  }
}

async function run(action) {
  if (busy.value || confirmingAction) return
  const signal = lifetime.signal
  if (action === 'read' && dirty.value) {
    confirmingAction = true
    let ok = false
    try {
      ok = await appConfirm('重新读取会替换当前填写的偏好，继续吗？')
    } finally {
      confirmingAction = false
    }
    if (!ok) return
  }
  if (signal.aborted || busy.value) return
  busy.value = action
  error.value = ''
  saved.value = false
  rollbackNotice.value = ''
  const write = action === 'save'
  if (action === 'read') preview.value = false
  const body = { ...scope.value }
  if (write) Object.assign(body, { version: version.value, preferences: { ...draft.value } })
  if (action === 'context') body.group = group.value
  if (!write) context.value = null
  try {
    const data = await api.request('/insights/reply-style' + (action === 'context' ? '/context' : ''), {
      method: write ? 'PUT' : 'POST', body, signal, retry: 0
    })
    if (signal.aborted) return
    if (Object.keys(scope.value).some(key => data?.[key] !== scope.value[key])) throw new Error('响应与账号、联系人或快照不匹配')
    if (action === 'context') {
      if (data.group !== body.group || data.group !== group.value || !count(data.window) || typeof data.has_more !== 'boolean' ||
          !Array.isArray(data.messages) || !data.messages.every(m => count(m?.time) && typeof m.text === 'string' && typeof m.truncated === 'boolean')) {
        throw new Error('共同群发言响应无效')
      }
      context.value = data
      return
    }
    if (!count(data.version) || Object.keys(fields).some(key => typeof data.preferences?.[key] !== 'string')) {
      throw new Error('表达偏好响应无效')
    }
    if (write) {
      if (data.version !== body.version + 1 || Object.keys(fields).some(key => data.preferences[key] !== body.preferences[key])) {
        throw new Error('保存回执不匹配')
      }
      saved.value = true
    } else {
      if (!validStats(data.stats)) throw new Error('表达画像统计无效')
      stats.value = data.stats
      needsRead.value = false
    }
    version.value = data.version
    original.value = data.preferences
    draft.value = { ...data.preferences }
    canRollback.value = !!data.can_rollback
  } catch (err) {
    if (signal.aborted) return
    if (action !== 'context') needsRead.value = true
    error.value = (write ? '保存未确认，请重新读取后核对。' : '') + err.message
  } finally {
    if (!signal.aborted) busy.value = ''
  }
}

watch(group, () => { context.value = null })
watch(() => props.groups, groups => {
  if (!groups.some(item => item.username === group.value)) group.value = ''
})
watch(() => [props.account, props.owner, props.username, props.generation], () => {
  lifetime.abort()
  lifetime = new AbortController()
  busy.value = ''
  preview.value = false
  extractOpen.value = false
  candidate.value = null
  stats.value = null
  context.value = null
  canRollback.value = false
  rollbackNotice.value = ''
  error.value = ''
  run('read')
}, { flush: 'sync' })
onMounted(() => run('read'))
onBeforeUnmount(() => lifetime.abort())
</script>

<style scoped>
.reply-style-panel {
  color: var(--txt-1, var(--app-text-primary, #132921));
}
.reply-style-divider {
  border-color: var(--hairline, var(--island-border, #dce7e2));
}
button {
  border-radius: 999px;
  padding: 0.25rem 0.65rem;
  color: var(--txt-1, inherit);
}
button:not(.key-glass) {
  border: 1px solid var(--island-border, var(--app-border, #dce7e2));
}
button:enabled:hover {
  color: var(--accent, #0e8254);
}
button:not(.key-glass):enabled:hover {
  border-color: var(--accent, #0e8254);
}
button:disabled {
  opacity: 0.45;
}
input, select {
  color: var(--txt-1, inherit);
}
input:focus, select:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}
</style>
