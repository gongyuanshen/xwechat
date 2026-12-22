import { monthSlots } from '~/utils/monthSlots'
import { snapshotSearchCriteria, searchBoundDate } from './savedSearchCriteria'
import { computed, nextTick, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { appAlert } from '~/composables/useAppDialog'
import { createAnchorContextCache } from '~/utils/anchorContextCache'
import { useAiApi } from '../useAiApi'
import {
  dateToUnixSeconds,
  formatMessageFullTime,
  highlightKeyword
} from '~/lib/chat/formatters'

const DEFAULT_CHAT_SOURCE = 'auto'

export const createEmptySearchContext = () => ({
  active: false,
  kind: 'search',
  label: '',
  username: '',
  anchorId: '',
  anchorIndex: -1,
  hasMoreBefore: false,
  hasMoreAfter: false,
  loadingBefore: false,
  loadingAfter: false,
  savedMessages: null,
  savedMeta: null
})

export const useChatSearch = ({
  api,
  heatColor,
  contacts,
  selectedAccount,
  selectedContact,
  privacyMode,
  allMessages,
  messagesMeta,
  messages,
  messageContainerRef,
  messageWindow,
  positioningMessage,
  messagePageSize,
  hasMoreMessages,
  isLoadingMessages,
  normalizeMessage,
  updateJumpToBottomState,
  scrollToMessageId,
  flashMessage,
  highlightMessageId,
  searchContext,
  senderFilter: externalSenderFilter,
  selectContact,
  loadMoreMessages,
  refreshSelectedMessages,
  blockStaleSnapshotPaging,
  invalidateSnapshotMessages,
  showJumpToBottom: externalShowJumpToBottom,
  hasPendingSnapshotUpdate,
  onApplyPendingSnapshotUpdate,
  onSnapshotChanged
}) => {
const senderFilter = externalSenderFilter ?? ref(null)
const senderFilterUsername = computed(() => String(senderFilter.value?.username || '').trim())
const senderFilterDisplayName = computed(() => {
  const username = senderFilterUsername.value
  if (!username) return ''
  return String(senderFilter.value?.displayName || username).trim() || username
})
const senderFilterAvatar = computed(() => {
  if (!senderFilterUsername.value) return ''
  return String(senderFilter.value?.avatar || '').trim()
})
const senderFilterActive = computed(() => !!senderFilterUsername.value)

const normalizeSenderFilterPayload = (payload) => {
  if (!payload) return null
  if (typeof payload === 'string') {
    const username = payload.trim()
    return username ? { username, displayName: username, avatar: '' } : null
  }
  if (typeof payload !== 'object') return null
  const username = String(payload.username || payload.memberId || '').trim()
  if (!username) return null
  const displayName = String(payload.displayName || username).trim() || username
  const avatar = String(payload.avatar || '').trim()
  return { username, displayName, avatar }
}

const setSenderFilter = (payload) => {
  const next = normalizeSenderFilterPayload(payload)
  senderFilter.value = next
  return next
}

const toggleSenderFilter = (payload) => {
  const next = normalizeSenderFilterPayload(payload)
  if (!next || next.username === senderFilterUsername.value) {
    senderFilter.value = null
    return null
  }
  senderFilter.value = next
  return next
}

const clearSenderFilter = () => {
  senderFilter.value = null
}

watch(
  [selectedAccount, () => selectedContact?.value?.username],
  ([nextAccount, nextContact], [prevAccount, prevContact]) => {
    if (nextAccount !== prevAccount || nextContact !== prevContact) {
      senderFilter.value = null
    }
  },
  { flush: 'sync' }
)

const isDesktopRenderer = () => {
if (!process.client || typeof window === 'undefined') return false
return !!window.wechatDesktop?.__brand
}

const logSearchPhase = (phase, payload = {}) => {
if (isDesktopRenderer()) {
  try {
    window.wechatDesktop?.logDebug?.('chat-search', phase, payload)
  } catch {}
}

console.info(`[chat-search] ${phase}`, payload)
}

const describeEventTarget = (target) => {
if (!target || typeof target !== 'object') return ''
const nodeName = String(target.nodeName || '').trim().toLowerCase()
let cls = ''
try {
  cls = typeof target.className === 'string'
    ? target.className
    : String(target.className?.baseVal || '')
} catch {
  cls = ''
}
cls = String(cls || '').trim().replace(/\s+/g, '.')
if (!nodeName) return cls.slice(0, 120)
if (!cls) return nodeName
return `${nodeName}.${cls}`.slice(0, 120)
}

const summarizeHitForLog = (hit, idx) => ({
index: Number(idx ?? -1),
renderType: String(hit?.renderType || '').trim(),
isSent: !!hit?.isSent
})

const buildRunSearchLogDetails = ({ source = 'unknown', reset = false } = {}) => {
const q = String(messageSearchQuery.value || '').trim()
return {
  source: String(source || 'unknown'),
  reset: !!reset,
  scope: String(messageSearchScope.value || 'conversation'),
  queryLength: q.length,
  hasSelectedContact: !!selectedContact.value?.username,
  hasSenderFilter: !!messageSearchSender.value,
  sessionType: String(messageSearchSessionType.value || '').trim(),
  rangeDays: String(messageSearchRangeDays.value || '').trim(),
  startDate: String(messageSearchStartDate.value || '').trim(),
  endDate: String(messageSearchEndDate.value || '').trim(),
  offset: Number(messageSearchOffset.value || 0),
  resultCount: Number(messageSearchResults.value?.length || 0)
}
}

const messageSearchOpen = ref(false)
const messageSearchQuery = ref('')
const messageSearchMode = ref('keyword')
const messageSearchRenderType = ref('text')
const messageSearchHasCriteria = computed(() => !!messageSearchQuery.value.trim() || !!messageSearchRenderType.value)
const messageSearchCoverage = ref('')
const messageSearchTicket = ref('')
const savedSearchFixedBounds = ref(null)
let messageSearchRequestBounds = null
let applyingSavedSearch = false
let applyingSavedSearchId = 0
const localSearchSettings = useSettingsDialog()
const localSearchApi = useAiApi()
const openLocalSearchSettings = () => localSearchSettings.openDialog('local-search')
const changeSearchMode = async mode => {
  if (mode === 'hybrid') {
    if (!messageSearchQuery.value.trim()) {
      messageSearchError.value = '智能搜索需要关键词；仅按类型筛选请使用关键词模式'
      return
    }
    try {
      const status = await localSearchApi.request('/local-search/status', { query: { account: selectedAccount.value } })
      if (!status.config?.enabled || !status.config?.active) {
        messageSearchCoverage.value = '请先启用本地检索并为所选聊天建立索引。'
        openLocalSearchSettings()
        return
      }
    } catch { messageSearchCoverage.value = '无法读取本地检索状态，请稍后重试'; return }
  }
  messageSearchMode.value = mode
  if (messageSearchHasCriteria.value) await runMessageSearch({ reset: true, source: 'retrieval-mode' })
}
const messageSearchScope = ref('global') // conversation | global
const messageSearchRangeDays = ref('') // empty means no time filter
const messageSearchSessionType = ref('') // empty means all (global only): group | single
const messageSearchSender = ref('') // 发送者筛选
const messageSearchSenderOptions = ref([])
const messageSearchSenderLoading = ref(false)
const messageSearchSenderError = ref('')
const messageSearchSenderOptionsKey = ref('')
const messageSearchSenderDropdownOpen = ref(false)
const messageSearchSenderDropdownRef = ref(null)
const messageSearchSenderDropdownInputRef = ref(null)
const messageSearchSenderDropdownQuery = ref('')
const messageSearchStartDate = ref('') // 自定义开始日期
const messageSearchEndDate = ref('') // 自定义结束日期
const messageSearchResults = ref([])
const messageSearchLoading = ref(false)
const messageSearchError = ref('')
const messageSearchBackendStatus = ref('')
const messageSearchIndexInfo = ref(null)
const messageSearchHasMore = ref(false)
const messageSearchOffset = ref(0)
let senderFacetRequestId = 0
let searchFilterVersion = 0
let savedSearchApplicationId = 0
let messageSearchReqId = 0
const minutesSearchProof = ref(null)
const minutesSearchSelection = computed(() => {
  if (!minutesSearchProof.value || !messageSearchOpen.value || messageSearchLoading.value ||
    messageSearchError.value || messageSearchBackendStatus.value !== 'success') return null
  const username = selectedContact.value?.username
  const hits = []
  const seen = new Set()
  for (const hit of messageSearchResults.value) {
    if (hit.username !== username || typeof hit.id !== 'string' || !hit.id || seen.has(hit.id)) continue
    hits.push({ username, id: hit.id })
    seen.add(hit.id)
    if (hits.length === 80) break
  }
  return hits.length ? { ...minutesSearchProof.value, hits } : null
})
watch([selectedAccount, () => selectedContact.value?.username, messageSearchScope, messageSearchQuery,
  messageSearchMode, messageSearchRenderType, messageSearchRangeDays, messageSearchSessionType, messageSearchSender,
  messageSearchStartDate, messageSearchEndDate], () => {
  ++searchFilterVersion
  ++senderFacetRequestId
  ++messageSearchReqId
  minutesSearchProof.value = null
  messageSearchLoading.value = false
  messageSearchHasMore.value = false
  messageSearchRequestBounds = null
  messageSearchSenderLoading.value = false
  messageSearchSenderOptionsKey.value = ''
}, { flush: 'sync' })
watch(selectedAccount, () => { ++savedSearchApplicationId; applyingSavedSearch = false }, { flush: 'sync' })
const messageSearchLimit = 50
const messageSearchTotal = ref(0)
const messageSearchSelectedIndex = ref(-1)
const messageSearchInputRef = ref(null)
let pendingMessageSearchFocus = false
const focusMessageSearchInput = () => {
  const inputEl = messageSearchInputRef.value
  if (!inputEl || !messageSearchOpen.value) return false
  pendingMessageSearchFocus = false
  try {
    inputEl.focus?.()
    inputEl.select?.()
  } catch {}
  return true
}
watch(messageSearchInputRef, (el) => {
  if (el && messageSearchOpen.value && pendingMessageSearchFocus) {
    focusMessageSearchInput()
  }
}, { flush: 'post' })
let messageSearchDebounceTimer = null
let messageSearchIndexPollTimer = null

// 搜索UI增强
const searchInputFocused = ref(false)
const showAdvancedFilters = ref(false)
const searchHistory = ref([])
const SEARCH_HISTORY_KEY = 'wechat_search_history'
const MAX_SEARCH_HISTORY = 10

// 加载搜索历史
const loadSearchHistory = () => {
if (!process.client) return
try {
  const saved = localStorage.getItem(SEARCH_HISTORY_KEY)
  if (saved) {
    searchHistory.value = JSON.parse(saved) || []
  }
} catch (e) {
  searchHistory.value = []
}
}

// 保存搜索历史
const saveSearchHistory = (query) => {
if (!process.client) return
if (!query || !query.trim()) return
const q = query.trim()
try {
  let history = [...searchHistory.value]
  // 移除重复项
  history = history.filter(item => item !== q)
  // 添加到开头
  history.unshift(q)
  // 限制数量
  if (history.length > MAX_SEARCH_HISTORY) {
    history = history.slice(0, MAX_SEARCH_HISTORY)
  }
  searchHistory.value = history
  localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(history))
} catch (e) {
  // ignore
}
}

// 清空搜索历史
const clearSearchHistory = () => {
if (!process.client) return
searchHistory.value = []
try {
  localStorage.removeItem(SEARCH_HISTORY_KEY)
} catch (e) {
  // ignore
}
}

// 应用搜索历史
const applySearchHistory = async (query) => {
messageSearchQuery.value = query
await runMessageSearch({ reset: true, source: 'history-apply' })
}

const messageSearchIndexExists = computed(() => !!messageSearchIndexInfo.value?.exists)
const messageSearchIndexReady = computed(() => !!messageSearchIndexInfo.value?.ready)
const messageSearchIndexBuildStatus = computed(() => String(messageSearchIndexInfo.value?.build?.status || ''))
const messageSearchIndexBuildIndexed = computed(() => Number(messageSearchIndexInfo.value?.build?.indexedMessages || 0))
const messageSearchIndexMetaCount = computed(() => {
const meta = messageSearchIndexInfo.value?.meta || {}
const v = meta.message_count ?? meta.messageCount ?? meta.message_count ?? 0
return Number(v || 0)
})

const messageSearchIndexProgressText = computed(() => {
if (messageSearchIndexBuildStatus.value !== 'building') return ''
const build = messageSearchIndexInfo.value?.build || {}
const n = Number(messageSearchIndexBuildIndexed.value || 0)
const completed = Number(build.completedConversations || 0)
const total = Number(build.totalConversations || 0)
const speed = Number(build.messagesPerSec || 0)
const parts = []
if (n > 0) parts.push(`已索引 ${n.toLocaleString()} 条`)
else parts.push('准备中')
if (total > 0) parts.push(`会话 ${completed.toLocaleString()}/${total.toLocaleString()}`)
if (speed > 0) parts.push(`${Math.round(speed).toLocaleString()} 条/秒`)
return parts.join('，')
})

const messageSearchIndexText = computed(() => {
if (!messageSearchIndexInfo.value) return ''
// 这里是全文搜索索引，不能让用户误以为已返回结果的语义索引不可用。
const label = messageSearchMode.value === 'hybrid' ? '关键词索引' : '索引'
if (messageSearchIndexBuildStatus.value === 'building') return `${label}正在建立`
if (!messageSearchIndexExists.value) return `${label}未建立`
if (messageSearchIndexBuildStatus.value === 'error') return `${label}异常`
if (!messageSearchIndexReady.value) return `${label}未完成，需重建`
const n = Number(messageSearchIndexMetaCount.value || 0)
return n > 0 ? `${label}已就绪（${n.toLocaleString()} 条）` : `${label}已就绪`
})

const messageSearchIndexActionText = computed(() => {
if (messageSearchIndexBuildStatus.value === 'building') return '建立中'
return messageSearchIndexExists.value ? '重建索引' : '建立索引'
})

const messageSearchIndexActionDisabled = computed(() => {
return messageSearchIndexBuildStatus.value === 'building' || messageSearchLoading.value
})

const formatCount = (n) => {
const v = Number(n || 0)
if (!Number.isFinite(v) || v <= 0) return ''
try {
  return v.toLocaleString()
} catch {
  return String(v)
}
}

const messageSearchSenderDisabled = computed(() => {
if (!selectedAccount.value) return true
return false
})

const messageSearchSelectedSenderInfo = computed(() => {
const u = String(messageSearchSender.value || '').trim()
if (!u) return null
const list = Array.isArray(messageSearchSenderOptions.value) ? messageSearchSenderOptions.value : []
const found = list.find((s) => String(s?.username || '').trim() === u)
if (found) return found
return { username: u, displayName: u, avatar: null, count: null }
})

const messageSearchSelectedSenderInitial = computed(() => {
const info = messageSearchSelectedSenderInfo.value
if (!info) return '人'
const n = String(info.displayName || info.username || '').trim()
return n ? n.charAt(0) : '人'
})

const messageSearchSenderLabel = computed(() => {
const cur = String(messageSearchSender.value || '').trim()
if (!cur) {
  return '不限发送者'
}
const info = messageSearchSelectedSenderInfo.value
return String(info?.displayName || info?.username || cur)
})

const filteredMessageSearchSenderOptions = computed(() => {
const list = Array.isArray(messageSearchSenderOptions.value) ? messageSearchSenderOptions.value : []
const q = String(messageSearchSenderDropdownQuery.value || '').trim().toLowerCase()
if (!q) return list
return list.filter((s) => {
  const u = String(s?.username || '').toLowerCase()
  const n = String(s?.displayName || '').toLowerCase()
  return u.includes(q) || n.includes(q)
})
})

const closeMessageSearchSenderDropdown = () => {
messageSearchSenderDropdownOpen.value = false
messageSearchSenderDropdownQuery.value = ''
}

const getMessageSearchSenderFacetKey = () => {
const acc = String(selectedAccount.value || '').trim()
if (!acc) return ''
const scope = String(messageSearchScope.value || 'conversation')
const conv = scope === 'conversation' ? String(selectedContact.value?.username || '') : ''
const q = String(messageSearchQuery.value || '').trim()
const range = String(messageSearchRangeDays.value || '')
const sd = String(messageSearchStartDate.value || '')
const ed = String(messageSearchEndDate.value || '')
const st = scope === 'global' ? String(messageSearchSessionType.value || '').trim() : ''
return [acc, scope, conv, q, messageSearchRenderType.value, range, sd, ed, st].join('|')
}

const ensureMessageSearchSendersLoaded = async () => {
const key = getMessageSearchSenderFacetKey()
if (!key) return
if (messageSearchSenderOptionsKey.value === key && !messageSearchSenderLoading.value) return
const version = searchFilterVersion
const list = await fetchMessageSearchSenders()
if (version !== searchFilterVersion || key !== getMessageSearchSenderFacetKey()) return
messageSearchSenderOptionsKey.value = key
return list
}

const toggleMessageSearchSenderDropdown = async () => {
if (messageSearchSenderDisabled.value) return
if (messageSearchSenderDropdownOpen.value) {
  closeMessageSearchSenderDropdown()
  return
}
messageSearchSenderDropdownOpen.value = true
await ensureMessageSearchSendersLoaded()
await nextTick()
try {
  messageSearchSenderDropdownInputRef.value?.focus?.()
} catch {}
}

const selectMessageSearchSender = (username) => {
messageSearchSender.value = String(username || '')
closeMessageSearchSenderDropdown()
}

const fetchMessageSearchIndexStatus = async () => {
if (!selectedAccount.value) return null
logSearchPhase('search-index-status:start', {
  queryLength: String(messageSearchQuery.value || '').trim().length
})
try {
  const resp = await api.getChatSearchIndexStatus({ account: selectedAccount.value, source: DEFAULT_CHAT_SOURCE })
  messageSearchIndexInfo.value = resp?.index || null
  logSearchPhase('search-index-status:end', {
    exists: !!messageSearchIndexInfo.value?.exists,
    ready: !!messageSearchIndexInfo.value?.ready,
    buildStatus: String(messageSearchIndexInfo.value?.build?.status || '').trim()
  })
  return messageSearchIndexInfo.value
} catch (e) {
  logSearchPhase('search-index-status:error', {
    status: e?.status,
    errorType: e?.name
  })
  return null
}
}

const fetchMessageSearchSenders = async () => {
const requestId = ++senderFacetRequestId
const version = searchFilterVersion
const current = () => requestId === senderFacetRequestId && version === searchFilterVersion
messageSearchSenderError.value = ''
if (!selectedAccount.value) {
  messageSearchSenderOptions.value = []
  messageSearchSenderOptionsKey.value = ''
  logSearchPhase('search-senders:skip:no-account')
  return []
}

const scope = String(messageSearchScope.value || 'conversation')
const msgQ = String(messageSearchQuery.value || '').trim()

const params = {
  account: selectedAccount.value,
  source: DEFAULT_CHAT_SOURCE,
  limit: 200
}

if (scope === 'conversation') {
  if (!selectedContact.value?.username) {
    // 没有当前会话时，“发送者”筛选仍应可点开；按全局索引加载发送者，
    // 避免按钮在搜索前/结果后看起来失效。
    logSearchPhase('search-senders:fallback-global:no-selected-contact', { scope })
  } else {
    params.username = selectedContact.value.username
  }
}

if (msgQ) {
  params.message_q = msgQ
}

if (messageSearchRenderType.value) params.render_types = messageSearchRenderType.value

const range = String(messageSearchRangeDays.value || '')
if (range === 'custom') {
  const start = dateToUnixSeconds(messageSearchStartDate.value, false)
  const end = dateToUnixSeconds(messageSearchEndDate.value, true)
  if (start != null) params.start_time = start
  if (end != null) params.end_time = end
  if (start != null && end != null && start > end) {
    messageSearchSenderError.value = '时间范围不合法：开始日期不能晚于结束日期'
    messageSearchSenderOptions.value = []
    messageSearchSenderOptionsKey.value = ''
    return []
  }
} else {
  const days = Number(range || 0)
  if (days > 0 && Number.isFinite(days)) {
    const end = Math.floor(Date.now() / 1000)
    const start = Math.max(0, end - Math.floor(days * 24 * 3600))
    params.start_time = start
    params.end_time = end
  }
}

if (savedSearchFixedBounds.value) {
  delete params.start_time
  delete params.end_time
  if (savedSearchFixedBounds.value.start_time !== null) params.start_time = savedSearchFixedBounds.value.start_time
  if (savedSearchFixedBounds.value.end_time !== null) params.end_time = savedSearchFixedBounds.value.end_time
}

if (scope === 'global') {
  const st = String(messageSearchSessionType.value || '').trim()
  if (st) params.session_type = st
}

messageSearchSenderLoading.value = true
logSearchPhase('search-senders:start', {
  scope,
  queryLength: msgQ.length
})
try {
  const resp = await api.listChatSearchSenders(params)
  if (!current()) return []
  const status = String(resp?.status || '')
  if (status !== 'success') {
    logSearchPhase('search-senders:non-success', {
      scope,
      status,
      queryLength: msgQ.length
    })
    if (status !== 'index_building') {
      messageSearchSenderError.value = String(resp?.message || '加载发送者失败')
    }
    messageSearchSenderOptions.value = []
    messageSearchSenderOptionsKey.value = ''
    return []
  }
  const list = Array.isArray(resp?.senders) ? resp.senders : []
  messageSearchSenderOptions.value = list
  messageSearchSenderOptionsKey.value = getMessageSearchSenderFacetKey()
  const cur = String(messageSearchSender.value || '').trim()
  if (cur && !list.some((s) => String(s?.username || '').trim() === cur)) {
    messageSearchSender.value = ''
  }
  logSearchPhase('search-senders:end', {
    scope,
    queryLength: msgQ.length,
    optionCount: list.length
  })
  return list
} catch (e) {
  if (!current()) return []
  messageSearchSenderError.value = e?.message || '加载发送者失败'
  messageSearchSenderOptions.value = []
  messageSearchSenderOptionsKey.value = ''
  logSearchPhase('search-senders:error', {
    scope,
    queryLength: msgQ.length,
    status: e?.status,
    errorType: e?.name
  })
  return []
} finally {
  if (current()) messageSearchSenderLoading.value = false
}
}

let messageSearchIndexPollToken = 0
let messageSearchIndexPollingActive = false

const stopMessageSearchIndexPolling = () => {
messageSearchIndexPollingActive = false
messageSearchIndexPollToken += 1
if (messageSearchIndexPollTimer) clearTimeout(messageSearchIndexPollTimer)
messageSearchIndexPollTimer = null
}

const ensureMessageSearchIndexPolling = () => {
if (messageSearchIndexPollingActive || messageSearchIndexPollTimer) return
messageSearchIndexPollingActive = true
const token = ++messageSearchIndexPollToken
const pollOnce = async () => {
  messageSearchIndexPollTimer = null
  if (token !== messageSearchIndexPollToken || !messageSearchOpen.value) {
    if (token === messageSearchIndexPollToken) stopMessageSearchIndexPolling()
    return
  }

  let info = null
  try {
    info = await fetchMessageSearchIndexStatus()
  } catch {
    if (token === messageSearchIndexPollToken && messageSearchOpen.value) {
      messageSearchIndexPollTimer = setTimeout(() => { void pollOnce() }, 1200)
    } else if (token === messageSearchIndexPollToken) {
      stopMessageSearchIndexPolling()
    }
    return
  }
  if (token !== messageSearchIndexPollToken || !messageSearchOpen.value) {
    if (token === messageSearchIndexPollToken) stopMessageSearchIndexPolling()
    return
  }
  const exists = !!info?.exists
  const ready = !!info?.ready
  const bs = String(info?.build?.status || '')
  const done = exists && ready && bs !== 'building'
  if (done) {
    stopMessageSearchIndexPolling()
    if (String(messageSearchScope.value || '') === 'conversation') {
      await fetchMessageSearchSenders()
    }
    if (messageSearchHasCriteria.value) {
      await runMessageSearch({ reset: true, source: 'index-poll-ready' })
    }
    return
  }
  if (token === messageSearchIndexPollToken && messageSearchOpen.value) {
    messageSearchIndexPollTimer = setTimeout(() => { void pollOnce() }, 1200)
  } else if (token === messageSearchIndexPollToken) {
    stopMessageSearchIndexPolling()
  }
}
messageSearchIndexPollTimer = setTimeout(() => { void pollOnce() }, 1200)
}

const onMessageSearchIndexAction = async () => {
if (!selectedAccount.value) return
const rebuild = messageSearchIndexExists.value
try {
  const resp = await api.buildChatSearchIndex({ account: selectedAccount.value, rebuild, source: DEFAULT_CHAT_SOURCE })
  messageSearchIndexInfo.value = resp?.index || null
  messageSearchBackendStatus.value = 'index_building'
  ensureMessageSearchIndexPolling()
} catch (e) {
  messageSearchError.value = e?.message || '建立索引失败'
}
}
const getMessageSearchHitAvatarUrl = (hit) => {
if (!hit) return ''
const scope = String(messageSearchScope.value || '')
const url =
  scope === 'global'
    ? (hit.conversationAvatar || hit.senderAvatar || '')
    : (hit.senderAvatar || hit.conversationAvatar || '')
return String(url || '').trim()
}

const getMessageSearchHitAvatarAlt = (hit) => {
if (!hit) return '头像'
const scope = String(messageSearchScope.value || '')
if (scope === 'global') {
  const name = String(hit.conversationName || hit.username || '').trim()
  return name ? `${name} 头像` : '头像'
}
let name = String(hit.senderDisplayName || '').trim()
if (!name) {
  name = hit.isSent ? '我' : String(hit.senderUsername || '').trim()
}
return name ? `${name} 头像` : '头像'
}

const getMessageSearchHitAvatarInitial = (hit) => {
if (!hit) return '?'
const scope = String(messageSearchScope.value || '')
let text = ''
if (scope === 'global') {
  text = String(hit.conversationName || hit.username || '').trim()
} else {
  text = String(hit.senderDisplayName || '').trim()
  if (!text) {
    text = hit.isSent ? '我' : String(hit.senderUsername || '').trim()
  }
}
return (text.charAt(0) || '?').toString()
}

const buildTransientSearchTargetContact = ({ username, displayName = '', avatar = '', isGroup = null } = {}) => {
const u = String(username || '').trim()
if (!u) return null
const name = String(displayName || u).trim() || u
return {
  id: u,
  username: u,
  name,
  avatar: String(avatar || '').trim() || null,
  avatarColor: '#4B5563',
  lastMessage: '',
  lastMessageTime: '',
  unreadCount: 0,
  isGroup: typeof isGroup === 'boolean' ? isGroup : u.endsWith('@chatroom'),
  isTop: false
}
}

const resolveSearchTargetContact = ({ username, displayName = '', avatar = '', isGroup = null } = {}) => {
const u = String(username || '').trim()
if (!u) return null
const existing = contacts.value.find((c) => String(c?.username || '').trim() === u)
if (existing) return existing
if (String(selectedContact.value?.username || '').trim() === u) return selectedContact.value
return buildTransientSearchTargetContact({ username: u, displayName, avatar, isGroup })
}
// 回到最新按钮
const showJumpToBottom = externalShowJumpToBottom ?? ref(false)

// 时间侧边栏（按日期定位）
const timeSidebarOpen = ref(false)
const timeSidebarYear = ref(null)
const timeSidebarMonth = ref(null) // 1-12
const timeSidebarCounts = ref({}) // { 'YYYY-MM-DD': count }
const timeSidebarMax = ref(0)
const timeSidebarTotal = ref(0)
const timeSidebarLoading = ref(false)
const timeSidebarReady = ref(false)
const timeSidebarError = ref('')
const timeSidebarSelectedDate = ref('') // YYYY-MM-DD (current/selected day)
const isJumpingToFirst = ref(false)
// 只缓存完整统计，按访问顺序淘汰，避免长期浏览积累无界缓存。
const timeSidebarCache = new Map()
const TIME_SIDEBAR_CACHE_TTL_MS = 30_000
const TIME_SIDEBAR_CACHE_LIMIT = 120
const timeSidebarWeekdays = ['一', '二', '三', '四', '五', '六', '日']

const timeSidebarMonthLabel = computed(() => {
const y = Number(timeSidebarYear.value || 0)
const m = Number(timeSidebarMonth.value || 0)
if (!y || !m) return ''
return `${y}年${m}月`
})

const timeSidebarYearOptions = computed(() => {
// WeChat history normally starts after 2011, but keep a broader range for safety.
const nowY = new Date().getFullYear()
const minY = 2000
const maxY = Math.max(nowY, Number(timeSidebarYear.value || 0) || nowY)
const years = []
for (let y = maxY; y >= minY; y--) years.push(y)
return years
})

const timeSidebarActiveDays = computed(() => {
const counts = timeSidebarCounts.value || {}
const keys = Object.keys(counts)
return keys.length
})

const _pad2 = (n) => String(n).padStart(2, '0')

const _dateStrFromEpochSeconds = (ts) => {
  const t = Number(ts || 0)
  if (!t) return ''
  try {
    const d = new Date(t * 1000)
    return `${d.getFullYear()}-${_pad2(d.getMonth() + 1)}-${_pad2(d.getDate())}`
  } catch {
    return ''
  }
}

// Calendar heatmap color: keep the date readable while still showing activity intensity.
const _calendarHeatColor = (count, maxV) => {
  const v = Math.max(0, Number(count || 0))
  const m = Math.max(0, Number(maxV || 0))
  if (!(v > 0)) return ''
  if (!(m > 0) || typeof heatColor !== 'function') return 'rgba(3, 193, 96, 0.12)'
  const levels = 6
  const ratio = Math.max(0, Math.min(1, v / m))
  const level = Math.min(levels, Math.max(1, Math.ceil(ratio * levels)))
  const valueForLevel = Math.max(1, Math.round(level * (m / levels)))
  return heatColor(valueForLevel, m)
}

const timeSidebarCalendarCells = computed(() => {
  const y = Number(timeSidebarYear.value || 0)
  const m = Number(timeSidebarMonth.value || 0) // 1-12
  if (!y || !m) return []

  const maxV = Math.max(0, Number(timeSidebarMax.value || 0))
  const counts = timeSidebarCounts.value || {}
  const selected = String(timeSidebarSelectedDate.value || '').trim()

  const out = []
  for (const { key, day, dateStr } of monthSlots(y, m)) {
    if (!dateStr) {
      out.push({
        key, day, dateStr,
        count: 0,
        countText: '',
        disabled: true,
        className: 'calendar-day-outside',
        style: null,
        title: ''
      })
      continue
    }

    const count = Math.max(0, Number(counts[dateStr] || 0))
    const known = timeSidebarReady.value && !timeSidebarLoading.value && !timeSidebarError.value
    const disabled = !known || count <= 0
    const style = !disabled
      ? { backgroundColor: _calendarHeatColor(count, Math.max(maxV, count)) }
      : null

    const className = [
      disabled ? 'calendar-day-empty' : '',
      !disabled ? 'calendar-day-has-messages' : '',
      (selected && dateStr === selected) ? 'calendar-day-selected' : ''
    ].filter(Boolean).join(' ')

    out.push({
      key, day, dateStr,
      count,
      countText: known ? String(count) : '—',
      disabled,
      className,
      style,
      title: known ? `${dateStr}：${count} 条` : `${dateStr}：尚未完成统计`
    })
  }
  return out
})
const isViewingSearchResults = () => Boolean(
  messageSearchOpen.value
  && (
    messageSearchLoading.value
    || messageSearchResults.value.length > 0
    || String(messageSearchQuery.value || '').trim().length > 0
  )
)

const isBrowsingHistoryOrSearch = () => {
  if (searchContext.value?.active) return true
  if (showJumpToBottom?.value) return true
  const container = messageContainerRef.value
  if (container && (Number(container.scrollHeight || 0) - Number(container.scrollTop || 0) - Number(container.clientHeight || 0)) > 160) {
    return true
  }
  return isViewingSearchResults()
}

const closeMessageSearch = (reason = 'manual') => {
logSearchPhase('message-search:close', {
  reason: String(reason || 'manual'),
  queryLength: String(messageSearchQuery.value || '').trim().length,
  resultCount: Number(messageSearchResults.value?.length || 0),
  selectedIndex: Number(messageSearchSelectedIndex.value ?? -1)
})
messageSearchOpen.value = false
pendingMessageSearchFocus = false
minutesSearchProof.value = null
closeMessageSearchSenderDropdown()
messageSearchError.value = ''
messageSearchLoading.value = false
messageSearchBackendStatus.value = ''
stopMessageSearchIndexPolling()
if (messageSearchDebounceTimer) clearTimeout(messageSearchDebounceTimer)
messageSearchDebounceTimer = null
if (hasPendingSnapshotUpdate?.() && !isBrowsingHistoryOrSearch()) {
  void onApplyPendingSnapshotUpdate?.()
}
}

let timeSidebarReqId = 0
let timeSidebarPending = null

const cancelTimeSidebarRequest = () => {
  ++timeSidebarReqId
  timeSidebarPending?.controller.abort()
  timeSidebarPending = null
  timeSidebarLoading.value = false
}

const closeTimeSidebar = () => {
cancelTimeSidebarRequest()
timeSidebarOpen.value = false
timeSidebarError.value = ''
timeSidebarReady.value = false
_applyTimeSidebarMonthData(null)
}

const _timeSidebarCacheKey = ({ account, username, source, year, month }) => {
const acc = String(account || '').trim()
const u = String(username || '').trim()
const y = Number(year || 0)
const m = Number(month || 0)
return JSON.stringify([acc, u, source, y, m])
}

const _applyTimeSidebarMonthData = (data) => {
const counts = (data && typeof data.counts === 'object' && !Array.isArray(data.counts)) ? data.counts : {}
timeSidebarCounts.value = counts
timeSidebarMax.value = Math.max(0, Number(data?.max || 0))
timeSidebarTotal.value = Math.max(0, Number(data?.total || 0))
}

const loadTimeSidebarMonth = ({ year, month, force } = {}) => {
if (!selectedAccount.value) return
if (!selectedContact.value?.username) return

const y = Number(year || timeSidebarYear.value || 0)
const m = Number(month || timeSidebarMonth.value || 0)
if (!y || !m) return

timeSidebarYear.value = y
timeSidebarMonth.value = m

const key = _timeSidebarCacheKey({
  account: selectedAccount.value,
  username: selectedContact.value.username,
  source: DEFAULT_CHAT_SOURCE,
  year: y,
  month: m
})

if (!force && timeSidebarPending?.key === key) return timeSidebarPending.promise
// 即使命中缓存，也必须先让上一月份的请求失效。
cancelTimeSidebarRequest()
timeSidebarReady.value = false
timeSidebarError.value = ''
_applyTimeSidebarMonthData(null)
const now = Date.now()
for (const [cacheKey, entry] of timeSidebarCache) {
  if (now - entry.cachedAt >= TIME_SIDEBAR_CACHE_TTL_MS) timeSidebarCache.delete(cacheKey)
}
if (!force) {
  const cached = timeSidebarCache.get(key)
  if (cached) {
    timeSidebarCache.delete(key)
    timeSidebarCache.set(key, cached)
    _applyTimeSidebarMonthData(cached.data)
    timeSidebarReady.value = true
    return
  }
}

const reqId = timeSidebarReqId
const pending = { key, controller: new AbortController(), promise: null }
timeSidebarPending = pending
timeSidebarLoading.value = true
pending.promise = (async () => {
try {
  const resp = await api.getChatMessageDailyCounts({
    account: selectedAccount.value,
    username: selectedContact.value.username,
    year: y,
    month: m,
    source: DEFAULT_CHAT_SOURCE,
    signal: pending.controller.signal
  })
  if (reqId !== timeSidebarReqId) return
  if (String(resp?.status || '') !== 'success') {
    throw new Error(String(resp?.message || '加载日历失败'))
  }
  if (resp?.scanLimited) throw new Error('日历统计不完整，请重试')

  const data = {
    counts: resp?.counts || {},
    max: Number(resp?.max || 0),
    total: Number(resp?.total || 0)
  }

  _applyTimeSidebarMonthData(data)
  timeSidebarReady.value = true
  timeSidebarCache.delete(key)
  timeSidebarCache.set(key, { data, cachedAt: Date.now() })
  while (timeSidebarCache.size > TIME_SIDEBAR_CACHE_LIMIT) {
    timeSidebarCache.delete(timeSidebarCache.keys().next().value)
  }
} catch (e) {
  if (reqId !== timeSidebarReqId) return
  timeSidebarError.value = e?.message || '加载日历失败'
  _applyTimeSidebarMonthData({ counts: {}, max: 0, total: 0 })
} finally {
  if (reqId === timeSidebarReqId) {
    timeSidebarLoading.value = false
    timeSidebarPending = null
  }
}
})()
return pending.promise
}

const retryTimeSidebarMonth = () => loadTimeSidebarMonth({ force: true })

watch([selectedAccount, () => selectedContact.value?.username], () => {
  closeTimeSidebar()
  timeSidebarYear.value = null
  timeSidebarMonth.value = null
  timeSidebarSelectedDate.value = ''
}, { flush: 'sync' })

const _pickTimeSidebarInitialYearMonth = () => {
const list = messages.value || []
const last = Array.isArray(list) && list.length ? list[list.length - 1] : null
const ts = Number(last?.createTime || 0)
const d = ts ? new Date(ts * 1000) : new Date()
return { year: d.getFullYear(), month: d.getMonth() + 1 }
}

const _applyTimeSidebarSelectedDate = async (dateStr, { syncMonth } = {}) => {
const ds = String(dateStr || '').trim()
if (!ds) return
if (timeSidebarSelectedDate.value !== ds) {
  timeSidebarSelectedDate.value = ds
}
if (!syncMonth || !timeSidebarOpen.value) return

const parts = ds.split('-')
const y = Number(parts?.[0] || 0)
const m = Number(parts?.[1] || 0)
if (!y || !m) return

if (Number(timeSidebarYear.value || 0) !== y || Number(timeSidebarMonth.value || 0) !== m) {
  timeSidebarYear.value = y
  timeSidebarMonth.value = m
  // Fire and forget; request id guard + cache inside loadTimeSidebarMonth will handle racing.
  await loadTimeSidebarMonth({ year: y, month: m, force: false })
}
}

const toggleTimeSidebar = async () => {
if (timeSidebarOpen.value) {
  closeTimeSidebar()
  return
}
timeSidebarOpen.value = true
closeMessageSearch()

const { year, month } = _pickTimeSidebarInitialYearMonth()
timeSidebarYear.value = year
timeSidebarMonth.value = month

// Default selected day: current viewport's latest loaded message day (usually "latest").
const list = messages.value || []
const last = Array.isArray(list) && list.length ? list[list.length - 1] : null
const ds = _dateStrFromEpochSeconds(Number(last?.createTime || 0))
if (ds) timeSidebarSelectedDate.value = ds

await loadTimeSidebarMonth({ year, month, force: false })
}

const prevTimeSidebarMonth = async () => {
const y0 = Number(timeSidebarYear.value || 0)
const m0 = Number(timeSidebarMonth.value || 0)
if (!y0 || !m0) return
const y = m0 === 1 ? (y0 - 1) : y0
const m = m0 === 1 ? 12 : (m0 - 1)
await loadTimeSidebarMonth({ year: y, month: m, force: false })
}

const nextTimeSidebarMonth = async () => {
const y0 = Number(timeSidebarYear.value || 0)
const m0 = Number(timeSidebarMonth.value || 0)
if (!y0 || !m0) return
const y = m0 === 12 ? (y0 + 1) : y0
const m = m0 === 12 ? 1 : (m0 + 1)
await loadTimeSidebarMonth({ year: y, month: m, force: false })
}

const onTimeSidebarYearMonthChange = async () => {
if (!timeSidebarOpen.value) return
const y = Number(timeSidebarYear.value || 0)
const m = Number(timeSidebarMonth.value || 0)
if (!y || !m) return
await loadTimeSidebarMonth({ year: y, month: m, force: false })
}

const ensureMessageSearchScopeValid = () => {
if (messageSearchScope.value === 'conversation' && !selectedContact.value) {
  messageSearchScope.value = 'global'
}
}

const toggleMessageSearch = async () => {
const nextOpen = !messageSearchOpen.value
logSearchPhase('message-search:toggle', {
  nextOpen,
  queryLength: String(messageSearchQuery.value || '').trim().length,
  resultCount: Number(messageSearchResults.value?.length || 0)
})
messageSearchOpen.value = nextOpen
ensureMessageSearchScopeValid()
if (!messageSearchOpen.value) {
  closeMessageSearch('toggle-close')
  return
}
closeTimeSidebar()
pendingMessageSearchFocus = true
await nextTick()
focusMessageSearchInput()
logSearchPhase('message-search:open:ready', {
  scope: String(messageSearchScope.value || 'conversation'),
  hasSelectedContact: !!selectedContact.value?.username
})
await fetchMessageSearchIndexStatus()
await fetchMessageSearchSenders()
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'toggle-open-with-query' })
}
}

