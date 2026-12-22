<template>
  <button type="button" class="inbox-trigger" title="自动回复收件箱" aria-haspopup="dialog"
    :aria-label="`自动回复收件箱${counts ? ' · 待处理 ' + total : error ? ' · 读取失败' : ''}`" @click="open">
    <Inbox :size="15" aria-hidden="true" />收件箱
    <span v-if="error || total" class="badge">{{ error ? '!' : total }}</span>
  </button>
  <dialog
    ref="panel"
    aria-label="自动回复收件箱"
    @cancel="onDialogCancel"
    @close="!$event.target.open && requestKind && closed()"
  >
    <header class="flex items-center justify-between">
      <h3 class="font-semibold">自动回复收件箱</h3>
      <button type="button" aria-label="关闭收件箱" @click="panel.close()"><X :size="18" /></button>
    </header>
    <nav class="flex flex-wrap gap-1" aria-label="收件箱筛选">
      <button v-for="(label, key) in labels" :key="key" type="button" :aria-pressed="status === key" @click="load(key, 1)">
        {{ label }} <span v-if="counts">{{ counts[key] }}</span>
      </button>
    </nav>
    <p class="hint">角标只计入待审批和发送待核对。查看记录不会发送消息。</p>
    <p v-if="matterError" role="alert" class="text-red-600" data-testid="inbox-matter-error">{{ matterError }}</p>
    <p v-else-if="matterNotice" role="status" class="hint" data-testid="inbox-matter-notice">{{ matterNotice }}</p>
    <p v-if="error" role="alert" class="text-red-600">{{ error }}</p>
    <p v-else-if="loading" role="status">读取中…</p>
    <p v-else-if="!items.length">暂无{{ labels[status] }}记录</p>
    <ol v-else>
      <li v-for="item in items" :key="item.id || item.session_id">
        <div class="min-w-0 break-words"><strong>{{ item.target_name }}</strong>
          <p class="hint">{{ status === 'paused' ? item.reason.detail : new Date(item.created_at * 1000).toLocaleString('zh-CN') }}</p>
        </div>
        <div class="item-actions">
          <button
            type="button"
            class="shrink-0"
            :disabled="loading || savingMatterKey === itemKey(item)"
            data-testid="inbox-save-matter-btn"
            @click="openSaveMatter(item)"
          >
            {{ savingMatterKey === itemKey(item) ? '定位原消息…' : '存为事项' }}
          </button>
          <button type="button" class="shrink-0" @click="select(item)">{{ actions[status] }}</button>
        </div>
      </li>
    </ol>
    <footer class="flex flex-wrap items-center gap-2">
      <button type="button" :disabled="loading" @click="load(status, page)">刷新</button>
      <span class="ml-auto">第 {{ page }} 页</span>
      <button type="button" :disabled="loading || page === 1" @click="load(status, page - 1)">上一页</button>
      <button type="button" :disabled="loading || !counts || page * 5 >= counts[status]" @click="load(status, page + 1)">下一页</button>
    </footer>
    <MatterSaveDialog
      v-if="matterDraft"
      :account="matterDraft.account"
      :source="matterDraft.source"
      :title="matterDraft.title"
      :context-note="matterDraft.contextNote"
      @close="closeMatterDialog"
      @saved="onMatterSaved"
      @locked="clear"
    />
  </dialog>
</template>

<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { Inbox, X } from '@lucide/vue'
import { useApi as importedUseApi } from '~/composables/useApi'
import { useAiApi } from '~/composables/useAiApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { useVisibilityPolling } from '~/composables/useVisibilityPolling'
import { usePrivacyStore } from '~/stores/privacy'
import MatterSaveDialog from './MatterSaveDialog.vue'
import { isAbortError } from '~/utils/abort'

const VALID_ANCHOR_RE = /^[^:]+:[^:]+:[1-9][0-9]*$/
const isValidAnchor = value => typeof value === 'string' && VALID_ANCHOR_RE.test(value.trim())
const isLockedError = cause => Number(cause?.status || cause?.statusCode || cause?.response?.status || 0) === 423

