<template>
  <Teleport to="body">
    <dialog ref="panel" class="studio theme-scope" aria-labelledby="studio-title" aria-describedby="studio-summary" @cancel.prevent="emit('close')" @keydown.stop>
      <header>
        <h2 id="studio-title">沟通专员</h2>
        <button type="button" aria-label="关闭沟通专员" @click="emit('close')">关闭</button>
      </header>
      <p id="studio-summary">仅保存在本账号。切换专员将新开对话，保留资料范围与未发送的问题，不会启用自动回复。</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="notice" role="status" class="notice">{{ notice }}</p>
      <p v-if="loading" role="status">正在读取专员…</p>
      <button v-else-if="!items" type="button" @click="load">重新读取</button>

      <template v-else-if="step === 0">
        <h3>选择一个起点</h3>
        <div class="templates">
          <button v-for="item in templates" :key="item.title" type="button" @click="begin(item)">
            <strong>{{ item.title }}</strong><small>{{ item.relationship }}</small>
          </button>
        </div>
        <div class="studio-actions">
          <button type="button" @click="begin()">从空白创建</button>
          <button type="button" :disabled="importing" @click="triggerImport">从文件导入</button>
          <button v-if="current" type="button" @click="emit('select', null)">不使用专员</button>
        </div>
        <input ref="importInput" type="file" accept=".json,application/json" class="sr-only" aria-label="选择专员模板文件" @change="onImportFile">

        <section v-if="importPreview" class="import-preview" aria-label="导入模板预览">
          <h4>导入模板预览（版本 v{{ importPreview.template_version }}）</h4>
          <p v-if="importPreview.duplicate_title" class="duplicate-warning" role="status">
            当前账号已存在同名专员“<span :class="{ 'privacy-blur': privacyMode }">{{ importPreview.title }}</span>”。确认导入将新建独立专员并生成新 ID，不会覆盖原有专员。
          </p>
          <dl :class="{ 'privacy-blur': privacyMode }">
            <dt>专员名称</dt><dd>{{ importPreview.title }}</dd>
            <template v-for="field in questions" :key="field.key">
              <dt>{{ field.label }}</dt><dd>{{ importPreview[field.key] }}</dd>
            </template>
            <dt>审批偏好</dt><dd>{{ approvals[importPreview.approval] }}</dd>
          </dl>
          <p>仅导入表达偏好；模型选择、联系人绑定、资料授权和自动回复均不会从模板迁移。</p>
          <footer>
            <button type="button" :disabled="importing" @click="cancelImport">取消导入</button>
            <button class="primary" type="button" :disabled="importing" @click="confirmImport">{{ importing ? '正在导入…' : '确认导入' }}</button>
          </footer>
        </section>

        <h3 v-if="items.length">已保存的专员</h3>
        <details v-for="item in items" :key="item.id" :open="current?.id === item.id">
          <summary>
            <span :class="{ 'privacy-blur': privacyMode }">{{ item.title }}</span>
            · {{ approvals[item.approval] }} <strong v-if="current?.id === item.id">当前选用</strong>
          </summary>
          <dl :class="{ 'privacy-blur': privacyMode }">
            <template v-for="field in questions" :key="field.key"><dt>{{ field.label }}</dt><dd>{{ item[field.key] }}</dd></template>
          </dl>
          <button v-if="current?.id !== item.id" class="primary" type="button" @click="select(item)">选用此专员</button>
          <button type="button" :disabled="exportingId === item.id" @click="exportTemplate(item)">{{ exportingId === item.id ? '正在导出…' : '导出模板' }}</button>
          <button type="button" @click="begin(item)">修改并另存</button>
        </details>
      </template>

      <form v-else autocomplete="off" :aria-busy="saving" @submit.prevent="advance">
        <p role="status">第 {{ step }} / 4 轮</p>
        <dl v-if="step > 1" :class="{ 'privacy-blur': privacyMode }">
          <dt>专员名称</dt><dd>{{ draft.title }}</dd>
          <template v-for="field in questions.slice(0, step - 1)" :key="field.key">
            <dt>{{ field.label }}</dt><dd>{{ draft[field.key] }}</dd>
          </template>
        </dl>
        <label v-if="step === 1">专员名称
          <input v-model="draft.title" required maxlength="48" :class="{ 'privacy-blur': privacyMode }">
        </label>
        <label v-if="question" :key="step">{{ question.prompt }}
          <textarea v-model="draft[question.key]" :aria-label="question.label" :maxlength="question.limit" :placeholder="question.hint"
                    :class="{ 'privacy-blur': privacyMode }" rows="3" required />
        </label>
        <fieldset v-else :disabled="saving">
          <legend>如果日后为联系人开启拟人回复，需要哪一级审批？</legend>
          <label v-for="(label, key) in approvals" :key="key" class="level">
            <input v-model="draft.approval" type="radio" name="approval" :value="key">{{ label }}
          </label>
          <p>本对话始终只试写。提问时，这些偏好会随问题交给所选模型；不要填写密码或隐私资料。</p>
        </fieldset>
        <footer>
          <button type="button" :disabled="saving" @click="move(step - 1)">{{ step === 1 ? '返回列表' : '上一轮' }}</button>
          <button class="primary" type="submit" :disabled="saving || !ready">{{ saving ? '正在保存…' : step === 4 ? '保存并选用' : '下一轮' }}</button>
        </footer>
      </form>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'