const runMessageSearch = async ({ reset, source = 'unknown' } = {}) => {
minutesSearchProof.value = null
if (!selectedAccount.value) {
  logSearchPhase('runMessageSearch:skip:no-account', buildRunSearchLogDetails({ source, reset }))
  return
}
ensureMessageSearchScopeValid()

const q = String(messageSearchQuery.value || '').trim()
logSearchPhase('runMessageSearch:start', buildRunSearchLogDetails({ source, reset }))
if (!q && (messageSearchMode.value === 'hybrid' || !messageSearchRenderType.value)) {
  ++messageSearchReqId
  messageSearchLoading.value = false
  logSearchPhase('runMessageSearch:skip:empty-query', buildRunSearchLogDetails({ source, reset }))
  messageSearchResults.value = []
  messageSearchHasMore.value = false
  messageSearchError.value = messageSearchMode.value === 'hybrid' ? '智能搜索需要关键词；仅按类型筛选请使用关键词模式' : '请输入关键词或选择消息类型'
  messageSearchSelectedIndex.value = -1
  messageSearchBackendStatus.value = ''
  messageSearchTotal.value = 0
  stopMessageSearchIndexPolling()
  return
}

if (reset) {
  messageSearchOffset.value = 0
  messageSearchTicket.value = ''
  messageSearchResults.value = []
  messageSearchSelectedIndex.value = -1
}

const reqId = ++messageSearchReqId
messageSearchLoading.value = true
messageSearchError.value = ''
messageSearchBackendStatus.value = ''
logSearchPhase('runMessageSearch:request:start', {
  ...buildRunSearchLogDetails({ source, reset }),
  reqId
})

const scope = String(messageSearchScope.value || 'conversation')

const params = {
  account: selectedAccount.value,
  source: DEFAULT_CHAT_SOURCE,
  q,
  limit: messageSearchLimit,
  offset: messageSearchOffset.value
}

if (messageSearchRenderType.value) params.render_types = messageSearchRenderType.value

const range = String(messageSearchRangeDays.value || '')
if (range === 'custom') {
  const start = dateToUnixSeconds(messageSearchStartDate.value, false)
  const end = dateToUnixSeconds(messageSearchEndDate.value, true)
  if (start != null) params.start_time = start
  if (end != null) params.end_time = end
  if (start != null && end != null && start > end) {
    messageSearchLoading.value = false
    messageSearchError.value = '时间范围不合法：开始日期不能晚于结束日期'
    return
  }
} else {
  const days = Number(range || 0)
  if (days > 0 && Number.isFinite(days)) {
    const end = Math.floor(Date.now() / 1000)
    const start = Math.max(0, end - Math.floor(days * 24 * 3600))
    params.start_time = start
    params.end_time = end
  }
}

if (savedSearchFixedBounds.value) {
  delete params.start_time
  delete params.end_time
  if (savedSearchFixedBounds.value.start_time !== null) params.start_time = savedSearchFixedBounds.value.start_time
  if (savedSearchFixedBounds.value.end_time !== null) params.end_time = savedSearchFixedBounds.value.end_time
}

if (scope === 'global') {
  const st = String(messageSearchSessionType.value || '').trim()
  if (st) params.session_type = st
}

if (String(messageSearchSender.value || '').trim()) {
  params.sender = String(messageSearchSender.value || '').trim()
}

if (scope === 'conversation') {
  if (!selectedContact.value?.username) {
    logSearchPhase('runMessageSearch:skip:no-selected-contact', buildRunSearchLogDetails({ source, reset }))
    messageSearchLoading.value = false
    messageSearchError.value = '请选择一个会话再搜索'
    return
  }
  params.username = selectedContact.value.username
}

try {
  if (reset || messageSearchRequestBounds === null) {
    messageSearchRequestBounds = { start_time: params.start_time, end_time: params.end_time }
  } else {
    delete params.start_time
    delete params.end_time
    if (messageSearchRequestBounds.start_time !== undefined) params.start_time = messageSearchRequestBounds.start_time
    if (messageSearchRequestBounds.end_time !== undefined) params.end_time = messageSearchRequestBounds.end_time
  }
  params.retrieval_mode = messageSearchMode.value
  if (messageSearchTicket.value) params.search_ticket = messageSearchTicket.value
  const resp = await api.searchChatMessages(params)
  if (reqId !== messageSearchReqId) {
    logSearchPhase('runMessageSearch:response:stale', {
      ...buildRunSearchLogDetails({ source, reset }),
      reqId,
      activeReqId: Number(messageSearchReqId || 0),
      status: String(resp?.status || '').trim()
    })
    return
  }

  if (resp?.index) {
    messageSearchIndexInfo.value = resp.index
  }
  messageSearchCoverage.value = resp?.coverage?.message || ''
  messageSearchTicket.value = resp?.searchTicket || ''

  const status = String(resp?.status || '')
  messageSearchBackendStatus.value = status

  if (status === 'index_building') {
    logSearchPhase('runMessageSearch:response:index-building', {
      ...buildRunSearchLogDetails({ source, reset }),
      reqId,
      status
    })
    if (reset) {
      messageSearchResults.value = []
      messageSearchSelectedIndex.value = -1
    }
    messageSearchHasMore.value = false
    messageSearchTotal.value = 0
    ensureMessageSearchIndexPolling()
    return
  }

  if (status === 'index_error') {
    logSearchPhase('runMessageSearch:response:index-error', {
      ...buildRunSearchLogDetails({ source, reset }),
      reqId,
      status
    })
    if (reset) {
      messageSearchResults.value = []
      messageSearchSelectedIndex.value = -1
    }
    messageSearchHasMore.value = false
    messageSearchTotal.value = 0
    messageSearchError.value = String(resp?.message || '索引错误')
    stopMessageSearchIndexPolling()
    return
  }

  if (status !== 'success') {
    logSearchPhase('runMessageSearch:response:non-success', {
      ...buildRunSearchLogDetails({ source, reset }),
      reqId,
      status
    })
    if (reset) {
      messageSearchResults.value = []
      messageSearchSelectedIndex.value = -1
    }
    messageSearchHasMore.value = false
    messageSearchTotal.value = 0
    messageSearchError.value = String(resp?.message || '搜索失败')
    stopMessageSearchIndexPolling()
    return
  }

  const hits = Array.isArray(resp?.hits) ? resp.hits : []
  if(resp?.resetSearch) messageSearchSelectedIndex.value=-1
  if (reset || resp?.resetSearch) {
    messageSearchResults.value = hits
  } else {
    messageSearchResults.value = [...messageSearchResults.value, ...hits]
  }
  messageSearchHasMore.value = !!resp?.hasMore
  messageSearchTotal.value = Number(resp?.total ?? resp?.totalInScan ?? 0)
  if (scope === 'conversation' && params.retrieval_mode === 'keyword' && (q || params.render_types)) {
    minutesSearchProof.value = {
      keyword: q,
      ...(params.start_time !== undefined ? { start_time: params.start_time } : {}),
      ...(params.end_time !== undefined ? { end_time: params.end_time } : {}),
      ...(params.render_types ? { render_types: params.render_types } : {}),
      ...(params.sender ? { sender: params.sender } : {})
    }
  }
  stopMessageSearchIndexPolling()

  if (messageSearchSelectedIndex.value < 0 && messageSearchResults.value.length) {
    messageSearchSelectedIndex.value = 0
  }

  logSearchPhase('runMessageSearch:response:success', {
    ...buildRunSearchLogDetails({ source, reset }),
    reqId,
    status,
    hitsCount: hits.length,
    total: Number(resp?.total ?? resp?.totalInScan ?? 0),
    hasMore: !!resp?.hasMore,
    backendScope: String(resp?.scope || '').trim()
  })

  // 保存搜索历史（仅在有结果时保存）
  if (!privacyMode.value && reset && hits.length > 0) {
    saveSearchHistory(q)
  }
} catch (e) {
  if (reqId !== messageSearchReqId) return
  messageSearchError.value = e?.message || '搜索失败'
  logSearchPhase('runMessageSearch:error', {
    ...buildRunSearchLogDetails({ source, reset }),
    reqId,
    status: e?.status,
    errorType: e?.name
  })
} finally {
  if (reqId === messageSearchReqId) {
    messageSearchLoading.value = false
    logSearchPhase('runMessageSearch:finalize', {
      ...buildRunSearchLogDetails({ source, reset }),
      reqId,
      loading: !!messageSearchLoading.value,
      hasError: Boolean(messageSearchError.value)
    })
  }
}
}