const props = defineProps({ account: { type: String, required: true } })
const emit = defineEmits(['select'])
const api = useAiApi()
const getChatApi = () => (typeof globalThis.useApi === 'function' ? globalThis.useApi() : importedUseApi())
const suspended = useDesktopSuspended()
const settings = useSettingsDialog()
const { privacyMode } = storeToRefs(usePrivacyStore())
const labels = { awaiting_approval: '待审批', needs_review: '发送待核对', paused: '暂停会话' }
const actions = { awaiting_approval: '查看草稿', needs_review: '核对回执', paused: '会话设置' }
const panel = ref(null), counts = ref(null), items = ref([]), page = ref(1), status = ref('awaiting_approval')
const error = ref(''), loading = ref(false), active = ref(true)
const matterDraft = ref(null), savingMatterKey = ref(''), matterError = ref(''), matterNotice = ref('')
const total = computed(() => counts.value && counts.value.awaiting_approval + counts.value.needs_review)
let request, requestKind, matterLookup = null, matterLookupSeq = 0
const polling = useVisibilityPolling(() => {
  if (active.value && !suspended.value && !privacyMode.value && props.account && !panel.value?.open && !loading.value && !error.value) {
    void load()
  }
}, 10000)

const itemKey = item => `${status.value}:${item?.id || item?.session_id || ''}`

function clearMatterState() {
  matterLookupSeq += 1
  matterLookup?.abort()
  matterLookup = null
  matterDraft.value = null
  savingMatterKey.value = ''
  matterError.value = ''
  matterNotice.value = ''
}

function closeMatterDialog() {
  matterDraft.value = null
}

function onDialogCancel(event) {
  if (matterDraft.value) {
    event.preventDefault()
    closeMatterDialog()
  }
}

function onMatterSaved(saved) {
  matterDraft.value = null
  matterError.value = ''
  matterNotice.value = saved?.title ? `已保存事项：${saved.title}` : '已保存事项。'
}

function buildMatterTitle(item, kind) {
  const name = String(item?.target_name || item?.session_id || '').trim()
  if (kind === 'awaiting_approval') return `待审批回复 · ${name}`.slice(0, 200)
  if (kind === 'needs_review') return `核对发送回执 · ${name}`.slice(0, 200)
  const reason = String(item?.reason?.detail || '').trim()
  return `跟进暂停会话 · ${name}${reason ? `：${reason}` : ''}`.slice(0, 200)
}

async function openSaveMatter(item) {
  if (!active.value || suspended.value || privacyMode.value || !props.account || !item?.session_id) return
  const account = props.account
  const kind = status.value
  const username = String(item.session_id).trim()
  const key = itemKey(item)
  const title = buildMatterTitle(item, kind)
  const contextNote = `来源：自动回复收件箱（${labels[kind]}）· ${item.target_name}`
  matterLookupSeq += 1
  const token = matterLookupSeq
  matterLookup?.abort()
  matterLookup = null
  matterError.value = ''
  matterNotice.value = ''

  const directAnchor = item.source && typeof item.source === 'object' && item.source.username === username && isValidAnchor(item.source.anchor)
    ? item.source.anchor.trim()
    : (isValidAnchor(item.source_anchor) ? item.source_anchor.trim() : '')
  if (directAnchor) {
    matterDraft.value = { account, source: { username, anchor: directAnchor }, title, contextNote }
    return
  }

  const controller = matterLookup = new AbortController()
  savingMatterKey.value = key
  try {
    const resp = await getChatApi().listChatMessages({
      account, username, limit: 5, order: 'desc', signal: controller.signal,
    })
    if (token !== matterLookupSeq || controller.signal.aborted || !active.value || suspended.value || privacyMode.value ||
      props.account !== account || !panel.value?.open) {
      return
    }
    if ((resp?.account && resp.account !== account) || (resp?.username && resp.username !== username)) {
      throw new Error('原会话消息响应与当前账号或会话不匹配，请重试。')
    }
    const match = (Array.isArray(resp?.messages) ? resp.messages : []).find(msg => isValidAnchor(msg?.id))
    if (!match) {
      matterError.value = '该会话暂无可绑定的聊天原消息，无法存为事项。'
      return
    }
    matterDraft.value = { account, source: { username, anchor: match.id.trim() }, title, contextNote }
  } catch (cause) {
    if (token !== matterLookupSeq || isAbortError(cause, controller)) return
    if (isLockedError(cause)) {
      clear()
      return
    }
    matterError.value = (typeof cause?.data?.detail === 'string' && cause.data.detail.trim()) || cause?.message || '读取原会话消息失败，请稍后重试。'
  } finally {
    if (matterLookup === controller) matterLookup = null
    if (token === matterLookupSeq && savingMatterKey.value === key) savingMatterKey.value = ''
  }
}

