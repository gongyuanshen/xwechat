<template>
  <Teleport to="body">
    <div
      v-if="open && !isBlocked"
      class="global-search-backdrop glass-modal-backdrop fixed inset-0 z-[270] flex items-start justify-center pt-[9vh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="全局跨源搜索"
      data-testid="global-search-dialog"
      @pointerdown="onBackdropPointerDown"
      @pointerup="onBackdropPointerUp"
      @pointercancel="backdropPressed = false"
      @click="onBackdropClick"
    >
      <div
        class="global-search-panel glass-modal-panel w-full max-w-[760px] overflow-hidden rounded-[22px]"
        @keydown="onDialogKeydown"
      >
        <form class="global-search-header flex items-center gap-2.5 border-b px-4 py-3" @submit.prevent="onFormSubmit">
          <div class="frosted-track flex min-w-0 flex-1 items-center gap-2 rounded-full px-3 py-1.5">
            <svg class="h-4 w-4 shrink-0 opacity-65" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-4.35-4.35M10.5 18a7.5 7.5 0 1 1 0-15 7.5 7.5 0 0 1 0 15Z" />
            </svg>
            <input
              ref="inputRef"
              v-model="query"
              type="search"
              autocomplete="off"
              class="global-search-input min-w-0 flex-1 bg-transparent text-sm outline-none"
              :disabled="!activeAccount && !applicationAccounts.loading"
              placeholder="跨源搜索聊天、文件、图片文字、本地资料、事项、收藏、朋友圈、语音、公众号…"
              aria-label="全局跨源搜索关键词"
              aria-autocomplete="list"
              :aria-activedescendant="activeOptionId"
              data-testid="global-search-input"
              @keydown="onInputKeydown"
            >
          </div>
          <span v-if="activeAccount" class="global-search-account rounded-full border px-2.5 py-0.5 text-[11px] truncate max-w-[140px]" :title="activeAccount" data-testid="global-search-account">
            {{ activeAccount }}
          </span>
          <button
            type="submit"
            class="global-search-submit key-glass key-glass-btn rounded-full px-3 py-1 text-xs font-medium disabled:cursor-not-allowed disabled:opacity-50"
            :disabled="isSearching || !activeAccount || !query.trim()"
            data-testid="global-search-submit"
          >
            <span>{{ isSearching ? '搜索中…' : '搜索' }}</span>
          </button>
          <kbd class="global-search-kbd rounded-md border px-1.5 py-0.5 text-[10px] font-mono">Esc</kbd>
        </form>

        <div
          class="global-search-tabs flex items-center gap-1 overflow-x-auto border-b px-3 py-2"
          role="tablist"
          aria-label="搜索来源筛选"
          data-testid="global-search-tabs"
        >
          <button
            v-for="tab in SOURCE_TABS"
            :key="tab.id"
            type="button"
            role="tab"
            :aria-selected="activeTab === tab.id"
            :data-source-tab="tab.id"
            class="global-search-tab shrink-0 rounded-full px-2.5 py-1 text-xs transition-colors"
            :class="{ 'global-search-tab--active key-glass key-glass-accent': activeTab === tab.id }"
            @click="selectTab(tab.id)"
            @keydown="onTabKeydown($event, tab.id)"
          >
            <span>{{ tab.label }}</span>
            <span v-if="tabCount(tab.id) > 0" class="global-search-tab-count ml-1 tabular-nums">{{ tabCount(tab.id) }}{{ tabHasMore(tab.id) ? '+' : '' }}</span>
          </button>
        </div>

        <div v-if="formError || actionError" class="global-search-alert border-b px-4 py-2 text-xs" role="alert" data-testid="global-search-error">
          {{ formError || actionError }}
        </div>

        <div v-if="activeTabErrors.length" class="global-search-alert border-b px-4 py-2 text-xs" role="alert" data-testid="global-search-source-errors">
          <div v-for="err in activeTabErrors" :key="err.sourceId" class="flex items-center justify-between gap-2">
            <span>{{ err.label }}：{{ err.message }}</span>
            <button type="button" class="underline shrink-0" @click="retrySource(err.sourceId)">重试</button>
          </div>
        </div>

        <div
          ref="listRef"
          class="global-search-list max-h-[420px] overflow-y-auto py-1.5"
          role="listbox"
          aria-label="跨源搜索结果"
          data-testid="global-search-list"
          data-search-scroll
        >
          <div v-if="applicationAccounts.loading && !activeAccount" class="global-search-placeholder px-4 py-8 text-center text-xs" role="status">
            正在加载账号…
          </div>
          <div v-else-if="!activeAccount" class="global-search-placeholder px-4 py-8 text-center text-xs" role="status" data-testid="global-search-no-account">
            暂无可用资料账号，请先导入微信数据或恢复应用备份。
          </div>
          <div v-else-if="!hasSubmitted && !query.trim()" class="global-search-placeholder px-4 py-8 text-center text-xs" data-testid="global-search-idle">
            输入关键词即可跨源检索本地内容（空格分隔最多 8 个词）。仅检索已有本地内容，不自动提取或调用模型。
          </div>
          <div v-else-if="isSearching && visibleEntries.length === 0" class="global-search-placeholder px-4 py-8 text-center text-xs" role="status" data-testid="global-search-loading">
            正在检索本地来源…
          </div>
          <div v-else-if="activeTabNotice && visibleEntries.length === 0" class="global-search-placeholder px-4 py-8 text-center text-xs" role="status" data-testid="global-search-status">
            {{ activeTabNotice }}
          </div>
          <div v-else-if="hasSubmitted && visibleEntries.length === 0 && !activeTabErrors.length" class="global-search-placeholder px-4 py-8 text-center text-xs" data-testid="global-search-empty">
            当前筛选来源下没有匹配结果。
          </div>

          <div
            v-for="(entry, idx) in visibleEntries"
            :id="`global-search-opt-${idx}`"
            :key="entry.key"
            role="option"
            :aria-selected="idx === activeIndex"
            :data-search-key="entry.key"
            :data-source="entry.source.id"
            data-testid="global-search-option"
            class="global-search-item relative mx-2 flex cursor-pointer items-start justify-between gap-3 rounded-[14px] px-3 py-2.5 transition-colors"
            :class="{ 'global-search-item--active key-glass key-glass-accent': idx === activeIndex }"
            @mouseenter="activeIndex = idx"
            @click="openEntry(entry, $event.currentTarget)"
          >
            <span
              v-if="idx === activeIndex"
              class="global-search-active-bar"
              aria-hidden="true"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 flex-wrap">
                <span class="global-search-source-badge rounded-full px-2 py-0.5 text-[10px] font-medium shrink-0">
                  {{ entry.source.label }}
                </span>
                <span class="truncate text-sm font-medium">{{ entry.item.title || entry.item.username || '未命名条目' }}</span>
                <span v-if="entry.item.is_revoked" class="global-search-revoked rounded-full px-1.5 py-0.5 text-[10px]">已撤回</span>
              </div>
              <p class="global-search-meta mt-0.5 truncate text-[11px]">
                {{ formatMeta(entry.source, entry.item) }}
              </p>
              <p v-if="formatSnippet(entry.item)" class="global-search-snippet mt-1 line-clamp-2 text-xs whitespace-pre-line">
                {{ formatSnippet(entry.item) }}
              </p>
              <p v-if="formatProvenance(entry.source, entry.item)" class="global-search-provenance mt-0.5 text-[11px]">
                {{ formatProvenance(entry.source, entry.item) }}
              </p>
            </div>
            <span class="global-search-action shrink-0 self-center rounded-full border px-2.5 py-1 text-[11px] font-medium">
              {{ entry.source.action }}
            </span>
          </div>
        </div>

        <div class="global-search-footer flex items-center justify-between gap-2 border-t px-4 py-2 text-[11px]">
          <span>↑ / ↓ 选择 · Enter 跳转 · Tab 切换来源 · Esc 关闭</span>
          <div class="flex items-center gap-3">
            <span class="tabular-nums" data-testid="global-search-count">{{ visibleEntries.length }} 条结果</span>
            <button type="button" class="global-search-full-link underline" data-testid="global-search-open-full" @click="openFullSearchPage">
              完整搜索页
            </button>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, unref, watch } from 'vue'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import { useUnifiedSearchApi } from '~/composables/useUnifiedSearchApi'