const loadMoreSearchResults = async () => {
if (!messageSearchHasMore.value) return
if (messageSearchLoading.value) return
messageSearchOffset.value = Number(messageSearchOffset.value || 0) + messageSearchLimit
await runMessageSearch({ reset: false, source: 'load-more' })
}

let snapshotWindowRefreshSeq = 0
let lastSnapshotWindowRefresh = { seq: 0, username: '', status: '' }

const exitSearchContext = async ({ applyPending = true } = {}) => {
if (!searchContext.value?.active) return
const accountAtExit = selectedAccount.value
const u = String(searchContext.value.username || '').trim()
const targetUsername = u || String(selectedContact.value?.username || '').trim()
const saved = searchContext.value.savedMessages
const savedMeta = searchContext.value.savedMeta
const pendingRefresh = Boolean(hasPendingSnapshotUpdate?.())

if (!pendingRefresh && u && saved) {
  allMessages.value = { ...allMessages.value, [u]: saved }
}
if (!pendingRefresh && u && savedMeta) {
  messagesMeta.value = { ...messagesMeta.value, [u]: savedMeta }
}

searchContext.value = {
  active: false,
  kind: 'search',
  label: '',
  username: '',
  anchorId: '',
  anchorIndex: -1,
  hasMoreBefore: false,
  hasMoreAfter: false,
  loadingBefore: false,
  loadingAfter: false,
  savedMessages: null,
  savedMeta: null
}
highlightMessageId.value = ''
if (pendingRefresh && applyPending) {
  const beforeSeq = snapshotWindowRefreshSeq
  try {
    await onApplyPendingSnapshotUpdate?.()
  } catch (error) {
    console.warn('[chat-search] 退出定位应用待更新快照失败，回退常规刷新:', error)
  }
  if (
    selectedAccount.value !== accountAtExit
    || !targetUsername
    || selectedContact.value?.username !== targetUsername
    || searchContext.value?.active
  ) {
    return
  }
  if (
    lastSnapshotWindowRefresh.seq > beforeSeq
    && lastSnapshotWindowRefresh.username === targetUsername
  ) {
    return
  }
  await refreshSelectedMessages()
  return
}
if (
  !pendingRefresh
  && applyPending
  && saved === null
  && targetUsername
  && selectedAccount.value === accountAtExit
  && selectedContact.value?.username === targetUsername
) {
  await refreshSelectedMessages()
  return
}
await nextTick()
updateJumpToBottomState()
}

