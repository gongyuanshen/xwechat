<template>
  <dialog ref="panel" aria-labelledby="knowledge-title" @cancel.prevent="close" @keydown.stop>
    <header class="bar">
      <div>
        <h2 id="knowledge-title">沟通策略包</h2>
        <span :class="sensitive">{{ account }}</span><span v-if="registry"> · 版本 {{ registry.revision }}</span>
      </div>
      <button type="button" :disabled="!!busy" @click="run('load')">重新读取</button>
      <button type="button" :disabled="writing" @click="close">关闭</button>
    </header>
    <nav v-if="registry" aria-label="策略包管理">
      <button v-for="(title, key) in views" :key="key" :aria-pressed="view === key" :disabled="!!busy" @click="view = key">{{ title }}</button>
    </nav>
    <p v-if="error" role="alert"><span :class="sensitive">{{ error }}</span><span v-if="stale"> 请重新读取并核对版本。</span></p>
    <p v-if="busy || notice" role="status">{{ busy ? progress[busy] : notice }}</p>

    <div v-if="registry" :key="view" class="body">
      <template v-if="view === 'packs'">
        <p class="hint">可以组合使用。启用后，还需在会话中选择；匹配的策略卡可能发送给生成和审查模型。</p>
        <div class="browse">
          <div class="packs" aria-label="策略包列表">
            <button v-for="pack in registry.packs" :key="pack.id" :aria-pressed="pack.id === current.id" :disabled="!!busy" @click="selected = pack.id">
              {{ pack.title }}<small>{{ pack.enabled ? '已启用' : '已停用' }}</small>
            </button>
          </div>
          <section :key="current.id">
            <div class="bar">
              <h3>{{ current.title }} · {{ cards.length }} 张</h3>
              <button :disabled="!!busy || stale" @click="run('change', { action: current.enabled ? 'disable' : 'enable', id: current.id })">
                {{ current.enabled ? '停用此包' : '启用此包' }}
              </button>
            </div>
            <p v-if="!cards.length" class="hint">还没有策略卡。可在「文档入库」中校对并添加。</p>
            <details v-for="card in cards" :key="card.id">
              <summary>
                <span :class="card.pack_id === 'custom' && sensitive">{{ card.title }}</span>
                <strong v-if="card.withdrawn"> · 已撤回</strong>
              </summary>
              <dl :class="card.pack_id === 'custom' && sensitive">
                <dt>触发词</dt><dd>{{ card.triggers.join('、') }}</dd>
                <dt>核心主张</dt><dd>{{ card.claim }}</dd>
                <dt>术语表</dt><dd>{{ card.glossary }}</dd>
                <dt>回合证据</dt><dd>{{ card.evidence }}</dd>
                <template v-if="card.source"><dt>文件来源</dt><dd>{{ card.source.filename }} · {{ card.source.file_hash }}</dd></template>
              </dl>
              <button :disabled="!!busy || stale" @click="run('change', { action: card.withdrawn ? 'restore' : 'withdraw', id: card.id })">
                {{ card.withdrawn ? '恢复此卡' : '撤回此卡' }}
              </button>
            </details>
          </section>
        </div>
      </template>

      <template v-else-if="view === 'history'">
        <p class="hint">回滚会将全部策略包的启停状态、卡片和撤回记录恢复到所选版本，并保留之后的历史。</p>
        <div v-for="entry in registry.history" :key="entry.revision" class="bar version">
          <strong>版本 {{ entry.revision }}</strong>
          <span :class="sensitive">{{ entry.summary }}</span>
          <strong v-if="entry.revision === registry.revision">当前版本</strong>
          <button v-else :disabled="!!busy || stale" @click="rollback(entry.revision)">回滚至版本 {{ entry.revision }}</button>
        </div>
      </template>

      <template v-else>
        <p class="hint">本机提取 PDF、DOCX 或 TXT（最多 10 MiB、20 万字），不保存原文。校对后只将策略卡、文件名和文件哈希存入本地资料与版本历史。</p>
        <label v-if="!preview" class="picker">
          选择文档并提取
          <input type="file" class="sr-only" accept=".pdf,.docx,.txt" :disabled="!!busy || stale" @change="chooseFile" />
        </label>
        <form v-else @submit.prevent="save">
          <div class="bar">
            <strong :class="sensitive">{{ preview.source.filename }}</strong>
            <button type="button" :disabled="!!busy" @click="discard">更换文档</button>
          </div>
          <p v-if="preview.skipped_images">已跳过 {{ preview.skipped_images }} 张图片，请对照原文件核实。</p>
          <pre :class="sensitive" aria-label="提取原文" tabindex="0">{{ preview.text }}</pre>
          <fieldset :disabled="!!busy" @input="confirmed = false">
            <legend>校对并填写一张「自有话术」策略卡</legend>
            <label>标题<input v-model.trim="draft.title" :class="sensitive" name="title" maxlength="60" required /></label>
            <label>触发词（1–8 个，用逗号分隔）<input v-model="draft.triggers" :class="sensitive" name="triggers" maxlength="280" required /></label>
            <p v-if="draft.triggers && !validTriggers" class="hint">每个触发词需 2–32 字，不可重复或留空。</p>
            <label>核心主张<textarea v-model.trim="draft.claim" :class="sensitive" name="claim" rows="3" maxlength="240" required /></label>
            <label>术语表<input v-model.trim="draft.glossary" :class="sensitive" name="glossary" maxlength="120" required /></label>
            <label>回合证据模板<textarea v-model.trim="draft.evidence" :class="sensitive" name="evidence" rows="2" maxlength="160" required /></label>
          </fieldset>
          <label class="check"><input v-model="confirmed" type="checkbox" :disabled="!!busy || stale || !complete" required />我已对照原文校对本卡，确认可用于模型生成和审查。</label>
          <button type="submit" :disabled="!!busy || stale || !complete || !confirmed">保存至自有话术</button>
        </form>
      </template>
    </div>
  </dialog>