import { useMattersApi } from '~/composables/useMattersApi'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { stepQuickSwitcherIndex } from '~/utils/quickSwitcher'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal, TOP_PRIORITY_MODAL_SELECTOR } from '~/utils/modal'

const SOURCE_TABS = [
  { id: 'all', label: '全部' },
  { id: 'chat', label: '聊天记录', api: 'unified', path: '/chat', action: '打开原消息' },
  { id: 'documents', label: '文件', api: 'unified', path: '/chat', action: '打开原消息' },
  { id: 'ocr', label: '图片文字', api: 'unified', path: '/chat', action: '打开原消息' },
  { id: 'notes', label: '本地资料', api: 'unified', path: '/library', action: '打开资料' },
  { id: 'matters', label: '事项', api: 'matters', path: '/matters', action: '打开事项' },
  { id: 'contacts', label: '联系人', api: 'unified', path: '/contacts', action: '打开联系人' },
  { id: 'favorites', label: '微信收藏', api: 'unified', path: '/favorites', action: '打开收藏' },
  { id: 'sns', label: '朋友圈', api: 'unified', path: '/sns', action: '打开动态' },
  { id: 'voice', label: '语音转写', api: 'unified', path: '/chat', action: '打开原消息', optional: true },
  { id: 'biz', label: '公众号', api: 'unified', path: '/biz', action: '打开公众号', optional: true },
]

