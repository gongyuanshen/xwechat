import { computed, nextTick, onUnmounted, ref, shallowRef, watch } from 'vue'
import { canSaveLibraryMessage } from './savedSearchCriteria'
import { imageQuality, readMediaBlob } from '~/utils/chatMediaActions'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { appAlert } from '~/composables/useAppDialog'
import { isAbortError } from '~/utils/abort'
import {
  formatFileSize,
  formatMessageFullTime,
  formatMessageTime,
  formatTimeDivider,
  getVoiceDurationInSeconds,
  getVoiceWidth
} from '~/lib/chat/formatters'
import { createPerfTrace, isChatPerfLoggingEnabled, logPerfChannel } from '~/lib/chat/perf-logger'
import {
  buildImageGroupKey,
  deriveImageGroupMessages,
  findImageGroupKeyByMessageId
} from '~/lib/chat/image-groups'
import { createMessageNormalizer, dedupeMessagesById } from '~/lib/chat/message-normalizer'
import { PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT } from '~/lib/voice-transcript-invalidation'
import {
  confirmedReviewOperation,
  extractSendErrorMeta,
  mapBackendStatusToReceiptState,
  reconcileOptimisticWithSynced
} from '~/utils/sendReceipt'
import { makeSessionDraftKey } from '~/utils/nativeSendHelpers'

const DEFAULT_CHAT_SOURCE = 'auto'
const IMAGE_GROUP_LAYOUT_DURATION_MS = 250
const IMAGE_GROUP_LAYOUT_EASING = 'cubic-bezier(0.2, 0, 0, 1)'
const VOICE_DISPATCH_TOKEN = Symbol('voiceDispatchToken')

const voiceErrorDetail = (error) => error?.data?.detail || error?.detail || {}

const LOCAL_MEDIA_PREVIEW_PATHS = new Set([
  '/chat/media/image',
  '/chat/media/emoji',
  '/chat/media/video',
  '/chat/media/video_thumb'
])
const LOCAL_VIDEO_PREVIEW_PATH_RE = /^\/chat\/media\/video\/preview\/[a-f0-9]{64}$/

export const formatPreviewImageSaveLabel = (label) => {
  const text = String(label || '').trim()
  if (!text) return '另存为'
  return text === '画质未知' ? '保存图片（画质未知）' : `保存${text}`
}

export const resolveScopedLocalMediaApiUrl = (
  rawUrl,
  { account = '', username = '', apiBase = '/api', allowVideoPreview = false } = {}
) => {
  const trimmed = String(rawUrl || '').trim()
  if (!trimmed || trimmed.startsWith('//') || typeof window === 'undefined') return ''
  let base
  let source
  try {
    base = new URL(apiBase || '/api', window.location.href)
    source = new URL(trimmed, window.location.href)
  } catch {
    return ''
  }
  if (source.origin !== base.origin) return ''
  const basePath = base.pathname.replace(/\/$/, '')
  if (!source.pathname.startsWith(`${basePath}/`)) return ''
  const subPath = source.pathname.slice(basePath.length)
  const isVideoPreview = allowVideoPreview && LOCAL_VIDEO_PREVIEW_PATH_RE.test(subPath)
  if (!LOCAL_MEDIA_PREVIEW_PATHS.has(subPath) && !isVideoPreview) return ''
  const acc = String(account || '').trim()
  const user = String(username || '').trim()
  const accounts = source.searchParams.getAll('account')
  if (!acc || accounts.length !== 1 || accounts[0] !== acc) return ''
  const usernames = source.searchParams.getAll('username')
  if (isVideoPreview) {
    if (usernames.length > 1 || (usernames.length === 1 && usernames[0] !== user)) return ''
  } else if (!user || usernames.length !== 1 || usernames[0] !== user) {
    return ''
  }
  const normalizedPath = source.pathname.startsWith('/api/') ? source.pathname : `/api${subPath}`
  return `${normalizedPath}${source.search}`
}

export const loadVerifiedChatImageAsset = async ({
  item,
  account = '',
  username = '',
  apiBase = '/api',
  signal
} = {}) => {
  const base = new URL(apiBase || '/api', window.location.href)
  const source = new URL(String(item?.url || '').trim(), window.location.href)
  if (source.origin !== base.origin || source.pathname !== `${base.pathname.replace(/\/$/, '')}/chat/media/image`) {
    return { isLocalImage: false, url: String(item?.url || '').trim() }
  }
  const acc = String(account || '').trim()
  const user = String(username || '').trim()
  const accounts = source.searchParams.getAll('account')
  const usernames = source.searchParams.getAll('username')
  if (!acc || !user || accounts.length !== 1 || usernames.length !== 1 || accounts[0] !== acc || usernames[0] !== user) {
    throw new Error('图片不属于当前账号或会话')
  }
  const anchorCandidate = String(item?.messageId || item?.id || '').trim()
  if (canSaveLibraryMessage({ id: anchorCandidate })) {
    source.searchParams.set('anchor', anchorCandidate)
  }
  const response = await fetch(source, { signal, cache: 'no-store' })
  const blob = await readMediaBlob(response)
  if (signal?.aborted) return { isLocalImage: true, aborted: true, asset: null }
  const variant = response.headers.get('X-Image-Variant')
  const label = imageQuality(variant)
  if (!blob.type.startsWith('image/')) throw new Error('图片版本或格式无效')
  const url = URL.createObjectURL(blob)
  if (signal?.aborted) {
    URL.revokeObjectURL(url)
    return { isLocalImage: true, aborted: true, asset: null }
  }
  const apiUrl = source.pathname.startsWith('/api/') ? `${source.pathname}${source.search}` : ''
  return {
    isLocalImage: true,
    aborted: false,
    asset: {
      account: acc,
      username: user,
      id: String(item?.id || ''),
      messageId: canSaveLibraryMessage({ id: anchorCandidate }) ? anchorCandidate : '',
      signal,
      url,
      blob,
      label,
      apiUrl,
      variant
    }
  }
}

export const clearProjectVoiceTranscripts = (loadedConversations) => {
  if (!loadedConversations || typeof loadedConversations !== 'object') return
  for (const list of Object.values(loadedConversations)) {
    if (!Array.isArray(list)) continue
    for (const message of list) {
      const model = String(message?.voiceTranscriptModel || '').trim().toLowerCase()
      const status = String(message?.voiceTranscriptStatus || '').trim().toLowerCase()
      if (model === 'wechat-native') continue
      if (!model && status !== 'loading') continue
      message.voiceTranscript = ''
      message.voiceTranscriptStatus = 'idle'
      message.voiceTranscriptError = ''
      message.voiceTranscriptLanguage = ''
      message.voiceTranscriptModel = ''
    }
  }
}