const locateSearchHit = async (hit) => {
if (!process.client) return
if (!selectedAccount.value) {
  logSearchPhase('locateSearchHit:skip:no-account')
  return
}
if (!hit?.id) {
  logSearchPhase('locateSearchHit:skip:missing-hit-id')
  return
}

const targetUsername = String(hit?.username || selectedContact.value?.username || '').trim()
const account = selectedAccount.value
const version = ++anchorNavigationVersion
if (!targetUsername) {
  logSearchPhase('locateSearchHit:skip:missing-target-username', { version })
  return
}

// Correlate navigation steps without recording the contact or message identifier.
logSearchPhase('locateSearchHit:start', { version })

const targetContact = resolveSearchTargetContact({
  username: targetUsername,
  displayName: String(hit?.conversationName || hit?.username || targetUsername).trim(),
  avatar: String(hit?.conversationAvatar || hit?.senderAvatar || '').trim(),
  isGroup: targetUsername.endsWith('@chatroom')
})
logSearchPhase('locateSearchHit:target-resolved', {
  version,
  contactResolved: !!targetContact,
  contactSource: targetContact
    ? (contacts.value.find((c) => String(c?.username || '').trim() === targetUsername) ? 'contacts' : 'transient')
    : 'none'
})
if (targetContact && selectedContact.value?.username !== targetUsername) {
  logSearchPhase('locateSearchHit:selectContact:start', { version })
  await selectContact(targetContact, { skipLoadMessages: true })
  logSearchPhase('locateSearchHit:selectContact:done', { version })
}

if (searchContext.value?.active && searchContext.value.username !== targetUsername) {
  await exitSearchContext({ applyPending: false })
  logSearchPhase('locateSearchHit:exitSearchContext:done', { version })
}

if (account !== selectedAccount.value || version !== anchorNavigationVersion) return
if (!searchContext.value?.active) {
  searchContext.value = {
    active: true,
    kind: 'search',
    label: '',
    username: targetUsername,
    anchorId: String(hit.id),
    anchorIndex: -1,
    hasMoreBefore: true,
    hasMoreAfter: true,
    loadingBefore: false,
    loadingAfter: false,
    savedMessages: allMessages.value[targetUsername] || [],
    savedMeta: messagesMeta.value[targetUsername] || null
  }
} else {
  searchContext.value.kind = 'search'
  searchContext.value.label = ''
  searchContext.value.anchorId = String(hit.id)
  searchContext.value.hasMoreBefore = true
  searchContext.value.hasMoreAfter = true
  searchContext.value.loadingBefore = false
  searchContext.value.loadingAfter = false
}
const context = searchContext.value
const current = () => account === selectedAccount.value && version === anchorNavigationVersion && searchContext.value === context && context.active
logSearchPhase('locateSearchHit:search-context:ready', {
  version,
  contextActive: !!searchContext.value?.active,
  savedMessagesCount: Number(searchContext.value?.savedMessages?.length || 0)
})

try {
  logSearchPhase('locateSearchHit:messagesAround:start', {
    version,
    before: 35,
    after: 35
  })
  const resp = await api.getChatMessagesAround({
    account,
    username: targetUsername,
    anchor_id: String(hit.id),
    before: 35,
    after: 35,
    source: DEFAULT_CHAT_SOURCE
  })
  if (!current()) return

  const raw = resp?.messages || []
  const mapped = raw.map(normalizeMessage)
  allMessages.value = { ...allMessages.value, [targetUsername]: mapped }
  messagesMeta.value = { ...messagesMeta.value, [targetUsername]: { total: mapped.length, hasMore: false, snapshotGeneration: resp.snapshotGeneration } }
  logSearchPhase('locateSearchHit:messagesAround:end', {
    version,
    messageCount: mapped.length,
    anchorIndex: Number(resp?.anchorIndex ?? -1)
  })

  searchContext.value.anchorId = String(resp?.anchorId || hit.id)
  searchContext.value.anchorIndex = Number(resp?.anchorIndex ?? -1)

  logSearchPhase('locateSearchHit:scroll:start', {
    version,
    messageCount: mapped.length
  })
  const ok = await scrollToMessageId(searchContext.value.anchorId)
  logSearchPhase('locateSearchHit:scroll:end', {
    version,
    scrollFound: !!ok
  })
  if (ok) flashMessage(searchContext.value.anchorId)
} catch (e) {
  if (!current()) return
  logSearchPhase('locateSearchHit:error', {
    version,
    status: e?.status,
    errorType: e?.name
  })
  showErrorAlert(e?.message || '定位失败')
}
}