const QUERYABLE_SOURCES = SOURCE_TABS.filter(tab => tab.id !== 'all')
const SOURCE_MAP = Object.fromEntries(QUERYABLE_SOURCES.map(tab => [tab.id, tab]))

const NOTE_KIND_LABELS = {
  message: '聊天原文',
  report: 'AI 报告',
  attachment: '附件副本',
  extracted_text: '识别/提取文字',
  favorite: '微信收藏',
  biz: '公众号/服务号',
}

const MATTER_STATUS_LABELS = {
  todo: '待办',
  in_progress: '进行中',
  done: '已完成',
}

const BIZ_KIND_LABELS = {
  article: '公众号文章',
  service_card: '服务号卡片',
  pay_record: '微信支付通知',
}

const FIELD_LABELS = {
  filename: '文件名',
  username: '账号',
  nickname: '昵称',
  remark: '备注',
  alias: '微信号',
  region: '地区',
  source: '来源',
  attachments: '附件信息',
  contentDesc: '动态文字',
  title: '标题',
  summary: '摘要',
  content: '正文',
  notes: '备注',
  tags: '标签',
  url: '链接',
  quoteTitle: '引用标题',
  quoteContent: '引用正文',
  amount: '金额',
  extracted_text: '已提取文字',
  voice_transcript: '语音转写',
  biz_name: '公众号名称',
  merchant: '商户',
  body: '卡片正文',
}

const STATUS_LABELS = {
  unavailable: '此来源暂不可用，当前账号可能尚未导入对应数据库。',
  index_building: '索引正在准备，完成后可重新查询此来源。',
  index_error: '索引准备失败，请前往搜索页查看原因。',
  unsupported: '当前后端暂未启用此来源检索。',
}

const props = defineProps({
  open: { type: Boolean, default: false },
  focusToken: { type: Number, default: 0 },
  suspended: { type: Boolean, default: false },
  privacyMode: { type: Boolean, default: false },
})

const emit = defineEmits(['close'])

const applicationAccounts = useApplicationAccountsStore()
const chatAccounts = useChatAccountsStore()
const privacyStore = usePrivacyStore()
const unifiedSearchApi = useUnifiedSearchApi()
const mattersApi = useMattersApi()
const searchVisit = useSearchVisit()
const aiNavigationTarget = useState('ai-navigation-target', () => null)

const inputRef = ref(null)
const listRef = ref(null)
const query = ref('')
const activeTab = ref('all')
const activeIndex = ref(0)
const hasSubmitted = ref(false)
const lastSubmittedQuery = ref('')
const formError = ref('')
const actionError = ref('')
const groups = ref({})

const localLocked = ref(false)
const localBackendChanging = ref(false)
let removeLockListener = null
let removeBackendChangingListener = null
let backdropPressed = false
let debounceTimer = null
let searchGeneration = 0
let settledAccount = ''
const controllers = new Map()

const activeAccount = computed(() =>
  String(unref(applicationAccounts.selectedAccount) || unref(chatAccounts.selectedAccount) || '').trim(),
)
const activeRevision = computed(() => {
  const revisions = unref(applicationAccounts.revisions) || {}
  return revisions[activeAccount.value] || 0
})
const isSuspended = computed(() =>
  Boolean(props.suspended || localLocked.value || localBackendChanging.value || unref(searchVisit.suspended)),
)
const isPrivacyBlocked = computed(() =>
  Boolean(props.privacyMode || unref(privacyStore?.privacyMode)),
)
const isBlocked = computed(() => isSuspended.value || isPrivacyBlocked.value)

const extractStatus = cause => cause?.status ?? cause?.statusCode ?? cause?.response?.status
const extractMessage = cause => {
  const detail = cause?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (detail && typeof detail === 'object' && typeof detail.message === 'string' && detail.message.trim()) {
    return detail.message.trim()
  }
  return cause?.message || '搜索请求失败'
}

const isUnsupportedSource422 = cause => {
  if (extractStatus(cause) !== 422) return false
  const detail = cause?.data?.detail
  return Array.isArray(detail) && detail.some(err => Array.isArray(err?.loc) && err.loc.includes('source'))
}

const itemKey = (sourceId, item) => JSON.stringify([item?.source ?? sourceId, item?.username, item?.id])

const isSearching = computed(() =>
  Object.values(groups.value).some(group => group?.loading),
)