const props = defineProps({ account: { type: String, required: true }, current: Object, privacyMode: Boolean })
const emit = defineEmits(['select', 'close'])
const api = useAiApi()
const suspended = useDesktopSuspended()
const templates = [
  { title: '跨部门协作', relationship: '其他部门的项目伙伴', goal: '说明依赖关系，核对下一步的负责人和时间。', boundaries: '不替其他团队承诺排期，不公开归责。' },
  { title: '客户跟进', relationship: '正在评估方案的客户', goal: '确认对方最关心的问题，约定一个可选择的下一步。', boundaries: '不虚构优惠、库存或截止日期，不擅自承诺价格。' },
  { title: '家校沟通', relationship: '孩子的任课老师', goal: '核对具体观察，商量家长可以配合的一件事。', boundaries: '不给孩子贴标签，不透露其他学生的信息。' },
  { title: '会议约时间', relationship: '需要共同讨论的参会者', goal: '说明议题，询问可用时段并核对时区。', boundaries: '只提及已确认的空闲时间，不把意向说成已预约。' },
]
const questions = [
  { key: 'relationship', label: '对象关系', prompt: '你在和谁沟通？你们是什么关系？', hint: '例如：同一项目的设计同事', limit: 160 },
  { key: 'goal', label: '沟通目标', prompt: '希望这次沟通有什么结果？', hint: '例如：确认下一次交付的范围', limit: 400 },
  { key: 'boundaries', label: '禁区边界', prompt: '哪些话不能说，哪些决定要留给你？', hint: '例如：不替别人承诺，不透露内部预算', limit: 400 },
]
const approvals = { preview: '仅试写，不用于自动回复', manual: '逐条人工批准后才可发送', review: '独立审查通过方可自动发送，否则转人工' }
const ALLOWED_TEMPLATE_KEYS = ['template_version', 'title', 'relationship', 'goal', 'boundaries', 'approval']
const ALLOWED_TEMPLATE_SET = new Set(ALLOWED_TEMPLATE_KEYS)
const MAX_TEMPLATE_BYTES = 64 * 1024
const panel = ref(null), items = ref(null), draft = ref(null), step = ref(0)
const loading = ref(false), saving = ref(false), error = ref(''), notice = ref('')
const importInput = ref(null), importPreview = ref(null), importPayload = ref(null), importing = ref(false), exportingId = ref('')
const question = computed(() => questions[step.value - 1])
const ready = computed(() => draft.value.title.trim() && (!question.value || draft.value[question.value.key].trim()))
const controller = new AbortController()
const query = { account: props.account }
let opener

