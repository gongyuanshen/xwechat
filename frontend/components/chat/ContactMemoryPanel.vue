<template>
  <section class="session-detail-card bento-card memory space-y-3 rounded-[16px] p-3.5 text-xs leading-5" aria-label="联系人记忆" :aria-busy="busy">
    <div class="flex items-center justify-between gap-2">
      <h4 class="font-semibold">联系人记忆 · 本机加密</h4>
      <button type="button" class="key-glass key-glass-btn" :disabled="busy" @click="run('state')"><span>重新读取</span></button>
    </div>
    <p v-if="error" role="alert" class="break-words text-red-600 dark:text-red-300">{{ error }}</p>
    <p v-if="busy" role="status">正在处理…</p>
    <p v-else-if="notice" role="status" class="text-emerald-700 dark:text-emerald-300">{{ notice }}</p>
    <fieldset v-if="state" :disabled="busy || stale" class="min-w-0 space-y-3">
      <p class="opacity-75">只在应用锁解锁时使用。提取在本机识别最近 200 条文本中对方明确陈述的信息，不调用模型。</p>
      <div class="flex flex-wrap gap-1.5">
        <button type="button" class="key-glass key-glass-btn" @click="run('extract')"><span>从对话提取</span></button>
        <button type="button" class="key-glass key-glass-btn" @click="edit()"><span>添加记忆</span></button>
        <button type="button" class="key-glass key-glass-btn" @click="run('health')"><span>记忆体检</span></button>
      </div>
      <details>
        <summary>提取设置 · {{ state.observe ? '定期提取' : '仅手动提取' }} · {{ state.automatic ? '自动入库' : '先待审' }}</summary>
        <label><input type="checkbox" :checked="state.observe" @change="configure('observe', $event)"> 定期从本机快照提取（每 6 小时）</label>
        <label><input type="checkbox" :checked="state.automatic" @change="configure('automatic', $event)"> 新候选跳过待审，自动入库</label>
      </details>
      <div v-if="issues || state.checked" class="space-y-1 rounded-lg bg-slate-500/10 p-2">
        <p v-if="state.checked" class="opacity-70">最近体检：{{ date(state.checked) }}</p>
        <template v-if="issues">
          <p>冲突 {{ state.health.conflicts.length }} · 过期 {{ state.health.expired.length }} · 孤立向量 {{ state.health.orphaned.length }}</p>
          <p>{{ state.health.damaged ? '索引损坏' : '缺失或异常向量 ' + state.health.invalid.length }}</p>
          <button type="button" @click="run('repair')">修复记忆</button>
        </template>
        <p v-else>未发现冲突、过期承诺或索引异常。</p>
      </div>
      <div v-if="editor" class="space-y-1.5 rounded-lg border p-2">
        <h5 class="font-medium">{{ editor.id ? '编辑记忆' : '添加到已入库记忆' }}</h5>
        <label>类别
          <select v-model="editor.category">
            <option v-for="(name, id) in categories" :key="id" :value="id">{{ name }}</option>
          </select>
        </label>
        <label>主题<input v-model.trim="editor.label" maxlength="60" placeholder="例如：居住地"></label>
        <label>内容<textarea v-model.trim="editor.text" rows="2" maxlength="640" /></label>
        <label v-if="editor.category === 'commitment'">截止时间（可选）<input v-model="editor.due" type="datetime-local" step="1"></label>
        <button type="button" :disabled="!editor.label || !editor.text" @click="save">保存记忆</button>
        <button type="button" class="ml-1" @click="editor = null">取消</button>
      </div>
      <div class="flex gap-1.5">
        <input v-model="query" class="frosted-track" aria-label="搜索已入库记忆" placeholder="搜索已入库记忆" maxlength="500" @keydown.enter="onSearchEnter">
        <button type="button" class="key-glass key-glass-btn shrink-0" :disabled="!query.trim()" @click="search"><span>向量检索</span></button>
      </div>
      <div class="frosted-track flex flex-wrap gap-1 rounded-[12px] p-1">
        <button v-for="(name, key) in tabs" :key="key" type="button" :class="tab === key ? 'key-glass key-glass-accent' : ''" :aria-pressed="tab === key"
          @click="tab = key; limit = 20"><span>{{ name }} {{ byStatus(key).length }}</span></button>
      </div>
      <p v-if="!shown.length" class="opacity-70">{{ tab === 'hits' ? '没有匹配的有效记忆。' : '这里还没有记忆。' }}</p>
      <ol v-else class="max-h-80 divide-y overflow-y-auto">
        <li v-for="m in shown.slice(0, limit)" :key="m.id" class="space-y-1 break-words py-2">
          <p class="font-medium">#{{ m.id }} · {{ categories[m.category] }} · {{ m.label }}
            <span v-if="state.health.conflicts.includes(m.id)" class="text-amber-600">冲突</span>
            <span v-if="state.health.expired.includes(m.id)" class="text-amber-600">已过期</span>
          </p>
          <p class="whitespace-pre-wrap">{{ m.text }}</p>
          <p v-if="m.due_at">截止 {{ date(m.due_at) }}</p>
          <details v-if="m.source" class="opacity-75"><summary>对方原话 · {{ date(m.source_time) }}</summary>{{ m.quote }}</details>
          <p v-else class="opacity-70">手动添加</p>
          <div v-if="['pending', 'active'].includes(m.status)" class="flex gap-1">
            <button v-if="m.status === 'pending'" type="button" @click="run('approve', { id: m.id })">通过</button>
            <button type="button" @click="edit(m)">编辑</button>
            <button type="button" @click="run('reject', { id: m.id })">{{ m.status === 'pending' ? '驳回' : '停用' }}</button>
          </div>
          <p v-else>{{ m.status === 'expired' ? '过期归档' : '已驳回或停用' }}</p>
        </li>
        <li v-if="shown.length > limit"><button type="button" @click="limit += 20">显示更多</button></li>
      </ol>
      <details v-if="state.history.length">
        <summary>最近操作（至多 40 条）</summary>
        <ol class="max-h-40 overflow-auto">
          <li v-for="h in state.history" :key="h.id">{{ date(h.at) }} · {{ events[h.action] }} {{ h.memory_id ? '#' + h.memory_id : '' }}</li>
        </ol>
      </details>
      <details class="space-y-2 border-t pt-2">
        <summary>快照、回滚与清空</summary>
        <div class="flex gap-1">
          <button type="button" :disabled="!state.revision" @click="run('snapshot')">创建回滚点</button>
          <button type="button" :disabled="!state.can_rollback" @click="run('rollback')">回滚记忆</button>
        </div>
        <p class="opacity-75">保留一个回滚点，修复或导入会自动更新。加密导出包含各状态记忆及原话，只能在同一账号、本人和联系人下导入。另设口令，请自行保管。</p>
        <label>快照口令（至少 8 位）<input v-model="password" type="password" autocomplete="new-password" maxlength="256"></label>
        <button type="button" :disabled="!validPassword || !state.revision" @click="run('export', { password })">导出加密快照</button>
        <label>选择加密快照<input ref="upload" type="file" accept=".xwmem" @change="file = $event.target.files[0]"></label>
        <button type="button" :disabled="!validPassword || !file" @click="run('restore', { password })">导入快照</button>
        <button type="button" class="ml-1 text-red-600" :disabled="!state.revision" @click="run('clear')">清空此联系人记忆</button>
      </details>
    </fieldset>
  </section>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useAiApi } from '~/composables/useAiApi'