const anchorContextCache = createAnchorContextCache(async params => {
  const response = await api.getChatMessagesAround({ ...params, ai_diagnostic: true })
  if (!response?.messages?.length) throw new Error('未找到原消息，记录可能已更新或移除')
  return response
})
let anchorNavigationVersion = 0
watch(selectedAccount, () => { anchorContextCache.clear(); ++anchorNavigationVersion; ++messageSearchReqId; savedSearchFixedBounds.value = null; messageSearchLoading.value = false }, { flush: 'sync' })
onUnmounted(() => { anchorContextCache.clear(); ++anchorNavigationVersion })
const anchorParams = (account, username, anchor) => ({ account, username, anchor_id: anchor, before: 35, after: 35, source: DEFAULT_CHAT_SOURCE })
const prepareAnchorContext = ({ targetUsername, anchorId } = {}) => {
  const account = selectedAccount.value, username = String(targetUsername || '').trim(), anchor = String(anchorId || '').trim()
  if (!account || !username || !anchor) return
  const cached = allMessages.value[username] || []
  const cachedIndex = cached.findIndex(message => String(message.id) === anchor)
  // 已加载的原消息可直接用于 AI 出处对照，无需再次请求同一段聊天。
  if (cachedIndex >= 0) {
    const start = Math.max(0, cachedIndex - 2)
    return { messages: cached.slice(start, cachedIndex + 3), anchorId: anchor, anchorIndex: cachedIndex - start }
  }
  return anchorContextCache.read(anchorParams(account, username, anchor))
}
const locateByAnchorId = async ({ targetUsername, anchorId, kind, label, throwOnError = false, signal, snapshotGeneration, notification, pinServerId } = {}) => {
if (!process.client) return false
if (!selectedAccount.value) {
  if (throwOnError) throw new Error('请先选择聊天账号')
  return false
}
const u = String(targetUsername || selectedContact.value?.username || '').trim()
const anchor = String(anchorId || '').trim()
if (!u || !anchor) {
  if (throwOnError) throw new Error('该来源缺少定位信息')
  return false
}
const account = selectedAccount.value, navigationVersion = ++anchorNavigationVersion
const stillCurrent = () => !signal?.aborted && navigationVersion === anchorNavigationVersion && selectedAccount.value === account && selectedContact.value?.username === u

// Verify alerts and current pins before changing the conversation or its message window.
const params = { ...anchorParams(account, u, anchor), signal }
let verified
if (kind === 'pin') {
  if (!stillCurrent()) return false
  const context = searchContext.value
  // The server rechecks membership and uniqueness in the same snapshot as the anchor lookup.
  verified = await api.getChatMessagesAround({ ...params, pinServerId, pinGeneration: snapshotGeneration })
  if (!stillCurrent() || searchContext.value !== context) return false
  if (verified.account !== account || verified.username !== u || verified.snapshotGeneration !== snapshotGeneration ||
      verified.anchorServerId !== pinServerId || verified.anchorId !== anchor || verified.messages[verified.anchorIndex]?.id !== anchor) {
    throw new Error('置顶消息或原文已变化，请刷新置顶消息后重试。')
  }
} else if (notification) {
  const previous = selectedContact.value
  verified = await api.getChatMessagesAround(params)
  if (signal?.aborted || navigationVersion !== anchorNavigationVersion || selectedAccount.value !== account ||
      previous !== selectedContact.value) return false
  const row = verified.messages[verified.anchorIndex]
  if (verified.account !== account || verified.username !== u || verified.anchorId !== anchor ||
      row?.id !== anchor || row.createTime !== notification.createTime || row.isSent !== false ||
      !notification.serverId || verified.anchorServerId !== notification.serverId ||
      (notification.serverId === '0' && verified.snapshotGeneration !== notification.generation)) {
    throw new Error('通知对应的原消息已变化或无法核实。')
  }
}

// 已显示的消息直接滚动并高亮，避免相同引用反复读取数据库。
if (kind === 'ai' && selectedContact.value?.username === u && allMessages.value[u]?.some(message => String(message.id) === anchor)) {
  const found = await scrollToMessageId(anchor)
  if (!stillCurrent()) return false
  if (found) {
    if (searchContext.value.active) {
      searchContext.value.anchorId = anchor
      searchContext.value.kind = 'ai'
      searchContext.value.label = String(label || '')
    }
    flashMessage(anchor); return true
  }
}

const targetContact = resolveSearchTargetContact({
  username: u,
  displayName: notification ? u : String(selectedContact.value?.name || u).trim(),
  avatar: notification ? '' : String(selectedContact.value?.avatar || '').trim(),
  isGroup: u.endsWith('@chatroom')
})
if (targetContact && selectedContact.value?.username !== u) {
  await selectContact(targetContact, { skipLoadMessages: true, ...(notification && { reason: 'desktop-notification', expectedAccount: account }) })
}

if (!stillCurrent()) return false

if (searchContext.value?.active && searchContext.value.username !== u) {
  await exitSearchContext({ applyPending: false })
  if (!stillCurrent()) return false
}

const kindNorm = String(kind || 'search').trim() || 'search'
const labelNorm = String(label || '').trim()
const hasMoreBeforeInit = kindNorm === 'first' ? false : true
const previousContext = { ...searchContext.value }

if (!searchContext.value?.active) {
  searchContext.value = {
    active: true,
    kind: kindNorm,
    label: labelNorm,
    username: u,
    anchorId: anchor,
    anchorIndex: -1,
    hasMoreBefore: hasMoreBeforeInit,
    hasMoreAfter: true,
    loadingBefore: false,
    loadingAfter: false,
    savedMessages: allMessages.value[u] || [],
    savedMeta: messagesMeta.value[u] || null
  }
} else {
  searchContext.value.kind = kindNorm
  searchContext.value.label = labelNorm
  searchContext.value.anchorId = anchor
  searchContext.value.username = u
  searchContext.value.hasMoreBefore = hasMoreBeforeInit
  searchContext.value.hasMoreAfter = true
  searchContext.value.loadingBefore = false
  searchContext.value.loadingAfter = false
}

let applied = false
const context = searchContext.value
try {
  const resp = notification || kind === 'pin' ? verified : await (kindNorm === 'ai' ? anchorContextCache.read(params) : api.getChatMessagesAround(params))
  // 切换账号、会话或退出定位后，旧请求不得覆盖当前聊天。
  if (!stillCurrent() || searchContext.value !== context || !context.active || context.anchorId !== anchor) return false

  const raw = resp?.messages || []
  if (!raw.length) throw new Error('未找到原消息，记录可能已更新或移除')
  if (kind === 'search' && (resp.account !== account || resp.username !== u ||
      resp.anchorId !== anchor || raw[resp.anchorIndex]?.id !== anchor ||
      resp.snapshotGeneration !== snapshotGeneration)) {
    throw new Error('原消息或资料版本已变化，请返回查找结果后重新查询。')
  }
  const mapped = raw.map(normalizeMessage)
  allMessages.value = { ...allMessages.value, [u]: mapped }
  messagesMeta.value = { ...messagesMeta.value, [u]: { total: mapped.length, hasMore: false, snapshotGeneration: resp.snapshotGeneration } }
  applied = true

  searchContext.value.anchorId = String(resp?.anchorId || anchor)
  searchContext.value.anchorIndex = Number(resp?.anchorIndex ?? -1)

  if (kindNorm === 'first') {
    await nextTick()
    const container = messageContainerRef.value
    if (container) container.scrollTop = 0
    updateJumpToBottomState()
    const firstMessageId = String(mapped[0]?.id || '').trim()
    if (firstMessageId) flashMessage(firstMessageId)
  } else {
    const ok = await scrollToMessageId(searchContext.value.anchorId)
    if (!stillCurrent() || searchContext.value !== context || !context.active) return false
    if (ok) flashMessage(searchContext.value.anchorId)
    else throw new Error('原消息暂未显示，请重试定位')
  }
  return true
} catch (e) {
  if (!stillCurrent()) return false
  if (!applied && searchContext.value === context && context.anchorId === anchor) searchContext.value = previousContext
  if (throwOnError) throw e
  showErrorAlert(e?.message || '定位失败')
  return false
}
}