export const useChatMessages = ({
  api,
  apiBase,
  selectedAccount,
  selectedContact,
  privacyMode,
  searchContext,
  senderFilter = null,
  suspended = null,
  onSnapshotChanged,
  onSendReceiptChanged
}) => {
  const activeSenderFilter = senderFilter || ref(null)
  const senderFilterUsername = computed(() => String(activeSenderFilter.value?.username || '').trim())
  const outgoingOperationsBySession = ref({})
  const reconciledReceiptsByMsgId = ref({})
  const sendOperationsError = ref('')
  let pendingLedgerLoad
  const messagePageSize = 50
  const messageTypeFilterScanPageSize = 640

  const allMessages = ref({})
  const messagesMeta = ref({})
  const isLoadingMessages = ref(false)
  const messagesError = ref('')
  const messageContainerRef = ref(null)
  const messageWindow = shallowRef(null)
  const positioningMessage = shallowRef(null)
  const activeMessagesFor = ref('')
  const showJumpToBottom = ref(false)
  let lastRenderMessagesFingerprint = ''
  let messageLoadSeq = 0
  let messageLoadController = null
  let messageLoadTargetUsername = ''
  let projectTranscriptRevision = 0

  const abortMessageLoad = () => {
    messageLoadSeq += 1
    isLoadingMessages.value = false
    const controller = messageLoadController
    messageLoadController = null
    messageLoadTargetUsername = ''
    if (!controller || controller.signal.aborted) return
    try { controller.abort() } catch {}
  }

  const isDesktopRenderer = () => {
    if (!process.client || typeof window === 'undefined') return false
    return !!window.wechatDesktop?.__brand
  }

  const previewImageUrl = ref(null)
  const previewImageLoading = ref(false)
  const previewImageError = ref('')
  const previewImageAsset = shallowRef(null)
  let previewRequest
  let largeRequest
  let resourceRequest
  const previewImageItems = ref([])
  const previewImageIndex = ref(-1)
  const previewVideoUrl = ref(null)
  const previewVideoSourceUrl = ref(null)
  const previewVideoPosterUrl = ref('')
  const previewVideoId = ref('')
  const previewVideoError = ref('')
  const previewVideoGenerating = ref(false)
  const previewVideoNotice = ref('')
  let videoPreviewSequence = 0
  let videoPreviewController = null
  const localPreviewVideoSource = computed(() => {
    if (!previewVideoSourceUrl.value || typeof window === 'undefined') return null
    try {
      const base = new URL(apiBase, window.location.href)
      const source = new URL(previewVideoSourceUrl.value, window.location.href)
      return source.origin === base.origin
        && source.pathname === `${base.pathname.replace(/\/$/, '')}/chat/media/video`
        ? source : null
    } catch {
      return null
    }
  })
  const canGenerateVideoPreview = computed(() => !!(
    localPreviewVideoSource.value && !previewVideoGenerating.value
    && previewVideoUrl.value === previewVideoSourceUrl.value
    && (previewVideoError.value || previewVideoNotice.value)
  ))

  const resourceSidebarOpen = ref(false)
  const resourceTimeGroup = ref('day')
  const resourceItems = ref([])
  const resourceLoading = ref(false)
  const resourceError = ref('')
  const resourceHasMore = ref(true)
  const resourceOffset = ref(0)
  const resourcePageSize = 32
  let resourceScrollCheckScheduled = false

  const voiceRefs = new Map()
  const currentPlayingVoice = ref(null)
  const playingVoiceId = ref(null)
  const pendingVoiceStarts = shallowRef(new Map())
  const voiceTranscriptionStatus = ref(null)
  const voiceTranscriptionStatusLoading = ref(false)
  let voiceTranscriptionStatusPromise = null
  const voiceTranscriptionStatusKnown = computed(() => !!voiceTranscriptionStatus.value)
  const voiceTranscriptionAvailable = computed(() => voiceTranscriptionStatus.value?.available === true)
  const voiceTranscriptionUnavailableReason = computed(() => String(
    voiceTranscriptionStatus.value?.reason || '本地语音模型尚未准备好。'
  ).trim())

  const refreshVoiceTranscriptionStatus = async ({ force = false } = {}) => {
    if (!force && voiceTranscriptionStatus.value) return voiceTranscriptionStatus.value
    if (voiceTranscriptionStatusPromise) return await voiceTranscriptionStatusPromise
    voiceTranscriptionStatusLoading.value = true
    voiceTranscriptionStatusPromise = (async () => {
      try {
        voiceTranscriptionStatus.value = await api.getVoiceTranscriptionStatus()
      } catch (error) {
        voiceTranscriptionStatus.value = {
          available: false,
          reason: String(error?.message || '无法读取本地语音转文字状态').trim()
        }
        throw error
      } finally {
        voiceTranscriptionStatusLoading.value = false
        voiceTranscriptionStatusPromise = null
      }
      return voiceTranscriptionStatus.value
    })()
    return await voiceTranscriptionStatusPromise
  }


  const highlightServerIdStr = ref('')
  const highlightMessageId = ref('')
  const expandedImageGroupKeys = ref(new Set())
  const imageGroupActiveItemIds = ref(new Map())
  const activeImageGroupTransitionKey = ref('')
  const imageGroupTransitioning = ref(false)
  let highlightTimer = null
  let activeImageGroupAnimations = []
  let activeImageGroupMotionCleanups = []
  let imageGroupTransitionSequence = 0

  const messageTypeFilter = ref('all')
  const localMediaVersion = ref(0)
  const largeImagePreferences = ref({})
  const messageTypeFilterOptions = [
    { value: 'all', label: '全部' },
    { value: 'text', label: '文本' },
    { value: 'image', label: '图片' },
    { value: 'emoji', label: '表情' },
    { value: 'video', label: '视频' },
    { value: 'voice', label: '语音' },
    { value: 'file', label: '文件' },
    { value: 'link', label: '链接' },
    { value: 'quote', label: '引用' },
    { value: 'chatHistory', label: '聊天记录' },
    { value: 'transfer', label: '转账' },
    { value: 'redPacket', label: '红包' },
    { value: 'location', label: '位置' },
    { value: 'voip', label: '通话' },
    { value: 'system', label: '系统' }
  ]

  const normalizeMessage = createMessageNormalizer({
    apiBase,
    getSelectedAccount: () => selectedAccount.value,
    getSelectedContact: () => selectedContact.value,
    getLocalMediaVersion: () => localMediaVersion.value,
    shouldPreferLargeImage: (message) => shouldPreferLargeImageByPreference(message),
    getLargeImageVersion: (message) => getLargeImagePreferenceVersion(message)
  })

  const getLargeImagePreferenceStorageKey = () => {
    const account = String(selectedAccount.value || '').trim()
    const username = String(selectedContact.value?.username || '').trim()
    if (!account || !username) return ''
    return `wechatda:large_image_preferences:${account}:${username}`
  }

  const makeLargeImagePreferenceKeys = (message) => {
    const keys = []
    const serverId = String(message?.serverIdStr || message?.serverId || '').trim()
    const md5 = String(message?.imageMd5 || '').trim().toLowerCase()
    const fileId = String(message?.imageFileId || '').trim()
    const id = String(message?.id || '').trim()
    const localId = Number(message?.localId || 0)
    if (serverId) keys.push(`server:${serverId}`)
    if (md5) keys.push(`md5:${md5}`)
    if (fileId) keys.push(`file:${fileId}`)
    if (id) keys.push(`id:${id}`)
    if (localId) keys.push(`local:${localId}`)
    return keys
  }

  const MAX_CACHED_CONVERSATIONS = 16
  const cachedConversationOrder = []
  let loadedLargeImagePrefKey = ''
  let loadedLargeImagePrefRaw = null

  const touchAndTrimConversationCache = (username) => {
    const key = String(username || '').trim()
    const currentKeys = new Set([
      ...Object.keys(allMessages.value || {}),
      ...Object.keys(messagesMeta.value || {}),
    ])
    for (let i = cachedConversationOrder.length - 1; i >= 0; i -= 1) {
      if (!currentKeys.has(cachedConversationOrder[i])) {
        cachedConversationOrder.splice(i, 1)
      }
    }
    const tracked = new Set(cachedConversationOrder)
    for (const existingKey of currentKeys) {
      if (existingKey && existingKey !== key && !tracked.has(existingKey)) {
        cachedConversationOrder.unshift(existingKey)
        tracked.add(existingKey)
      }
    }
    if (key && currentKeys.has(key)) {
      const existingIdx = cachedConversationOrder.indexOf(key)
      if (existingIdx >= 0) cachedConversationOrder.splice(existingIdx, 1)
      cachedConversationOrder.push(key)
    }

    const pinned = new Set([
      key,
      String(selectedContact.value?.username || '').trim(),
      String(searchContext.value?.username || '').trim(),
    ].filter(Boolean))

    let nextMessages = null
    let nextMeta = null
    while (cachedConversationOrder.length > MAX_CACHED_CONVERSATIONS) {
      const evictIdx = cachedConversationOrder.findIndex((item) => !pinned.has(item))
      if (evictIdx < 0) break
      const [evicted] = cachedConversationOrder.splice(evictIdx, 1)
      if (!evicted) continue
      if (Object.prototype.hasOwnProperty.call(allMessages.value, evicted)) {
        if (!nextMessages) nextMessages = { ...allMessages.value }
        delete nextMessages[evicted]
      }
      if (Object.prototype.hasOwnProperty.call(messagesMeta.value, evicted)) {
        if (!nextMeta) nextMeta = { ...messagesMeta.value }
        delete nextMeta[evicted]
      }
    }
    if (nextMessages) allMessages.value = nextMessages
    if (nextMeta) messagesMeta.value = nextMeta
  }

  const loadLargeImagePreferences = ({ force = false } = {}) => {
    if (!process.client || typeof window === 'undefined') {
      largeImagePreferences.value = {}
      loadedLargeImagePrefKey = ''
      loadedLargeImagePrefRaw = null
      return {}
    }
    const key = getLargeImagePreferenceStorageKey()
    if (!key) {
      largeImagePreferences.value = {}
      loadedLargeImagePrefKey = ''
      loadedLargeImagePrefRaw = null
      return {}
    }
    try {
      const raw = window.localStorage.getItem(key)
      if (!force && key === loadedLargeImagePrefKey && raw === loadedLargeImagePrefRaw) {
        return largeImagePreferences.value
      }
      if (!raw || raw === '{}') {
        largeImagePreferences.value = {}
        loadedLargeImagePrefKey = key
        loadedLargeImagePrefRaw = raw
        return largeImagePreferences.value
      }
      const parsed = JSON.parse(raw)
      largeImagePreferences.value = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
      loadedLargeImagePrefKey = key
      loadedLargeImagePrefRaw = raw
    } catch {
      largeImagePreferences.value = {}
      loadedLargeImagePrefKey = key
      loadedLargeImagePrefRaw = null
    }
    return largeImagePreferences.value
  }

  const saveLargeImagePreferences = () => {
    if (!process.client || typeof window === 'undefined') return
    const key = getLargeImagePreferenceStorageKey()
    if (!key) return
    try {
      const serialized = JSON.stringify(largeImagePreferences.value || {})
      window.localStorage.setItem(key, serialized)
      loadedLargeImagePrefKey = key
      loadedLargeImagePrefRaw = serialized
    } catch {}
  }

  const getLargeImagePreferenceValue = (message) => {
    const prefs = largeImagePreferences.value || {}
    for (const key of makeLargeImagePreferenceKeys(message)) {
      const value = Number(prefs[key] || 0)
      if (value > 0) return value
    }
    return 0
  }

  const shouldPreferLargeImageByPreference = (message) => getLargeImagePreferenceValue(message) > 0
  const getLargeImagePreferenceVersion = (message) => getLargeImagePreferenceValue(message) || localMediaVersion.value

  const rememberLargeImagePreference = (message, triedAt = Date.now()) => {
    const keys = makeLargeImagePreferenceKeys(message)
    if (!keys.length) return
    const stamp = Number(triedAt || Date.now())
    const next = { ...(largeImagePreferences.value || {}) }
    for (const key of keys) next[key] = stamp
    largeImagePreferences.value = next
    saveLargeImagePreferences()
  }

  loadLargeImagePreferences()

  const bumpLocalMediaVersion = () => {
    localMediaVersion.value = (localMediaVersion.value + 1) % 1000000000
    return localMediaVersion.value
  }

  const renormalizeLoadedMessages = (username) => {
    const key = String(username || '').trim()
    if (!key) return
    const existing = allMessages.value[key]
    if (!Array.isArray(existing) || !existing.length) return

    loadLargeImagePreferences()
    const refreshed = hydrateQuoteImageUrls(dedupeMessagesById(existing.map((message) => {
      const normalized = normalizeMessage(message)
      return {
        ...message,
        ...normalized,
        _emojiDownloading: !!message?._emojiDownloading,
        _emojiDownloaded: typeof message?._emojiDownloaded === 'boolean' ? message._emojiDownloaded : normalized._emojiDownloaded,
        _imageLargeLoading: !!message?._imageLargeLoading,
        _imageLargeError: String(message?._imageLargeError || ''),
        _imageLargeLastTriedAt: Number(message?._imageLargeLastTriedAt || 0),
        _quoteImageError: false,
        _quoteThumbError: false
      }
    })))

    allMessages.value = {
      ...allMessages.value,
      [key]: refreshed
    }
  }

  const messages = computed(() => {
    if (!selectedContact.value) return []
    return allMessages.value[selectedContact.value.username] || []
  })

  const hasMoreMessages = computed(() => {
    if (!selectedContact.value) return false
    const key = selectedContact.value.username
    const meta = messagesMeta.value[key]
    if (!meta) return false
    if (meta.hasMore != null) return !!meta.hasMore
    const total = Number(meta.total || 0)
    const loaded = messages.value.length
    return total > loaded
  })

  const reverseMessageSides = ref(false)
  const reverseSidesStorageKey = computed(() => {
    const account = String(selectedAccount.value || '').trim()
    const username = String(selectedContact.value?.username || '').trim()
    if (account && username) return `wechatda:reverse_message_sides:${account}:${username}`
    return 'wechatda:reverse_message_sides:global'
  })

  const clearReverseMessageSides = () => {
    reverseMessageSides.value = false
    if (!process.client) return
    try {
      localStorage.removeItem(reverseSidesStorageKey.value)
    } catch {}
  }

  watch(reverseSidesStorageKey, () => clearReverseMessageSides(), { immediate: true })

  const toggleReverseMessageSides = () => {
    clearReverseMessageSides()
  }

  const getCurrentSessionKey = () => makeSessionDraftKey(
    selectedAccount.value,
    selectedContact.value?.username
  )

  const getSessionOutgoingList = (account, username) => {
    const key = makeSessionDraftKey(account, username)
    if (!key) return []
    const list = outgoingOperationsBySession.value[key]
    return Array.isArray(list) ? list : []
  }

  const setSessionOutgoingList = (account, username, nextList) => {
    const key = makeSessionDraftKey(account, username)
    if (!key) return
    outgoingOperationsBySession.value = {
      ...outgoingOperationsBySession.value,
      [key]: nextList
    }
  }

  const registerOptimisticOutgoing = ({
    account,
    username,
    intentId,
    content,
    quote = null,
    mentions = []
  }) => {
    const acc = String(account || selectedAccount.value || '').trim()
    const user = String(username || selectedContact.value?.username || '').trim()
    const id = String(intentId || '').trim()
    if (!acc || !user || !id) return null
    const nowSec = Math.floor(Date.now() / 1000)
    const entry = {
      key: `optimistic:${id}`,
      intentId: id,
      operationId: '',
      account: acc,
      username: user,
      content: String(content ?? ''),
      quote: quote ? { ...quote } : null,
      mentions: Array.isArray(mentions) ? mentions.map((m) => ({ ...m })) : [],
      createTime: nowSec,
      localId: 0,
      serverMessageId: '',
      receiptState: 'waiting_send',
      stage: 'client.queued',
      errorCode: '',
      errorMessage: '',
      reviewResolution: '',
      reviewBusy: '',
      reviewError: '',
      resending: false
    }
    const existing = getSessionOutgoingList(acc, user).filter((item) => item.intentId !== id)
    setSessionOutgoingList(acc, user, [...existing, entry])
    void nextTick(() => {
      if (String(selectedContact.value?.username || '').trim() === user) {
        scrollToBottom()
      }
    })
    return entry
  }

  const updateOptimisticOutgoing = (account, username, intentOrOpId, patch = {}) => {
    const acc = String(account || selectedAccount.value || '').trim()
    const user = String(username || selectedContact.value?.username || '').trim()
    const target = String(intentOrOpId || '').trim()
    if (!acc || !user || !target) return null
    const current = getSessionOutgoingList(acc, user)
    let updatedItem = null
    const next = current.map((item) => {
      if (item.intentId !== target && item.operationId !== target && item.key !== target) return item
      updatedItem = { ...item, ...patch }
      return updatedItem
    })
    if (updatedItem) setSessionOutgoingList(acc, user, next)
    return updatedItem
  }

  const dismissOptimisticOutgoing = (account, username, keyOrId) => {
    const acc = String(account || selectedAccount.value || '').trim()
    const user = String(username || selectedContact.value?.username || '').trim()
    const target = String(keyOrId || '').trim()
    if (!acc || !user || !target) return
    const current = getSessionOutgoingList(acc, user)
    const next = current.filter((item) => {
      const matches = item.key === target || item.intentId === target || item.operationId === target
      if (!matches) return true
      // Never silently dismiss an unresolved needs_review operation.
      return item.receiptState === 'needs_review'
    })
    if (next.length !== current.length) {
      setSessionOutgoingList(acc, user, next)
    }
  }

  const normalizeBackendOperationToOutgoing = (op) => {
    if (!op || typeof op !== 'object') return null
    const operationId = String(op.operation_id || '').trim()
    const intentId = String(op.intent_id || '').trim()
    if (!operationId && !intentId) return null
    const receiptState = mapBackendStatusToReceiptState({
      status: op.status,
      confirmation: op.confirmation,
      needsReview: !!op.needs_review,
      errorCode: op.error_code || '',
      resolution: op.review_resolution || ''
    })
    return {
      key: intentId ? `optimistic:${intentId}` : `op:${operationId}`,
      intentId,
      operationId,
      account: String(op.account || '').trim(),
      username: String(op.username || '').trim(),
      content: '',
      quote: null,
      mentions: [],
      createTime: Math.floor(Number(op.created_at || Date.now() / 1000)),
      localId: Number(op.local_id || 0),
      serverMessageId: String(op.server_message_id || '').trim(),
      receiptState,
      stage: String(op.status || '').trim(),
      errorCode: receiptState === 'local_outgoing_observed' && op.review_resolution === 'observed_sent'
        ? '' : String(op.error_code || '').trim(),
      errorMessage: receiptState === 'needs_review'
        ? '该次原生发送已进入提交阶段但结果未明，请先在微信客户端核对'
        : (op.review_resolution === 'confirmed_not_sent' ? '已人工确认未发出（未自动重发，可按需手动重发）' : ''),
      reviewResolution: String(op.review_resolution || '').trim(),
      reviewBusy: '',
      reviewError: '',
      resending: false
    }
  }

  const mergeBackendReceipts = (account, username, ops) => {
    const merged = [...getSessionOutgoingList(account, username)]
    for (const rawOp of ops) {
      const normalized = normalizeBackendOperationToOutgoing(rawOp)
      if (!normalized || normalized.account !== account || normalized.username !== username) {
        throw new Error('发送账本回执不属于当前会话')
      }
      const idx = merged.findIndex(item =>
        (normalized.operationId && item.operationId === normalized.operationId)
        || (normalized.intentId && item.intentId === normalized.intentId))
      if (idx < 0) {
        merged.push(normalized)
        continue
      }
      const prev = merged[idx]
      // A read started before a manual review may contain the old unknown state.
      if (prev.reviewResolution && !normalized.reviewResolution) continue
      merged[idx] = {
        ...prev,
        operationId: normalized.operationId || prev.operationId,
        intentId: normalized.intentId || prev.intentId,
        localId: normalized.localId || prev.localId,
        serverMessageId: normalized.serverMessageId || prev.serverMessageId,
        receiptState: normalized.receiptState,
        stage: normalized.stage,
        errorCode: normalized.errorCode,
        errorMessage: normalized.errorMessage,
        reviewResolution: normalized.reviewResolution,
      }
    }
    setSessionOutgoingList(account, username, merged)
    reconcileSessionOutgoingWithSynced(account, username, allMessages.value[username] || [])
  }

  const refreshLedgerReceipt = async (account, username, intentId, signal) => {
    const current = () => !signal?.aborted && selectedAccount.value === account && selectedContact.value?.username === username
    if (!current()) return
    try {
      const resp = await api.listChatSendOperations({ account, username, intent_id: intentId, limit: 1, signal })
      if (!current()) return
      const op = resp?.operations?.[0]
      if (!op || op.account !== account || op.username !== username || op.intent_id !== intentId) {
        throw new Error('发送账本没有返回当前会话的同步回执')
      }
      mergeBackendReceipts(account, username, [op])
      sendOperationsError.value = ''
    } catch (error) {
      if (current()) sendOperationsError.value = extractSendErrorMeta(error, '同步发送回执失败').message
    }
  }

  const loadSessionSendOperations = async (accountArg = null, usernameArg = null) => {
    if (typeof api?.listChatSendOperations !== 'function') return []
    const acc = String(accountArg ?? selectedAccount.value ?? '').trim()
    const user = String(usernameArg ?? selectedContact.value?.username ?? '').trim()
    if (!acc || !user) return []
    pendingLedgerLoad?.abort()
    pendingLedgerLoad = new AbortController()
    const { signal } = pendingLedgerLoad
    const current = () => !signal.aborted && selectedAccount.value === acc && selectedContact.value?.username === user
    sendOperationsError.value = ''
    try {
      const resp = await api.listChatSendOperations({
        account: acc,
        username: user,
        needs_review: true,
        limit: 50,
        signal
      })
      if (!current()) return []
      if (!Array.isArray(resp?.operations)) throw new Error('待核实发送账本格式无效')
      const ops = resp.operations
      mergeBackendReceipts(acc, user, ops)
      // A window that was away may have missed an invalidation; absence is not a verdict.
      const stillPending = new Set(ops.map(op => op.intent_id))
      for (const item of getSessionOutgoingList(acc, user)) {
        if (!current()) return []
        if (item.receiptState === 'needs_review' && item.intentId && !stillPending.has(item.intentId)) {
          await refreshLedgerReceipt(acc, user, item.intentId, signal)
        }
      }
      return ops
    } catch (error) {
      if (current()) sendOperationsError.value = extractSendErrorMeta(error, '读取待核实发送记录失败').message
      return []
    }
  }

  const reviewSendOperation = async ({ account = null, username = null, operationId, intentId = '', resolution, note = '' }) => {
    const acc = String(account || selectedAccount.value || '').trim()
    const user = String(username || selectedContact.value?.username || '').trim()
    const opId = String(operationId || '').trim()
    if (!acc || !user || !opId) {
      throw new Error('缺少待核销的操作 ID')
    }
    if (resolution !== 'observed_sent' && resolution !== 'confirmed_not_sent') {
      throw new Error('无效的人工核销结论')
    }
    if (typeof api?.reviewChatSendOperation !== 'function') {
      throw new Error('当前客户端未接入人工核销接口')
    }

    const matchTarget = opId || intentId
    updateOptimisticOutgoing(acc, user, matchTarget, {
      reviewBusy: resolution,
      reviewError: ''
    })

    try {
      const resp = await api.reviewChatSendOperation(opId, { resolution, ...(note ? { note } : {}) })
      const op = confirmedReviewOperation(resp, {
        account: acc, username: user, operationId: opId, intentId, resolution
      })
      updateOptimisticOutgoing(acc, user, matchTarget, {
        operationId: op.operation_id,
        intentId: op.intent_id,
        receiptState: mapBackendStatusToReceiptState({ status: op.status, resolution }),
        stage: op.status,
        reviewResolution: op.review_resolution,
        errorCode: resolution === 'observed_sent' ? '' : String(op.error_code || ''),
        errorMessage: resolution === 'observed_sent' ? '' : '已人工确认未发出（未自动重发，可按需手动重发）',
        reviewBusy: '',
        reviewError: ''
      })
      onSendReceiptChanged?.(acc, user, op.intent_id)
      return resp
    } catch (error) {
      const meta = extractSendErrorMeta(error, '提交人工核销失败')
      updateOptimisticOutgoing(acc, user, matchTarget, {
        reviewBusy: '',
        reviewError: meta.code ? `${meta.code}：${meta.message}` : meta.message
      })
      throw error
    }
  }

  const reconcileSessionOutgoingWithSynced = (account, username, syncedList) => {
    const key = makeSessionDraftKey(account, username)
    if (!key) return
    const current = outgoingOperationsBySession.value[key]
    if (!Array.isArray(current) || !current.length) return
    const { remainingOptimistic, matchedReceiptsByMsgId } = reconcileOptimisticWithSynced(current, syncedList)
    if (matchedReceiptsByMsgId.size > 0) {
      const nextMap = { ...reconciledReceiptsByMsgId.value }
      for (const [msgId, meta] of matchedReceiptsByMsgId.entries()) {
        nextMap[`${key}::${msgId}`] = meta
      }
      reconciledReceiptsByMsgId.value = nextMap
    }
    if (remainingOptimistic.length !== current.length) {
      setSessionOutgoingList(account, username, remainingOptimistic)
    }
  }

  const activeSessionOutgoingOperations = computed(() => {
    const key = getCurrentSessionKey()
    if (!key) return []
    const list = outgoingOperationsBySession.value[key]
    if (!Array.isArray(list) || !list.length) return []
    const { remainingOptimistic } = reconcileOptimisticWithSynced(list, messages.value || [])
    return remainingOptimistic
  })

  const activeSessionNeedsReviewOperations = computed(() => (
    activeSessionOutgoingOperations.value.filter((item) => item.receiptState === 'needs_review')
  ))

  const getMessageSendReceipt = (message) => {
    if (!message || typeof message !== 'object') return null
    if (message._optimistic && message._sendReceipt) return message._sendReceipt
    const key = getCurrentSessionKey()
    const id = String(message.id || '').trim()
    if (!key || !id) return null
    return reconciledReceiptsByMsgId.value[`${key}::${id}`] || null
  }

  const buildOptimisticDisplayMessage = (item) => {
    const isGroup = !!selectedContact.value?.isGroup || String(selectedContact.value?.username || '').endsWith('@chatroom')
    const hasQuote = !!item.quote
    const redactedPlaceholder = item.receiptState === 'needs_review'
      ? '（待核实发送操作，正文已脱敏未落盘）'
      : item.reviewResolution === 'confirmed_not_sent'
        ? '（已核实未发出的发送操作，正文已脱敏未落盘）'
        : item.reviewResolution === 'observed_sent'
          ? '（已核实发出的发送操作，正文已脱敏未落盘）'
          : '（历史发送操作，正文已脱敏未落盘）'
    const displayContent = item.content || redactedPlaceholder
    return {
      id: item.key,
      localId: Number(item.localId || 0),
      serverId: item.serverMessageId || 0,
      serverIdStr: String(item.serverMessageId || ''),
      type: hasQuote ? 49 : 1,
      sender: '我',
      senderUsername: String(selectedAccount.value || ''),
      senderDisplayName: '',
      senderEnterpriseName: '',
      content: displayContent,
      time: formatMessageTime(item.createTime),
      fullTime: formatMessageFullTime(item.createTime),
      createTime: Number(item.createTime || 0),
      isSent: true,
      isRevoked: false,
      renderType: hasQuote ? 'quote' : 'text',
      quoteTitle: hasQuote ? String(item.quote.display_name || '') : '',
      quoteContent: hasQuote ? String(item.quote.text || '') : '',
      quoteServerId: hasQuote ? String(item.quote.server_id || '') : '',
      quoteType: hasQuote ? '1' : '',
      atUsers: [],
      atUsernames: Array.isArray(item.mentions) ? item.mentions.map((m) => m.member_id) : [],
      isGroup,
      avatar: null,
      avatarColor: '#4B5563',
      _optimistic: true,
      _sendReceipt: item,
      sendReceipt: {
        state: item.receiptState,
        status: item.stage || item.receiptState,
        operationId: item.operationId,
        intentId: item.intentId,
        serverMessageId: item.serverMessageId,
        errorCode: item.errorCode,
        errorMessage: item.errorMessage
      }
    }
  }

  const renderMessages = computed(() => {
    const list = messages.value || []
    const reverseSides = !!reverseMessageSides.value
    const expansionFingerprint = Array.from(expandedImageGroupKeys.value).sort().join('|')
    const pendingItems = (!searchContext.value?.active && !senderFilterUsername.value)
      ? activeSessionOutgoingOperations.value
      : []
    const fingerprint = `${String(selectedContact.value?.username || '').trim()}:${list.length}:${pendingItems.length}:${reverseSides ? '1' : '0'}:${expansionFingerprint}`
    const shouldLogRender = isDesktopRenderer()
      && isChatPerfLoggingEnabled()
      && fingerprint !== lastRenderMessagesFingerprint
    if (shouldLogRender) {
      logPerfChannel('chat-messages', 'renderMessages:start', {
        count: list.length,
        reverseSides
      })
    }
    const displayMessages = deriveImageGroupMessages(list, expandedImageGroupKeys.value)
    let previousTs = 0
    const rendered = displayMessages.map((message) => {
      const ts = Number(message.createTime || 0)
      const show = !previousTs || (ts && Math.abs(ts - previousTs) >= 300)
      if (ts) previousTs = ts
      // Keep the source reference so older rows do not rerender when history is prepended.
      const displayMessage = reverseSides ? {
        ...message,
        isSent: !message.isSent,
        ...(Array.isArray(message.imageGroupItems) ? {
          imageGroupItems: message.imageGroupItems.map(item => ({ ...item, isSent: !item.isSent }))
        } : {})
      } : message
      return {
        message: displayMessage,
        showTimeDivider: !!show,
        timeDivider: show ? formatTimeDivider(ts) : ''
      }
    })
    for (const item of pendingItems) {
      const optimisticMsg = buildOptimisticDisplayMessage(item)
      const ts = Number(optimisticMsg.createTime || 0)
      const show = !previousTs || (ts && Math.abs(ts - previousTs) >= 300)
      if (ts) previousTs = ts
      rendered.push({
        message: optimisticMsg,
        showTimeDivider: !!show,
        timeDivider: show ? formatTimeDivider(ts) : ''
      })
    }
    if (shouldLogRender) {
      lastRenderMessagesFingerprint = fingerprint
      logPerfChannel('chat-messages', 'renderMessages:end', {
        count: rendered.length,
        reverseSides
      })
    }
    return rendered
  })

  const updateJumpToBottomState = () => {
    const container = messageContainerRef.value
    if (!container) {
      showJumpToBottom.value = false
      return
    }
    const distance = container.scrollHeight - container.scrollTop - container.clientHeight
    showJumpToBottom.value = distance > 160
  }

  const scrollToBottom = () => {
    const container = messageContainerRef.value
    if (!container) return
    container.scrollTop = container.scrollHeight
    updateJumpToBottomState()
  }

  const flashMessage = (id) => {
    highlightMessageId.value = String(id || '').trim()
    if (highlightTimer) clearTimeout(highlightTimer)
    highlightTimer = setTimeout(() => {
      highlightMessageId.value = ''
      highlightServerIdStr.value = ''
      highlightTimer = null
    }, 2200)
  }

  const toggleImageGroupExpanded = (groupKey, forceExpanded = null) => {
    const key = String(groupKey || '').trim()
    if (!key) return false
    const next = new Set(expandedImageGroupKeys.value)
    const shouldExpand = typeof forceExpanded === 'boolean' ? forceExpanded : !next.has(key)
    if (shouldExpand) next.add(key)
    else next.delete(key)
    expandedImageGroupKeys.value = next
    return shouldExpand
  }

  const getImageGroupActiveItemId = (groupKey) => (
    imageGroupActiveItemIds.value.get(String(groupKey || '').trim()) || ''
  )

  const setImageGroupActiveItemId = (groupKey, messageId) => {
    const key = String(groupKey || '').trim()
    const id = String(messageId || '').trim()
    if (!key || !id || imageGroupActiveItemIds.value.get(key) === id) return false
    const next = new Map(imageGroupActiveItemIds.value)
    next.set(key, id)
    imageGroupActiveItemIds.value = next
    return true
  }

  const captureImageGroupActiveItem = (groupKey) => {
    const container = messageContainerRef.value
    const key = String(groupKey || '').trim()
    if (!container || !key) return ''
    const stack = Array.from(
      container.querySelectorAll?.('[data-testid="image-group-stack"][data-group-key]') || []
    ).find((element) => String(element?.dataset?.groupKey || '') === key)
    const activeIndex = Number.parseInt(String(stack?.dataset?.activeIndex || ''), 10)
    const activeCard = Number.isSafeInteger(activeIndex)
      ? Array.from(stack?.querySelectorAll?.('[data-card-index]') || []).find(
          (element) => Number.parseInt(String(element?.dataset?.cardIndex || ''), 10) === activeIndex
        )
      : null
    const messageId = String(activeCard?.dataset?.messageId || '').trim()
    if (messageId) setImageGroupActiveItemId(key, messageId)
    return messageId
  }

  const findMessageElementById = (container, messageId) => {
    const target = String(messageId || '').trim()
    if (!container || !target) return null
    return Array.from(container.querySelectorAll?.('[data-msg-id]') || []).find(
      (element) => String(element?.dataset?.msgId || '').trim() === target
    ) || null
  }

  const captureImageGroupScrollAnchor = (groupKey) => {
    const container = messageContainerRef.value
    if (!container) return null
    const first = (messages.value || []).find((message) => buildImageGroupKey(message) === groupKey)
    const messageId = String(first?.id || '').trim()
    const element = findMessageElementById(container, messageId)
    if (!element) return null
    return {
      container,
      messageId,
      top: element.getBoundingClientRect().top
    }
  }

  const restoreImageGroupScrollAnchor = (anchor) => {
    if (!anchor?.container?.isConnected) return
    const element = findMessageElementById(anchor.container, anchor.messageId)
    if (!element) return
    const delta = element.getBoundingClientRect().top - Number(anchor.top || 0)
    if (Number.isFinite(delta) && Math.abs(delta) >= 0.5) {
      anchor.container.scrollTop += delta
    }
    updateJumpToBottomState()
  }

  const readImageGroupElementPose = (element) => {
    if (!element?.isConnected || typeof window === 'undefined') return null
    const rect = element.getBoundingClientRect()
    const style = window.getComputedStyle(element)
    let scaleX = 1
    let scaleY = 1
    let rotation = 0
    if (style.transform && style.transform !== 'none' && typeof DOMMatrixReadOnly === 'function') {
      try {
        const matrix = new DOMMatrixReadOnly(style.transform)
        scaleX = Math.max(0.001, Math.hypot(matrix.a, matrix.b))
        scaleY = Math.max(0.001, Math.hypot(matrix.c, matrix.d))
        rotation = Math.atan2(matrix.b, matrix.a) * (180 / Math.PI)
      } catch {}
    }
    const layoutWidth = Math.max(1, Number(element.offsetWidth || rect.width || 1))
    const layoutHeight = Math.max(1, Number(element.offsetHeight || rect.height || 1))
    return {
      centerX: rect.left + (rect.width / 2),
      centerY: rect.top + (rect.height / 2),
      width: layoutWidth * scaleX,
      height: layoutHeight * scaleY,
      rotation,
      opacity: Math.max(0, Math.min(1, Number.parseFloat(style.opacity) || 0)),
      zIndex: Number.parseInt(style.zIndex, 10) || 0
    }
  }

  const captureImageGroupLayout = (groupKey) => {
    const container = messageContainerRef.value
    const key = String(groupKey || '').trim()
    const cards = new Map()
    if (!container || !key) return { cards, control: null }

    for (const element of container.querySelectorAll?.('[data-image-group-key][data-image-group-item-index]') || []) {
      if (String(element?.dataset?.imageGroupKey || '') !== key) continue
      const index = Number.parseInt(String(element?.dataset?.imageGroupItemIndex || ''), 10)
      const pose = readImageGroupElementPose(element)
      if (!Number.isSafeInteger(index) || index < 0 || !pose) continue
      cards.set(index, { element, pose })
    }

    const controlElement = Array.from(
      container.querySelectorAll?.('[data-image-group-control-key]') || []
    ).find((element) => String(element?.dataset?.imageGroupControlKey || '') === key)
    const controlPose = readImageGroupElementPose(controlElement)
    return {
      cards,
      control: controlElement && controlPose ? { element: controlElement, pose: controlPose } : null
    }
  }

  const readImageGroupMotionTarget = (element) => {
    if (!element?.isConnected || typeof window === 'undefined') return null
    const previousTransition = element.style.transition
    const previousTransform = element.style.transform
    const previousTransformOrigin = element.style.transformOrigin
    const previousWillChange = element.style.willChange
    const previousPosition = element.style.position
    const previousZIndex = element.style.zIndex
    const finalStyle = window.getComputedStyle(element)
    const finalTransform = previousTransform || (
      finalStyle.transform && finalStyle.transform !== 'none' ? finalStyle.transform : 'none'
    )
    const finalOpacity = Math.max(0, Math.min(1, Number.parseFloat(finalStyle.opacity) || 0))

    element.style.transition = 'none'
    element.style.transform = 'none'
    const baseRect = element.getBoundingClientRect()
    element.style.transform = previousTransform
    element.style.transition = previousTransition

    return {
      baseRect,
      finalTransform,
      finalOpacity,
      restore: () => {
        element.style.transition = previousTransition
        element.style.transform = previousTransform
        element.style.transformOrigin = previousTransformOrigin
        element.style.willChange = previousWillChange
        element.style.position = previousPosition
        element.style.zIndex = previousZIndex
      }
    }
  }

  const buildImageGroupStartTransform = (sourcePose, baseRect) => {
    const baseWidth = Math.max(1, Number(baseRect?.width || 1))
    const baseHeight = Math.max(1, Number(baseRect?.height || 1))
    const baseCenterX = Number(baseRect?.left || 0) + (baseWidth / 2)
    const baseCenterY = Number(baseRect?.top || 0) + (baseHeight / 2)
    const translateX = Number(sourcePose?.centerX || 0) - baseCenterX
    const translateY = Number(sourcePose?.centerY || 0) - baseCenterY
    const scaleX = Math.max(0.001, Number(sourcePose?.width || 1) / baseWidth)
    const scaleY = Math.max(0.001, Number(sourcePose?.height || 1) / baseHeight)
    const rotation = Number(sourcePose?.rotation || 0)
    return `translate3d(${translateX}px, ${translateY}px, 0) rotate(${rotation}deg) scale(${scaleX}, ${scaleY})`
  }

  const registerImageGroupMotionCleanup = (cleanup) => {
    if (typeof cleanup === 'function') activeImageGroupMotionCleanups.push(cleanup)
  }

  const animateImageGroupMotionElement = (element, sourcePose, { fadeLabel = false } = {}) => {
    const target = readImageGroupMotionTarget(element)
    if (!target || typeof element.animate !== 'function') return null

    element.style.transformOrigin = '50% 50%'
    element.style.willChange = 'transform, opacity'
    if (!element.closest?.('[data-testid="image-group-stack"]')) {
      element.style.position = 'relative'
      element.style.zIndex = String(100 + Number(sourcePose?.zIndex || 0))
    }
    registerImageGroupMotionCleanup(target.restore)

    return element.animate([
      {
        transform: buildImageGroupStartTransform(sourcePose, target.baseRect),
        opacity: fadeLabel ? 0.25 : Number(sourcePose?.opacity ?? 1)
      },
      {
        transform: target.finalTransform,
        opacity: target.finalOpacity
      }
    ], {
      duration: IMAGE_GROUP_LAYOUT_DURATION_MS,
      easing: IMAGE_GROUP_LAYOUT_EASING,
      fill: 'both'
    })
  }

  const clearActiveImageGroupMotion = () => {
    const animations = activeImageGroupAnimations
    const cleanups = activeImageGroupMotionCleanups
    activeImageGroupAnimations = []
    activeImageGroupMotionCleanups = []
    for (const animation of animations) {
      try { animation.cancel() } catch {}
    }
    for (const cleanup of cleanups.reverse()) {
      try { cleanup() } catch {}
    }
  }

  const animateImageGroupLayout = async (sourceLayout, groupKey) => {
    const targetLayout = captureImageGroupLayout(groupKey)
    const animations = []

    for (const [index, source] of sourceLayout?.cards || []) {
      const target = targetLayout.cards.get(index)
      if (!target) continue
      const animation = animateImageGroupMotionElement(target.element, source.pose)
      if (animation) animations.push(animation)
    }

    if (sourceLayout?.control && targetLayout.control) {
      const animation = animateImageGroupMotionElement(
        targetLayout.control.element,
        sourceLayout.control.pose,
        { fadeLabel: true }
      )
      if (animation) animations.push(animation)
    }

    activeImageGroupAnimations = animations
    await Promise.allSettled(animations.map((animation) => animation.finished))
  }

  const clearImageGroupTransitionState = (sequence = null) => {
    if (sequence != null && sequence !== imageGroupTransitionSequence) return
    clearActiveImageGroupMotion()
    activeImageGroupTransitionKey.value = ''
    imageGroupTransitioning.value = false
    if (typeof document !== 'undefined') {
      delete document.documentElement.dataset.imageGroupTransition
      delete document.documentElement.dataset.imageGroupTransitionKey
    }
  }

  const cancelImageGroupTransition = () => {
    imageGroupTransitionSequence += 1
    clearImageGroupTransitionState()
  }

  const shouldReduceImageGroupMotion = () => (
    typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )

  const transitionImageGroupExpanded = async (groupKey, forceExpanded = null) => {
    const key = String(groupKey || '').trim()
    if (!key) return false

    const currentlyExpanded = expandedImageGroupKeys.value.has(key)
    const shouldExpand = typeof forceExpanded === 'boolean' ? forceExpanded : !currentlyExpanded
    if (shouldExpand === currentlyExpanded) return currentlyExpanded
    if (imageGroupTransitioning.value) return currentlyExpanded

    const canAnimate = (
      typeof document !== 'undefined'
      && document.visibilityState === 'visible'
      && typeof Element !== 'undefined'
      && typeof Element.prototype?.animate === 'function'
      && !shouldReduceImageGroupMotion()
    )
    if (!canAnimate) {
      if (shouldExpand) captureImageGroupActiveItem(key)
      return toggleImageGroupExpanded(key, shouldExpand)
    }

    const sequence = ++imageGroupTransitionSequence
    const direction = shouldExpand ? 'expand' : 'collapse'
    let committed = false

    imageGroupTransitioning.value = true
    activeImageGroupTransitionKey.value = key
    document.documentElement.dataset.imageGroupTransition = direction
    document.documentElement.dataset.imageGroupTransitionKey = key
    await nextTick()
    if (sequence !== imageGroupTransitionSequence) return currentlyExpanded
    if (shouldExpand) captureImageGroupActiveItem(key)
    const anchor = captureImageGroupScrollAnchor(key)
    const sourceLayout = captureImageGroupLayout(key)

    try {
      committed = true
      toggleImageGroupExpanded(key, shouldExpand)
      await nextTick()
      if (sequence !== imageGroupTransitionSequence) return shouldExpand
      restoreImageGroupScrollAnchor(anchor)
      await animateImageGroupLayout(sourceLayout, key)
    } catch {
      if (!committed && sequence === imageGroupTransitionSequence) {
        committed = true
        toggleImageGroupExpanded(key, shouldExpand)
        await nextTick()
        restoreImageGroupScrollAnchor(anchor)
      }
    } finally {
      if (!committed && sequence === imageGroupTransitionSequence) {
        toggleImageGroupExpanded(key, shouldExpand)
        await nextTick()
        restoreImageGroupScrollAnchor(anchor)
      }
      clearImageGroupTransitionState(sequence)
      await nextTick()
    }

    return shouldExpand
  }

  const clearExpandedImageGroups = () => {
    cancelImageGroupTransition()
    if (expandedImageGroupKeys.value.size) expandedImageGroupKeys.value = new Set()
    if (imageGroupActiveItemIds.value.size) imageGroupActiveItemIds.value = new Map()
  }

  const scrollToMessageId = async (id) => {
    const target = String(id || '').trim()
    if (!target) return false
    const account = selectedAccount.value
    const username = selectedContact.value?.username
    const navigation = Symbol()
    positioningMessage.value = navigation
    const sameConversation = () => positioningMessage.value === navigation &&
      selectedAccount.value === account && selectedContact.value?.username === username
    let release
    try {
      const groupKey = findImageGroupKeyByMessageId(messages.value, target)
      if (groupKey && !expandedImageGroupKeys.value.has(groupKey)) toggleImageGroupExpanded(groupKey, true)
      await nextTick()
      // 跨会话替换列表后先等待布局提交；平滑滚动可能被路由布局更新中断。
      await new Promise(resolve => requestAnimationFrame(resolve))
      if (!sameConversation()) return false
      const container = messageContainerRef.value
      release = await messageWindow.value?.mountForScroll(target)
      if (!sameConversation() || messageContainerRef.value !== container) return false
      const element = container?.querySelector?.(`[data-msg-id="${CSS.escape(target)}"]`)
      if (!element || typeof element.scrollIntoView !== 'function') return false
      element.scrollIntoView({ block: 'center', behavior: 'instant' })
      await new Promise(resolve => requestAnimationFrame(resolve))
      // “定位成功”必须代表原消息已进入可见区，而非仅发出了滚动请求。
      if (!sameConversation() || messageContainerRef.value !== container || !container.contains(element)) return false
      const viewport = container.getBoundingClientRect(), bounds = element.getBoundingClientRect()
      return bounds.height > 0 && bounds.bottom > viewport.top && bounds.top < viewport.bottom
    } finally {
      release?.()
      if (positioningMessage.value === navigation) positioningMessage.value = null
    }
  }

  const toImagePreviewItem = (url, source = {}) => {
    const u = String(url || '').trim()
    if (!u) return null
    const rawId = String(source?.id || source?.messageId || u)
    const explicitMsgId = String(source?.messageId || '').trim()
    const messageId = canSaveLibraryMessage({ id: explicitMsgId })
      ? explicitMsgId
      : (canSaveLibraryMessage({ id: rawId }) ? rawId : '')
    return {
      url: u,
      kind: source.kind === 'emoji' || source.renderType === 'emoji' ? 'emoji' : 'image',
      id: rawId,
      messageId,
      createTime: Number(source?.createTime || 0),
      label: String(source?.label || source?.content || '').trim()
    }
  }

  const buildPreviewGalleryFromLoadedMessages = () => {
    const list = Array.isArray(messages.value) ? messages.value : []
    const out = []
    const push = (url, source) => out.push(toImagePreviewItem(url, source))
    for (const message of list) {
      const msgAnchor = canSaveLibraryMessage(message) ? message.id : ''
      if (message?.renderType === 'image') {
        push(message.imageUrl, { ...message, messageId: msgAnchor })
      }
      if (message?.renderType === 'emoji') {
        push(message.emojiUrl, { ...message, id: `${message.id || ''}:emoji`, messageId: msgAnchor, label: message.content || '表情' })
      }
      if (message?.quoteImageUrl) {
        push(message.quoteImageUrl, { ...message, id: `${message.id || ''}:quote-image`, messageId: msgAnchor })
      }
      if (message?.quoteThumbUrl) {
        push(message.quoteThumbUrl, { ...message, id: `${message.id || ''}:quote-thumb`, messageId: msgAnchor })
      }
    }
    return out
  }

  const clearPreviewImage = () => {
    largeRequest?.abort()
    previewRequest?.abort()
    if (previewImageAsset.value) URL.revokeObjectURL(previewImageAsset.value.url)
    previewImageAsset.value = null
    previewImageUrl.value = null
    previewImageLoading.value = false
    previewImageError.value = ''
  }

  const selectPreviewImage = async (index) => {
    clearPreviewImage()
    previewImageIndex.value = index
    const item = previewImageItems.value[index]
    const base = new URL(apiBase, window.location.href)
    const source = new URL(item.url, window.location.href)
    if (source.origin !== base.origin || source.pathname !== `${base.pathname.replace(/\/$/, '')}/chat/media/image`) {
      previewImageUrl.value = item.url
      return
    }
    const account = selectedAccount.value
    const username = selectedContact.value?.username
    const { signal } = previewRequest = new AbortController()
    previewImageLoading.value = true
    try {
      const loaded = await loadVerifiedChatImageAsset({ item, account, username, apiBase, signal })
      if (signal.aborted || loaded.aborted || !loaded.asset) return
      previewImageAsset.value = loaded.asset
      previewImageUrl.value = loaded.asset.url
      const resource = resourceItems.value.find(row => row.id === item.id && row.url === item.url)
      if (resource) resource.variant = loaded.asset.label
    } catch (error) {
      if (!signal.aborted) previewImageError.value = error.message
    } finally {
      if (!signal.aborted) previewImageLoading.value = false
    }
  }

  const openImagePreview = (url, gallery = null, kind = 'image', id = '') => {
    const target = String(url || '').trim()
    if (!target || suspended?.value) return
    const source = Array.isArray(gallery) && gallery.length ? gallery : buildPreviewGalleryFromLoadedMessages()
    const normalized = []
    const seen = new Set()
    for (const item of source) {
      const next = typeof item === 'string' ? toImagePreviewItem(item) : toImagePreviewItem(item?.url || item?.imageUrl || item?.thumbUrl, item)
      if (!next || seen.has(next.id)) continue
      seen.add(next.id)
      normalized.push(next)
    }
    let index = normalized.findIndex(item => item.url === target && (!id || item.id === id))
    if (index < 0) index = normalized.push(toImagePreviewItem(target, { kind, id })) - 1
    previewImageItems.value = normalized
    return selectPreviewImage(index)
  }

  const closeImagePreview = () => {
    clearPreviewImage()
    previewImageItems.value = []
    previewImageIndex.value = -1
  }

  const previewImageCount = computed(() => previewImageItems.value.length)
  const canSwitchPreviewImage = computed(() => previewImageItems.value.length > 1)

  const switchPreviewImage = (direction) => {
    const list = previewImageItems.value
    if (!Array.isArray(list) || list.length <= 1) return
    const current = Number(previewImageIndex.value || 0)
    const step = Number(direction || 0) < 0 ? -1 : 1
    const next = (current + step + list.length) % list.length
    return selectPreviewImage(next)
  }

  const showPrevPreviewImage = () => switchPreviewImage(-1)
  const showNextPreviewImage = () => switchPreviewImage(1)

  const previewImageCounterText = computed(() => {
    const total = previewImageItems.value.length
    if (total <= 1) return ''
    const current = Math.max(0, Number(previewImageIndex.value || 0)) + 1
    return `${current} / ${total}`
  })

  const toResourceItem = (message) => {
    const renderType = String(message?.renderType || '').trim()
    if (renderType === 'image' && message?.imageUrl) {
      return {
        id: String(message?.id || `image:${message?.localId || ''}:${message?.imageUrl || ''}`),
        kind: 'image',
        url: String(message.imageUrl || ''),
        thumbUrl: String(message.imageUrl || ''),
        createTime: Number(message?.createTime || 0),
        message,
        variant: imageQuality('unknown')
      }
    }
    if (renderType === 'video' && (message?.videoThumbUrl || message?.videoUrl)) {
      return {
        id: String(message?.id || `video:${message?.localId || ''}:${message?.videoUrl || message?.videoThumbUrl || ''}`),
        kind: 'video',
        url: String(message?.videoUrl || ''),
        thumbUrl: String(message?.videoThumbUrl || message?.videoUrl || ''),
        createTime: Number(message?.createTime || 0),
        message,
        variant: '视频',
        variantShort: '视'
      }
    }
    return null
  }

  const resetResourceState = () => {
    resourceRequest?.abort()
    resourceLoading.value = false
    resourceItems.value = []
    resourceOffset.value = 0
    resourceHasMore.value = true
    resourceError.value = ''
  }

  const loadResourceItems = async ({ reset = false } = {}) => {
    if (!selectedAccount.value || !selectedContact.value?.username) return
    if (resourceLoading.value) return
    if (!reset && !resourceHasMore.value) return
    if (reset) resetResourceState()

    const { signal } = resourceRequest = new AbortController()
    resourceLoading.value = true
    resourceError.value = ''
    try {
      const response = await api.listChatMessages({
        account: selectedAccount.value,
        username: selectedContact.value.username,
        signal,
        limit: resourcePageSize,
        offset: reset ? 0 : resourceOffset.value,
        order: 'desc',
        render_types: 'image,video',
        source: DEFAULT_CHAT_SOURCE
      })
      if (signal.aborted) return
      const raw = Array.isArray(response?.messages) ? response.messages : []
      loadLargeImagePreferences()
      const mapped = raw.map(normalizeMessage).map(toResourceItem).filter(Boolean)
      const seen = new Set((reset ? [] : resourceItems.value).map((item) => String(item?.id || '')))
      const deduped = mapped.filter((item) => {
        const id = String(item?.id || '')
        if (!id || seen.has(id)) return false
        seen.add(id)
        return true
      })
      resourceItems.value = reset ? deduped : [...resourceItems.value, ...deduped]
      resourceOffset.value = (reset ? 0 : resourceOffset.value) + raw.length
      resourceHasMore.value = !!response?.hasMore
    } catch (error) {
      if (!signal.aborted) resourceError.value = error?.message || '加载资源失败'
    } finally {
      if (!signal.aborted) resourceLoading.value = false
    }
  }

  const openResourceSidebar = async () => {
    resourceSidebarOpen.value = true
    if (!resourceItems.value.length) {
      await loadResourceItems({ reset: true })
    }
  }

  const closeResourceSidebar = () => {
    resourceRequest?.abort()
    resourceLoading.value = false
    resourceSidebarOpen.value = false
  }

  const toggleResourceSidebar = async () => {
    if (resourceSidebarOpen.value) {
      closeResourceSidebar()
      return
    }
    await openResourceSidebar()
  }

  const onResourceSidebarScroll = (event) => {
    const el = event?.target
    if (!el || resourceScrollCheckScheduled) return
    resourceScrollCheckScheduled = true

    const run = () => {
      resourceScrollCheckScheduled = false
      if (resourceLoading.value || !resourceHasMore.value) return
      const distance = Number(el.scrollHeight || 0) - Number(el.scrollTop || 0) - Number(el.clientHeight || 0)
      if (distance < 520) {
        void loadResourceItems()
      }
    }

    if (process.client && typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(run)
    } else {
      setTimeout(run, 16)
    }
  }

  const resourceGroupOptions = [
    { value: 'day', label: '按天' },
    { value: 'week', label: '按周' },
    { value: 'month', label: '按月' },
    { value: 'year', label: '按年' }
  ]

  const formatResourceGroupKey = (ts, mode) => {
    const d = new Date(Number(ts || 0) * 1000)
    if (!Number.isFinite(d.getTime())) return '未知时间'
    const y = d.getFullYear()
    const m = String(d.getMonth() + 1).padStart(2, '0')
    const day = String(d.getDate()).padStart(2, '0')
    if (mode === 'year') return `${y}年`
    if (mode === 'month') return `${y}年${m}月`
    if (mode === 'week') {
      const tmp = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()))
      const weekDay = tmp.getUTCDay() || 7
      tmp.setUTCDate(tmp.getUTCDate() + 4 - weekDay)
      const weekYear = tmp.getUTCFullYear()
      const yearStart = new Date(Date.UTC(weekYear, 0, 1))
      const week = Math.ceil((((tmp - yearStart) / 86400000) + 1) / 7)
      return `${weekYear}年第${String(week).padStart(2, '0')}周`
    }
    return `${y}-${m}-${day}`
  }

  const groupedResourceItems = computed(() => {
    const groups = []
    let lastKey = ''
    for (const item of resourceItems.value) {
      const key = formatResourceGroupKey(item?.createTime, resourceTimeGroup.value)
      if (key !== lastKey) {
        groups.push({ type: 'divider', key: `divider:${key}`, label: key })
        lastKey = key
      }
      groups.push({ type: 'item', key: `item:${item.id}`, item })
    }
    return groups
  })

  const resourceGridColumnCount = computed(() => {
    const mode = String(resourceTimeGroup.value || 'day')
    if (mode === 'year') return 10
    if (mode === 'month') return 8
    if (mode === 'week') return 4
    return 3
  })

  const resourceGridGap = computed(() => {
    const mode = String(resourceTimeGroup.value || 'day')
    if (mode === 'year') return 4
    if (mode === 'month') return 6
    return 8
  })

  const resourceGridStyle = computed(() => ({
    gridTemplateColumns: `repeat(${resourceGridColumnCount.value}, minmax(0, 1fr))`,
    gap: `${resourceGridGap.value}px`
  }))

  const openResourcePreview = (resource) => {
    if (!resource) return
    if (resource.kind === 'video') {
      openVideoPreview(resource.url, resource.thumbUrl, resource.id)
      return
    }
    const gallery = resourceItems.value
      .filter((item) => item.kind === 'image' && item.url)
      .map((item) => ({ url: item.url, id: item.id, messageId: canSaveLibraryMessage(item) ? item.id : '', createTime: item.createTime, label: item.variant }))
    openImagePreview(resource.url, gallery, 'image', resource.id)
  }

  const openVideoPreview = (url, poster, id = '') => {
    closeVideoPreview()
    const normalizedUrl = String(url || '').trim() || null
    previewVideoUrl.value = normalizedUrl
    previewVideoSourceUrl.value = normalizedUrl
    previewVideoPosterUrl.value = String(poster || '').trim()
    let resolvedId = String(id || '').trim()
    if (!resolvedId && normalizedUrl) {
      const fromMessages = (Array.isArray(messages.value) ? messages.value : []).find(
        (msg) => msg?.renderType === 'video' && String(msg?.videoUrl || '').trim() === normalizedUrl
      )
      const fromResources = !fromMessages
        ? (Array.isArray(resourceItems.value) ? resourceItems.value : []).find(
            (res) => res?.kind === 'video' && String(res?.url || '').trim() === normalizedUrl
          )
        : null
      resolvedId = String(fromMessages?.id || fromResources?.id || '').trim()
    }
    previewVideoId.value = resolvedId
  }

  const cancelVideoPreviewGeneration = () => {
    videoPreviewSequence += 1
    videoPreviewController?.abort()
    videoPreviewController = null
    previewVideoGenerating.value = false
    previewVideoNotice.value = '已取消生成本地预览。'
  }

  const closeVideoPreview = () => {
    cancelVideoPreviewGeneration()
    previewVideoUrl.value = null
    previewVideoSourceUrl.value = null
    previewVideoPosterUrl.value = ''
    previewVideoId.value = ''
    previewVideoError.value = ''
    previewVideoNotice.value = ''
  }

  const buildMediaPreviewPayload = ({ mode = 'image' } = {}) => {
    const account = String(selectedAccount.value || '').trim()
    const username = String(selectedContact.value?.username || '').trim()
    const conversationName = String(selectedContact.value?.name || username || '').trim()
    if (!account || !username) {
      throw new Error('缺少当前账号或会话信息，无法打开独立媒体预览窗口')
    }
    const scope = { account, username, apiBase }

    if (mode === 'video') {
      const currentRawUrl = String(previewVideoUrl.value || previewVideoSourceUrl.value || '').trim()
      const currentScopedUrl = resolveScopedLocalMediaApiUrl(currentRawUrl, { ...scope, allowVideoPreview: true })
      if (!currentScopedUrl) {
        throw new Error('当前视频非本机当前会话媒体，无法在独立窗口中打开')
      }
      const currentPoster = resolveScopedLocalMediaApiUrl(previewVideoPosterUrl.value, scope)
      const items = []
      const seen = new Set()
      const pushVideo = (rawUrl, rawPoster, rawId, createTime = 0, label = '') => {
        const scopedUrl = resolveScopedLocalMediaApiUrl(rawUrl, { ...scope, allowVideoPreview: true })
        if (!scopedUrl) return
        const id = String(rawId || scopedUrl).trim()
        const key = `${id}|${scopedUrl}`
        if (seen.has(key)) return
        seen.add(key)
        items.push({
          id,
          kind: 'video',
          url: scopedUrl,
          posterUrl: resolveScopedLocalMediaApiUrl(rawPoster, scope),
          messageId: canSaveLibraryMessage({ id }) ? id : '',
          label: String(label || '视频').trim(),
          createTime: Number(createTime || 0)
        })
      }
      for (const message of (Array.isArray(messages.value) ? messages.value : [])) {
        if (message?.renderType === 'video' && message?.videoUrl) {
          pushVideo(message.videoUrl, message.videoThumbUrl, message.id, message.createTime, '视频')
        }
      }
      const currentId = String(previewVideoId.value || '').trim()
      let currentIndex = items.findIndex((entry) => (
        entry.url === currentScopedUrl && (!currentId || entry.id === currentId)
      ))
      if (currentIndex < 0) {
        items.push({
          id: currentId || currentScopedUrl,
          kind: 'video',
          url: currentScopedUrl,
          posterUrl: currentPoster,
          messageId: canSaveLibraryMessage({ id: currentId }) ? currentId : '',
          label: '视频',
          createTime: 0
        })
        currentIndex = items.length - 1
      }
      return {
        account,
        username,
        conversationName,
        privacyMode: Boolean(privacyMode?.value),
        currentIndex,
        items
      }
    }

    const rawItems = Array.isArray(previewImageItems.value) ? previewImageItems.value : []
    const rawCurrentIndex = Number(previewImageIndex.value ?? -1)
    const currentItem = rawItems[rawCurrentIndex]
    if (!currentItem) {
      throw new Error('当前没有可独立打开的预览图片')
    }
    const items = []
    let mappedIndex = -1
    for (let i = 0; i < rawItems.length; i += 1) {
      const entry = rawItems[i]
      const scopedUrl = resolveScopedLocalMediaApiUrl(entry?.url, scope)
      if (!scopedUrl) continue
      const messageId = canSaveLibraryMessage({ id: entry?.messageId })
        ? entry.messageId
        : (canSaveLibraryMessage({ id: entry?.id }) ? entry.id : '')
      if (i === rawCurrentIndex) mappedIndex = items.length
      items.push({
        id: String(entry?.id || scopedUrl),
        kind: entry?.kind === 'emoji' ? 'emoji' : 'image',
        url: scopedUrl,
        posterUrl: '',
        messageId,
        label: String(entry?.label || '').trim(),
        createTime: Number(entry?.createTime || 0)
      })
    }
    if (mappedIndex < 0 || !items.length) {
      throw new Error('当前图片非本机当前会话媒体，无法在独立窗口中打开')
    }
    return {
      account,
      username,
      conversationName,
      privacyMode: Boolean(privacyMode?.value),
      currentIndex: mappedIndex,
      items
    }
  }

  const isCurrentPreviewVideo = (video) => previewVideoUrl.value && video
    && new URL(video.currentSrc || video.src, window.location.href).href
      === new URL(previewVideoUrl.value, window.location.href).href

  const onPreviewVideoReady = (event) => {
    const video = event.currentTarget
    // Metadata alone may precede decoder readiness. Inspect the picture only
    // once current frame data is available (loadeddata/canplay also call here).
    if (!isCurrentPreviewVideo(video) || video.readyState < 2) return
    if (video.videoWidth > 0 && video.videoHeight > 0) return
    video.pause()
    previewVideoError.value = localPreviewVideoSource.value
      ? '当前环境无法显示此视频的画面。'
      : '当前环境无法显示此视频的画面。此视频来源不支持生成本地预览。'
  }

  const onPreviewVideoError = (event) => {
    const video = event.currentTarget
    if (!isCurrentPreviewVideo(video)) return
    video.pause()
    previewVideoError.value = localPreviewVideoSource.value
      ? '视频加载失败，可能是资源不存在或当前环境不支持播放。'
      : '视频加载失败。此视频来源不支持生成本地预览。'
  }

  const generateVideoPreview = async () => {
    if (previewVideoGenerating.value) return
    const source = localPreviewVideoSource.value
    if (!source) {
      previewVideoError.value = '此视频来源不支持生成本地预览。'
      return
    }
    const sequence = ++videoPreviewSequence
    const account = selectedAccount.value
    const username = selectedContact.value?.username
    const controller = new AbortController()
    videoPreviewController = controller
    previewVideoGenerating.value = true
    previewVideoError.value = ''
    previewVideoNotice.value = '正在生成本地预览…'
    try {
      const result = await api.generateChatVideoPreview(source.search, { signal: controller.signal })
      if (sequence !== videoPreviewSequence || controller.signal.aborted
        || account !== selectedAccount.value || username !== selectedContact.value?.username) return
      let output
      try { output = new URL(result?.url) } catch { throw new Error('本地视频预览响应无效。') }
      const previewPath = `${source.pathname}/preview/`
      if (result?.status !== 'success' || output.origin !== source.origin
        || !output.pathname.startsWith(previewPath)
        || !/^[a-f0-9]{64}$/.test(output.pathname.slice(previewPath.length))
        || (source.searchParams.has('account')
          && output.searchParams.get('account') !== source.searchParams.get('account'))) {
        throw new Error('本地视频预览响应与当前视频不匹配。')
      }
      previewVideoUrl.value = output.href
      previewVideoNotice.value = '本地预览已生成。'
    } catch (error) {
      if (sequence !== videoPreviewSequence || controller.signal.aborted) return
      const detail = error?.data?.detail
      previewVideoError.value = typeof detail === 'string' ? detail : String(error?.message || '生成本地预览失败。')
      previewVideoNotice.value = ''
    } finally {
      if (sequence === videoPreviewSequence) {
        previewVideoGenerating.value = false
        videoPreviewController = null
      }
    }
  }

  const setVoiceRef = (id, element) => {
    const key = String(id || '').trim()
    if (!key) return
    if (element) {
      voiceRefs.set(key, element)
    } else {
      voiceRefs.delete(key)
    }
  }

  const playVoiceById = async (voiceId) => {
    const key = String(voiceId || '').trim()
    if (!key) return
    const audio = voiceRefs.get(key)
    if (!audio) return

    try {
      if (currentPlayingVoice.value && currentPlayingVoice.value !== audio) {
        currentPlayingVoice.value.pause()
        currentPlayingVoice.value.currentTime = 0
      }
    } catch {}

    if (currentPlayingVoice.value === audio && !audio.paused) {
      try {
        audio.pause()
        audio.currentTime = 0
      } catch {}
      currentPlayingVoice.value = null
      playingVoiceId.value = null
      return
    }

    const start = Symbol()
    pendingVoiceStarts.value = new Map(pendingVoiceStarts.value).set(start, key)
    try {
      await audio.play()
      if (!pendingVoiceStarts.value.has(start) || voiceRefs.get(key) !== audio) {
        audio.pause()
        return
      }
      currentPlayingVoice.value = audio
      playingVoiceId.value = key
      audio.onended = () => {
        if (playingVoiceId.value === key) {
          currentPlayingVoice.value = null
          playingVoiceId.value = null
        }
      }
    } catch {} finally {
      const pending = new Map(pendingVoiceStarts.value)
      pending.delete(start)
      pendingVoiceStarts.value = pending
    }
  }

  const playVoice = async (message) => {
    await playVoiceById(message?.id)
  }

  const invalidateProjectVoiceTranscripts = () => {
    projectTranscriptRevision += 1
    clearProjectVoiceTranscripts(allMessages.value)
  }

  const clearPendingVoiceTranscriptions = () => {
    for (const list of Object.values(allMessages.value || {})) {
      if (!Array.isArray(list)) continue
      for (const message of list) {
        if (
          String(message?.voiceTranscriptStatus || '').trim().toLowerCase() === 'loading'
          && message?.[VOICE_DISPATCH_TOKEN]
        ) {
          message.voiceTranscriptStatus = 'idle'
          message.voiceTranscriptError = ''
          delete message[VOICE_DISPATCH_TOKEN]
        }
      }
    }
  }

  // 批量读取当前会话语音消息的转写缓存并合并进消息列表（仅恢复展示，不触发识别）。
  // serverIdStr 为精确字符串，禁止转 Number（19 位 svr_id 超出 JS Number 安全范围）。
  const restoreVoiceTranscripts = async (username) => {
    const transcriptRevision = projectTranscriptRevision
    const accountAtStart = String(selectedAccount.value || '').trim()
    const key = String(username || '').trim()
    if (!key || privacyMode?.value) return
    const list = allMessages.value[key]
    if (!Array.isArray(list) || !list.length) return
    if (!list.some((m) => String(m?.renderType || '') === 'voice')) return
    void refreshVoiceTranscriptionStatus().catch((error) => {
      console.error('读取本地语音转文字状态失败:', error)
    })

    const pending = list.filter((m) => {
      if (String(m?.renderType || '') !== 'voice') return false
      if (!String(m?.serverIdStr || '').trim()) return false
      const status = String(m?.voiceTranscriptStatus || 'idle')
      return !status || status === 'idle'
    })
    if (!pending.length) return

    try {
      const resp = await api.lookupChatVoiceTranscriptionCache({
        account: accountAtStart,
        server_ids: pending.map((m) => String(m.serverIdStr).trim())
      })
      if (
        transcriptRevision !== projectTranscriptRevision
        || String(selectedAccount.value || '').trim() !== accountAtStart
      ) return
      const items = resp?.items
      if (!items || typeof items !== 'object') return

      const current = allMessages.value[key]
      if (!Array.isArray(current) || !current.length) return
      for (const m of current) {
        const sid = String(m?.serverIdStr || '').trim()
        if (!sid) continue
        const status = String(m?.voiceTranscriptStatus || 'idle')
        if (status && status !== 'idle') continue
        const hit = items[sid]
        if (!hit) continue
        m.voiceTranscript = String(hit.text || '').trim()
        m.voiceTranscriptLanguage = String(hit.language || '').trim()
        m.voiceTranscriptModel = String(hit.model || '').trim()
        m.voiceTranscriptStatus = 'success'
      }
    } catch (error) {
      console.error('恢复语音转写缓存失败:', error)
    }
  }

  const transcribeVoiceLocally = async (message, { force = false } = {}) => {
    const transcriptRevision = projectTranscriptRevision
    const accountAtStart = String(selectedAccount.value || '').trim()
    const usernameAtStart = String(selectedContact.value?.username || '').trim()
    // svr_id 必须保留精确字符串，不能经过 Number。
    const serverIdStr = String(message?.serverIdStr ?? '').trim()
    const serverId = serverIdStr || String(message?.serverId ?? '').trim()
    const usableServerId = serverId && serverId !== '0' ? serverId : ''
    if (
      !message
      || !accountAtStart || !usernameAtStart || !usableServerId
      || message.voiceTranscriptStatus === 'loading'
    ) return

    const key = usernameAtStart
    const list = key ? allMessages.value[key] : null
    const target =
      (Array.isArray(list) ? list.find((item) => item?.id === message.id) : null) || message
    if (target.voiceTranscriptStatus === 'loading') return
    const dispatchToken = Symbol('voiceDispatch')
    Object.defineProperty(target, VOICE_DISPATCH_TOKEN, {
      configurable: true,
      enumerable: false,
      value: dispatchToken,
      writable: true
    })
    target.voiceTranscriptStatus = 'loading'
    target.voiceTranscriptError = ''

    const requestIsCurrent = () => !(
      target[VOICE_DISPATCH_TOKEN] !== dispatchToken
      || transcriptRevision !== projectTranscriptRevision
      || String(selectedAccount.value || '').trim() !== accountAtStart
      || String(selectedContact.value?.username || '').trim() !== usernameAtStart
    )

    const setVoiceError = (error, fallback = '本地语音转文字失败') => {
      if (!requestIsCurrent()) return
      const detail = voiceErrorDetail(error)
      target.voiceTranscriptError = String((typeof detail === 'string' ? detail : detail?.message) || error?.message || fallback).trim()
      target.voiceTranscriptStatus = 'error'
    }

    try {
      const capability = await refreshVoiceTranscriptionStatus({ force: true })
      if (!requestIsCurrent()) return
      if (!capability?.available) {
        throw new Error(String(capability?.reason || '本地语音模型尚未准备好。').trim())
      }
      const result = await api.transcribeChatVoice({
        account: accountAtStart,
        server_id: usableServerId,
        force: !!force
      })
      if (!requestIsCurrent()) return

      const text = String(result?.text || '').trim()
      if (!text) {
        setVoiceError(null, '本地语音转文字未返回文字。')
        return
      }
      target.voiceTranscript = text
      target.voiceTranscriptLanguage = String(result?.language || '').trim()
      target.voiceTranscriptModel = String(result?.model || '').trim()
      target.voiceTranscriptStatus = 'success'
      target.voiceTranscriptError = ''
    } catch (error) {
      setVoiceError(error)
    } finally {
      if (target[VOICE_DISPATCH_TOKEN] === dispatchToken) {
        delete target[VOICE_DISPATCH_TOKEN]
        if (String(target.voiceTranscriptStatus || '').trim().toLowerCase() === 'loading') {
          target.voiceTranscriptStatus = 'idle'
          target.voiceTranscriptError = ''
        }
      }
    }
  }

  const getQuoteVoiceId = (message) => `quote-${String(message?.quoteServerId || message?.id || '')}`

  const playQuoteVoice = async (message) => {
    await playVoiceById(getQuoteVoiceId(message))
  }

  const isQuotedVoice = (message) => String(message?.quoteType || '').trim() === '34'
  const isQuotedImage = (message) => {
    return !!String(message?.quoteImageUrl || '').trim() || String(message?.quoteContent || '').trim() === '[图片]'
  }
  const isQuotedLink = (message) => {
    return String(message?.quoteType || '').trim() === '5' || !!String(message?.quoteThumbUrl || '').trim()
  }
  const getQuotedLinkText = (message) => {
    const title = String(message?.quoteTitle || '').trim()
    const content = String(message?.quoteContent || '').trim()
    return content || title || ''
  }

  const onQuoteImageError = (message) => {
    if (message) message._quoteImageError = true
  }

  const onQuoteThumbError = (message) => {
    if (message) message._quoteThumbError = true
  }

  const onAvatarError = (event, target) => {
    try { event?.target && (event.target.style.display = 'none') } catch {}
    try { if (target) target.avatar = null } catch {}
  }

  const shouldShowEmojiDownload = (message) => {
    if (!message?.emojiMd5) return false
    const url = String(message?.emojiRemoteUrl || '').trim()
    if (!url) return false
    if (!/^https?:\/\//i.test(url)) return false
    return true
  }

  const onEmojiDownloadClick = async (message) => {
    if (!process.client) return
    if (!message?.emojiMd5) return
    if (!selectedAccount.value) return

    const emojiUrl = String(message?.emojiRemoteUrl || '').trim()
    if (!emojiUrl) {
      void appAlert('该表情没有可用的下载地址')
      return
    }
    if (message._emojiDownloading) return

    message._emojiDownloading = true
    try {
      await api.downloadChatEmoji({
        account: selectedAccount.value,
        md5: message.emojiMd5,
        emoji_url: emojiUrl,
        force: !!message._emojiRenderError
      })
      message._emojiDownloaded = true
      if (message.emojiLocalUrl) {
        message.emojiUrl = `${message.emojiLocalUrl}&v=${Date.now()}`
      }
      message._emojiRenderError = false
    } catch (error) {
      showErrorAlert(error?.message || '下载失败')
    } finally {
      message._emojiDownloading = false
    }
  }

  const shouldShowImageLargeReload = (message) => {
    if (!message || String(message?.renderType || '').trim() !== 'image') return false
    if (!String(message?.imageUrl || '').trim()) return false
    return !!(
      String(message?.imageMd5 || '').trim()
      || String(message?.imageFileId || '').trim()
      || String(message?.serverIdStr || message?.serverId || '').trim()
    )
  }

  const buildManualLargeImageUrl = (message, version = Date.now()) => {
    const account = String(selectedAccount.value || '').trim()
    const username = String(selectedContact.value?.username || '').trim()
    if (!account || !username || !message) return ''

    const md5 = String(message?.imageMd5 || '').trim()
    const fileId = String(message?.imageFileId || '').trim()
    const serverId = String(message?.serverIdStr || message?.serverId || '').trim()
    if (!md5 && !fileId && !serverId) return ''

    const query = new URLSearchParams()
    query.set('account', account)
    query.set('username', username)
    if (md5) query.set('md5', md5)
    if (fileId) query.set('file_id', fileId)
    // Resolve local media by its direct key or by the message server ID.
    if (serverId) query.set('server_id', serverId)
    query.set('prefer_live', 'true')
    query.set('deep_scan', 'true')
    query.set('v', String(Number(version || Date.now())))
    return `${apiBase}/chat/media/image?${query.toString()}`
  }

  const isSameMessageIdentity = (left, right) => {
    if (!left || !right) return false
    const leftId = String(left?.id || '').trim()
    const rightId = String(right?.id || '').trim()
    if (leftId && rightId) return leftId === rightId

    const leftServerValue = left.serverIdStr || left.serverId
    const rightServerValue = right.serverIdStr || right.serverId
    if (typeof leftServerValue === 'number' && !Number.isSafeInteger(leftServerValue)) return false
    if (typeof rightServerValue === 'number' && !Number.isSafeInteger(rightServerValue)) return false
    const leftServerId = String(leftServerValue || '').trim()
    const rightServerId = String(rightServerValue || '').trim()
    if (leftServerId && leftServerId !== '0' && rightServerId && leftServerId === rightServerId) return true

    return false
  }

  const hydrateQuoteImageUrls = (list, extraSources = []) => {
    const input = Array.isArray(list) ? list : []
    if (!input.length) return input

    const imageByServerId = new Map()
    const sources = [
      ...(Array.isArray(extraSources) ? extraSources : []),
      ...input
    ]
    for (const item of sources) {
      if (String(item?.renderType || '').trim() !== 'image') continue
      const serverId = String(item?.serverIdStr || item?.serverId || '').trim()
      if (!serverId) continue
      if (!String(item?.imageUrl || item?.imageMd5 || item?.imageFileId || '').trim()) continue
      imageByServerId.set(serverId, item)
    }
    if (!imageByServerId.size) return input

    let changed = false
    const output = input.map((message) => {
      const quoteServerId = String(message?.quoteServerId || '').trim()
      if (!quoteServerId) return message
      const quoteType = String(message?.quoteType || '').trim()
      const quoteContent = String(message?.quoteContent || '').trim()
      if (quoteType !== '3' && quoteContent !== '[图片]') return message

      const original = imageByServerId.get(quoteServerId)
      if (!original) return message

      const nextUrl = String(original?.imageUrl || '').trim()
      if (!nextUrl || nextUrl === String(message?.quoteImageUrl || '').trim()) return message

      changed = true
      return {
        ...message,
        quoteImageUrl: nextUrl,
        _quoteImageError: false
      }
    })

    return changed ? output : input
  }

  const persistLargeImageUrlForLoadedMessage = (message, nextUrl, triedAt) => {
    const username = String(selectedContact.value?.username || '').trim()
    const url = String(nextUrl || '').trim()
    if (!username || !url || !message) return false

    const list = allMessages.value[username]
    if (!Array.isArray(list) || !list.length) return false

    const index = list.findIndex((item) => isSameMessageIdentity(item, message))
    if (index < 0) return false

    const nextList = [...list]
    nextList[index] = {
      ...nextList[index],
      imageUrl: url,
      _imageLargeLoading: false,
      _imageLargeError: '',
      _imageLargeLastTriedAt: Number(triedAt || Date.now())
    }
    const hydrated = hydrateQuoteImageUrls(nextList)
    allMessages.value = {
      ...allMessages.value,
      [username]: hydrated
    }
    return true
  }

  const preloadImageUrl = (url, signal) => {
    const src = String(url || '').trim()
    if (!src) return Promise.reject(new Error('缺少图片地址'))
    if (!process.client || typeof window === 'undefined') return Promise.resolve()

    return new Promise((resolve, reject) => {
      const img = new window.Image()
      let timer = null
      let settled = false
      const cleanup = () => {
        if (timer) {
          window.clearTimeout(timer)
          timer = null
        }
        signal.removeEventListener('abort', cancel)
        img.onload = null
        img.onerror = null
        img.removeAttribute?.('src')
      }
      const finish = (ok, value) => {
        if (settled) return
        settled = true
        cleanup()
        if (ok) resolve(value)
        else reject(value instanceof Error ? value : new Error(String(value || '图片加载失败')))
      }

      const cancel = () => finish(false, signal.reason)
      signal.addEventListener('abort', cancel)
      img.onload = () => {
        const width = Number(img.naturalWidth || 0)
        const height = Number(img.naturalHeight || 0)
        if (!width || !height) {
          finish(false, new Error('图片加载失败'))
          return
        }
        finish(true, { width, height })
      }
      img.onerror = () => finish(false, new Error('暂未找到可用大图'))
      timer = window.setTimeout(() => finish(false, new Error('查找大图超时')), 45000)
      try { img.decoding = 'async' } catch {}
      try { img.referrerPolicy = 'no-referrer' } catch {}
      img.src = src
    })
  }

  const onTryLoadLargeImageClick = async (message) => {
    if (!process.client) return
    if (!message || message._imageLargeLoading || suspended?.value) return

    const triedAt = Date.now()
    const nextUrl = buildManualLargeImageUrl(message, triedAt)
    if (!nextUrl) {
      message._imageLargeError = '缺少图片定位信息，无法重新查找'
      return
    }

    largeRequest?.abort()
    const { signal } = largeRequest = new AbortController()
    message._imageLargeLoading = true
    message._imageLargeError = ''

    try {
      await preloadImageUrl(nextUrl, signal)
      if (signal.aborted) return
      rememberLargeImagePreference(message, triedAt)
      message.imageUrl = nextUrl
      message._imageLargeLastTriedAt = triedAt
      message._imageLargeError = ''
      persistLargeImageUrlForLoadedMessage(message, nextUrl, triedAt)

      const index = previewImageItems.value.findIndex(item => item.id === message.id)
      if (index >= 0) {
        previewImageItems.value[index].url = nextUrl
        if (previewImageIndex.value === index) void selectPreviewImage(index)
      }
    } catch (error) {
      if (!signal.aborted) message._imageLargeError = error?.message || '暂未找到可用大图'
    } finally {
      message._imageLargeLoading = false
    }
  }

  const onFileClick = async (message) => {
    if (!message?.fileMd5) return
    try {
      if (!selectedAccount.value) return
      if (!selectedContact.value?.username) return
      await api.openChatMediaFolder({
        account: selectedAccount.value,
        username: selectedContact.value.username,
        kind: 'file',
        md5: message.fileMd5
      })
    } catch (error) {
      console.error('打开文件夹失败:', error)
      showErrorAlert(error?.message || '打开文件夹失败')
    }
  }

  const loadMessages = async ({ username, reset, throwOnError = false, signal }) => {
    if (!username || !selectedAccount.value) return

    abortMessageLoad()
    const requestController = typeof AbortController === 'function' ? new AbortController() : null
    const abort = () => requestController?.abort()
    signal?.addEventListener('abort', abort, { once: true })
    if (signal?.aborted) abort()
    messageLoadController = requestController
    messageLoadTargetUsername = String(username || '').trim()
    const loadSeq = ++messageLoadSeq
    const accountAtStart = String(selectedAccount.value || '').trim()
    const filterAtStart = String(messageTypeFilter.value || 'all').trim() || 'all'
    const senderFilterAtStart = senderFilterUsername.value
    const trace = createPerfTrace('chat-messages', {
      reset: !!reset,
      loadSeq,
      typeFilter: filterAtStart !== 'all',
      senderFilter: !!senderFilterAtStart
    })

    trace.log('loadMessages:enter', {
      sameSession: activeMessagesFor.value === username
    })
    messagesError.value = ''
    isLoadingMessages.value = true
    activeMessagesFor.value = username

    try {
      const existing = allMessages.value[username] || []
      const container = messageContainerRef.value
      const beforeScrollHeight = container ? container.scrollHeight : 0
      const beforeScrollTop = container ? container.scrollTop : 0
      const beforeWindowed = messageWindow.value?.controlsScroll()
      const filterActive = !!(messageTypeFilter.value && messageTypeFilter.value !== 'all')
      const currentMeta = messagesMeta.value[username] || {}
      const scanOffset = reset
        ? 0
        : Math.max(0, Number(currentMeta.nextScanOffset ?? currentMeta.scanOffset ?? 0) || 0)
      const filterOffset = reset
        ? 0
        : Math.max(0, Number(currentMeta.nextFilterOffset ?? 0) || 0)
      let requestScanOffset = scanOffset
      let requestFilterOffset = filterOffset
      let response = null
      let snapshotGeneration = reset ? null : currentMeta.snapshotGeneration
      const rawChunks = []
      const seenFilterCursors = new Set()
      // 筛选模式按“扫描窗口”分页。不要为了凑满 50 条一直扫；一旦拿到
      // 可渲染结果就先提交给 UI。只有当前窗口没有匹配时，才向前跳过
      // 少量空窗口，避免稀疏类型（红包/文件等）滚到顶部后看起来没反应。
      const maxFilterRequests = filterActive ? 6 : 1

      for (let requestIndex = 0; requestIndex < maxFilterRequests; requestIndex += 1) {
        const requestOffset = filterActive ? requestFilterOffset : (reset ? 0 : existing.length)
        const cursorKey = filterActive ? `${requestScanOffset}:${requestFilterOffset}` : 'default'
        if (filterActive && seenFilterCursors.has(cursorKey)) break
        if (filterActive) seenFilterCursors.add(cursorKey)

        const params = {
          account: accountAtStart,
          username,
          limit: messagePageSize,
          offset: requestOffset,
          order: 'asc'
        }
        if (filterActive) {
          params.render_types = messageTypeFilter.value
          params.filter_mode = 'progressive'
          params.scan_offset = requestScanOffset
          params.scan_limit = messageTypeFilterScanPageSize
        }
        if (senderFilterAtStart) {
          params.sender_username = senderFilterAtStart
        }
        params.source = DEFAULT_CHAT_SOURCE
        if (requestController) params.signal = requestController.signal
        if (isChatPerfLoggingEnabled()) params.perfTraceId = trace.id
        trace.log('loadMessages:request:start', {
          requestIndex,
          offset: requestOffset,
          scanOffset: filterActive ? requestScanOffset : null,
          filterOffset: filterActive ? requestFilterOffset : null,
          scanLimit: filterActive ? messageTypeFilterScanPageSize : null,
          existingCount: existing.length
        })

        response = await api.listChatMessages(params)
        if (loadSeq !== messageLoadSeq || requestController?.signal.aborted || selectedAccount.value !== accountAtStart) return
        const responseGeneration = response.snapshotGeneration
        if (snapshotGeneration !== null && responseGeneration !== snapshotGeneration) {
          await onSnapshotChanged()
          return
        }
        snapshotGeneration = responseGeneration
        const pageRaw = Array.isArray(response?.messages) ? response.messages : []
        rawChunks.push(pageRaw)
        trace.log('loadMessages:request:end', {
          requestIndex,
          rawCount: pageRaw.length,
          accumulatedRawCount: rawChunks.reduce((sum, chunk) => sum + chunk.length, 0),
          total: Number(response?.total || 0),
          hasMore: response?.hasMore,
          nextScanOffset: response?.nextScanOffset,
          nextFilterOffset: response?.nextFilterOffset
        })

        if (!filterActive) break
        if (!response?.hasMore) break
        if (pageRaw.length > 0) break

        const nextScanOffset = Math.max(
          0,
          Number(response?.nextScanOffset ?? (requestScanOffset + messageTypeFilterScanPageSize)) || 0
        )
        const nextFilterOffset = Math.max(0, Number(response?.nextFilterOffset ?? 0) || 0)
        const nextCursorKey = `${nextScanOffset}:${nextFilterOffset}`
        if (nextCursorKey === cursorKey || seenFilterCursors.has(nextCursorKey)) break
        requestScanOffset = nextScanOffset
        requestFilterOffset = nextFilterOffset
      }

      if (!response) response = { messages: [], total: 0, hasMore: false }
      const raw = filterActive
        ? rawChunks.slice().reverse().flat()
        : rawChunks.flat()
      trace.log('loadMessages:normalize:start', {
        rawCount: raw.length
      })
      loadLargeImagePreferences()
      const mapped = dedupeMessagesById(raw.map(normalizeMessage))
      trace.log('loadMessages:normalize:end', {
        mappedCount: mapped.length
      })

      if (
        loadSeq !== messageLoadSeq
        || requestController?.signal.aborted
        || activeMessagesFor.value !== username
        || String(selectedAccount.value || '').trim() !== accountAtStart
        || String(selectedContact.value?.username || '').trim() !== String(username || '').trim()
        || (String(messageTypeFilter.value || 'all').trim() || 'all') !== filterAtStart
        || senderFilterUsername.value !== senderFilterAtStart
      ) {
        trace.log('loadMessages:abort-stale', {
          sameSession: activeMessagesFor.value === username,
          currentLoadSeq: messageLoadSeq,
          filterChanged: messageTypeFilter.value !== filterAtStart || senderFilterUsername.value !== senderFilterAtStart
        })
        return
      }

      trace.log('loadMessages:state-commit:start', {
        mappedCount: mapped.length
      })
      if (reset) {
        const nextList = hydrateQuoteImageUrls(mapped)
        allMessages.value = { ...allMessages.value, [username]: nextList }
        if (!senderFilterAtStart) {
          reconcileSessionOutgoingWithSynced(accountAtStart, username, nextList)
        }
      } else {
        const existingIds = new Set(existing.map((message) => String(message?.id || '')))
        const older = mapped.filter((message) => {
          const id = String(message?.id || '')
          if (!id) return true
          if (existingIds.has(id)) return false
          existingIds.add(id)
          return true
        })
        const nextMessages = hydrateQuoteImageUrls([...older, ...existing])
        allMessages.value = {
          ...allMessages.value,
          [username]: nextMessages
        }
      }
      trace.log('loadMessages:state-commit:end', {
        storedCount: (allMessages.value[username] || []).length
      })

      void restoreVoiceTranscripts(username)

      messagesMeta.value = {
        ...messagesMeta.value,
        [username]: {
          snapshotGeneration,
          total: Number(response?.total || 0),
          hasMore: response?.hasMore,
          renderTypes: filterActive ? String(messageTypeFilter.value || '') : '',
          filterMode: filterActive ? 'progressive' : '',
          scanOffset: filterActive ? scanOffset : null,
          filterOffset: filterActive ? filterOffset : null,
          scanLimit: filterActive ? messageTypeFilterScanPageSize : null,
          nextScanOffset: filterActive
            ? Math.max(
              scanOffset,
              Number(response?.nextScanOffset ?? (scanOffset + messageTypeFilterScanPageSize)) || scanOffset
            )
            : null,
          nextFilterOffset: filterActive
            ? Math.max(0, Number(response?.nextFilterOffset ?? 0) || 0)
            : null
        }
      }
      touchAndTrimConversationCache(username)
      trace.log('loadMessages:meta-commit:end', {
        total: Number(response?.total || 0),
        hasMore: response?.hasMore,
        nextScanOffset: response?.nextScanOffset,
        nextFilterOffset: response?.nextFilterOffset
      })

      trace.log('loadMessages:nextTick:start')
      await nextTick()
      trace.log('loadMessages:nextTick:end', {
        renderedCount: (allMessages.value[username] || []).length
      })
      const nextContainer = messageContainerRef.value
      if (nextContainer) {
        if (reset) {
          nextContainer.scrollTop = nextContainer.scrollHeight
        } else if (!beforeWindowed && !messageWindow.value?.controlsScroll()) {
          const afterScrollHeight = nextContainer.scrollHeight
          nextContainer.scrollTop = beforeScrollTop + (afterScrollHeight - beforeScrollHeight)
        }
      }
      updateJumpToBottomState()
      trace.log('loadMessages:scroll:end', {
        hasContainer: !!nextContainer,
        scrollTop: nextContainer ? nextContainer.scrollTop : null,
        scrollHeight: nextContainer ? nextContainer.scrollHeight : null
      })
    } catch (error) {
      const failure = { status: error?.status, errorName: error?.name, reset: !!reset, loadSeq }
      trace.log('loadMessages:error', failure)
      if (isAbortError(error, requestController)) {
        trace.log('loadMessages:request:aborted')
        return
      }
      console.error('[chat-messages] loadMessages:error', failure)
      if (loadSeq === messageLoadSeq) {
        messagesError.value = error?.message || '加载聊天记录失败'
        if (throwOnError) throw error
      }
    } finally {
      signal?.removeEventListener('abort', abort)
      if (messageLoadController === requestController) {
        messageLoadController = null
        messageLoadTargetUsername = ''
      }
      if (loadSeq === messageLoadSeq) {
        isLoadingMessages.value = false
      }
      trace.log('loadMessages:exit', {
        loading: isLoadingMessages.value,
        hasError: Boolean(messagesError.value)
      })
    }
  }

  const loadMoreMessages = async () => {
    if (!selectedContact.value) return
    if (isLoadingMessages.value) return
    if (searchContext.value?.active) return
    await loadMessages({ username: selectedContact.value.username, reset: false })
  }

  const refreshSelectedMessages = async (options = {}) => {
    if (!selectedContact.value) return
    searchContext.value = { ...searchContext.value, active: false, savedMessages: null, savedMeta: null }
    bumpLocalMediaVersion()
    await loadMessages({ username: selectedContact.value.username, reset: true, ...options })
  }

  const blockStaleSnapshotPaging = () => {
    abortMessageLoad()
    const username = selectedContact.value?.username
    const current = username ? allMessages.value[username] : null
    const currentMeta = username ? messagesMeta.value[username] : null
    // Keep the visible messages and reading position intact while blocking
    // stale-generation paging and evicting other conversations' cached data.
    allMessages.value = current ? { [username]: current } : {}
    cachedConversationOrder.length = 0
    if (username && current) cachedConversationOrder.push(username)
    messagesMeta.value = username && currentMeta
      ? { [username]: { ...currentMeta, hasMore: false } }
      : {}
  }

  const invalidateSnapshotMessages = () => {
    abortMessageLoad()
    const username = selectedContact.value?.username
    const current = username ? allMessages.value[username] : null
    // Keep the visible rows until their replacement arrives; no old offset or
    // cached conversation may be used to page into the newly published files.
    allMessages.value = current ? { [username]: current } : {}
    cachedConversationOrder.length = 0
    if (username && current) cachedConversationOrder.push(username)
    messagesMeta.value = {}
    bumpLocalMediaVersion()
  }

  const refreshCurrentMessageMedia = async () => {
    if (!selectedContact.value?.username) return
    const trace = createPerfTrace('chat-messages', { action: 'refreshCurrentMessageMedia' })
    trace.log('refreshCurrentMessageMedia:start', {
      localMediaVersion: Number(localMediaVersion.value || 0)
    })
    bumpLocalMediaVersion()
    trace.log('refreshCurrentMessageMedia:version-bumped', {
      localMediaVersion: Number(localMediaVersion.value || 0)
    })
    renormalizeLoadedMessages(selectedContact.value.username)
    trace.log('refreshCurrentMessageMedia:renormalized', {
      renderedCount: (allMessages.value[selectedContact.value.username] || []).length
    })
    await nextTick()
    trace.log('refreshCurrentMessageMedia:end')
  }

  const clearVoicePlaybackState = () => {
    try {
      currentPlayingVoice.value?.pause?.()
      if (currentPlayingVoice.value) currentPlayingVoice.value.currentTime = 0
    } catch {}
    currentPlayingVoice.value = null
    playingVoiceId.value = null
    pendingVoiceStarts.value = new Map()
    voiceRefs.clear()
  }

  const resetMessageState = () => {
    projectTranscriptRevision += 1
    pendingLedgerLoad?.abort()
    abortMessageLoad()
    clearPendingVoiceTranscriptions()
    clearVoicePlaybackState()
    allMessages.value = {}
    cachedConversationOrder.length = 0
    messagesMeta.value = {}
    messagesError.value = ''
    highlightMessageId.value = ''
    highlightServerIdStr.value = ''
    clearExpandedImageGroups()
    closeImagePreview()
    closeVideoPreview()
    resetResourceState()
    resourceSidebarOpen.value = false
  }

  const contactProfileCardOpen = ref(false)
  const contactProfileCardMessageId = ref('')
  const contactProfileLoading = ref(false)
  const contactProfileVerificationLoading = ref(false)
  const contactProfileVerificationLoaded = ref(false)
  const contactProfileVerificationError = ref('')
  const contactProfileError = ref('')
  const contactProfileData = ref(null)
  const CONTACT_PROFILE_REQUEST_TIMEOUT_MS = 4500
  const CONTACT_PROFILE_HOVER_INTENT_MS = 250
  const CONTACT_PROFILE_CACHE_TTL_MS = 5 * 60 * 1000
  const CONTACT_VERIFICATION_CACHE_TTL_MS = 5 * 60 * 1000
  const CONTACT_PROFILE_CACHE_MAX_ENTRIES = 128
  const contactProfileCache = new Map()
  const contactProfileInflight = new Map()
  const contactVerificationCache = new Map()
  const contactVerificationInflight = new Map()
  let contactProfileFetchSeq = 0
  let contactProfileHoverIntentTimer = null
  let contactProfileHoverHideTimer = null
  let activeContactProfileRequest = null
  let activeContactVerificationRequest = null

  const makeContactProfileCacheKey = (account, username) => (
    `${String(account || '').trim()}\u0000${String(username || '').trim()}`
  )

  const readTimedCache = (cache, key, ttlMs) => {
    const entry = cache.get(key)
    if (!entry) return null
    if ((Date.now() - Number(entry.updatedAt || 0)) > ttlMs) {
      cache.delete(key)
      return null
    }
    return entry
  }

  const writeTimedCache = (cache, key, data) => {
    cache.delete(key)
    cache.set(key, { updatedAt: Date.now(), data })
    while (cache.size > CONTACT_PROFILE_CACHE_MAX_ENTRIES) {
      const oldestKey = cache.keys().next().value
      if (oldestKey == null) break
      cache.delete(oldestKey)
    }
  }

  const withContactProfileTimeout = (promise, ms, message = '请求超时', controller = null) => {
    let timer = null
    return new Promise((resolve, reject) => {
      timer = setTimeout(() => {
        timer = null
        const error = new Error(message)
        error.code = 'ETIMEDOUT'
        if (controller && !controller.signal.aborted) {
          try { controller.abort() } catch {}
        }
        reject(error)
      }, Math.max(1, Number(ms || 0)))

      Promise.resolve(promise).then(
        (value) => {
          if (timer) clearTimeout(timer)
          timer = null
          resolve(value)
        },
        (error) => {
          if (timer) clearTimeout(timer)
          timer = null
          reject(error)
        }
      )
    })
  }

  const abortInflightRequest = (entry, inflight) => {
    if (!entry) return
    if (inflight.get(entry.key) === entry) inflight.delete(entry.key)
    if (entry.controller && !entry.controller.signal.aborted) {
      try { entry.controller.abort() } catch {}
    }
  }

  const abortActiveContactProfileRequest = () => {
    const entry = activeContactProfileRequest
    activeContactProfileRequest = null
    abortInflightRequest(entry, contactProfileInflight)
  }

  const abortActiveContactVerificationRequest = () => {
    const entry = activeContactVerificationRequest
    activeContactVerificationRequest = null
    abortInflightRequest(entry, contactVerificationInflight)
  }

  const abortContactRequestsExcept = (key) => {
    if (activeContactProfileRequest?.key && activeContactProfileRequest.key !== key) {
      abortActiveContactProfileRequest()
    }
    if (activeContactVerificationRequest?.key && activeContactVerificationRequest.key !== key) {
      abortActiveContactVerificationRequest()
    }
  }

  const requestContactProfile = ({ account, username }) => {
    const key = makeContactProfileCacheKey(account, username)
    const cached = readTimedCache(contactProfileCache, key, CONTACT_PROFILE_CACHE_TTL_MS)
    if (cached) return Promise.resolve(cached.data)

    const pending = contactProfileInflight.get(key)
    if (pending) {
      activeContactProfileRequest = pending
      return pending.promise
    }

    const controller = typeof AbortController === 'function' ? new AbortController() : null
    const params = {
      account,
      source: DEFAULT_CHAT_SOURCE,
      username
    }
    if (controller) params.signal = controller.signal

    const entry = { key, controller, promise: null }
    entry.promise = withContactProfileTimeout(
      api.getChatContactProfile(params),
      CONTACT_PROFILE_REQUEST_TIMEOUT_MS,
      '联系人资料加载超时',
      controller
    ).then((response) => {
      writeTimedCache(contactProfileCache, key, response)
      return response
    }).finally(() => {
      if (contactProfileInflight.get(key) === entry) contactProfileInflight.delete(key)
      if (activeContactProfileRequest === entry) activeContactProfileRequest = null
    })
    contactProfileInflight.set(key, entry)
    activeContactProfileRequest = entry
    return entry.promise
  }

  const requestContactFriendVerifications = ({ account, username }) => {
    const key = makeContactProfileCacheKey(account, username)
    const cached = readTimedCache(contactVerificationCache, key, CONTACT_VERIFICATION_CACHE_TTL_MS)
    if (cached) return Promise.resolve(cached.data)

    const pending = contactVerificationInflight.get(key)
    if (pending) {
      activeContactVerificationRequest = pending
      return pending.promise
    }

    const controller = typeof AbortController === 'function' ? new AbortController() : null
    const params = {
      account,
      q: username,
      source: 'decrypted',
      limit: 200,
      offset: 0
    }
    if (controller) params.signal = controller.signal

    const entry = { key, controller, promise: null }
    entry.promise = withContactProfileTimeout(
      api.listFriendVerifications(params),
      CONTACT_PROFILE_REQUEST_TIMEOUT_MS,
      '好友验证记录加载超时',
      controller
    ).then((response) => {
      const records = (Array.isArray(response?.items) ? response.items : [])
        .filter((item) => String(item?.userName || '').trim() === username)
        .map((item) => ({
          userName: username,
          isSender: !!item?.isSender,
          content: String(item?.content || '').trim(),
          remark: String(item?.remark || '').trim(),
          timeText: String(item?.timeText || '').trim(),
          timestamp: Number(item?.timestamp || 0)
        }))
      writeTimedCache(contactVerificationCache, key, records)
      return records
    }).finally(() => {
      if (contactVerificationInflight.get(key) === entry) contactVerificationInflight.delete(key)
      if (activeContactVerificationRequest === entry) activeContactVerificationRequest = null
    })
    contactVerificationInflight.set(key, entry)
    activeContactVerificationRequest = entry
    return entry.promise
  }

  const contactProfileInitialLoading = computed(() => (
    !!contactProfileLoading.value && !contactProfileData.value
  ))

  const contactProfileResolvedName = computed(() => {
    const profile = contactProfileData.value || {}
    const displayName = String(profile?.displayName || '').trim()
    if (displayName) return displayName
    const contactName = String(selectedContact.value?.name || '').trim()
    if (contactName) return contactName
    return String(profile?.username || selectedContact.value?.username || '').trim()
  })

  const contactProfileResolvedUsername = computed(() => {
    const profile = contactProfileData.value || {}
    return String(profile?.username || selectedContact.value?.username || '').trim()
  })

  const contactProfileResolvedNickname = computed(() => String(contactProfileData.value?.nickname || '').trim())
  const contactProfileResolvedAlias = computed(() => String(contactProfileData.value?.alias || '').trim())
  const contactProfileResolvedRegion = computed(() => String(contactProfileData.value?.region || '').trim())
  const contactProfileResolvedRemark = computed(() => String(contactProfileData.value?.remark || '').trim())
  const contactProfileResolvedSignature = computed(() => String(contactProfileData.value?.signature || '').trim())
  const contactProfileResolvedSource = computed(() => String(contactProfileData.value?.source || '').trim())
  const contactProfileResolvedGroupNickname = computed(() => String(contactProfileData.value?.groupNickname || '').trim())
  const contactProfileIsFriend = computed(() => String(contactProfileData.value?.type || '').trim() === 'friend')
  const contactProfileFriendVerifications = computed(() => (
    Array.isArray(contactProfileData.value?.friendVerifications)
      ? contactProfileData.value.friendVerifications
      : []
  ))
  const contactProfileResolvedHeaderSubtitle = computed(() => {
    const username = contactProfileResolvedUsername.value
    if (username) return `微信ID：${username}`
    const alias = contactProfileResolvedAlias.value
    return alias ? `微信号：${alias}` : ''
  })
  const contactProfileResolvedAddTime = computed(() => {
    const text = String(contactProfileData.value?.addTimeText || '').trim()
    if (text) return text
    const value = contactProfileData.value?.addTime
    if (value == null || value === '') return ''
    const ts = Number(value)
    if (!Number.isFinite(ts) || ts <= 0) return ''
    const date = new Date((ts > 10000000000 ? ts : ts * 1000))
    if (Number.isNaN(date.getTime())) return ''
    const y = date.getFullYear()
    const m = String(date.getMonth() + 1).padStart(2, '0')
    const d = String(date.getDate()).padStart(2, '0')
    return `${y}-${m}-${d}`
  })
  const contactProfileResolvedCommonChatroomCount = computed(() => {
    const value = contactProfileData.value?.commonChatroomCount
    if (value == null || value === '') return null
    const count = Number(value)
    return Number.isFinite(count) && count >= 0 ? count : null
  })
  const contactProfileResolvedCommonChatrooms = computed(() => {
    const rows = Array.isArray(contactProfileData.value?.commonChatrooms)
      ? contactProfileData.value.commonChatrooms
      : []
    const seen = new Set()
    return rows
      .map((row) => {
        const item = row && typeof row === 'object' ? row : {}
        const username = String(item.username || item.roomUsername || '').trim()
        if (!username || seen.has(username)) return null
        seen.add(username)
        return {
          username,
          displayName: String(item.displayName || item.name || item.nickname || '').trim() || '未命名群聊',
          avatar: String(item.avatar || item.avatarUrl || '').trim(),
          avatarColor: String(item.avatarColor || '').trim() || '#07c160'
        }
      })
      .filter(Boolean)
  })
  const contactProfileHasMoreInfo = computed(() => (
    (contactProfileResolvedCommonChatroomCount.value != null && contactProfileResolvedCommonChatroomCount.value > 0)
    || contactProfileResolvedCommonChatrooms.value.length > 0
    || !!contactProfileResolvedSource.value
    || !!contactProfileResolvedAddTime.value
  ))
  const contactProfileResolvedAvatar = computed(() => {
    const avatar = String(contactProfileData.value?.avatar || '').trim()
    if (avatar) return avatar
    return String(selectedContact.value?.avatar || '').trim()
  })
  const contactProfileResolvedAvatarColor = computed(() => (
    String(contactProfileData.value?.avatarColor || '').trim()
    || String(selectedContact.value?.avatarColor || '').trim()
    || '#6b7280'
  ))

  const contactProfileResolvedGender = computed(() => {
    const value = contactProfileData.value?.gender
    if (value == null || value === '') return ''
    const gender = Number(value)
    if (!Number.isFinite(gender)) return ''
    if (gender === 1) return '男'
    if (gender === 2) return '女'
    if (gender === 0) return '未知'
    return String(gender)
  })

  const contactProfileResolvedSourceScene = computed(() => {
    const value = contactProfileData.value?.sourceScene
    if (value == null || value === '') return null
    const scene = Number(value)
    return Number.isFinite(scene) ? scene : null
  })

  const applyCachedContactVerifications = (profile, account, username) => {
    const key = makeContactProfileCacheKey(account, username)
    const cached = readTimedCache(contactVerificationCache, key, CONTACT_VERIFICATION_CACHE_TTL_MS)
    contactProfileVerificationLoaded.value = !!cached
    contactProfileVerificationError.value = ''
    return {
      ...profile,
      friendVerifications: cached ? cached.data : []
    }
  }

  const loadContactFriendVerifications = async () => {
    const seq = contactProfileFetchSeq
    const account = String(selectedAccount.value || '').trim()
    const username = String(contactProfileData.value?.username || '').trim()
    if (!account || !username || !contactProfileIsFriend.value) return

    const key = makeContactProfileCacheKey(account, username)
    abortContactRequestsExcept(key)
    contactProfileVerificationLoading.value = true
    contactProfileVerificationError.value = ''
    try {
      const records = await requestContactFriendVerifications({ account, username })
      if (
        seq !== contactProfileFetchSeq
        || String(contactProfileData.value?.username || '').trim() !== username
      ) return
      contactProfileData.value = {
        ...(contactProfileData.value || {}),
        friendVerifications: records
      }
      contactProfileVerificationLoaded.value = true
    } catch (error) {
      if (seq !== contactProfileFetchSeq || isAbortError(error)) return
      contactProfileVerificationLoaded.value = false
      contactProfileVerificationError.value = error?.code === 'ETIMEDOUT'
        ? '加载超时，请重试'
        : (error?.message || '好友验证记录加载失败')
    } finally {
      if (seq === contactProfileFetchSeq) contactProfileVerificationLoading.value = false
    }
  }

  const fetchContactProfile = async (options = {}) => {
    const seq = ++contactProfileFetchSeq
    const username = String(options?.username || contactProfileData.value?.username || selectedContact.value?.username || '').trim()
    const displayNameFallback = String(options?.displayName || '').trim()
    const avatarFallback = String(options?.avatar || '').trim()
    const account = String(selectedAccount.value || '').trim()
    if (!username || !account) {
      contactProfileData.value = null
      contactProfileLoading.value = false
      return
    }
    const key = makeContactProfileCacheKey(account, username)
    abortContactRequestsExcept(key)

    const contextPatch = {
      groupNickname: String(options?.groupNickname || contactProfileData.value?.groupNickname || '').trim(),
      avatarColor: String(options?.avatarColor || contactProfileData.value?.avatarColor || selectedContact.value?.avatarColor || '').trim()
    }

    contactProfileLoading.value = true
    contactProfileError.value = ''
    try {
      const response = await requestContactProfile({ account, username })
      if (seq !== contactProfileFetchSeq) return
      const matched = response?.contact && typeof response.contact === 'object' ? response.contact : null
      if (matched) {
        const normalized = { ...matched, ...contextPatch, username }
        if (!String(normalized.displayName || '').trim() && displayNameFallback) {
          normalized.displayName = displayNameFallback
        }
        if (!String(normalized.avatar || '').trim() && avatarFallback) {
          normalized.avatar = avatarFallback
        }
        contactProfileData.value = applyCachedContactVerifications(normalized, account, username)
      } else {
        const fallbackType = username.endsWith('@chatroom')
          ? 'group'
          : (username.startsWith('gh_') ? 'official' : 'friend')
        contactProfileData.value = applyCachedContactVerifications({
          username,
          type: fallbackType,
          displayName: displayNameFallback || selectedContact.value?.name || username,
          avatar: avatarFallback || selectedContact.value?.avatar || '',
          avatarColor: contextPatch.avatarColor,
          nickname: '',
          alias: '',
          gender: null,
          region: '',
          remark: '',
          signature: '',
          source: '',
          sourceScene: null,
          addTime: null,
          addTimeText: '',
          commonChatroomCount: null,
          commonChatrooms: [],
          ...contextPatch
        }, account, username)
      }
    } catch (error) {
      if (seq !== contactProfileFetchSeq) return
      if (isAbortError(error)) return
      contactProfileData.value = applyCachedContactVerifications({
        username,
        type: username.endsWith('@chatroom') ? 'group' : (username.startsWith('gh_') ? 'official' : 'friend'),
        displayName: displayNameFallback || selectedContact.value?.name || username,
        avatar: avatarFallback || selectedContact.value?.avatar || '',
        avatarColor: contextPatch.avatarColor,
        nickname: '',
        alias: '',
        gender: null,
        region: '',
        remark: '',
        signature: '',
        source: '',
        sourceScene: null,
        addTime: null,
        addTimeText: '',
        commonChatroomCount: null,
        commonChatrooms: [],
        ...contextPatch
      }, account, username)
      contactProfileError.value = error?.code === 'ETIMEDOUT' ? '' : (error?.message || '加载联系人资料失败')
    } finally {
      if (seq === contactProfileFetchSeq) contactProfileLoading.value = false
    }
  }

  const clearContactProfileHoverIntentTimer = () => {
    if (contactProfileHoverIntentTimer) {
      clearTimeout(contactProfileHoverIntentTimer)
      contactProfileHoverIntentTimer = null
    }
  }

  const clearContactProfileHoverHideTimer = () => {
    if (contactProfileHoverHideTimer) {
      clearTimeout(contactProfileHoverHideTimer)
      contactProfileHoverHideTimer = null
    }
  }

  const closeContactProfileCard = () => {
    clearContactProfileHoverIntentTimer()
    clearContactProfileHoverHideTimer()
    contactProfileFetchSeq++
    abortActiveContactProfileRequest()
    abortActiveContactVerificationRequest()
    contactProfileLoading.value = false
    contactProfileVerificationLoading.value = false
    contactProfileVerificationLoaded.value = false
    contactProfileVerificationError.value = ''
    contactProfileCardOpen.value = false
    contactProfileCardMessageId.value = ''
  }

  const applyContactProfilePreview = (options = {}) => {
    const username = String(options?.username || '').trim()
    const account = String(selectedAccount.value || '').trim()
    if (!username || !account) return
    const displayName = String(options?.displayName || username).trim() || username
    const avatar = String(options?.avatar || '').trim()
    const avatarColor = String(options?.avatarColor || '').trim()
    const groupNickname = String(options?.groupNickname || '').trim()
    const currentUsername = String(contactProfileData.value?.username || '').trim()

    if (currentUsername !== username) {
      contactProfileData.value = applyCachedContactVerifications({
        username,
        type: username.endsWith('@chatroom') ? 'group' : (username.startsWith('gh_') ? 'official' : 'friend'),
        displayName,
        avatar,
        avatarColor,
        nickname: '',
        alias: '',
        gender: null,
        region: '',
        remark: '',
        signature: '',
        source: '',
        sourceScene: null,
        addTime: null,
        addTimeText: '',
        commonChatroomCount: null,
        commonChatrooms: [],
        groupNickname
      }, account, username)
      return
    }

    contactProfileData.value = applyCachedContactVerifications({
      ...(contactProfileData.value || {}),
      displayName: String(contactProfileData.value?.displayName || '').trim() || displayName,
      avatar: String(contactProfileData.value?.avatar || '').trim() || avatar,
      avatarColor: avatarColor || String(contactProfileData.value?.avatarColor || '').trim(),
      groupNickname
    }, account, username)
  }

  const openContactProfileCardAfterIntent = ({ cardId, ...options }) => {
    const username = String(options?.username || '').trim()
    const account = String(selectedAccount.value || '').trim()
    if (!cardId || !username || !account) return
    abortContactRequestsExcept(makeContactProfileCacheKey(account, username))
    applyContactProfilePreview({ ...options, username })
    contactProfileCardMessageId.value = cardId
    contactProfileCardOpen.value = true
    void fetchContactProfile({ ...options, username })
  }

  const scheduleContactProfileCard = (options = {}) => {
    clearContactProfileHoverIntentTimer()
    clearContactProfileHoverHideTimer()
    contactProfileHoverIntentTimer = setTimeout(() => {
      contactProfileHoverIntentTimer = null
      openContactProfileCardAfterIntent(options)
    }, CONTACT_PROFILE_HOVER_INTENT_MS)
  }

  const getMentionContactProfileCardId = (message, user) => {
    const messageId = String(message?.id ?? '').trim()
    const username = String(user?.username || '').trim()
    if (!messageId || !username) return ''
    return `mention:${messageId}:${username}`
  }

  const isMentionContactProfileCardForMessage = (message) => {
    const messageId = String(message?.id ?? '').trim()
    if (!messageId) return false
    return String(contactProfileCardMessageId.value || '').startsWith(`mention:${messageId}:`)
  }

  const onMessageAvatarMouseEnter = (message) => {
    if (!!message?.isSent) return
    const messageId = String(message?.id ?? '').trim()
    if (!messageId) return
    const username = String(message?.senderUsername || '').trim()
    if (!username || username === 'self') return

    const senderName = String(message?.senderDisplayName || message?.sender || '').trim()
    const senderAvatar = String(message?.avatar || '').trim()
    scheduleContactProfileCard({
      cardId: messageId,
      username,
      displayName: senderName,
      avatar: senderAvatar,
      avatarColor: String(message?.avatarColor || '').trim(),
      groupNickname: message?.isGroup ? senderName : ''
    })
  }

  const onMentionMouseEnter = (message, user) => {
    const username = String(user?.username || '').trim()
    if (!username) return
    if (username === 'notify@all') return
    const cardId = getMentionContactProfileCardId(message, user)
    if (!cardId) return

    const displayName = String(user?.displayName || user?.nickname || user?.remark || username).trim()
    const avatar = String(user?.avatar || '').trim()
    scheduleContactProfileCard({
      cardId,
      username,
      displayName,
      avatar,
      avatarColor: String(user?.avatarColor || '').trim(),
      groupNickname: displayName
    })
  }

  const onMessageAvatarMouseLeave = () => {
    clearContactProfileHoverIntentTimer()
    clearContactProfileHoverHideTimer()
    contactProfileHoverHideTimer = setTimeout(() => {
      closeContactProfileCard()
    }, 120)
  }

  const onMentionMouseLeave = () => {
    onMessageAvatarMouseLeave()
  }

  const onContactCardMouseEnter = () => {
    clearContactProfileHoverIntentTimer()
    clearContactProfileHoverHideTimer()
  }

  const onProjectVoiceTranscriptsInvalidated = () => {
    invalidateProjectVoiceTranscripts()
    if (selectedContact.value?.username) void refreshSelectedMessages()
  }

  if (typeof window !== 'undefined') {
    window.addEventListener(PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT, onProjectVoiceTranscriptsInvalidated)
  }

  watch(
    () => selectedContact.value?.username,
    (username) => {
      closeVideoPreview()
      clearPendingVoiceTranscriptions()
      const nextUsername = String(username || '').trim()
      if (nextUsername && Object.prototype.hasOwnProperty.call(allMessages.value || {}, nextUsername)) {
        touchAndTrimConversationCache(nextUsername)
      }
      if (messageLoadTargetUsername && messageLoadTargetUsername !== nextUsername) {
        abortMessageLoad()
      }
      clearExpandedImageGroups()
      loadLargeImagePreferences()
      clearContactProfileHoverHideTimer()
      closeContactProfileCard()
      contactProfileError.value = ''
      contactProfileData.value = null
      resetResourceState()
      if (resourceSidebarOpen.value) {
        void loadResourceItems({ reset: true })
      }
      if (nextUsername && selectedAccount.value) {
        void loadSessionSendOperations(selectedAccount.value, nextUsername)
      }
    }
  )

  watch(
    () => selectedAccount.value,
    () => {
      closeVideoPreview()
      clearPendingVoiceTranscriptions()
      clearExpandedImageGroups()
      loadLargeImagePreferences()
      clearContactProfileHoverHideTimer()
      closeContactProfileCard()
      contactProfileError.value = ''
      contactProfileData.value = null
      resetResourceState()
    }
  )

  watch([selectedAccount, () => selectedContact.value?.username, () => suspended?.value], () => {
    closeImagePreview()
    resetResourceState()
    if (suspended?.value) closeResourceSidebar()
  }, { flush: 'sync' })

  onUnmounted(() => {
    closeImagePreview()
    resourceRequest?.abort()
    pendingLedgerLoad?.abort()
    closeVideoPreview()
    if (typeof window !== 'undefined') {
      window.removeEventListener(PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT, onProjectVoiceTranscriptsInvalidated)
    }
    abortMessageLoad()
    clearPendingVoiceTranscriptions()
    if (highlightTimer) clearTimeout(highlightTimer)
    highlightTimer = null
    cancelImageGroupTransition()
    clearContactProfileHoverIntentTimer()
    clearContactProfileHoverHideTimer()
    abortActiveContactProfileRequest()
    abortActiveContactVerificationRequest()
    clearVoicePlaybackState()
  })

  return {
    allMessages,
    messagesMeta,
    messages,
    renderMessages,
    hasMoreMessages,
    isLoadingMessages,
    messagesError,
    messageContainerRef,
    messageWindow,
    positioningMessage,
    showJumpToBottom,
    messagePageSize,
    messageTypeFilter,
    messageTypeFilterOptions,
    reverseMessageSides,
    previewImageUrl,
    previewImageLoading,
    previewImageError,
    previewImageAsset,
    previewImageItems,
    previewImageIndex,
    previewImageCount,
    previewImageCounterText,
    canSwitchPreviewImage,
    previewVideoUrl,
    previewVideoSourceUrl,
    previewVideoPosterUrl,
    previewVideoId,
    previewVideoError,
    previewVideoGenerating,
    previewVideoNotice,
    canGenerateVideoPreview,
    resourceSidebarOpen,
    resourceTimeGroup,
    resourceItems,
    groupedResourceItems,
    resourceGroupOptions,
    resourceGridStyle,
    resourceLoading,
    resourceError,
    resourceHasMore,
    voiceRefs,
    currentPlayingVoice,
    playingVoiceId,
    pendingVoiceStarts,
    voiceTranscriptionStatus,
    voiceTranscriptionStatusLoading,
    voiceTranscriptionStatusKnown,
    voiceTranscriptionAvailable,
    voiceTranscriptionUnavailableReason,
    refreshVoiceTranscriptionStatus,
    highlightServerIdStr,
    highlightMessageId,
    expandedImageGroupKeys,
    imageGroupActiveItemIds,
    activeImageGroupTransitionKey,
    imageGroupTransitioning,
    contactProfileCardOpen,
    contactProfileCardMessageId,
    contactProfileLoading,
    contactProfileInitialLoading,
    contactProfileVerificationLoading,
    contactProfileVerificationLoaded,
    contactProfileVerificationError,
    contactProfileError,
    contactProfileData,
    contactProfileResolvedName,
    contactProfileResolvedUsername,
    contactProfileResolvedNickname,
    contactProfileResolvedAlias,
    contactProfileResolvedGender,
    contactProfileResolvedRegion,
    contactProfileResolvedRemark,
    contactProfileResolvedSignature,
    contactProfileResolvedSource,
    contactProfileResolvedGroupNickname,
    contactProfileIsFriend,
    contactProfileFriendVerifications,
    contactProfileResolvedSourceScene,
    contactProfileResolvedHeaderSubtitle,
    contactProfileResolvedAddTime,
    contactProfileResolvedCommonChatroomCount,
    contactProfileResolvedCommonChatrooms,
    contactProfileHasMoreInfo,
    contactProfileResolvedAvatar,
    contactProfileResolvedAvatarColor,
    normalizeMessage,
    updateJumpToBottomState,
    scrollToBottom,
    flashMessage,
    scrollToMessageId,
    toggleImageGroupExpanded,
    transitionImageGroupExpanded,
    getImageGroupActiveItemId,
    setImageGroupActiveItemId,
    openImagePreview,
    closeImagePreview,
    showPrevPreviewImage,
    showNextPreviewImage,
    openVideoPreview,
    closeVideoPreview,
    buildMediaPreviewPayload,
    onPreviewVideoError,
    onPreviewVideoReady,
    generateVideoPreview,
    cancelVideoPreviewGeneration,
    openResourceSidebar,
    closeResourceSidebar,
    toggleResourceSidebar,
    loadResourceItems,
    onResourceSidebarScroll,
    openResourcePreview,
    setVoiceRef,
    playVoice,
    transcribeVoiceLocally,
    restoreVoiceTranscripts,
    invalidateProjectVoiceTranscripts,
    playQuoteVoice,
    getQuoteVoiceId,
    getVoiceDurationInSeconds,
    getVoiceWidth,
    isQuotedVoice,
    isQuotedImage,
    isQuotedLink,
    getQuotedLinkText,
    onQuoteImageError,
    onQuoteThumbError,
    onAvatarError,
    shouldShowEmojiDownload,
    onEmojiDownloadClick,
    shouldShowImageLargeReload,
    onTryLoadLargeImageClick,
    onFileClick,
    toggleReverseMessageSides,
    loadMessages,
    loadMoreMessages,
    refreshSelectedMessages,
    blockStaleSnapshotPaging,
    invalidateSnapshotMessages,
    refreshCurrentMessageMedia,
    resetMessageState,
    outgoingOperationsBySession,
    activeSessionOutgoingOperations,
    activeSessionNeedsReviewOperations,
    sendOperationsError,
    registerOptimisticOutgoing,
    updateOptimisticOutgoing,
    dismissOptimisticOutgoing,
    loadSessionSendOperations,
    refreshLedgerReceipt,
    reviewSendOperation,
    getMessageSendReceipt,
    fetchContactProfile,
    loadContactFriendVerifications,
    clearContactProfileHoverHideTimer,
    closeContactProfileCard,
    getMentionContactProfileCardId,
    isMentionContactProfileCardForMessage,
    onMessageAvatarMouseEnter,
    onMessageAvatarMouseLeave,
    onMentionMouseEnter,
    onMentionMouseLeave,
    onContactCardMouseEnter,
    formatFileSize
  }
}