</template>

<script setup>
import { appConfirm } from '~/composables/useAppDialog'
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useAiApi } from '~/composables/useAiApi'

const props = defineProps({ account: { type: String, required: true }, privacyMode: Boolean })
const emit = defineEmits(['close'])
const views = { packs: '策略卡', import: '文档入库', history: '版本历史' }
const progress = { load: '正在读取策略包…', change: '正在更新版本…', preview: '正在提取原文…', import: '正在保存策略卡…' }
const api = useAiApi(), lifetime = new AbortController()
const panel = ref(null), registry = shallowRef(null), view = ref('packs'), selected = ref('')
const busy = ref(''), error = ref(''), notice = ref(''), stale = ref(false)
const preview = shallowRef(null), draft = ref(null), confirmed = ref(false)
const sensitive = computed(() => ({ 'privacy-blur': props.privacyMode }))
const writing = computed(() => ['change', 'import'].includes(busy.value))
const current = computed(() => registry.value.packs.find(pack => pack.id === selected.value))
const cards = computed(() => registry.value.cards.filter(card => card.pack_id === selected.value))
const triggers = computed(() => draft.value.triggers.split(/[,，、]/).map(word => word.trim()))
const validTriggers = computed(() => {
  const normalized = triggers.value.map(word => word.normalize('NFKC').replace(/\s/g, '').toLowerCase())
  return normalized.length <= 8 && new Set(normalized).size === normalized.length &&
    normalized.every((word, i) => [...word].length >= 2 && [...triggers.value[i]].length >= 2 && [...triggers.value[i]].length <= 32)
})
const complete = computed(() => Object.values(draft.value).every(Boolean) && validTriggers.value)

let confirmingAction = false
async function discard() {
  if (confirmingAction) return false
  if (draft.value && Object.values(draft.value).some(Boolean)) {
    confirmingAction = true
    let ok = false
    try {
      ok = await appConfirm('放弃尚未保存的策略卡？', { danger: true })
    } finally {
      confirmingAction = false
    }
    if (!ok || lifetime.signal.aborted) return false
  }
  preview.value = draft.value = null
  confirmed.value = false
  return true
}
async function close() {
  if (!writing.value && await discard() && !writing.value && !lifetime.signal.aborted) emit('close')
}