function validate(item) {
  if (typeof item?.id !== 'string' || !/^[0-9a-f]{32}$/.test(item.id)
      || typeof item.approval !== 'string' || !Object.hasOwn(approvals, item.approval)
      || ['title', 'relationship', 'goal', 'boundaries'].some(key => typeof item[key] !== 'string' || !item[key].trim())) {
    throw new Error('沟通专员配置返回格式异常')
  }
  return item
}
function validateTemplateObject(data, { allowPreviewMeta = false } = {}) {
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new Error('模板内容必须为 JSON 对象，已拒绝导入')
  }
  const allowed = allowPreviewMeta ? new Set([...ALLOWED_TEMPLATE_KEYS, 'duplicate_title', 'existing_count']) : ALLOWED_TEMPLATE_SET
  const extra = Object.keys(data).filter(key => !allowed.has(key))
  if (extra.length) {
    throw new Error(`模板包含不允许的额外字段（${extra.join('、')}），已拒绝导入`)
  }
  if (data.template_version !== 1) {
    throw new Error('模板版本不受支持或缺失（仅支持 template_version=1），已拒绝导入')
  }
  if (typeof data.approval !== 'string' || !Object.hasOwn(approvals, data.approval)
      || ['title', 'relationship', 'goal', 'boundaries'].some(key => typeof data[key] !== 'string' || !data[key].trim())) {
    throw new Error('模板字段缺失、类型无效或内容为空，已拒绝导入')
  }
  if (allowPreviewMeta && typeof data.duplicate_title !== 'boolean') {
    throw new Error('导入预览返回格式异常')
  }
  return data
}
async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await api.request('/agent/specialists', { query, signal: controller.signal, retry: 0 })
    if (!Array.isArray(result)) throw new Error('沟通专员列表返回格式异常')
    items.value = result.map(validate)
  } catch (e) { error.value = e.message }
  finally { loading.value = false }
}
function move(to) {
  step.value = to
  error.value = ''
  notice.value = ''
  if (to !== 0) { importPreview.value = null; importPayload.value = null }
  nextTick(() => panel.value?.querySelector('input:not([type=radio]):not([type=file]), textarea, input:checked, .templates button')?.focus())
}
function begin({ title = '', relationship = '', goal = '', boundaries = '', approval = 'preview' } = {}) {
  draft.value = { title, relationship, goal, boundaries, approval }
  move(1)
}
function select({ id, title }) {
  emit('select', { id, title })
}
function safeFilename(title) {
  const cleaned = String(title || 'specialist').replace(/[<>:"/\\|?*\x00-\x1f]+/g, '_').trim()
  return `specialist-${cleaned || 'template'}.json`
}
async function exportTemplate(item) {
  if (exportingId.value) return
  exportingId.value = item.id
  error.value = ''
  notice.value = ''
  try {
    const result = await api.request(`/agent/specialists/${encodeURIComponent(item.id)}/export`, {
      query,
      signal: controller.signal,
      retry: 0,
    })
    if (controller.signal.aborted) return
    validateTemplateObject(result)
    const clean = Object.fromEntries(ALLOWED_TEMPLATE_KEYS.map(key => [key, result[key]]))
    const blob = new Blob([JSON.stringify(clean, null, 2)], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    try {
      const link = document.createElement('a')
      link.href = url
      link.download = safeFilename(clean.title)
      document.body.appendChild(link)
      link.click()
      link.remove()
    } finally {
      URL.revokeObjectURL(url)
    }
    notice.value = '已导出模板（仅含表达偏好，不包含密钥、聊天记录或授权设置）。'
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
  } finally {
    if (exportingId.value === item.id) exportingId.value = ''
  }
}
function triggerImport() {
  error.value = ''
  notice.value = ''
  importInput.value?.click()
}
function cancelImport() {
  importPreview.value = null
  importPayload.value = null
  error.value = ''
}
async function onImportFile(event) {
  const input = event?.target
  const file = input?.files?.[0]
  if (input) input.value = ''
  if (!file) return
  error.value = ''
  notice.value = ''
  importPreview.value = null
  importPayload.value = null
  let parsed
  try {
    if (typeof file.size === 'number' && file.size > MAX_TEMPLATE_BYTES) {
      throw new Error('模板文件体积超出限制（最大 64 KiB），已拒绝导入')
    }
    const rawText = await file.text()
    if (controller.signal.aborted) return
    if (new TextEncoder().encode(rawText).length > MAX_TEMPLATE_BYTES) {
      throw new Error('模板文件体积超出限制（最大 64 KiB），已拒绝导入')
    }
    try {
      parsed = JSON.parse(rawText)
    } catch {
      throw new Error('模板文件损坏或不是有效的 JSON 格式，未导入任何专员')
    }
    validateTemplateObject(parsed)
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
    return
  }
  importing.value = true
  try {
    const preview = await api.request('/agent/specialists/import-preview', {
      method: 'POST',
      query,
      body: parsed,
      signal: controller.signal,
      retry: 0,
    })
    if (controller.signal.aborted) return
    validateTemplateObject(preview, { allowPreviewMeta: true })
    importPreview.value = preview
    importPayload.value = parsed
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
  } finally {
    importing.value = false
  }
}
async function confirmImport() {
  if (importing.value || !importPreview.value || !importPayload.value) return
  importing.value = true
  error.value = ''
  notice.value = ''
  try {
    const result = await api.request('/agent/specialists/import', {
      method: 'POST',
      query,
      body: importPayload.value,
      signal: controller.signal,
      retry: 0,
    })
    if (controller.signal.aborted) return
    validate(result)
    for (const key of ['title', 'relationship', 'goal', 'boundaries', 'approval']) {
      if (result[key] !== importPreview.value[key]) {
        throw new Error('导入结果与预览模板不一致')
      }
    }
    items.value = [result, ...(items.value || []).filter(entry => entry.id !== result.id)]
    importPreview.value = null
    importPayload.value = null
    notice.value = '已导入新专员，模型选择、联系人绑定和资料授权需在当前账号重新设置。'
  } catch (e) {
    if (!controller.signal.aborted) error.value = e.message
  } finally {
    importing.value = false
  }
}
async function advance() {
  if (saving.value || !ready.value) return
  if (step.value < 4) return move(step.value + 1)
  saving.value = true
  error.value = ''
  try {
    const body = Object.fromEntries(Object.entries(draft.value).map(([key, value]) => [key, value.trim()]))
    const result = await api.request('/agent/specialists', { method: 'POST', query, body, signal: controller.signal, retry: 0 })
    if (controller.signal.aborted) return
    validate(result)
    if (Object.keys(body).some(key => body[key] !== result[key])) throw new Error('保存结果与填写的专员配置不一致')
    select(result)
  } catch (e) { error.value = e.message }
  finally { saving.value = false }
}
function dismiss() {
  controller.abort()
  emit('close')
}
watch(suspended, blocked => { if (blocked) dismiss() }, { flush: 'sync' })
onDeactivated(dismiss)
onMounted(() => {
  opener = document.activeElement
  panel.value.showModal()
  void load()
})
onBeforeUnmount(() => {
  controller.abort()
  panel.value.close()
  if (opener?.isConnected) opener.focus({ preventScroll: true })
})
</script>

<style scoped>
.studio { width: min(35rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); margin: auto; padding: 20px; border-radius: 16px; background: var(--app-surface-bg); color: var(--app-text-primary); font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
.studio::backdrop { background: rgb(15 23 42 / 44%); }
header, footer { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
h2 { font-size: 18px; font-weight: 600; }
h3, h4, label, legend { display: block; margin: 16px 0 6px; font-weight: 500; }
p, small, dt { display: block; color: var(--app-text-secondary); font-size: 13px; margin: 6px 0; }
p[role=alert] { color: var(--danger-color); }
.notice { color: var(--chat-accent); }
.studio-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.import-preview { margin-top: 12px; padding: 12px; border: 1px solid var(--app-border); border-radius: 10px; background: var(--app-surface-soft); }
.import-preview h4 { margin-top: 0; }
.duplicate-warning { padding: 8px 10px; border-radius: 8px; border: 1px solid var(--warning-color, #d97706); color: var(--app-text-primary); background: color-mix(in srgb, var(--warning-color, #d97706) 10%, transparent); }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.templates { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); gap: 8px; margin: 8px 0; }
.templates button { text-align: left; padding: 12px; }
button, input:not([type=radio]):not([type=file]), textarea { border: 1px solid var(--app-border); border-radius: 8px; padding: 7px 12px; font: inherit; }
button { cursor: pointer; }
button:hover { background: var(--app-neutral-btn-hover); }
button.primary { background: var(--chat-accent); color: var(--chat-input-bg); }
button:disabled { opacity: .5; cursor: not-allowed; }
:focus-visible { outline: 2px solid var(--chat-focus-ring); outline-offset: 2px; }
details { margin-top: 8px; padding: 12px; border-radius: 8px; background: var(--app-surface-soft); }
details button + button { margin-left: 8px; }
summary { cursor: pointer; }
dl { display: grid; grid-template-columns: auto 1fr; gap: 6px 14px; margin: 12px 0; }
dt { margin: 0; }
dd { white-space: pre-wrap; }
input:not([type=radio]):not([type=file]), textarea { display: block; margin-top: 6px; width: 100%; background: var(--app-surface-soft); font-weight: 400; }
.level { display: flex; align-items: center; gap: 8px; margin: 8px 0; font-weight: 400; }
input[type=radio] { accent-color: var(--chat-accent); }
footer { margin-top: 18px; }
</style>