const visibleEntries = computed(() => {
  const list = []
  const tabSources = activeTab.value === 'all' ? QUERYABLE_SOURCES : [SOURCE_MAP[activeTab.value]].filter(Boolean)
  for (const source of tabSources) {
    const group = groups.value[source.id]
    if (!group || !Array.isArray(group.items) || !group.items.length) continue
    for (const item of group.items) {
      list.push({
        key: itemKey(source.id, item),
        source,
        group,
        item,
      })
    }
  }
  return list
})

const activeTabErrors = computed(() => {
  const tabSources = activeTab.value === 'all' ? QUERYABLE_SOURCES : [SOURCE_MAP[activeTab.value]].filter(Boolean)
  const list = []
  for (const source of tabSources) {
    const group = groups.value[source.id]
    if (group?.error) list.push({ sourceId: source.id, label: source.label, message: group.error })
  }
  return list
})

const activeTabNotice = computed(() => {
  if (activeTab.value === 'all') return ''
  const group = groups.value[activeTab.value]
  if (!group || group.loading || group.error) return ''
  const status = group.result?.status
  if (status && status !== 'ready') {
    return group.result?.coverage?.message || STATUS_LABELS[status] || '此来源暂不可用。'
  }
  return ''
})

const activeOptionId = computed(() => {
  if (activeIndex.value < 0 || activeIndex.value >= visibleEntries.value.length) return undefined
  return `global-search-opt-${activeIndex.value}`
})

const tabCount = tabId => {
  if (tabId === 'all') {
    return QUERYABLE_SOURCES.reduce((sum, src) => sum + (groups.value[src.id]?.items?.length || 0), 0)
  }
  return groups.value[tabId]?.items?.length || 0
}

const tabHasMore = tabId => {
  if (tabId === 'all') {
    return QUERYABLE_SOURCES.some(src => Boolean(groups.value[src.id]?.result?.has_more))
  }
  return Boolean(groups.value[tabId]?.result?.has_more)
}

const formatDate = value => {
  if (value == null || !Number.isFinite(Number(value))) return ''
  return new Date(Number(value) * 1000).toLocaleString()
}

const formatMeta = (source, item) => {
  const parts = []
  if (source.id === 'notes') {
    if (item.folder_name) parts.push(item.folder_name)
    if (item.item_kind) parts.push(NOTE_KIND_LABELS[item.item_kind] || item.item_kind)
  } else if (source.id === 'matters') {
    if (item.matter_status) parts.push(MATTER_STATUS_LABELS[item.matter_status] || item.matter_status)
    if (item.due_at != null) parts.push(`期限 ${formatDate(item.due_at)}`)
    if (item.sender_name) parts.push(item.sender_name)
  } else if (source.id === 'biz') {
    if (item.biz_name || item.conversation_name) parts.push(item.biz_name || item.conversation_name)
    if (item.item_kind) parts.push(BIZ_KIND_LABELS[item.item_kind] || item.item_kind)
  } else if (source.id === 'voice') {
    if (item.conversation_name || item.username) parts.push(item.conversation_name || item.username)
    if (item.sender && item.sender !== item.username) parts.push(item.sender_name || item.sender)
    if (item.duration_seconds != null) parts.push(`${item.duration_seconds}s`)
  } else if (source.id === 'contacts' || source.id === 'sns') {
    if (item.username) parts.push(item.username)
  } else if (item.anchor) {
    if (item.conversation_name || item.username) parts.push(item.conversation_name || item.username)
    if (item.sender && item.sender !== item.username) parts.push(item.sender_name || item.sender)
  }
  if (item.timestamp != null) parts.push(formatDate(item.timestamp))
  return parts.filter(Boolean).join(' · ')
}

const formatSnippet = item => {
  const raw = String(item?.snippet || item?.summary || '')
  if (!raw) return ''
  return raw
    .split('\n')
    .filter(line => line && line !== item.title && line !== item.username)
    .join('\n')
}

const formatProvenance = (source, item) => {
  const pieces = []
  if (Array.isArray(item.matched_fields) && item.matched_fields.length) {
    pieces.push('命中' + item.matched_fields.map(f => FIELD_LABELS[f] || f).join('、'))
  }
  if (source.id === 'ocr' || item.extraction?.extraction_method === 'local_ocr') {
    pieces.push('OCR 识别文字，请核对原图')
  }
  if (source.id === 'voice' && (item.transcript_model_label || item.transcript_source === 'local_asr')) {
    pieces.push(`本地转写${item.transcript_model_label ? `（${item.transcript_model_label}）` : ''}`)
  }
  return pieces.join(' · ')
}

const clearDebounce = () => {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer)
    debounceTimer = null
  }
}