function chooseFile(event) {
  const file = event.target.files[0]
  if (!file) return
  event.target.value = ''
  notice.value = ''
  if ([...file.name].length > 180) { error.value = '文件名不能超过 180 字。'; return }
  if (!/\.(pdf|docx|txt)$/i.test(file.name) || !file.size || file.size > 10 * 1024 * 1024) {
    error.value = '请选择非空且不超过 10 MiB 的 PDF、DOCX 或 TXT 文件。'
    return
  }
  run('preview', file)
}

function save() {
  if (!confirmed.value || !complete.value) return
  const { source, receipt } = preview.value
  run('import', { source, receipt, confirmed: true, card: { ...draft.value, triggers: triggers.value } })
}
async function rollback(target) {
  if (busy.value || confirmingAction) return
  const currentAccount = props.account
  confirmingAction = true
  let ok = false
  try {
    ok = await appConfirm('将全部策略包回滚到版本 ' + target + '？此操作会创建一个新版本。')
  } finally {
    confirmingAction = false
  }
  if (ok) {
    if (lifetime.signal.aborted || currentAccount !== props.account || busy.value) return
    run('change', { action: 'rollback', target })
  }
}

const validDigest = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value)
const validSource = source => typeof source?.filename === 'string' && source.filename && validDigest(source.file_hash)
function validate(data, account) {
  if (data?.account !== account || !Number.isSafeInteger(data.revision) || data.revision < 0 ||
      !Array.isArray(data.packs) || !data.packs.every(p => p?.id && p.title && typeof p.enabled === 'boolean') ||
      !data.packs.some(p => p.id === 'custom') ||
      (selected.value && !data.packs.some(p => p.id === selected.value)) ||
      !Array.isArray(data.cards) || !data.cards.length || !data.cards.every(c => c?.id && c.title && c.claim && c.glossary && c.evidence &&
        (c.pack_id === 'custom' ? validSource(c.source) : c.source === null) &&
        Array.isArray(c.triggers) && c.triggers.length && typeof c.withdrawn === 'boolean' && data.packs.some(p => p.id === c.pack_id)) ||
      !Array.isArray(data.history) || !data.history.every(h => Number.isSafeInteger(h?.revision) && h.summary) ||
      !data.history.some(h => h.revision === data.revision)) throw new Error('策略包回执无效或与当前账号不符。')
}

async function run(action, payload) {
  if (busy.value || (stale.value && action !== 'load')) return
  busy.value = action
  error.value = notice.value = ''
  const { account } = props
  const options = { retry: 0, signal: lifetime.signal }
  try {
    if (writing.value) {
      options.method = 'POST'
      options.body = { account, revision: registry.value.revision, ...payload }
    } else {
      options.query = { account }
      if (action === 'preview') {
        options.method = 'POST'
        options.body = payload
        options.headers = { 'X-Document-Name': encodeURIComponent(payload.name), 'Content-Type': 'application/octet-stream' }
      }
    }
    const result = await api.request(action === 'load' ? '/knowledge' : '/knowledge/' + action, options)
    if (lifetime.signal.aborted) return
    if (action === 'preview') {
      if (result?.account !== account || !validSource(result.source) || result.source.filename !== payload.name ||
          !validDigest(result.receipt) || !result.text?.trim() || !Number.isSafeInteger(result.skipped_images) || result.skipped_images < 0) {
        throw new Error('文档预览与当前账号或文件不符。')
      }
      preview.value = result
      draft.value = { title: '', triggers: '', claim: '', glossary: '', evidence: '' }
      return
    }
    validate(result, account)
    if (writing.value && result.revision !== registry.value.revision + 1) throw new Error('策略包更新版本不符。')
    registry.value = result
    if (!selected.value) selected.value = result.packs[0].id
    stale.value = confirmed.value = false
    if (action === 'import') {
      preview.value = draft.value = null
      view.value = 'packs'
      selected.value = 'custom'
      notice.value = '策略卡已保存至自有话术。'
    } else if (writing.value) notice.value = '已保存版本 ' + result.revision + '。'
  } catch (e) {
    if (lifetime.signal.aborted) return
    if (e.status === 423) registry.value = preview.value = draft.value = null
    stale.value = action === 'load' || e.status === 423 || (writing.value && ![400, 422].includes(e.status))
    confirmed.value = false
    error.value = e.message
  } finally {
    busy.value = ''
  }
}