const deferSnapshotWindow = () => {
  anchorContextCache.clear()
  timeSidebarCache.clear()
  if (searchContext.value?.active) {
    searchContext.value = {
      ...searchContext.value,
      hasMoreBefore: false,
      hasMoreAfter: false,
      savedMessages: null,
      savedMeta: null,
    }
  }
  blockStaleSnapshotPaging?.()
}

const refreshSnapshotWindow = async ({ signal } = {}) => {
  const account = selectedAccount.value
  const username = selectedContact.value?.username || ''
  ++anchorNavigationVersion
  ++messageSearchReqId
  messageSearchLoading.value = false
  messageSearchTotal.value = 0
  messageSearchSelectedIndex.value = -1
  messageSearchIndexInfo.value = null
  messageSearchBackendStatus.value = ''
  messageSearchTicket.value = ''
  messageSearchCoverage.value = ''
  stopMessageSearchIndexPolling()
  anchorContextCache.clear()
  timeSidebarCache.clear()
  searchContext.value = createEmptySearchContext()
  messageSearchResults.value = []
  messageSearchHasMore.value = false
  messageSearchOffset.value = 0
  invalidateSnapshotMessages()
  if (!username) return
  try {
    await refreshSelectedMessages({ throwOnError: true, signal })
    if (!signal?.aborted && account === selectedAccount.value && selectedContact.value?.username === username) {
      lastSnapshotWindowRefresh = {
        seq: ++snapshotWindowRefreshSeq,
        username,
        status: 'loaded'
      }
    }
  } catch (error) {
    if (!signal?.aborted && account === selectedAccount.value && selectedContact.value?.username === username) {
      lastSnapshotWindowRefresh = {
        seq: ++snapshotWindowRefreshSeq,
        username,
        status: 'failed'
      }
    }
    throw error
  }
}

const locateByDate = async (dateStr) => {
if (!process.client) return
if (!selectedAccount.value) return
if (!selectedContact.value?.username) return

const ds = String(dateStr || '').trim()
if (!ds) return
await _applyTimeSidebarSelectedDate(ds, { syncMonth: true })

try {
  const resp = await api.getChatMessageAnchor({
    account: selectedAccount.value,
    username: selectedContact.value.username,
    kind: 'day',
    date: ds,
    source: DEFAULT_CHAT_SOURCE
  })
  const status = String(resp?.status || '')
  const anchorId = String(resp?.anchorId || '').trim()
  if (status !== 'success' || !anchorId) {
    void appAlert('当日暂无聊天记录')
    return
  }
  await locateByAnchorId({ targetUsername: selectedContact.value.username, anchorId, kind: 'date', label: ds })
} catch (e) {
  showErrorAlert(e?.message || '定位失败')
}
}

let firstJumpController = null
const cancelFirstJump = () => {
  firstJumpController?.abort()
  firstJumpController = null
  isJumpingToFirst.value = false
}
watch([selectedAccount, () => selectedContact.value?.username], cancelFirstJump, { flush: 'sync' })
onDeactivated(cancelFirstJump)
onUnmounted(cancelFirstJump)

const jumpToConversationFirst = async () => {
  const account = selectedAccount.value
  const username = selectedContact.value?.username
  if (!process.client || !account || !username || isJumpingToFirst.value) return
  const controller = firstJumpController = new AbortController()
  const { signal } = controller
  const navigationVersion = ++anchorNavigationVersion
  const current = () => !signal.aborted && navigationVersion === anchorNavigationVersion
  isJumpingToFirst.value = true
  try {
    const resp = await api.getChatMessageAnchor({ account, username, kind: 'first', source: DEFAULT_CHAT_SOURCE, signal })
    if (!current()) return
    const anchorId = String(resp?.anchorId || '').trim()
    if (resp?.status !== 'success' || !anchorId) {
      void appAlert('暂无聊天记录')
      return
    }
    const ds = _dateStrFromEpochSeconds(Number(resp?.createTime || 0))
    if (ds) await _applyTimeSidebarSelectedDate(ds, { syncMonth: true })
    if (!current()) return
    await locateByAnchorId({ targetUsername: username, anchorId, kind: 'first', label: '', signal })
  } catch (error) {
    if (current()) showErrorAlert(error.message)
  } finally {
    if (firstJumpController === controller) {
      firstJumpController = null
      isJumpingToFirst.value = false
    }
  }
}

const onTimeSidebarDayClick = async (cell) => {
if (!timeSidebarReady.value || timeSidebarLoading.value || timeSidebarError.value || !cell || cell.disabled) return
const ds = String(cell.dateStr || '').trim()
if (!ds) return
await locateByDate(ds)
}

const _mergeContextMessages = (username, nextList) => {
const u = String(username || '').trim()
if (!u) return
const list = Array.isArray(nextList) ? nextList : []
allMessages.value = { ...allMessages.value, [u]: list }
// Keep meta aligned; context mode doesn't rely on hasMore from meta.
const prevMeta = messagesMeta.value[u] || null
messagesMeta.value = {
  ...messagesMeta.value,
  [u]: {
    snapshotGeneration: prevMeta?.snapshotGeneration,
    total: Math.max(Number(prevMeta?.total || 0), list.length),
    hasMore: false
  }
}
}

const loadMoreSearchContextAfter = async () => {
if (!process.client) return
if (!selectedAccount.value) return
if (!searchContext.value?.active) return
if (searchContext.value.loadingAfter) return
if (!searchContext.value.hasMoreAfter) return

const u = String(searchContext.value.username || selectedContact.value?.username || '').trim()
if (!u) return
const existing = allMessages.value[u] || []
const last = Array.isArray(existing) && existing.length ? existing[existing.length - 1] : null
const anchorId = String(last?.id || '').trim()
if (!anchorId) {
  searchContext.value.hasMoreAfter = false
  return
}

const ctxUsername = u
const context = searchContext.value, account = selectedAccount.value, version = anchorNavigationVersion
const generation = messagesMeta.value[u]?.snapshotGeneration
const current = () => searchContext.value === context && context.active && selectedAccount.value === account && version === anchorNavigationVersion
searchContext.value.loadingAfter = true
try {
  const resp = await api.getChatMessagesAround({
    account,
    username: ctxUsername,
    anchor_id: anchorId,
    before: 0,
    after: messagePageSize,
    source: DEFAULT_CHAT_SOURCE
  })

  if (!current()) return
  if (resp.snapshotGeneration !== generation) {
    await onSnapshotChanged()
    return
  }

  const raw = resp?.messages || []
  const mapped = raw.map(normalizeMessage)

  const existingIds = new Set(existing.map((m) => String(m?.id || '')))
  const appended = []
  for (const m of mapped) {
    const id = String(m?.id || '').trim()
    if (!id) continue
    if (existingIds.has(id)) continue
    existingIds.add(id)
    appended.push(m)
  }

  if (!appended.length) {
    searchContext.value.hasMoreAfter = false
    return
  }

  _mergeContextMessages(ctxUsername, [...existing, ...appended])
} catch (e) {
  if (!current()) return
  showErrorAlert(e?.message || '加载更多消息失败')
} finally {
  if (current()) {
    searchContext.value.loadingAfter = false
  }
}
}