const abortAllRequests = () => {
  for (const controller of controllers.values()) controller.abort()
  controllers.clear()
}

const resetState = ({ clearQuery = true } = {}) => {
  searchGeneration++
  clearDebounce()
  abortAllRequests()
  if (clearQuery) query.value = ''
  groups.value = {}
  hasSubmitted.value = false
  lastSubmittedQuery.value = ''
  formError.value = ''
  actionError.value = ''
  activeIndex.value = 0
}

const closeDialog = ({ restoreFocus = true } = {}) => {
  resetState({ clearQuery: true })
  emit('close', { restoreFocus })
}

const handleLockIntercept = () => {
  resetState({ clearQuery: true })
  emit('close', { restoreFocus: false })
}

const scrollActiveIntoView = () => {
  nextTick(() => {
    const container = listRef.value
    if (!container || activeIndex.value < 0) return
    const itemEl = container.querySelector(`#global-search-opt-${activeIndex.value}`)
    itemEl?.scrollIntoView?.({ block: 'nearest' })
  })
}

const selectTab = tabId => {
  activeTab.value = tabId
  activeIndex.value = 0
  scrollActiveIntoView()
}

const stepTab = delta => {
  const idx = SOURCE_TABS.findIndex(tab => tab.id === activeTab.value)
  const nextIdx = (idx + delta + SOURCE_TABS.length) % SOURCE_TABS.length
  selectTab(SOURCE_TABS[nextIdx].id)
}

const onTabKeydown = (event, tabId) => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const idx = SOURCE_TABS.findIndex(tab => tab.id === tabId)
  const nextIdx = event.key === 'Home'
    ? 0
    : event.key === 'End'
      ? SOURCE_TABS.length - 1
      : (idx + (event.key === 'ArrowRight' ? 1 : -1) + SOURCE_TABS.length) % SOURCE_TABS.length
  selectTab(SOURCE_TABS[nextIdx].id)
}

const querySingleSource = async (source, account, text, token) => {
  controllers.get(source.id)?.abort()
  const controller = new AbortController()
  controllers.set(source.id, controller)
  const current = () => token === searchGeneration && controllers.get(source.id) === controller && !isBlocked.value
  const group = groups.value[source.id]
  group.loading = true
  group.error = ''

  try {
    if (source.api === 'matters') {
      const rows = await mattersApi.list(account, { signal: controller.signal })
      if (!current()) return
      const tokens = text.toLowerCase().split(/\s+/).filter(Boolean)
      const matched = []
      for (const matter of rows) {
        const titleText = String(matter.title || '')
        const sourceText = String(matter.source?.text || '')
        const senderText = String(matter.source?.sender || '')
        const combined = `${titleText}\n${sourceText}\n${senderText}`.toLowerCase()
        if (!tokens.every(tok => combined.includes(tok))) continue
        const matchedFields = []
        if (tokens.some(tok => titleText.toLowerCase().includes(tok))) matchedFields.push('title')
        if (tokens.some(tok => sourceText.toLowerCase().includes(tok))) matchedFields.push('content')
        matched.push({
          id: matter.id,
          source: 'matters',
          title: titleText,
          snippet: sourceText,
          matched_fields: matchedFields.length ? matchedFields : ['title'],
          timestamp: matter.updated_at ?? matter.created_at ?? matter.due_at ?? null,
          due_at: matter.due_at ?? null,
          matter_status: matter.status,
          sender_name: senderText,
          username: matter.source?.username || '',
        })
      }
      group.result = {
        account,
        query: text,
        source: 'matters',
        status: 'ready',
        items: matched.slice(0, 10),
        has_more: matched.length > 10,
        next_offset: Math.min(matched.length, 10),
        coverage: { available: rows.length, searched: rows.length, message: '搜索当前账号已保存事项的标题与关联原文。' },
      }
      group.items = group.result.items
      return
    }

    const params = { q: text, source: source.id, offset: 0, limit: 8 }
    if (source.id === 'ocr') params.images_only = true
    const result = await unifiedSearchApi.search(account, params, controller.signal)
    if (!current()) return
    if (result?.account !== account || result?.source !== source.id) {
      throw new Error('搜索结果与当前账号或来源不匹配')
    }
    group.result = result
    group.items = result.status === 'ready' && Array.isArray(result.items) ? result.items : []
  } catch (cause) {
    if (!current() || controller.signal.aborted) return
    if (extractStatus(cause) === 423) {
      handleLockIntercept()
      return
    }
    if (source.optional && isUnsupportedSource422(cause)) {
      group.result = {
        account,
        query: text,
        source: source.id,
        status: 'unsupported',
        items: [],
        has_more: false,
        next_offset: 0,
        coverage: { available: null, searched: null, message: STATUS_LABELS.unsupported },
      }
      group.items = []
      return
    }
    group.error = extractMessage(cause)
  } finally {
    if (current()) {
      group.loading = false
      if (activeIndex.value >= visibleEntries.value.length) {
        activeIndex.value = visibleEntries.value.length ? 0 : -1
      } else if (activeIndex.value < 0 && visibleEntries.value.length) {
        activeIndex.value = 0
      }
    }
  }
}