import { toUnixSeconds } from '~/lib/chat/formatters'
import { saveAttachmentDownload } from '~/utils/attachmentDownload'
import { isImeComposing } from '~/utils/ime'

const props = defineProps({ scope: { type: Object, required: true } })
const emit = defineEmits(['changed', 'locked'])
const categories = { fact: '事实', preference: '偏好', relationship: '关系', commitment: '承诺', timeline: '时间线' }
const events = {
  manual: '手动添加', add: '添加记忆', auto_approve: '自动入库', candidate: '提取候选', reject: '驳回或停用', approve: '通过',
  edit: '编辑', quarantine: '冲突转待审', expire: '过期归档', repair: '修复索引', health: '记忆体检',
  issues: '体检发现异常', snapshot: '创建回滚点', rollback: '回滚', restore: '导入快照', configure: '调整提取设置'
}
const confirmText = {
  clear: '将永久删除该联系人的全部记忆、提取设置、历史、回滚点和引用记忆的加密草稿。已导出的加密文件不会删除。继续吗？',
  repair: '将覆盖回滚点，把冲突事实移回待审，归档过期承诺并重建向量索引。继续吗？',
  restore: '将用快照替换记忆，覆盖旧回滚点，停用定期提取和自动入库。继续吗？',
  rollback: '将与上次回滚点交换记忆，停用定期提取和自动入库。继续吗？'
}
const api = useAiApi(), lifetime = new AbortController()
const state = ref(null), busy = ref(false), error = ref(''), notice = ref(''), stale = ref(false)
const editor = ref(null), tab = ref('pending'), query = ref(''), limit = ref(20)
const password = ref(''), file = ref(null), upload = ref(null)
const validPassword = computed(() => password.value.length >= 8 && password.value.trim())
const issues = computed(() => state.value.health.damaged ||
  ['conflicts', 'expired', 'orphaned', 'invalid'].some(k => state.value.health[k].length))