async function load(kind, number) {
  request?.abort()
  requestKind = kind
  request = new AbortController()
  const { signal } = request
  const account = props.account
  loading.value = true
  error.value = ''
  items.value = []
  if (kind) {
    clearMatterState()
    status.value = kind
    page.value = number
  }
  try {
    const result = await api.request('/auto-reply/inbox', {
      query: { account, ...(kind && { status: kind, page: number }) }, signal, retry: 0,
    })
    if (signal.aborted) return
    if (result?.account !== account || Object.keys(labels).some(k => !Number.isSafeInteger(result.counts?.[k]) || result.counts[k] < 0)
      || (kind && (result.status !== kind || result.page !== number || result.page_size !== 5 || !Array.isArray(result.items)
        || result.items.some(item => !item.session_id || !item.target_name || (kind === 'paused' ? !item.reason?.detail : !item.id)
          || (kind === 'awaiting_approval' && !/^[a-f0-9]{64}$/.test(item.draft_digest)))))) {
      throw new Error('收件箱记录与账号或筛选不匹配，请刷新。')
    }
    counts.value = result.counts
    if (kind) items.value = result.items
  } catch (cause) {
    if (!signal.aborted) {
      if (isLockedError(cause)) {
        clear()
        return
      }
      counts.value = null
      error.value = cause.message
    }
  } finally { if (!signal.aborted) loading.value = false }
}
function open() {
  if (!active.value || suspended.value || privacyMode.value || !props.account) return
  panel.value.showModal()
  load(counts.value && !counts.value.awaiting_approval && counts.value.needs_review ? 'needs_review' : 'awaiting_approval', 1)
}
function select(item) {
  const target = { account: props.account, reply_stage: status.value === 'awaiting_approval' ? 'approval' : status.value,
    inbox: true, session_id: item.session_id, reply_id: item.id, draft_digest: item.draft_digest }
  clearMatterState()
  panel.value.close()
  emit('select', target)
}
function closed() {
  clearMatterState()
  request?.abort()
  items.value = []
  loading.value = false
}
function clear() {
  polling.stop()
  clearMatterState()
  panel.value?.close()
  closed()
  counts.value = null
  error.value = ''
}
watch([() => props.account, active, suspended, privacyMode], () => {
  clear()
  if (!active.value || suspended.value || privacyMode.value || !props.account) return
  load()
  polling.start()
}, { immediate: true, flush: 'sync' })
watch(settings.open, (isOpen, wasOpen) => {
  if (wasOpen && !isOpen && active.value && !suspended.value && !privacyMode.value && props.account && !panel.value?.open) {
    load()
  }
})
onDeactivated(() => { active.value = false })
onActivated(() => { active.value = true })
onBeforeUnmount(clear)
</script>

<style scoped>
.inbox-trigger { display: flex; align-items: center; gap: 4px; font-size: 12px; color: var(--session-list-name); padding: 4px; }
.badge { padding: 0 5px; font-size: 11px; border-radius: 12px; background: #bb372c; color: white; }
dialog { width: min(480px, 92vw); max-height: 85vh; padding: 20px; margin: auto; background: var(--app-surface-bg); color: var(--app-text-primary); border-radius: 16px; font-size: 14px; }
dialog[open] { display: grid; gap: 14px; }
dialog::backdrop { background: #0005; }
li { display: flex; align-items: center; justify-content: space-between; gap: 12px; border-top: 1px solid var(--app-border); padding: 10px 0; }
.item-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; flex-shrink: 0; }
dialog button { border-radius: 7px; padding: 5px 9px; font-size: 13px; }
button:enabled:hover, [aria-pressed=true], li button { background: rgba(7,193,96,.1); color: var(--app-accent); }
.hint { font-size: 12px; opacity: .75; }
button:disabled { opacity: .45; }
</style>