const loadMoreSearchContextBefore = async () => {
if (!process.client) return
if (!selectedAccount.value) return
if (!searchContext.value?.active) return
if (searchContext.value.loadingBefore) return
if (!searchContext.value.hasMoreBefore) return

const u = String(searchContext.value.username || selectedContact.value?.username || '').trim()
if (!u) return
const existing = allMessages.value[u] || []
const first = Array.isArray(existing) && existing.length ? existing[0] : null
const anchorId = String(first?.id || '').trim()
if (!anchorId) {
  searchContext.value.hasMoreBefore = false
  return
}

const c = messageContainerRef.value
const beforeScrollHeight = c ? c.scrollHeight : 0
const beforeScrollTop = c ? c.scrollTop : 0
const beforeWindowed = messageWindow?.value?.controlsScroll()

const ctxUsername = u
const context = searchContext.value, account = selectedAccount.value, version = anchorNavigationVersion
const generation = messagesMeta.value[u]?.snapshotGeneration
const current = () => searchContext.value === context && context.active && selectedAccount.value === account && version === anchorNavigationVersion
searchContext.value.loadingBefore = true
try {
  const resp = await api.getChatMessagesAround({
    account,
    username: ctxUsername,
    anchor_id: anchorId,
    before: messagePageSize,
    after: 0,
    source: DEFAULT_CHAT_SOURCE
  })

  if (!current()) return
  if (resp.snapshotGeneration !== generation) {
    await onSnapshotChanged()
    return
  }

  const raw = resp?.messages || []
  const mapped = raw.map(normalizeMessage)

  const existingIds = new Set(existing.map((m) => String(m?.id || '')))
  const prepended = []
  for (const m of mapped) {
    const id = String(m?.id || '').trim()
    if (!id) continue
    if (existingIds.has(id)) continue
    existingIds.add(id)
    prepended.push(m)
  }

  if (!prepended.length) {
    searchContext.value.hasMoreBefore = false
    return
  }

  _mergeContextMessages(ctxUsername, [...prepended, ...existing])

  await nextTick()
  const c2 = messageContainerRef.value
  if (c2 && !beforeWindowed && !messageWindow?.value?.controlsScroll()) {
    const afterScrollHeight = c2.scrollHeight
    c2.scrollTop = beforeScrollTop + (afterScrollHeight - beforeScrollHeight)
  }
} catch (e) {
  if (!current()) return
  showErrorAlert(e?.message || '加载更多消息失败')
} finally {
  if (current()) {
    searchContext.value.loadingBefore = false
  }
}
}

const onSearchHitPointerDown = (hit, idx, event) => {
logSearchPhase('search-result:pointerdown', {
  ...summarizeHitForLog(hit, idx),
  button: Number(event?.button ?? -1),
  detail: Number(event?.detail ?? 0),
  target: describeEventTarget(event?.target),
  currentTarget: describeEventTarget(event?.currentTarget)
})
}

const onSearchHitClickCapture = (hit, idx, event) => {
logSearchPhase('search-result:click-capture', {
  ...summarizeHitForLog(hit, idx),
  button: Number(event?.button ?? -1),
  detail: Number(event?.detail ?? 0),
  target: describeEventTarget(event?.target),
  currentTarget: describeEventTarget(event?.currentTarget)
})
}

const isSearchResultSenderEvent = (event) => {
try {
  const target = event?.target
  if (!target || typeof target.closest !== 'function') return false
  return !!target.closest('.sidebar-result-sender-clickable')
} catch {
  return false
}
}

const onSearchHitClick = async (hit, idx, event) => {
if (isSearchResultSenderEvent(event)) {
  logSearchPhase('onSearchHitClick:ignored-sender', summarizeHitForLog(hit, idx))
  return
}
messageSearchSelectedIndex.value = Number(idx || 0)
logSearchPhase('onSearchHitClick', {
  ...summarizeHitForLog(hit, idx),
  selectedIndex: Number(messageSearchSelectedIndex.value || 0)
})
await locateSearchHit(hit)
logSearchPhase('onSearchHitClick:done', {
  ...summarizeHitForLog(hit, idx),
  selectedIndex: Number(messageSearchSelectedIndex.value || 0)
})
}

const onSearchResultSenderClick = async (hit, event) => {
try {
  event?.stopPropagation?.()
  event?.preventDefault?.()
} catch {}
const senderUsername = String(hit?.senderUsername || '').trim()
if (!senderUsername) return
const alreadySelected = String(messageSearchSender.value || '').trim() === senderUsername
logSearchPhase('search-result-sender:click', { alreadySelected })
if (alreadySelected) {
  if (messageSearchHasCriteria.value) {
    await runMessageSearch({ reset: true, source: 'result-sender-click-same' })
  }
  return
}
messageSearchSender.value = senderUsername
}

const onSearchNext = async () => {
if (!messageSearchHasCriteria.value) return

if (!messageSearchResults.value.length && !messageSearchLoading.value) {
  await runMessageSearch({ reset: true, source: 'search-next-bootstrap' })
}
if (!messageSearchResults.value.length) return

const cur = Number(messageSearchSelectedIndex.value || 0)
const next = (cur + 1) % messageSearchResults.value.length
messageSearchSelectedIndex.value = next
await locateSearchHit(messageSearchResults.value[next])
}

const onSearchPrev = async () => {
if (!messageSearchHasCriteria.value) return

if (!messageSearchResults.value.length && !messageSearchLoading.value) {
  await runMessageSearch({ reset: true, source: 'search-prev-bootstrap' })
}
if (!messageSearchResults.value.length) return

const cur = Number(messageSearchSelectedIndex.value || 0)
const prev = (cur - 1 + messageSearchResults.value.length) % messageSearchResults.value.length
messageSearchSelectedIndex.value = prev
await locateSearchHit(messageSearchResults.value[prev])
}
const openMessageSearch = async () => {
closeTimeSidebar()
messageSearchOpen.value = true
pendingMessageSearchFocus = true
ensureMessageSearchScopeValid()
logSearchPhase('message-search:open:start', {
  scope: String(messageSearchScope.value || 'conversation'),
  queryLength: String(messageSearchQuery.value || '').trim().length
})
await nextTick()
focusMessageSearchInput()
await fetchMessageSearchIndexStatus()
if (messageSearchHasCriteria.value) await runMessageSearch({ reset: true, source: 'open-search' })
logSearchPhase('message-search:open:end', {
  scope: String(messageSearchScope.value || 'conversation'),
  queryLength: String(messageSearchQuery.value || '').trim().length
})
}
watch(messageSearchScope, async (next, prev) => {
logSearchPhase('message-search-scope:change', {
  previous: String(prev || '').trim(),
  next: String(next || '').trim(),
  open: !!messageSearchOpen.value,
  queryLength: String(messageSearchQuery.value || '').trim().length
})
if (applyingSavedSearch || !messageSearchOpen.value) return
ensureMessageSearchScopeValid()
closeMessageSearchSenderDropdown()
messageSearchSender.value = ''
messageSearchSenderOptions.value = []
messageSearchSenderOptionsKey.value = ''
const version = searchFilterVersion
await fetchMessageSearchSenders()
if (version !== searchFilterVersion || applyingSavedSearch || !messageSearchOpen.value) return
messageSearchOffset.value = 0
messageSearchResults.value = []
messageSearchSelectedIndex.value = -1
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'scope-change' })
}
})

watch(messageSearchRenderType, async () => {
if (applyingSavedSearch || !messageSearchOpen.value) return
closeMessageSearchSenderDropdown()
messageSearchSenderOptions.value = []
await runMessageSearch({ reset: true, source: 'message-type-change' })
})

watch(messageSearchRangeDays, async (next, prev) => {
if (!applyingSavedSearch) savedSearchFixedBounds.value = null
logSearchPhase('message-search-range:change', {
  previous: String(prev || '').trim(),
  next: String(next || '').trim(),
  open: !!messageSearchOpen.value,
  queryLength: String(messageSearchQuery.value || '').trim().length
})
if (applyingSavedSearch || !messageSearchOpen.value) return
closeMessageSearchSenderDropdown()
messageSearchOffset.value = 0
messageSearchResults.value = []
messageSearchSelectedIndex.value = -1
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'range-change' })
}
})

watch(messageSearchSessionType, async (next, prev) => {
logSearchPhase('message-search-session-type:change', {
  previous: String(prev || '').trim(),
  next: String(next || '').trim(),
  open: !!messageSearchOpen.value,
  queryLength: String(messageSearchQuery.value || '').trim().length
})
if (applyingSavedSearch || !messageSearchOpen.value) return
if (String(messageSearchScope.value || '') !== 'global') return
closeMessageSearchSenderDropdown()
messageSearchSender.value = ''
messageSearchSenderOptions.value = []
messageSearchSenderOptionsKey.value = ''
const version = searchFilterVersion
await fetchMessageSearchSenders()
if (version !== searchFilterVersion || applyingSavedSearch || !messageSearchOpen.value) return
messageSearchOffset.value = 0
messageSearchResults.value = []
messageSearchSelectedIndex.value = -1
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'session-type-change' })
}
})

watch([messageSearchStartDate, messageSearchEndDate], async ([nextStart, nextEnd], [prevStart, prevEnd]) => {
if (!applyingSavedSearch) savedSearchFixedBounds.value = null
logSearchPhase('message-search-custom-range:change', {
  previousStart: String(prevStart || '').trim(),
  previousEnd: String(prevEnd || '').trim(),
  nextStart: String(nextStart || '').trim(),
  nextEnd: String(nextEnd || '').trim(),
  open: !!messageSearchOpen.value
})
if (applyingSavedSearch || !messageSearchOpen.value) return
if (String(messageSearchRangeDays.value || '') !== 'custom') return
closeMessageSearchSenderDropdown()
messageSearchOffset.value = 0
messageSearchResults.value = []
messageSearchSelectedIndex.value = -1
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'custom-range-change' })
}
})

watch(messageSearchSender, async (next, prev) => {
logSearchPhase('message-search-sender:change', {
  hadSender: !!prev,
  hasSender: !!next,
  open: !!messageSearchOpen.value,
  queryLength: String(messageSearchQuery.value || '').trim().length
})
if (applyingSavedSearch || !messageSearchOpen.value) return
messageSearchOffset.value = 0
messageSearchResults.value = []
messageSearchSelectedIndex.value = -1
if (messageSearchHasCriteria.value) {
  await runMessageSearch({ reset: true, source: 'sender-change' })
}
})

watch(messageSearchQuery, (next, prev) => {
logSearchPhase('message-search-query:change', {
  previousLength: String(prev || '').trim().length,
  nextLength: String(next || '').trim().length,
  open: !!messageSearchOpen.value
})
if (applyingSavedSearch || !messageSearchOpen.value) return
if (messageSearchDebounceTimer) clearTimeout(messageSearchDebounceTimer)
messageSearchDebounceTimer = null
const q = String(messageSearchQuery.value || '').trim()
if (!messageSearchHasCriteria.value) {
  ++messageSearchReqId
  messageSearchResults.value = []
  messageSearchHasMore.value = false
  messageSearchTotal.value = 0
  messageSearchLoading.value = false
  stopMessageSearchIndexPolling()
  logSearchPhase('message-search-query:debounce:skip-empty', {
    queryLength: q.length
  })
  return
}
logSearchPhase('message-search-query:debounce:scheduled', {
  queryLength: q.length,
  delayMs: 280
})
messageSearchDebounceTimer = setTimeout(() => {
  logSearchPhase('message-search-query:debounce:fire', {
    queryLength: String(messageSearchQuery.value || '').trim().length
  })
  runMessageSearch({ reset: true, source: 'query-debounce' })
}, 280)
})

watch(
() => selectedContact.value?.username,
async () => {
  logSearchPhase('message-search-selected-contact:change', {
    open: !!messageSearchOpen.value,
    scope: String(messageSearchScope.value || '').trim(),
    hasSelectedContact: !!selectedContact.value?.username
  })
  if (applyingSavedSearch || !messageSearchOpen.value) return
  if (String(messageSearchScope.value || '') !== 'conversation') return
  closeMessageSearchSenderDropdown()
  messageSearchSender.value = ''
  messageSearchSenderOptions.value = []
  messageSearchSenderOptionsKey.value = ''
  const version = searchFilterVersion
await fetchMessageSearchSenders()
if (version !== searchFilterVersion || applyingSavedSearch || !messageSearchOpen.value) return
  if (messageSearchHasCriteria.value) {
    await runMessageSearch({ reset: true, source: 'selected-contact-change' })
  }
}
)