const date = value => new Date(value * 1000).toLocaleString('zh-CN')
const tabs = computed(() => ({ pending: '待审', active: '已入库', archived: '归档', ...(state.value.hits ? { hits: '匹配' } : {}) }))
function byStatus(key) {
  const { items, hits } = state.value
  if (key === 'hits') return hits.map(hit => items.find(item => hit.id === item.id))
  return items.filter(m => key === 'archived' ? ['expired', 'rejected'].includes(m.status) : m.status === key)
}
const shown = computed(() => byStatus(tab.value))
let confirmingAction = false
async function configure(key, event) {
  const checked = event.target.checked
  event.target.checked = !checked
  if (confirmingAction) return
  if (key === 'automatic' && checked) {
    confirmingAction = true
    let ok = false
    try {
      ok = await appConfirm('新提取的候选将跳过人工待审，确定仅对此联系人开启吗？')
    } finally {
      confirmingAction = false
    }
    if (!ok) return
  }
  if (lifetime.signal.aborted || !state.value) return
  run('configure', { observe: state.value.observe, automatic: state.value.automatic, [key]: checked })
}
function edit(item) {
  let due = ''
  if (item?.due_at) {
    const d = new Date(item.due_at * 1000)
    due = new Date(+d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19)
  }
  editor.value = item ? { ...item, due } : { category: 'fact', label: '', text: '', due }
}
function save() {
  const { id, category, label, text, due } = editor.value
  const due_at = category === 'commitment' ? toUnixSeconds(due) : null
  if (category === 'commitment' && due && !due_at) { error.value = '截止时间无效'; return }
  const entry = { category, label, text, due_at }
  if (id) run('edit', { id, entry })
  else run('add', { entry })
}
function search() {
  if (query.value.trim()) run('search', { query: query.value.trim() })
}
function verify(data, action) {
  if (Object.keys(props.scope).some(k => data?.[k] !== props.scope[k])) throw new Error('记忆来源与当前会话不匹配')
  if (action === 'clear' && data.cleared === true && data.revision === '') return
  if (typeof data.revision !== 'string' || !/^(?:[a-f0-9]{32})?$/.test(data.revision) ||
      !Array.isArray(data.items) || !Array.isArray(data.history) ||
      (!data.revision && (data.items.length || data.history.length || data.can_rollback || data.observe || data.automatic)) ||
      !data.items.every(i => i && Object.hasOwn(categories, i.category) && typeof i.text === 'string' && i.text.trim() &&
        typeof i.label === 'string' && i.label.trim() && Number.isSafeInteger(i.id) && i.id > 0 &&
        ['pending', 'active', 'expired', 'rejected'].includes(i.status)) ||
      new Set(data.items.map(i => i.id)).size !== data.items.length ||
      !data.history.every(h => h && Number.isSafeInteger(h.at) && Object.hasOwn(events, h.action)) ||
      !['observe', 'automatic', 'can_rollback'].every(k => typeof data[k] === 'boolean') ||
      !['conflicts', 'expired', 'orphaned', 'invalid'].every(k => Array.isArray(data.health?.[k])) ||
      typeof data.health.damaged !== 'boolean' || (action === 'search' && (!Array.isArray(data.hits) ||
        !data.hits.every(hit => data.items.some(i => i.id === hit.id && i.status === 'active')))) ||
      (action === 'export' && typeof data.snapshot !== 'string') || action === 'clear') throw new Error('记忆回执无效')
}
async function run(action, fields = {}) {
  if (busy.value || confirmingAction) return
  if (confirmText[action]) {
    confirmingAction = true
    let ok = false
    try {
      ok = await appConfirm(confirmText[action], { danger: action === 'clear' || action === 'restore' })
    } finally {
      confirmingAction = false
    }
    if (!ok) return
  }
  if (busy.value || lifetime.signal.aborted) return
  busy.value = true
  notice.value = error.value = ''
  try {
    if (action === 'restore') {
      if (file.value.size > 32 * 1024 * 1024) throw new Error('快照超过 32 MiB')
      fields.snapshot = await file.value.text()
      if (lifetime.signal.aborted) return
    }
    const body = { ...props.scope, revision: state.value?.revision ?? '', command: { action, ...fields } }
    const data = await api.request('/insights/contact-memory', { method: 'POST', body, retry: 0, signal: lifetime.signal })
    if (lifetime.signal.aborted) return
    verify(data, action)
    stale.value = false
    if (action === 'clear') {
      state.value = editor.value = null
      notice.value = '该联系人的记忆和设置已清空。'
      emit('changed', { action: 'clear', revision: '', id: null })
      return
    }
    if (action === 'export') {
      saveAttachmentDownload({ filename: 'contact-' + Date.now() + '.xwmem', blob: new Blob([data.snapshot], { type: 'application/octet-stream' }) })
      delete data.snapshot
      notice.value = '已请求下载，请确认加密快照已保存。'
    } else if (action === 'extract') notice.value = '本次新增 ' + data.added + ' 条。' + (data.has_more ? '已按最近窗口截取。' : '')
    else if (action !== 'state' && action !== 'search') notice.value = events[action] + '已完成。'
    state.value = data
    if (['add', 'edit', 'approve', 'reject', 'extract', 'repair', 'rollback', 'restore'].includes(action)) {
      emit('changed', { action, revision: data.revision, id: fields.id != null ? String(fields.id) : null })
    }
    if (['state', 'restore', 'rollback', 'edit', 'add'].includes(action)) editor.value = null
    if (action === 'search') tab.value = 'hits'
    else if (tab.value === 'hits' || ['state', 'restore', 'rollback', 'extract', 'repair', 'add'].includes(action)) {
      tab.value = action === 'add' || (!byStatus('pending').length && byStatus('active').length) ? 'active' : 'pending'
    }
    limit.value = 20
  } catch (err) {
    if (lifetime.signal.aborted) return
    if (err.status === 423 || action === 'state') state.value = editor.value = null
    if (err.status === 423) emit('locked')
    stale.value = ![400, 422].includes(err.status)
    error.value = err.message + (stale.value && state.value ? ' 请重新读取后核对。' : '')
  } finally {
    if (['export', 'restore', 'clear'].includes(action)) {
      password.value = ''
      file.value = null
      if (upload.value) upload.value.value = ''
    }
    busy.value = false
  }
}
const onSearchEnter = (event) => {
  if (isImeComposing(event)) return
  event.preventDefault()
  void search()
}