const executeSearch = async () => {
  clearDebounce()
  formError.value = ''
  actionError.value = ''
  if (isBlocked.value) {
    handleLockIntercept()
    return
  }
  const text = query.value.trim()
  if (!text) {
    resetState({ clearQuery: false })
    return
  }
  if (text.split(/\s+/).length > 8) {
    formError.value = '每次最多搜索 8 个词，请减少空格分隔的关键词。'
    return
  }
  const account = activeAccount.value
  if (!account) {
    formError.value = '暂无可用资料账号。'
    return
  }
  settledAccount = account
  const token = ++searchGeneration
  abortAllRequests()
  const nextGroups = {}
  for (const source of QUERYABLE_SOURCES) {
    nextGroups[source.id] = { items: [], result: null, loading: false, error: '', expanded: false, coverageOpen: false, failedOffset: 0, actionError: '' }
  }
  groups.value = nextGroups
  hasSubmitted.value = true
  lastSubmittedQuery.value = text
  activeIndex.value = 0
  await Promise.all(QUERYABLE_SOURCES.map(source => querySingleSource(source, account, text, token)))
}

const retrySource = sourceId => {
  const source = SOURCE_MAP[sourceId]
  const account = activeAccount.value
  const text = lastSubmittedQuery.value || query.value.trim()
  if (!source || !account || !text || isBlocked.value) return
  void querySingleSource(source, account, text, searchGeneration)
}

const buildVisitSnapshot = (openedSourceId = '', openedItem = null) => {
  const unifiedSources = QUERYABLE_SOURCES
    .filter(src => src.api === 'unified' && groups.value[src.id]?.result && groups.value[src.id].result.status !== 'unsupported')
    .map(src => src.id)
  const openedKey = openedSourceId && openedItem ? itemKey(openedSourceId, openedItem) : ''
  const snapshotGroups = {}
  for (const id of unifiedSources) {
    const group = groups.value[id]
    const items = Array.isArray(group.items) ? [...group.items] : []
    const itemIndex = id === openedSourceId && openedKey
      ? items.findIndex(candidate => itemKey(id, candidate) === openedKey)
      : -1
    snapshotGroups[id] = {
      ...group,
      items,
      expanded: Boolean(group.expanded || itemIndex >= 3),
    }
  }
  return {
    sources: unifiedSources,
    filtersOpen: false,
    groups: snapshotGroups,
    query: { account: activeAccount.value, q: lastSubmittedQuery.value },
  }
}

const openEntry = async (entry, rowEl = null) => {
  if (!entry || isBlocked.value) return
  actionError.value = ''
  const token = searchGeneration
  const { source, group, item } = entry
  const account = group?.result?.account || activeAccount.value
  const snapshotGeneration = group?.result?.snapshotGeneration

  let target
  if (source.path === '/chat') {
    if (!item.username || !item.anchor) {
      actionError.value = '该条目缺少精确消息锚点，无法跳转定位。'
      return
    }
    target = {
      kind: 'source',
      origin: 'search',
      account,
      username: item.username,
      anchor: item.anchor,
      snapshotGeneration,
    }
  } else if (source.path === '/library') {
    const itemId = item.library_item_id || item.id
    if (!itemId) {
      actionError.value = '该资料条目缺少唯一标识，无法跳转打开。'
      return
    }
    target = { account, item_id: itemId }
  } else if (source.path === '/matters') {
    if (!item.id) {
      actionError.value = '该事项缺少唯一标识，无法跳转打开。'
      return
    }
    target = { account, matter_id: item.id }
  } else if (source.path === '/biz') {
    if (!item.username || !item.id) {
      actionError.value = '该公众号条目缺少精确标识，无法跳转定位。'
      return
    }
    target = {
      account,
      id: item.id,
      username: item.username,
      localId: item.local_id ?? item.localId,
      articleIndex: item.article_index ?? item.articleIndex ?? 0,
      anchor: item.anchor || item.id,
      snapshotGeneration,
    }
  } else {
    if (!item.id) {
      actionError.value = '该条目缺少精确标识，无法跳转定位。'
      return
    }
    target = {
      account,
      id: item.id,
      username: item.username,
      localId: item.localId,
      serverId: item.serverId,
      snapshotGeneration,
    }
  }

  let assignedMatterTarget = null
  try {
    if (source.path === '/matters') {
      // /search has no 'matters' source, so do not mount a broken SearchReturnBar targeting /search.
      searchVisit.clear()
      if (unref(applicationAccounts.selectedAccount) !== account && typeof applicationAccounts.setSelectedAccount === 'function') {
        applicationAccounts.setSelectedAccount(account)
      }
      aiNavigationTarget.value = target
      assignedMatterTarget = aiNavigationTarget.value
      const result = await navigateTo('/matters')
      if (result === false || (isNavigationFailure(result) && !isNavigationFailure(result, NavigationFailureType.duplicated))) {
        throw new Error('未能打开事项，请重新点击。')
      }
      if (token === searchGeneration) {
        closeDialog({ restoreFocus: false })
      }
      return
    }
    await searchVisit.open({
      props: {
        account,
        revision: activeRevision.value,
        q: lastSubmittedQuery.value,
        start: '',
        end: '',
        embedded: false,
      },
      view: 'all',
      data: buildVisitSnapshot(source.id, item),
      row: rowEl,
      path: source.path,
      target,
    })
    if (token === searchGeneration) {
      closeDialog({ restoreFocus: false })
    }
  } catch (cause) {
    if (assignedMatterTarget && aiNavigationTarget.value === assignedMatterTarget) {
      aiNavigationTarget.value = null
    }
    if (token === searchGeneration) {
      actionError.value = extractMessage(cause)
    }
  }
}