let opener
onMounted(() => {
  opener = document.activeElement
  panel.value.showModal()
  run('load')
})
onBeforeUnmount(() => {
  lifetime.abort()
  panel.value.close()
  if (opener?.isConnected) opener.focus({ preventScroll: true })
})
</script>

<style scoped>
dialog {
  margin: auto; width: min(840px, calc(100vw - 32px)); max-height: calc(100dvh - 40px);
  border-radius: 14px; padding: 0; background: var(--app-surface-bg); color: var(--app-text-primary);
  box-shadow: 0 18px 60px rgb(0 0 0 / 20%); font-size: 13px; line-height: 1.6; overflow-wrap: anywhere;
}
dialog[open] { display: flex; flex-direction: column; }
dialog::backdrop { background: rgb(15 23 42 / 44%); }
.bar, nav { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.bar > :first-child, .version span { flex: 1; min-width: 0; }
header, .body { padding: 18px 22px; }
header { border-bottom: 1px solid var(--app-border); }
h2, h3, legend { font-weight: 600; }
h2 { font-size: 17px; }
h3 { font-size: 15px; }
header span, .hint, small, dt { color: var(--app-text-secondary); }
nav, [role] { padding: 12px 22px 0; }
[role="alert"] { color: var(--danger-color); padding-bottom: 12px; }
[role="status"] { color: var(--chat-accent); padding-bottom: 12px; }
.body { overflow: auto; min-height: 0; }
.browse { display: grid; grid-template-columns: 178px minmax(0, 1fr); gap: 20px; margin-top: 16px; }
.packs { display: flex; flex-direction: column; gap: 6px; }
.packs button { display: flex; gap: 6px; justify-content: space-between; align-items: center; text-align: left; }
small { font-size: 12px; white-space: nowrap; }
button, input:not([type="checkbox"], [type="file"]), textarea, .picker {
  padding: 6px 10px; border: 1px solid var(--app-border); background: transparent; border-radius: 7px; font-size: 13px; color: inherit;
}
button[aria-pressed="true"] { color: var(--chat-accent); border-color: currentColor; background: var(--app-surface-muted); }
button[type="submit"] { color: var(--chat-input-bg); background: var(--chat-accent); }
button:hover:enabled, .picker:hover, summary:hover { background: var(--app-surface-muted); color: var(--chat-accent); }
button:disabled { opacity: .5; cursor: not-allowed; }
:is(button, input, textarea, summary, pre):focus-visible, .picker:focus-within { outline: 2px solid var(--chat-focus-ring); outline-offset: 2px; }
details, .version { padding: 10px 0; border-bottom: 1px solid var(--app-border); }
.version > :first-child { flex: none; }
summary, .picker { cursor: pointer; }
summary { padding: 4px; }
dl { display: grid; grid-template-columns: 70px minmax(0, 1fr); gap: 8px; margin: 10px 0; }
.picker { display: inline-block; margin-top: 12px; }
form { margin-top: 16px; }
pre { max-height: 24vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; padding: 12px; margin: 12px 0; border-radius: 8px; background: var(--app-surface-muted); font: inherit; }
fieldset { min-width: 0; }
fieldset label { display: grid; gap: 4px; margin-top: 10px; }
.check { display: flex; align-items: center; gap: 8px; margin: 14px 0; }
@media (max-width: 620px) {
  .browse { grid-template-columns: 1fr; gap: 12px; }
  .packs { flex-direction: row; overflow-x: auto; padding: 3px; }
  .packs button { white-space: nowrap; }
  header, .body { padding: 12px; }
  nav, [role] { padding-inline: 12px; }
}
</style>