onMounted(() => run('state'))
onBeforeUnmount(() => lifetime.abort())
</script>

<style scoped>
.memory {
  color: var(--txt-1, var(--app-text-primary, #132921));
}
.memory button {
  border-radius: 999px;
  padding: 3px 9px;
  color: var(--txt-1, inherit);
}
.memory button:not(.key-glass) {
  border: 1px solid var(--island-border, var(--app-border, #dce7e2));
  background: transparent;
}
.memory input:not([type="checkbox"]),
.memory textarea,
.memory select {
  border: 1px solid var(--rail-well-border, var(--island-border, #dce7e2));
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  border-radius: 10px;
  padding: 4px 8px;
  color: var(--txt-1, inherit);
}
.memory select, .memory textarea, .memory input:not([type="checkbox"]) { display: block; width: 100%; min-width: 0; }
.memory input:not([type="checkbox"]):focus,
.memory textarea:focus,
.memory select:focus {
  outline: none;
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}
.memory button:enabled:hover, .memory button[aria-pressed="true"] {
  color: var(--accent, #0e8254);
}
.memory button:not(.key-glass):enabled:hover,
.memory button:not(.key-glass)[aria-pressed="true"] {
  border-color: var(--accent, #0e8254);
}
.memory button:disabled { opacity: .45; }
.memory label { display: block; }
.memory summary { cursor: pointer; font-weight: 500; }
</style>