const openFullSearchPage = async () => {
  if (isBlocked.value) return
  try {
    const result = await navigateTo('/search')
    if (result === false || (isNavigationFailure(result) && !isNavigationFailure(result, NavigationFailureType.duplicated))) {
      throw new Error('未能打开完整搜索页，请重试。')
    }
    closeDialog({ restoreFocus: false })
  } catch (cause) {
    actionError.value = extractMessage(cause)
  }
}

const onFormSubmit = () => {
  const trimmed = query.value.trim()
  if (!trimmed) return
  if (!hasSubmitted.value || trimmed !== lastSubmittedQuery.value) {
    void executeSearch()
    return
  }
  if (visibleEntries.value.length > 0) {
    const idx = activeIndex.value >= 0 && activeIndex.value < visibleEntries.value.length ? activeIndex.value : 0
    const targetEntry = visibleEntries.value[idx]
    const rowEl = listRef.value?.querySelector(`#global-search-opt-${idx}`) || null
    void openEntry(targetEntry, rowEl)
  }
}

const onInputKeydown = event => {
  if (isImeComposing(event)) {
    event.stopPropagation()
    return
  }
  const key = String(event.key || '')
  const total = visibleEntries.value.length
  if (key === 'Escape') {
    if (event.defaultPrevented || hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
    event.preventDefault()
    event.stopPropagation()
    closeDialog({ restoreFocus: true })
    return
  }
  if (key === 'Tab') {
    event.preventDefault()
    stepTab(event.shiftKey ? -1 : 1)
    return
  }
  if (key === 'ArrowDown') {
    event.preventDefault()
    if (total > 0) {
      activeIndex.value = stepQuickSwitcherIndex(activeIndex.value, total, 1)
      scrollActiveIntoView()
    }
    return
  }
  if (key === 'ArrowUp') {
    event.preventDefault()
    if (total > 0) {
      activeIndex.value = stepQuickSwitcherIndex(activeIndex.value, total, -1)
      scrollActiveIntoView()
    }
    return
  }
  if (key === 'Enter') {
    event.preventDefault()
    onFormSubmit()
  }
}

const onDialogKeydown = event => {
  if (isImeComposing(event)) return
  if (event.key === 'Escape') {
    if (event.defaultPrevented || hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
    event.preventDefault()
    event.stopPropagation()
    closeDialog({ restoreFocus: true })
  }
}

const onDocumentKeydown = event => {
  if (!props.open || isBlocked.value || event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
  if (hasBlockingModal(TOP_PRIORITY_MODAL_SELECTOR)) return
  event.preventDefault()
  event.stopPropagation()
  closeDialog({ restoreFocus: true })
}

const onBackdropPointerDown = event => {
  backdropPressed = event.button === 0 && event.isPrimary !== false && event.target === event.currentTarget
}
const onBackdropPointerUp = event => {
  backdropPressed = backdropPressed && event.target === event.currentTarget
}
const onBackdropClick = event => {
  const shouldClose = backdropPressed && event.target === event.currentTarget
  backdropPressed = false
  if (shouldClose) closeDialog({ restoreFocus: true })
}

watch(query, next => {
  clearDebounce()
  formError.value = ''
  actionError.value = ''
  const trimmed = String(next || '').trim()
  if (!trimmed) {
    resetState({ clearQuery: false })
    return
  }
  if (isBlocked.value || !activeAccount.value) return
  debounceTimer = setTimeout(() => {
    debounceTimer = null
    if (query.value.trim() === trimmed && !isBlocked.value) {
      void executeSearch()
    }
  }, 180)
})

watch(isBlocked, blocked => {
  if (blocked) handleLockIntercept()
}, { flush: 'sync', immediate: true })

watch(activeAccount, (next, prev) => {
  if (!settledAccount && next) {
    settledAccount = next
    return
  }
  if (settledAccount && next !== settledAccount) {
    settledAccount = next
    handleLockIntercept()
    return
  }
  if (prev && next !== prev) {
    handleLockIntercept()
  }
}, { flush: 'sync' })

watch(activeRevision, (next, prev) => {
  if (prev !== undefined && next !== prev && hasSubmitted.value) {
    handleLockIntercept()
  }
}, { flush: 'sync' })

watch(() => props.focusToken, () => {
  if (props.open && !isBlocked.value) {
    nextTick(() => inputRef.value?.focus())
  }
})

onMounted(() => {
  if (typeof document !== 'undefined') document.addEventListener('keydown', onDocumentKeydown)
  const desktop = typeof window !== 'undefined' ? window.wechatDesktop : null
  if (typeof desktop?.onAppLockChanged === 'function') {
    removeLockListener = desktop.onAppLockChanged(value => { localLocked.value = Boolean(value) })
  }
  if (typeof desktop?.onBackendChanging === 'function') {
    removeBackendChangingListener = desktop.onBackendChanging(value => { localBackendChanging.value = Boolean(value) })
  }
  if (isBlocked.value) {
    handleLockIntercept()
    return
  }
  settledAccount = activeAccount.value
  if (!applicationAccounts.loaded && !applicationAccounts.loading && typeof applicationAccounts.ensureLoaded === 'function') {
    void applicationAccounts.ensureLoaded()
  }
  nextTick(() => {
    inputRef.value?.focus()
  })
})

onBeforeUnmount(() => {
  if (typeof document !== 'undefined') document.removeEventListener('keydown', onDocumentKeydown)
  removeLockListener?.()
  removeBackendChangingListener?.()
  resetState({ clearQuery: true })
})
</script>

<style scoped>
.global-search-panel {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.global-search-header,
.global-search-tabs,
.global-search-footer {
  border-color: var(--hairline, var(--island-border, rgba(22, 70, 56, 0.09)));
}

.global-search-input {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.global-search-input::placeholder {
  color: var(--txt-3, var(--app-text-muted, #69837a));
}

.global-search-account,
.global-search-kbd,
.global-search-action {
  border-color: var(--bento-border, var(--island-border, rgba(255, 255, 255, 0.92)));
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.global-search-submit {
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.global-search-submit:hover:not(:disabled) {
  color: var(--accent, #0e8254);
}

.global-search-tab {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.global-search-tab:hover:not(.global-search-tab--active) {
  background: var(--bento-bg, rgba(255, 255, 255, 0.50));
  color: var(--txt-1, var(--app-text-primary, #132921));
}

.global-search-tab--active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.global-search-tab-count {
  font-size: 10px;
  opacity: 0.8;
}

.global-search-alert {
  border-color: var(--hairline, var(--island-border, rgba(22, 70, 56, 0.09)));
  background: rgba(220, 38, 38, 0.09);
  color: var(--danger-color, #b91c1c);
}

.global-search-placeholder,
.global-search-footer,
.global-search-meta,
.global-search-provenance {
  color: var(--txt-3, var(--app-text-muted, #69837a));
}

.global-search-snippet {
  color: var(--txt-2, var(--app-text-secondary, #466359));
}

.global-search-item {
  color: var(--txt-1, var(--app-text-primary, #132921));
  content-visibility: auto;
  contain-intrinsic-size: auto 62px;
}

.global-search-item:hover:not(.global-search-item--active) {
  background: var(--bento-bg, rgba(255, 255, 255, 0.45));
}

.global-search-active-bar {
  position: absolute;
  left: 4px;
  top: 10px;
  bottom: 10px;
  width: 3px;
  border-radius: 999px;
  background: var(--accent, #0e8254);
  z-index: 2;
}

.global-search-item--active .global-search-action {
  color: var(--accent, #0e8254);
}

.global-search-source-badge {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.global-search-revoked {
  background: rgba(220, 38, 38, 0.10);
  color: var(--danger-color, #b91c1c);
}

.global-search-full-link {
  color: var(--accent, #0e8254);
}

html[data-theme="dark"] .global-search-alert,
html[data-theme="dark"] .global-search-revoked {
  background: rgba(248, 113, 113, 0.16);
  color: #ffa59c;
}
</style>