watch(messageSearchOpen, (next, prev) => {
logSearchPhase('message-search-open:change', {
  previous: !!prev,
  next: !!next,
  queryLength: String(messageSearchQuery.value || '').trim().length,
  resultCount: Number(messageSearchResults.value?.length || 0)
})
})

watch(messageSearchResults, (next, prev) => {
const nextList = Array.isArray(next) ? next : []
const prevList = Array.isArray(prev) ? prev : []
logSearchPhase('message-search-results:change', {
  previousCount: prevList.length,
  nextCount: nextList.length,
  selectedIndex: Number(messageSearchSelectedIndex.value ?? -1)
})
})

const autoLoadReady = ref(true)

let timeSidebarScrollSyncRaf = null
const syncTimeSidebarSelectedDateFromScroll = () => {
if (!process.client) return
if (!timeSidebarOpen.value) return
if (!selectedContact.value) return

const c = messageContainerRef.value
if (!c) return

if (timeSidebarScrollSyncRaf) return
timeSidebarScrollSyncRaf = requestAnimationFrame(() => {
  timeSidebarScrollSyncRaf = null
  const containerRect = c.getBoundingClientRect()
  const targetY = containerRect.top + 24
  const els = c.querySelectorAll?.('[data-msg-id][data-create-time]') || []
  if (!els || !els.length) return

  // Rows follow document order, so find the first visible bottom with logarithmic layout reads.
  let low = 0
  let high = els.length - 1
  while (low < high) {
    const middle = Math.floor((low + high) / 2)
    if (els[middle].getBoundingClientRect().bottom >= targetY) high = middle
    else low = middle + 1
  }
  const chosen = els[low]
  const ts = Number(chosen?.getAttribute?.('data-create-time') || 0)
  const ds = _dateStrFromEpochSeconds(ts)
  if (!ds) return
  // Don't await inside rAF; keep scroll handler snappy.
  _applyTimeSidebarSelectedDate(ds, { syncMonth: true })
})
}

const contextAutoLoadTopReady = ref(true)
const contextAutoLoadBottomReady = ref(true)

const onMessageScrollInContextMode = async () => {
const c = messageContainerRef.value
if (!c) return
if (!searchContext.value?.active) return

const distBottom = c.scrollHeight - c.scrollTop - c.clientHeight

// Reset "ready" gates when user scrolls away from edges.
if (c.scrollTop > 160) contextAutoLoadTopReady.value = true
if (distBottom > 160) contextAutoLoadBottomReady.value = true

if (c.scrollTop <= 60 && contextAutoLoadTopReady.value && searchContext.value.hasMoreBefore && !searchContext.value.loadingBefore) {
  contextAutoLoadTopReady.value = false
  await loadMoreSearchContextBefore()
  return
}

if (distBottom <= 80 && contextAutoLoadBottomReady.value && searchContext.value.hasMoreAfter && !searchContext.value.loadingAfter) {
  contextAutoLoadBottomReady.value = false
  await loadMoreSearchContextAfter()
}
}

const onMessageScroll = async () => {
const c = messageContainerRef.value
if (!c) return
updateJumpToBottomState()
if (!selectedContact.value) return

// Keep the time sidebar selection in sync with the current viewport.
syncTimeSidebarSelectedDateFromScroll()
if (positioningMessage?.value) return

if (searchContext.value?.active) {
  await onMessageScrollInContextMode()
  return
}

const distanceFromBottom = Number(c.scrollHeight || 0) - Number(c.scrollTop || 0) - Number(c.clientHeight || 0)
if (hasPendingSnapshotUpdate?.() && distanceFromBottom <= 160 && !isViewingSearchResults()) {
  await onApplyPendingSnapshotUpdate?.()
  return
}

if (c.scrollTop > 300) {
  autoLoadReady.value = true
  return
}

if (c.scrollTop <= 240 && autoLoadReady.value && hasMoreMessages.value && !isLoadingMessages.value) {
  autoLoadReady.value = false
  await loadMoreMessages()
  await nextTick()
  const nextContainer = messageContainerRef.value
  if (nextContainer && nextContainer.scrollHeight <= nextContainer.clientHeight + 300) {
    autoLoadReady.value = true
  }
}
}

  const getSavedSearchCriteria = ({relative = false} = {}) => snapshotSearchCriteria({
    scope: messageSearchScope.value, username: selectedContact.value?.username || '',
    query: messageSearchQuery.value, retrieval_mode: messageSearchMode.value, render_types: messageSearchRenderType.value, relative,
    sender: messageSearchSender.value, session_type: messageSearchSessionType.value,
    range: messageSearchRangeDays.value, startDate: messageSearchStartDate.value,
    endDate: messageSearchEndDate.value, fixedBounds: savedSearchFixedBounds.value
  })
  const applySavedSearch = async (criteria) => {
    const account = selectedAccount.value
    const applicationId = ++savedSearchApplicationId
    const current = () => applicationId === savedSearchApplicationId && selectedAccount.value === account
    ++searchFilterVersion
    ++senderFacetRequestId
    messageSearchSenderLoading.value = false
    ++messageSearchReqId
    messageSearchLoading.value = false
    stopMessageSearchIndexPolling()
    applyingSavedSearch = true
    applyingSavedSearchId = applicationId
    if (messageSearchDebounceTimer) clearTimeout(messageSearchDebounceTimer)
    messageSearchDebounceTimer = null
    try {
      if (criteria.scope === 'conversation') {
        const contact = contacts.value.find(item => item.username === criteria.username)
        if (!contact) throw new Error('保存搜索中的会话不在当前账号中')
        await selectContact(contact)
        if (!current()) return
      }
      messageSearchOpen.value = true
      messageSearchScope.value = criteria.scope
      messageSearchQuery.value = criteria.query
      messageSearchMode.value = criteria.retrieval_mode
      messageSearchRenderType.value = criteria.render_types
      messageSearchSessionType.value = criteria.session_type
      messageSearchSender.value = criteria.sender
      messageSearchSenderOptions.value = []
      messageSearchSenderOptionsKey.value = ''
      messageSearchRangeDays.value = criteria.relative_days != null ? String(criteria.relative_days) : criteria.start_time !== null || criteria.end_time !== null ? 'custom' : ''
      messageSearchStartDate.value = searchBoundDate(criteria.start_time)
      messageSearchEndDate.value = searchBoundDate(criteria.end_time)
      savedSearchFixedBounds.value = criteria.relative_days != null ? null : {start_time:criteria.start_time,end_time:criteria.end_time}
      messageSearchRequestBounds = null
      messageSearchOffset.value = 0
      messageSearchTicket.value = ''
      messageSearchResults.value = []
      messageSearchHasMore.value = false
      messageSearchSelectedIndex.value = -1
      await nextTick()
    } finally { if (applicationId === applyingSavedSearchId) applyingSavedSearch = false }
    if (current()) await runMessageSearch({reset:true,source:'saved-search-apply'})
  }

  const resetSearchState = () => {
    closeMessageSearch()
    closeTimeSidebar()
    timeSidebarYear.value = null
    timeSidebarMonth.value = null
    _applyTimeSidebarMonthData({ counts: {}, max: 0, total: 0 })
    timeSidebarError.value = ''
    timeSidebarSelectedDate.value = ''
    messageSearchResults.value = []
    messageSearchOffset.value = 0
    messageSearchHasMore.value = false
    messageSearchBackendStatus.value = ''
    messageSearchTotal.value = 0
    messageSearchIndexInfo.value = null
    messageSearchSelectedIndex.value = -1
    searchContext.value = createEmptySearchContext()
    clearSenderFilter()
    highlightMessageId.value = ''
  }

  onMounted(() => {
    loadSearchHistory()
  })

  onUnmounted(() => {
    cancelTimeSidebarRequest()
    timeSidebarCache.clear()
    if (messageSearchDebounceTimer) clearTimeout(messageSearchDebounceTimer)
    messageSearchDebounceTimer = null
    stopMessageSearchIndexPolling()
    if (timeSidebarScrollSyncRaf) {
      cancelAnimationFrame(timeSidebarScrollSyncRaf)
      timeSidebarScrollSyncRaf = null
    }
  })

  return {
    getSavedSearchCriteria,
    applySavedSearch,
    savedSearchFixedBounds,
    senderFilter,
    senderFilterUsername,
    senderFilterDisplayName,
    senderFilterAvatar,
    senderFilterActive,
    setSenderFilter,
    toggleSenderFilter,
    clearSenderFilter,
    messageSearchOpen,
    messageSearchMode,
    messageSearchRenderType,
    messageSearchHasCriteria,
    messageSearchCoverage,
    changeSearchMode,
    openLocalSearchSettings,
    messageSearchQuery,
    messageSearchScope,
    messageSearchRangeDays,
    messageSearchSessionType,
    messageSearchSender,
    messageSearchSenderOptions,
    messageSearchSenderLoading,
    messageSearchSenderError,
    messageSearchSenderOptionsKey,
    messageSearchSenderDropdownOpen,
    messageSearchSenderDropdownRef,
    messageSearchSenderDropdownInputRef,
    messageSearchSenderDropdownQuery,
    messageSearchStartDate,
    messageSearchEndDate,
    messageSearchResults,
    minutesSearchSelection,
    messageSearchLoading,
    messageSearchError,
    messageSearchBackendStatus,
    messageSearchIndexInfo,
    messageSearchHasMore,
    messageSearchOffset,
    messageSearchTotal,
    messageSearchSelectedIndex,
    messageSearchInputRef,
    searchInputFocused,
    showAdvancedFilters,
    searchHistory,
    messageSearchIndexExists,
    messageSearchIndexReady,
    messageSearchIndexBuildStatus,
    messageSearchIndexBuildIndexed,
    messageSearchIndexMetaCount,
    messageSearchIndexProgressText,
    messageSearchIndexText,
    messageSearchIndexActionText,
    messageSearchIndexActionDisabled,
    messageSearchSenderDisabled,
    messageSearchSelectedSenderInfo,
    messageSearchSelectedSenderInitial,
    messageSearchSenderLabel,
    filteredMessageSearchSenderOptions,
    timeSidebarOpen,
    timeSidebarYear,
    timeSidebarMonth,
    timeSidebarCounts,
    timeSidebarMax,
    timeSidebarTotal,
    timeSidebarLoading,
    timeSidebarReady,
    timeSidebarError,
    timeSidebarSelectedDate,
    isJumpingToFirst,
    timeSidebarWeekdays,
    timeSidebarMonthLabel,
    timeSidebarYearOptions,
    timeSidebarActiveDays,
    timeSidebarCalendarCells,
    getMessageSearchHitAvatarUrl,
    getMessageSearchHitAvatarAlt,
    getMessageSearchHitAvatarInitial,
    closeMessageSearchSenderDropdown,
    ensureMessageSearchSendersLoaded,
    toggleMessageSearchSenderDropdown,
    selectMessageSearchSender,
    fetchMessageSearchIndexStatus,
    fetchMessageSearchSenders,
    onMessageSearchIndexAction,
    closeMessageSearch,
    closeTimeSidebar,
    loadTimeSidebarMonth,
    retryTimeSidebarMonth,
    toggleTimeSidebar,
    prevTimeSidebarMonth,
    nextTimeSidebarMonth,
    onTimeSidebarYearMonthChange,
    toggleMessageSearch,
    openMessageSearch,
    runMessageSearch,
    loadMoreSearchResults,
    exitSearchContext,
    locateSearchHit,
    locateByAnchorId,
    isViewingSearchResults,
    isBrowsingHistoryOrSearch,
    deferSnapshotWindow,
    refreshSnapshotWindow,
    prepareAnchorContext,
    locateByDate,
    jumpToConversationFirst,
    onTimeSidebarDayClick,
    loadMoreSearchContextAfter,
    loadMoreSearchContextBefore,
    onSearchHitPointerDown,
    onSearchHitClickCapture,
    onSearchHitClick,
    onSearchResultSenderClick,
    onSearchNext,
    onSearchPrev,
    syncTimeSidebarSelectedDateFromScroll,
    onMessageScrollInContextMode,
    onMessageScroll,
    clearSearchHistory,
    applySearchHistory,
    ensureMessageSearchScopeValid,
    resetSearchState
  }
}
