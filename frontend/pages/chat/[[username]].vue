<template>
  <div ref="chatPageRef" class="chat-page-shell relative h-screen w-full min-w-0 flex overflow-hidden" :class="{ 'is-popout': isPopoutMode }">
    <SessionListPanel v-if="!isPopoutMode" :state="chatState" @lookup="startLookup" @review="startReview" @close-lookup="lookup = null">
      <template #inbox>
        <AutoReplyInbox v-if="selectedAccount && !privacyMode && !mediaSuspended" :account="selectedAccount"
          @select="openSettingsDialog('auto-reply', $event)" />
      </template>
    </SessionListPanel>
    <MessageReview v-if="lookup?.view === 'review'" :account="selectedAccount" :revision="profiles.revisions[selectedAccount] || 0"
      :generation="snapshotRefresh.status.value ? snapshotRefresh.status.value.generation ?? 'legacy' : undefined" @close="lookup = null" />
    <SearchWorkspace v-else-if="lookup" ref="lookupPanel" embedded :term="searchQuery" :chat-account="selectedAccount" @close="lookup = null" />

    <div v-show="!lookup" class="chat-workspace relative flex min-w-0 flex-1">
    <div class="chat-page-main flex-1 flex flex-col min-h-0 min-w-0">
      <div class="flex-1 flex min-h-0 min-w-0">
        <ConversationPane
          v-show="!insightsPanelOpen || !selectedContact"
          :state="chatState"
        />
        <ChatInsightsPanel v-if="insightsPanelOpen && selectedContact" :key="`${selectedAccount}:${selectedContact.username}`" :state="insightsState" :recognition="recognitionState" :contact="selectedContact" :locate-source="locateInsightSource" :privacy-mode="privacyMode" :show-settings="insightsSettingsOpen" @configure="openSettingsDialog('ai')" @close="insightsPanelOpen = false" />
      </div>
    </div>

    <ResourceSidebar v-if="messageState.resourceSidebarOpen.value" :state="chatState" />
    <VoiceTranscriptionSidebar v-if="voiceSidebarOpen" :state="chatState" />
    <SessionDetailDrawer
      v-if="sessionDetailDrawerOpen"
      open
      :api="api"
      :account="selectedAccount"
      :username="selectedContact?.username"
      :snapshot-generation="snapshotRefresh.status.value ? snapshotRefresh.status.value.generation ?? 'legacy' : undefined"
      :contact="selectedContact"
      :privacy-mode="privacyMode"
      :active-sender-filter="searchState.senderFilterUsername.value"
      :active-kind-filter="messageTypeFilter"
      :can-popout="canOpenSessionPopout"
      :minutes-enabled="canOpenMinutes"
      :jump-disabled="isLoadingMessages || searchState.isJumpingToFirst.value"
      :export-disabled="exportState.isExportCreating.value"
      :can-open-related-chat="!isPopoutMode"
      :show-mode-switch="!isPopoutMode"
      :class="{ 'session-detail-drawer--overlay': isPopoutMode }"
      @close="closeSessionDetailDrawer"
      @switch-ai="switchDrawerToAi"
      @filter-kind="filterSessionDetailKind"
      @filter-sender="onFilterSender"
      @open-chat="openSessionDetailRelatedChat"
      @open-insights="closeSessionDetailDrawer(); toggleInsightsPanel()"
      @open-chat-minutes="closeSessionDetailDrawer(); openChatMinutes()"
      @open-export="closeSessionDetailDrawer(); exportState.openExportModal()"
      @open-messages="openAllSessionDetailMessages"
      @jump-first="jumpToSessionDetailFirst"
      @jump-shard="jumpToSessionDetailShard"
      @open-popout="openSessionPopout(selectedContact)"
    />
    <GroupMembersSidebar
      v-if="groupMembersSidebarOpen && selectedContact?.isGroup"
      :key="`${selectedAccount}:${selectedContact.username}`"
      :account="selectedAccount"
      :username="selectedContact.username"
      :privacy-mode="privacyMode"
      :active-sender-filter="searchState.senderFilterUsername.value"
      :state="chatState"
      @mention-member="onMentionMember"
      @filter-sender="onFilterSender"
    />
    <ChatAgentPanel v-if="aiSidebarOpen" :account="selectedAccount" :contact="selectedContact" :contacts="contacts" :focus-task-id="aiFocusTaskId" :locate-source="locateAiSource" :prepare-source="prepareAiSource" :profile-state="chatState" :show-mode-switch="!isPopoutMode && !!selectedContact" @close="aiSidebarOpen = false" @switch-detail="switchDrawerToDetail" />
    <ChatOverlays
      v-if="overlaysMounted"
      :state="chatState"
      :minutes-search-count="canOpenMinutes ? (minutesSearchSelection?.hits.length ?? 0) : 0"
      @quote-message="onQuoteMessage"
      @mention-member="onMentionMember"
      @open-search-minutes="openSearchMinutes"
    />
    </div>
    <ChatMinutesDialog
      v-if="minutesRequest"
      v-model:model-id="minutesModelId"
      v-model:format="minutesFormat"
      :scope="minutesRequest.search
        ? `当前会话 · 已加载的前 ${minutesRequest.search.hits.length} 条${minutesRequest.search.keyword ? '关键词结果' : '类型筛选结果'}`
        : '当前会话 · 最近 80 条消息以内'"
      :profiles="minutesProfiles"
      :busy="minutesBusy"
      :result="minutesResult"
      :error="minutesError"
      :output-label="minutesOutputLabel"
      @close="closeChatMinutes"
      @generate="generateChatMinutes"
      @open-output="openMinutesOutput"
    />
    <QuickSwitcher
      v-if="quickSwitcherOpen"
      :open="quickSwitcherOpen"
      :contacts="contacts"
      :selected-username="selectedContact?.username"
      :account="selectedAccount || ''"
      :privacy-mode="privacyMode"
      :can-popout="canOpenSessionPopout"
      @select="selectQuickSwitcherContact"
      @popout="openSessionPopout"
      @close="closeQuickSwitcher"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { storeToRefs } from 'pinia'

import AutoReplyInbox from '~/components/chat/AutoReplyInbox.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { useApplicationAccountsStore } from '~/stores/applicationAccounts'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import { CHAT_PANEL_LOADERS, useAppPreload } from '~/composables/useAppPreload'
import { useChatWarmup } from '~/composables/chat/useChatWarmup'

const ResourceSidebar = defineNamedAsyncComponent('ResourceSidebar', CHAT_PANEL_LOADERS.ResourceSidebar)
const VoiceTranscriptionSidebar = defineNamedAsyncComponent('VoiceTranscriptionSidebar', CHAT_PANEL_LOADERS.VoiceTranscriptionSidebar)
const QuickSwitcher = defineNamedAsyncComponent('QuickSwitcher', CHAT_PANEL_LOADERS.QuickSwitcher)
const ChatOverlays = defineNamedAsyncComponent('ChatOverlays', CHAT_PANEL_LOADERS.ChatOverlays)
const MessageReview = defineNamedAsyncComponent('MessageReview', CHAT_PANEL_LOADERS.MessageReview)
const SearchWorkspace = defineNamedAsyncComponent('SearchWorkspace', CHAT_PANEL_LOADERS.SearchWorkspace)
const GroupMembersSidebar = defineNamedAsyncComponent('GroupMembersSidebar', CHAT_PANEL_LOADERS.GroupMembersSidebar)
const SessionDetailDrawer = defineNamedAsyncComponent('SessionDetailDrawer', CHAT_PANEL_LOADERS.SessionDetailDrawer)
const ChatAgentPanel = defineNamedAsyncComponent('ChatAgentPanel', CHAT_PANEL_LOADERS.ChatAgentPanel)
const ChatInsightsPanel = defineNamedAsyncComponent('ChatInsightsPanel', CHAT_PANEL_LOADERS.ChatInsightsPanel)
const ChatMinutesDialog = defineNamedAsyncComponent('ChatMinutesDialog', CHAT_PANEL_LOADERS.ChatMinutesDialog)
import { useChatInsights } from '~/composables/chat/useChatInsights'
import { useMessageRecognition } from '~/composables/chat/useMessageRecognition'
import { useApi } from '~/composables/useApi'
import { createEmptySearchContext, useChatSearch } from '~/composables/chat/useChatSearch'
import { useChatSessions } from '~/composables/chat/useChatSessions'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { useChatReceiptSync } from '~/composables/chat/useChatReceiptSync'
import { useSnapshotRefresh } from '~/composables/chat/useSnapshotRefresh'
import { useGroupPins } from '~/composables/chat/useGroupPins'
import { useChatExport } from '~/composables/chat/useChatExport'
import { useChatMinutes } from '~/composables/chat/useChatMinutes'
import { useChatEditing } from '~/composables/chat/useChatEditing'
import { useChatHistoryWindows } from '~/composables/chat/useChatHistoryWindows'
import {
  formatCount as formatSearchCount,
  formatMessageFullTime,
  formatTransferAmount,
  getChatHistoryPreviewLines,
  getRedPacketText,
  getTransferTitle,
  highlightKeyword,
  isTransferOverdue,
  isTransferReturned
} from '~/lib/chat/formatters'
import { heatColor } from '~/lib/wrapped/heatmap'
import { parseTextWithEmoji } from '~/lib/wechat-emojis'
import { PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT } from '~/lib/voice-transcript-invalidation'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useFluidStatusStore } from '~/stores/fluidStatus'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { createAiNavigationConsumer } from '~/utils/createAiNavigationConsumer'
import { makeSessionDraftKey } from '~/utils/nativeSendHelpers'
import { usePrivacyStore } from '~/stores/privacy'
import { isImeComposing } from '~/utils/ime'
import { hasBlockingModal } from '~/utils/modal'

defineOptions({ name: 'ChatPage' })
definePageMeta({
  key: 'chat'
})

useHead({
  title: '聊天记录 - xwechat'
})

const route = useRoute()
const chatPageRef = ref(null)
const chatPageActive = ref(true)
const snapshotRefreshReady = ref(false)
const quickSwitcherOpen = ref(false)
const quickSwitcherRequested = useState('quick-switcher-requested', () => false)
let quickSwitcherOpener = null
let chatInitialized = false
let savedScrollPositions = []
const api = useApi()
const apiBase = useApiBase()
const { openDialog: openSettingsDialog } = useSettingsDialog()

const routeUsername = computed(() => {
  if (chatAccounts.isSessionWindow) return chatAccounts.sessionTarget?.username || ''
  const raw = route.params.username
  return (Array.isArray(raw) ? raw[0] : raw) || ''
})

const isDesktopShell = () => {
  if (!process.client || typeof window === 'undefined') return false
  return !!window.wechatDesktop?.__brand
}

const desktopDebugEnabled = ref(false)
const chatBootstrapStartedAt = process.client && typeof performance !== 'undefined' ? performance.now() : 0
let messageLoadSequence = 0
let selectionLoad = null
let firstSelectContactLogged = false
let firstLoadMessagesLogged = false

const resolveDesktopDebugEnabled = async () => {
  if (!isDesktopShell() || typeof window.wechatDesktop?.isDebugEnabled !== 'function') {
    desktopDebugEnabled.value = false
    return false
  }

  try {
    desktopDebugEnabled.value = !!(await window.wechatDesktop.isDebugEnabled())
  } catch {
    desktopDebugEnabled.value = false
  }

  return desktopDebugEnabled.value
}

const chatBootstrapElapsedMs = () => {
  if (!process.client || typeof performance === 'undefined') return null
  const elapsed = performance.now() - chatBootstrapStartedAt
  return Number.isFinite(elapsed) ? Number(elapsed.toFixed(1)) : null
}

const shouldLogChatBootstrap = () => isDesktopShell() || desktopDebugEnabled.value

const logChatBootstrap = (phase, details = {}) => {
  if (!shouldLogChatBootstrap()) return
  try {
    window.wechatDesktop?.logDebug?.('chat-bootstrap', phase, details)
  } catch {}
  console.info(`[chat-bootstrap] ${phase}`, {
    elapsedMs: chatBootstrapElapsedMs(),
    route: route.fullPath,
    ...details
  })
}

const waitForNextPaint = async () => {
  await nextTick()
  if (!process.client || typeof window === 'undefined') return
  await new Promise((resolve) => {
    window.requestAnimationFrame(() => {
      window.setTimeout(resolve, 0)
    })
  })
}

const nextMessageLoadToken = () => {
  messageLoadSequence += 1
  return messageLoadSequence
}

const buildTransientContact = ({ username, name = '', avatar = '', isGroup = null } = {}) => {
  const u = String(username || '').trim()
  const displayName = String(name || u).trim() || u
  return {
    id: u,
    username: u,
    name: displayName,
    avatar: String(avatar || '').trim() || null,
    avatarColor: '#4B5563',
    lastMessage: '',
    lastMessageTime: '',
    unreadCount: 0,
    isGroup: typeof isGroup === 'boolean' ? isGroup : u.endsWith('@chatroom'),
    isTop: false
  }
}

const buildChatPath = (username) => {
  return username ? `/chat/${encodeURIComponent(username)}` : '/chat'
}

const privacyStore = usePrivacyStore()
privacyStore.init()
const { privacyMode } = storeToRefs(privacyStore)

const chatAccounts = useChatAccountsStore()
const isPopoutMode = computed(() => chatAccounts.isSessionWindow === true)
const canOpenSessionPopout = computed(() => process.client && !isPopoutMode.value &&
  typeof window.wechatDesktop?.openSessionChatWindow === 'function')
const { selectedAccount } = storeToRefs(chatAccounts)

const searchContext = ref(createEmptySearchContext())
const senderFilter = ref(null)

const sessionState = useChatSessions({
  chatAccounts,
  selectedAccount,
  api
})

const {
  availableAccounts,
  contacts,
  selectedContact,
  searchQuery,
  filteredContacts,
  isLoadingContacts,
  contactsError,
  showSearchAccountSwitcher,
  sessionListWidth,
  sessionListResizing,
  loadContacts,
  loadSessionsForSelectedAccount,
  refreshSessionsForSelectedAccount,
  onSessionListResizerPointerDown,
  stopSessionListResize,
  resetSessionListWidth
} = sessionState

const { visit: searchVisit, lookup, epoch: searchEpoch, suspended: searchSuspended, clear: clearSearchVisit } = useSearchVisit()
const profiles = useApplicationAccountsStore()
const lookupPanel = ref(null)
function startReview() {
  if (isPopoutMode.value || searchSuspended.value || !selectedAccount.value) return
  searchState.closeMessageSearch('message-review')
  searchState.closeTimeSidebar()
  clearSearchVisit()
  lookup.value = { account: selectedAccount.value, q: '', view: 'review' }
}
function startLookup() {
  if (isPopoutMode.value || searchSuspended.value) return
  if (lookup.value && lookup.value.view !== 'review') {
    lookup.value.q = searchQuery.value
    return lookupPanel.value?.search?.()
  }
  searchState.closeMessageSearch('unified-search')
  searchState.closeTimeSidebar()
  clearSearchVisit()
  lookup.value = { account: selectedAccount.value, q: searchQuery.value }
}
watch(lookup, request => { searchQuery.value = request ? request.q : '' }, { flush: 'sync' })
watch([selectedAccount, searchEpoch, () => profiles.revisions[selectedAccount.value]], () => {
  lookup.value = null
  searchQuery.value = ''
}, { flush: 'sync' })

const mediaSuspended = useDesktopSuspended()
const messageState = useChatMessages({
  suspended: computed(() => !chatPageActive.value || mediaSuspended.value),
  api,
  apiBase,
  selectedAccount,
  selectedContact,
  privacyMode,
  searchContext,
  senderFilter,
  onSnapshotChanged: () => snapshotRefresh.refreshView(),
  onSendReceiptChanged: notifySendReceiptChanged
})

const publishSendReceipt = useChatReceiptSync({
  account: selectedAccount,
  username: computed(() => selectedContact.value?.username),
  active: computed(() => isDesktopShell() && chatPageActive.value && snapshotRefreshReady.value),
  onReceiptChanged: messageState.refreshLedgerReceipt
})

function notifySendReceiptChanged(account, username, intentId) {
  if (!isDesktopShell()) return
  try {
    publishSendReceipt(account, username, intentId)
  } catch (error) {
    messageState.sendOperationsError.value = `回执同步通知失败：${error.message}`
  }
}

const {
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
  previewVideoUrl,
  previewVideoPosterUrl,
  previewVideoError,
  highlightServerIdStr,
  highlightMessageId,
  normalizeMessage,
  updateJumpToBottomState,
  scrollToBottom,
  flashMessage,
  scrollToMessageId,
  openImagePreview,
  closeImagePreview,
  openVideoPreview,
  closeVideoPreview,
  onPreviewVideoError,
  loadMessages,
  loadMoreMessages,
  refreshSelectedMessages,
  refreshCurrentMessageMedia,
  resetMessageState,
  onAvatarError,
  contactProfileCardOpen,
  contactProfileCardMessageId,
  contactProfileLoading,
  contactProfileError,
  contactProfileResolvedName,
  contactProfileResolvedUsername,
  contactProfileResolvedNickname,
  contactProfileResolvedAlias,
  contactProfileResolvedGender,
  contactProfileResolvedRegion,
  contactProfileResolvedRemark,
  contactProfileResolvedSignature,
  contactProfileResolvedSource,
  contactProfileResolvedSourceScene,
  contactProfileResolvedAvatar,
  clearContactProfileHoverHideTimer,
  closeContactProfileCard,
  onMessageAvatarMouseEnter,
  onMessageAvatarMouseLeave,
  onContactCardMouseEnter,
  toggleReverseMessageSides
} = messageState

const groupAnnouncement = ref('')
const groupAnnouncementOpen = ref(false)
let groupAnnouncementRequestSeq = 0

const loadGroupAnnouncement = async (username) => {
  const seq = ++groupAnnouncementRequestSeq
  const account = String(selectedAccount.value || '').trim()
  const target = String(username || '').trim()
  groupAnnouncement.value = ''
  groupAnnouncementOpen.value = false
  if (!account || !target.endsWith('@chatroom')) return

  try {
    const response = await api.getChatContactProfile({ account, username: target, source: 'auto' })
    if (
      seq !== groupAnnouncementRequestSeq
      || account !== String(selectedAccount.value || '').trim()
      || target !== String(selectedContact.value?.username || '').trim()
    ) return
    groupAnnouncement.value = String(response?.contact?.announcement || '').trim()
  } catch (error) {
    if (seq === groupAnnouncementRequestSeq && account === String(selectedAccount.value || '').trim()) {
      console.warn('[chat] 加载群公告失败:', error)
    }
  }
}

const openGroupAnnouncement = () => {
  if (groupAnnouncement.value) groupAnnouncementOpen.value = true
}

const closeGroupAnnouncement = () => {
  groupAnnouncementOpen.value = false
}

let exitSearchContext = async () => {}

const runMessageLoad = async ({ username, reset = true, deferUntilPaint = false, reason = '', token = nextMessageLoadToken() } = {}) => {
  const nextUsername = String(username || '').trim()
  if (!nextUsername) return false

  if (deferUntilPaint) {
    logChatBootstrap('loadMessages:scheduled', {
      username: nextUsername,
      reason,
      token
    })
    await waitForNextPaint()
    if (token !== messageLoadSequence) {
      logChatBootstrap('loadMessages:skipped-stale', {
        username: nextUsername,
        reason,
        token
      })
      return false
    }
  }

  const isFirstLoad = !firstLoadMessagesLogged
  if (isFirstLoad) {
    firstLoadMessagesLogged = true
  }

  logChatBootstrap(isFirstLoad ? 'loadMessages:first:start' : 'loadMessages:start', {
    username: nextUsername,
    reason,
    token,
    reset
  })

  await loadMessages({ username: nextUsername, reset })

  logChatBootstrap(isFirstLoad ? 'loadMessages:first:end' : 'loadMessages:end', {
    username: nextUsername,
    reason,
    token,
    renderedMessages: messages.value.length
  })

  return true
}

let snapshotWindowLoadState = { seq: 0, username: '', status: '' }

const selectContact = async (contact, options = {}) => {
  if (!contact) return
  if (isPopoutMode.value && (contact.username !== chatAccounts.sessionTarget?.username ||
      selectedAccount.value !== chatAccounts.sessionTarget?.account)) {
    throw new Error('独立窗口不能切换会话')
  }
  const selectionReason = String(options.reason || 'manual-select').trim() || 'manual-select'
  const loadToken = nextMessageLoadToken()
  const prevUsername = selectedContact.value?.username || ''
  const nextUsername = contact?.username || ''
  if (searchContext.value?.active && searchContext.value.username && searchContext.value.username !== nextUsername) {
    await exitSearchContext({ applyPending: false })
  }
  if (options.expectedAccount &&
      (selectedAccount.value !== options.expectedAccount || !chatPageActive.value || loadToken !== messageLoadSequence)) return
  if (['manual-select', 'quick-switcher', 'desktop-notification'].includes(selectionReason)) lookup.value = null

  const isFirstSelect = !firstSelectContactLogged
  if (isFirstSelect) {
    firstSelectContactLogged = true
  }
  logChatBootstrap(isFirstSelect ? 'selectContact:first' : 'selectContact', {
    username: nextUsername,
    reason: selectionReason,
    deferLoadMessages: !!options.deferLoadMessages,
    skipLoadMessages: !!options.skipLoadMessages,
    syncRoute: options.syncRoute !== false
  })

  const accountAtSelect = selectedAccount.value
  if (prevUsername !== nextUsername) savedScrollPositions = []
  selectedContact.value = contact
  if (!nextUsername) return

  if (!options.skipLoadMessages) {
    const canApplyPending = Boolean(
      prevUsername
      && nextUsername !== prevUsername
      && typeof snapshotRefresh !== 'undefined'
      && snapshotRefresh?.hasPendingUpdate?.value
      && !snapshotRefresh?.paused?.value
      && snapshotRefreshReady?.value
      && !(typeof mediaSuspended !== 'undefined' && mediaSuspended?.value)
      && !searchState?.isViewingSearchResults?.()
    )
    if (canApplyPending) {
      const beforeSnapshotLoadSeq = snapshotWindowLoadState.seq
      selectionLoad = (async () => {
        try {
          await snapshotRefresh.applyPendingUpdate()
        } catch (error) {
          console.warn('[chat] 切换会话应用待更新快照失败，回退常规加载:', error)
        }
        if (
          loadToken !== messageLoadSequence
          || !chatPageActive.value
          || selectedAccount.value !== accountAtSelect
          || selectedContact.value?.username !== nextUsername
          || (typeof mediaSuspended !== 'undefined' && mediaSuspended?.value)
        ) {
          return false
        }
        if (
          snapshotWindowLoadState.seq > beforeSnapshotLoadSeq
          && snapshotWindowLoadState.username === nextUsername
        ) {
          return snapshotWindowLoadState.status === 'loaded'
        }
        return runMessageLoad({
          username: nextUsername,
          reset: true,
          deferUntilPaint: !!options.deferLoadMessages,
          reason: selectionReason,
          token: loadToken
        })
      })()
    } else {
      selectionLoad = runMessageLoad({
        username: nextUsername,
        reset: true,
        deferUntilPaint: !!options.deferLoadMessages,
        reason: selectionReason,
        token: loadToken
      })
    }
  }

  if (!isPopoutMode.value && chatPageActive.value && options.syncRoute !== false && nextUsername) {
    const current = routeUsername.value || ''
    if (current !== nextUsername) {
      await navigateTo(buildChatPath(nextUsername), { replace: options.replaceRoute !== false })
    }
  }
}

const applyRouteSelection = async (options = {}) => {
  if (!chatPageActive.value) return
  if (isPopoutMode.value && !chatAccounts.sessionTarget) return
  const selectionReason = String(options.reason || 'route-selection').trim() || 'route-selection'
  const requested = routeUsername.value || ''
  const fallbackToFirstWhenMissing = !isPopoutMode.value && !!options.fallbackToFirstWhenMissing
  // Returning via the chat icon should resume the conversation, not select row one.
  if (!requested && selectedContact.value?.username) {
    await navigateTo(buildChatPath(selectedContact.value.username), { replace: true })
    return
  }
  if ((!contacts.value || contacts.value.length === 0) && requested) {
    if (selectedContact.value?.username === requested) {
      return
    }
    await selectContact(buildTransientContact({ username: requested }), {
      syncRoute: false,
      deferLoadMessages: !!options.deferLoadMessages,
      reason: `${selectionReason}:transient-route-empty-list`
    })
    return
  }
  if (!contacts.value || contacts.value.length === 0) {
    selectedContact.value = null
    return
  }

  if (requested) {
    if (selectedContact.value?.username === requested) {
      return
    }
    const matched = contacts.value.find((contact) => contact.username === requested)
    if (matched) {
      if (selectedContact.value?.username !== matched.username) {
        await selectContact(matched, {
          syncRoute: false,
          deferLoadMessages: !!options.deferLoadMessages,
          reason: `${selectionReason}:matched-route`
        })
      }
      return
    }
    if (fallbackToFirstWhenMissing) {
      await selectContact(contacts.value[0], {
        syncRoute: true,
        replaceRoute: true,
        deferLoadMessages: !!options.deferLoadMessages,
        reason: `${selectionReason}:route-missing-fallback-first-contact`
      })
      return
    }
    await selectContact(buildTransientContact({ username: requested }), {
      syncRoute: false,
      deferLoadMessages: !!options.deferLoadMessages,
      reason: `${selectionReason}:transient-route`
    })
    return
  }

  await selectContact(contacts.value[0], {
    syncRoute: true,
    replaceRoute: true,
    deferLoadMessages: !!options.deferLoadMessages,
    reason: `${selectionReason}:fallback-first-contact`
  })
}

const searchState = useChatSearch({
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
  senderFilter,
  selectContact,
  loadMoreMessages,
  refreshSelectedMessages,
  blockStaleSnapshotPaging: messageState.blockStaleSnapshotPaging,
  invalidateSnapshotMessages: messageState.invalidateSnapshotMessages,
  showJumpToBottom: messageState.showJumpToBottom,
  hasPendingSnapshotUpdate: () => Boolean(snapshotRefresh?.hasPendingUpdate?.value),
  onApplyPendingSnapshotUpdate: () => snapshotRefresh?.applyPendingUpdate?.(),
  onSnapshotChanged: () => snapshotRefresh.refreshView()
})

exitSearchContext = searchState.exitSearchContext

const { minutesSearchSelection } = searchState
const {
  canOpenMinutes, request: minutesRequest, profiles: minutesProfiles, modelId: minutesModelId,
  format: minutesFormat, result: minutesResult, busy: minutesBusy, error: minutesError,
  outputLabel: minutesOutputLabel, open: openChatMinutes, close: closeChatMinutes,
  generate: generateChatMinutes, openOutput: openMinutesOutput
} = useChatMinutes({ selectedAccount, selectedContact, privacyMode, active: chatPageActive, isPopoutMode })
const openSearchMinutes = () => {
  if (minutesSearchSelection.value) void openChatMinutes(minutesSearchSelection.value)
}

const snapshotRefresh = useSnapshotRefresh({
  api,
  selectedAccount,
  manageWatcher: !chatAccounts.isSessionWindow,
  active: computed(() => chatPageActive.value && snapshotRefreshReady.value),
  getDisplayedGeneration: () => {
    const meta = messagesMeta.value[selectedContact.value?.username]
    return meta ? meta.snapshotGeneration : null
  },
  shouldDeferViewUpdate: () => searchState.isBrowsingHistoryOrSearch(),
  onDeferred: () => {
    searchState.deferSnapshotWindow()
  },
  onPublished: async ({ account, signal }) => {
    // A manual refresh may replace a legacy import without changing its generation.
    void groupPins.refresh()
    const targetUsername = selectedContact.value?.username || ''
    try {
      await searchState.refreshSnapshotWindow({ signal })
      if (!signal.aborted && account === selectedAccount.value && targetUsername && selectedContact.value?.username === targetUsername) {
        snapshotWindowLoadState = {
          seq: snapshotWindowLoadState.seq + 1,
          username: targetUsername,
          status: 'loaded'
        }
      }
    } catch (error) {
      if (!signal.aborted && account === selectedAccount.value && targetUsername && selectedContact.value?.username === targetUsername) {
        snapshotWindowLoadState = {
          seq: snapshotWindowLoadState.seq + 1,
          username: targetUsername,
          status: 'failed'
        }
      }
      throw error
    }
    if (signal.aborted || account !== selectedAccount.value) return
    await refreshSessionsForSelectedAccount({ sourceOverride: 'decrypted', force: true, throwOnError: true, signal })
    if (signal.aborted || account !== selectedAccount.value) return
    const rawNewCount = Number(
      snapshotRefresh.status.value?.new_messages_count
      ?? snapshotRefresh.status.value?.new_count
      ?? snapshotRefresh.status.value?.newCount
      ?? 0
    )
    lastSyncNewCount.value = Number.isFinite(rawNewCount) && rawNewCount > 0 ? Math.trunc(rawNewCount) : 0
    lastSyncSuccessAt.value = Date.now()
  }
})
const lastSyncSuccessAt = ref(0)
const lastSyncNewCount = ref(0)

const applyPendingSnapshotUpdate = () => snapshotRefresh.applyPendingUpdate()
const refreshChatFromWechat = () => snapshotRefresh.refreshOnce()

let locateServerIdTimer = null
const locateMessageByServerId = async (serverIdStr) => {
  if (!process.client) return false
  const target = String(serverIdStr || '').trim()
  if (!target) return false
  if (!selectedContact.value) return false
  const account = selectedAccount.value
  const username = selectedContact.value.username
  const sameConversation = () => selectedAccount.value === account && selectedContact.value?.username === username

  for (let i = 0; i < 30; i++) {
    if (!sameConversation()) return false
    const list = messages.value || []
    const found = list.find((message) => String(message?.serverIdStr || message?.serverId || '').trim() === target)
    if (found) {
      if (!await scrollToMessageId(found.id) || !sameConversation()) return false
      highlightServerIdStr.value = target
      if (locateServerIdTimer) clearTimeout(locateServerIdTimer)
      locateServerIdTimer = setTimeout(() => {
        highlightServerIdStr.value = ''
        locateServerIdTimer = null
      }, 1800)
      return true
    }

    if (!hasMoreMessages.value) break
    if (isLoadingMessages.value) {
      await new Promise((resolve) => setTimeout(resolve, 120))
      continue
    }
    await loadMoreMessages()
  }

  return false
}

const exportState = useChatExport({
  api,
  apiBase,
  contacts,
  selectedAccount,
  selectedContact,
  privacyMode
})

const historyState = useChatHistoryWindows({
  api,
  apiBase,
  selectedAccount,
  selectedContact,
  openImagePreview,
  openVideoPreview
})

const editingState = useChatEditing({
  api,
  selectedAccount,
  selectedContact,
  locateMessageByServerId
})

// A failed refresh also empties the account list; only a loaded list confirms removal.
watch(availableAccounts, (accounts) => {
  if (chatAccounts.loaded) editingState.draftStore.retainAccounts(accounts)
})

const {
  contextMenu,
  closeContextMenu
} = editingState

const {
  floatingWindows,
  closeTopFloatingWindow,
  closeChatHistoryModal,
  chatHistoryModalVisible,
  onFloatingWindowMouseMove,
  onFloatingWindowMouseUp
} = historyState

const { stopExportPolling } = exportState

watch(() => searchVisit.value?.returning, returning => {
  const trip = searchVisit.value
  if (!returning || trip?.view !== 'export-missing' || trip.data?.source !== 'dialog') return
  if (isPopoutMode.value || searchSuspended.value || trip.account !== selectedAccount.value
    || exportState.exportJob.value?.exportId !== trip.data.exportId) {
    clearSearchVisit()
    return
  }
  exportState.exportModalOpen.value = true
})

const voiceSidebarOpen = ref(false)
const voicePanelBusy = ref(false)
const voicePanelError = ref('')
const voiceBatchJob = ref({ status: 'idle', percent: 0 })
const voiceBatchConcurrency = ref(0)
let voiceBatchPollTimer = null
let voicePanelRequestRevision = 0

const isVoiceBatchActive = (job = voiceBatchJob.value) => {
  return ['queued', 'running'].includes(String(job?.status || '').toLowerCase())
}

const normalizeVoiceBatchConcurrency = (value) => {
  const concurrency = Number(value)
  return Number.isInteger(concurrency) && concurrency >= 0 ? concurrency : 0
}

const setVoiceBatchConcurrency = (value) => {
  if (voicePanelBusy.value || isVoiceBatchActive()) return
  voiceBatchConcurrency.value = normalizeVoiceBatchConcurrency(value)
}

const voiceApiErrorMessage = (error, fallback) => {
  const detail = error?.data?.detail || error?.detail
  if (detail && typeof detail === 'object') return String(detail.message || fallback)
  return String(detail || error?.message || fallback)
}

const isVoiceJobMissingError = (error) => {
  const status = Number(error?.statusCode || error?.status || error?.response?.status || 0)
  return status === 404 || /\b404\b|(?:任务|job).*(?:不存在|not found)/i.test(voiceApiErrorMessage(error, ''))
}

const beginVoicePanelRequest = () => {
  const context = {
    revision: ++voicePanelRequestRevision,
    account: String(selectedAccount.value || '')
  }
  voicePanelBusy.value = true
  voicePanelError.value = ''
  stopVoiceBatchPolling()
  return context
}

const voicePanelContextStillCurrent = (context) => (
  context?.revision === voicePanelRequestRevision
  && context.account === String(selectedAccount.value || '')
)

const stopVoiceBatchPolling = () => {
  if (!voiceBatchPollTimer) return
  clearTimeout(voiceBatchPollTimer)
  voiceBatchPollTimer = null
}

const scheduleVoiceBatchPoll = () => {
  stopVoiceBatchPolling()
  if (!process.client || !chatPageActive.value || !voiceSidebarOpen.value || !isVoiceBatchActive()) return
  voiceBatchPollTimer = window.setTimeout(() => {
    voiceBatchPollTimer = null
    void pollVoiceBatch()
  }, 1200)
}

const applyVoiceBatchJob = (job) => {
  const wasActive = isVoiceBatchActive()
  voiceBatchJob.value = job && typeof job === 'object' ? job : { status: 'idle', percent: 0 }
  if (job && Object.prototype.hasOwnProperty.call(job, 'requestedConcurrency')) {
    voiceBatchConcurrency.value = normalizeVoiceBatchConcurrency(job.requestedConcurrency)
  }
  if (wasActive && !isVoiceBatchActive() && selectedContact.value?.username) {
    void refreshSelectedMessages()
  }
  scheduleVoiceBatchPoll()
}

const pollVoiceBatch = async () => {
  if (!voiceSidebarOpen.value || !selectedAccount.value) return
  const context = {
    revision: voicePanelRequestRevision,
    account: String(selectedAccount.value)
  }
  const jobId = String(voiceBatchJob.value?.jobId || '').trim()
  try {
    const job = jobId && isVoiceBatchActive()
      ? await api.getVoiceTranscriptionBatch(jobId)
      : await api.getLatestVoiceTranscriptionBatch(context.account)
    if (!voicePanelContextStillCurrent(context)) return
    if (job?.account && String(job.account) !== context.account) {
      voiceBatchJob.value = { status: 'idle', percent: 0 }
      voicePanelError.value = '之前的批量转写任务与当前账号不匹配，请重新开始。'
      stopVoiceBatchPolling()
      return
    }
    voicePanelError.value = ''
    applyVoiceBatchJob(job)
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    if (isVoiceJobMissingError(error)) {
      voiceBatchJob.value = { status: 'idle', percent: 0 }
      voicePanelError.value = '之前的批量转写任务已失效，请重新开始。'
      stopVoiceBatchPolling()
      return
    }
    voicePanelError.value = voiceApiErrorMessage(error, '无法读取批量转写进度')
    scheduleVoiceBatchPoll()
  }
}

const refreshVoicePanel = async () => {
  if (voicePanelBusy.value) return
  const context = beginVoicePanelRequest()
  try {
    await messageState.refreshVoiceTranscriptionStatus({ force: true })
    if (!voicePanelContextStillCurrent(context)) return
    if (context.account) {
      const job = await api.getLatestVoiceTranscriptionBatch(context.account)
      if (!voicePanelContextStillCurrent(context)) return
      applyVoiceBatchJob(job)
    }
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    voicePanelError.value = voiceApiErrorMessage(error, '无法读取语音转文字状态')
  } finally {
    if (voicePanelContextStillCurrent(context)) {
      voicePanelBusy.value = false
      scheduleVoiceBatchPoll()
    }
  }
}

const setVoicePanelDevice = async (device) => {
  if (voicePanelBusy.value || isVoiceBatchActive()) return
  const context = beginVoicePanelRequest()
  try {
    await api.setVoiceTranscriptionDevice(device)
    await messageState.refreshVoiceTranscriptionStatus({ force: true })
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    voicePanelError.value = voiceApiErrorMessage(error, '无法保存推理设备')
  } finally {
    if (voicePanelContextStillCurrent(context)) voicePanelBusy.value = false
  }
}

const setVoicePanelModel = async (model) => {
  if (voicePanelBusy.value || isVoiceBatchActive()) return
  const context = beginVoicePanelRequest()
  try {
    await api.setVoiceTranscriptionModel(model)
    await messageState.refreshVoiceTranscriptionStatus({ force: true })
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    voicePanelError.value = voiceApiErrorMessage(error, '无法保存识别模型')
  } finally {
    if (voicePanelContextStillCurrent(context)) voicePanelBusy.value = false
  }
}

const startVoiceBatch = async () => {
  if (voicePanelBusy.value || isVoiceBatchActive() || !selectedAccount.value) return
  const context = beginVoicePanelRequest()
  try {
    const job = await api.startVoiceTranscriptionBatch({
      account: context.account,
      force: false,
      concurrency: normalizeVoiceBatchConcurrency(voiceBatchConcurrency.value)
    })
    if (!voicePanelContextStillCurrent(context)) return
    applyVoiceBatchJob(job)
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    voicePanelError.value = voiceApiErrorMessage(error, '无法开始批量语音转写')
  } finally {
    if (voicePanelContextStillCurrent(context)) {
      voicePanelBusy.value = false
      scheduleVoiceBatchPoll()
    }
  }
}

const cancelVoiceBatch = async () => {
  const jobId = String(voiceBatchJob.value?.jobId || '').trim()
  if (!jobId || voicePanelBusy.value || !isVoiceBatchActive()) return
  const context = beginVoicePanelRequest()
  try {
    const job = await api.cancelVoiceTranscriptionBatch(jobId)
    if (!voicePanelContextStillCurrent(context)) return
    applyVoiceBatchJob(job)
  } catch (error) {
    if (!voicePanelContextStillCurrent(context)) return
    voicePanelError.value = voiceApiErrorMessage(error, '无法取消批量语音转写')
  } finally {
    if (voicePanelContextStillCurrent(context)) {
      voicePanelBusy.value = false
      scheduleVoiceBatchPoll()
    }
  }
}

const closeVoiceSidebar = () => {
  if (!voiceSidebarOpen.value) return
  voiceSidebarOpen.value = false
  voicePanelRequestRevision += 1
  voicePanelBusy.value = false
  stopVoiceBatchPolling()
}

const openVoiceSidebar = () => {
  aiSidebarOpen.value = false
  messageState.closeResourceSidebar()
  searchState.closeMessageSearch('voice-panel')
  searchState.closeTimeSidebar()
  voiceSidebarOpen.value = true
  void refreshVoicePanel()
}

const toggleVoiceSidebar = () => {
  if (voiceSidebarOpen.value) {
    closeVoiceSidebar()
    return
  }
  openVoiceSidebar()
}

const toggleChatResourceSidebar = async () => {
  aiSidebarOpen.value = false
  closeVoiceSidebar()
  await messageState.toggleResourceSidebar()
}

const toggleChatMessageSearch = async () => {
  aiSidebarOpen.value = false
  closeVoiceSidebar()
  if (!searchState.messageSearchOpen.value) searchState.messageSearchScope.value = 'conversation'
  await searchState.toggleMessageSearch()
}

const openChatMessageSearch = async () => {
  aiSidebarOpen.value = false
  closeVoiceSidebar()
  if (selectedContact.value) searchState.messageSearchScope.value = 'conversation'
  await searchState.openMessageSearch()
}

const toggleChatTimeSidebar = async () => {
  aiSidebarOpen.value = false
  closeVoiceSidebar()
  await searchState.toggleTimeSidebar()
}

const openVoiceModelSettings = () => {
  closeVoiceSidebar()
  openSettingsDialog('voice')
}

const resetVoiceBatchState = () => {
  voicePanelRequestRevision += 1
  stopVoiceBatchPolling()
  voicePanelBusy.value = false
  voicePanelError.value = ''
  voiceBatchJob.value = { status: 'idle', percent: 0 }
}

const onProjectVoiceTranscriptsInvalidated = () => {
  resetVoiceBatchState()
}

let accountBootstrapInProgress = false
let accountChangeInProgress = false
let accountChangeQueued = false
let accountChangeDisposed = false

const resetAccountScopedState = () => {
  savedScrollPositions = []
  selectedContact.value = null
  resetMessageState()
  searchState.resetSearchState()
  closeContextMenu()
  clearContactProfileHoverHideTimer()
  closeContactProfileCard()
  resetVoiceBatchState()
}

const onAccountChange = async () => {
  if (!chatPageActive.value) {
    accountChangeQueued = true
    return
  }
  // A second selection can arrive while the previous account's session
  // request is being aborted.  Coalesce those changes and replay the latest
  // selected account instead of dropping the watcher event.
  if (accountChangeInProgress) {
    accountChangeQueued = true
    return
  }
  accountChangeInProgress = true
  snapshotRefreshReady.value = false
  try {
    const accountAtStart = String(selectedAccount.value || '').trim()
    logChatBootstrap('accountChange:start', {
      selectedAccount: selectedAccount.value
    })
    resetAccountScopedState()
    try {
      isLoadingContacts.value = true
      contactsError.value = ''
      await loadSessionsForSelectedAccount()
    } catch (error) {
      contactsError.value = error?.message || '加载会话失败'
    } finally {
      isLoadingContacts.value = false
    }

    if (accountAtStart !== String(selectedAccount.value || '').trim()) {
      accountChangeQueued = true
      return
    }

    logChatBootstrap('accountChange:applyRouteSelection:start', {
      selectedAccount: selectedAccount.value,
      contactCount: contacts.value.length
    })
    await applyRouteSelection({
      reason: 'account-change',
      fallbackToFirstWhenMissing: true
    })
    logChatBootstrap('accountChange:end', {
      selectedAccount: selectedAccount.value,
      selectedUsername: selectedContact.value?.username || '',
      contactCount: contacts.value.length
    })
  } finally {
    accountChangeInProgress = false
    if (accountChangeQueued && !accountChangeDisposed) {
      accountChangeQueued = false
      void onAccountChange().catch((error) => {
        contactsError.value = error?.message || '加载会话失败'
      })
    } else if (accountChangeDisposed) {
      accountChangeQueued = false
    } else {
      snapshotRefreshReady.value = true
    }
  }
}

const onGlobalClick = (event) => {
  if (contextMenu.value.visible) closeContextMenu()
  if (searchState.messageSearchSenderDropdownOpen.value) {
    const element = searchState.messageSearchSenderDropdownRef.value
    const target = event?.target
    if (element && target && !element.contains(target)) {
      searchState.closeMessageSearchSenderDropdown()
    }
  }
}

const hasBlockingTopModal = () => {
  if (exportState.exportModalOpen?.value || quickSwitcherOpen.value) return true
  return hasBlockingModal()
}

const onGlobalKeyDown = (event) => {
  if (!process.client || !chatPageActive.value) return
  if (event.defaultPrevented || isImeComposing(event)) return

  const key = String(event?.key || '')
  const lower = key.toLowerCase()

  if ((event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && lower === 'f') {
    if (hasBlockingTopModal()) return
    event.preventDefault()
    lookup.value = null
    void openChatMessageSearch()
    return
  }

  if (key === 'Escape') {
    if (hasBlockingTopModal()) return
    if (typeof document !== 'undefined' && document.querySelector('.group-member-context-menu, .today-overview-popover')) return
    if (lookup.value) {
      event.preventDefault()
      lookup.value = null
      return
    }
    if (contextMenu.value.visible) {
      event.preventDefault()
      closeContextMenu()
      return
    }
    if (messageState.previewImageCount.value) {
      event.preventDefault()
      closeImagePreview()
      return
    }
    if (previewVideoUrl.value) {
      event.preventDefault()
      closeVideoPreview()
      return
    }
    if (Array.isArray(floatingWindows.value) && floatingWindows.value.length) {
      event.preventDefault()
      closeTopFloatingWindow()
      return
    }
    if (chatHistoryModalVisible.value) {
      event.preventDefault()
      closeChatHistoryModal()
      return
    }
    if (groupAnnouncementOpen.value) {
      event.preventDefault()
      closeGroupAnnouncement()
      return
    }
    if (contactProfileCardOpen.value) {
      event.preventDefault()
      clearContactProfileHoverHideTimer()
      closeContactProfileCard()
      return
    }
    if (searchState.messageSearchSenderDropdownOpen.value) {
      event.preventDefault()
      searchState.closeMessageSearchSenderDropdown()
      return
    }
    if (searchState.messageSearchOpen.value) {
      event.preventDefault()
      searchState.closeMessageSearch()
      return
    }
    if (searchState.timeSidebarOpen.value) {
      event.preventDefault()
      searchState.closeTimeSidebar()
      return
    }
    if (voiceSidebarOpen.value) {
      event.preventDefault()
      closeVoiceSidebar()
      return
    }
    if (messageState.resourceSidebarOpen?.value) {
      event.preventDefault()
      messageState.closeResourceSidebar()
      return
    }
    if (groupMembersSidebarOpen.value) {
      event.preventDefault()
      groupMembersSidebarOpen.value = false
      return
    }
    if (sessionDetailDrawerOpen.value) {
      event.preventDefault()
      closeSessionDetailDrawer()
      return
    }
    if (aiSidebarOpen.value) {
      event.preventDefault()
      aiSidebarOpen.value = false
      return
    }
    if (insightsPanelOpen.value) {
      event.preventDefault()
      insightsPanelOpen.value = false
      return
    }
    if (searchContext.value?.active) {
      event.preventDefault()
      void exitSearchContext()
    }
  }
}

const RESUME_MEDIA_REFRESH_MIN_INTERVAL_MS = 1200
const RESUME_MEDIA_REFRESH_MIN_HIDDEN_MS = 30 * 1000

let lastResumeMediaRefreshAt = 0
let lastPageHiddenAt = 0

const hasLoadedConversationMedia = () => {
  const list = Array.isArray(messages.value) ? messages.value : []
  return list.some((message) => {
    return !!(
      String(message?.imageUrl || '').trim()
      || String(message?.videoThumbUrl || '').trim()
      || String(message?.quoteImageUrl || '').trim()
    )
  })
}

const maybeRefreshMediaOnResume = () => {
  if (!process.client) return
  if (!selectedContact.value?.username) return
  if (searchContext.value?.active) return
  if (!hasLoadedConversationMedia()) return

  const hiddenDuration = lastPageHiddenAt > 0 ? (Date.now() - lastPageHiddenAt) : 0
  if (hiddenDuration < RESUME_MEDIA_REFRESH_MIN_HIDDEN_MS) return

  const now = Date.now()
  if ((now - lastResumeMediaRefreshAt) < RESUME_MEDIA_REFRESH_MIN_INTERVAL_MS) return
  lastResumeMediaRefreshAt = now
  lastPageHiddenAt = 0
  void refreshCurrentMessageMedia()
}

const onWindowFocus = () => {
  maybeRefreshMediaOnResume()
}

const onVisibilityChange = () => {
  if (document.visibilityState === 'hidden') {
    lastPageHiddenAt = Date.now()
    return
  }
  if (document.visibilityState !== 'visible') return
  maybeRefreshMediaOnResume()
}

const attachChatViewListeners = () => {
  document.addEventListener('click', onGlobalClick)
  document.addEventListener('keydown', onGlobalKeyDown)
  document.addEventListener('mousemove', onFloatingWindowMouseMove, { passive: true })
  document.addEventListener('mouseup', onFloatingWindowMouseUp)
  document.addEventListener('touchmove', onFloatingWindowMouseMove, { passive: true })
  document.addEventListener('touchend', onFloatingWindowMouseUp)
  document.addEventListener('touchcancel', onFloatingWindowMouseUp)
  window.addEventListener('focus', onWindowFocus)
  document.addEventListener('visibilitychange', onVisibilityChange)
}

const detachChatViewListeners = () => {
  document.removeEventListener('click', onGlobalClick)
  document.removeEventListener('keydown', onGlobalKeyDown)
  document.removeEventListener('mousemove', onFloatingWindowMouseMove)
  document.removeEventListener('mouseup', onFloatingWindowMouseUp)
  document.removeEventListener('touchmove', onFloatingWindowMouseMove)
  document.removeEventListener('touchend', onFloatingWindowMouseUp)
  document.removeEventListener('touchcancel', onFloatingWindowMouseUp)
  window.removeEventListener('focus', onWindowFocus)
  document.removeEventListener('visibilitychange', onVisibilityChange)
}

onBeforeRouteLeave(() => {
  closeChatMinutes()
  closeVideoPreview()
  savedScrollPositions = [...chatPageRef.value.querySelectorAll('.overflow-y-auto')]
    .map(element => [element, element.scrollTop])
  for (const media of chatPageRef.value.querySelectorAll('audio, video')) media.pause()
})

onActivated(async () => {
  chatPageActive.value = true
  attachChatViewListeners()
  if (!chatInitialized) return
  const previousUsername = selectedContact.value?.username
  if (accountChangeQueued) {
    accountChangeQueued = false
    await onAccountChange()
  } else {
    await applyRouteSelection({ reason: 'route-resume' })
  }
  await nextTick()
  if (!chatPageActive.value) return
  for (const [element, scrollTop] of savedScrollPositions) element.scrollTop = scrollTop
  savedScrollPositions = []
  updateJumpToBottomState()
  if (voiceSidebarOpen.value) void pollVoiceBatch()
  if (previousUsername && selectedContact.value?.username === previousUsername) {
    void messageState.loadSessionSendOperations()
  }
  void consumeAiNavigation()
})

onDeactivated(() => {
  chatPageActive.value = false
  lookup.value = null
  closeSessionDetailDrawer()
  closeQuickSwitcher()
  detachChatViewListeners()
  stopVoiceBatchPolling()
  stopSessionListResize()
  onFloatingWindowMouseUp()
  closeContextMenu()
  clearContactProfileHoverHideTimer()
  closeContactProfileCard()
  closeImagePreview()
  closeVideoPreview()
  closeGroupAnnouncement()
})

onMounted(async () => {
  if (!process.client) return

  window.addEventListener(PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT, onProjectVoiceTranscriptsInvalidated)
  await resolveDesktopDebugEnabled()
  logChatBootstrap('route mount start', {
    requestedUsername: routeUsername.value,
    selectedAccount: selectedAccount.value,
    desktopShell: isDesktopShell()
  })

  logChatBootstrap('loadContacts:start', {
    selectedAccount: selectedAccount.value
  })
  accountBootstrapInProgress = true
  try {
    await chatAccounts.ensureLoaded()
    if (accountChangeDisposed) return
    await loadContacts()
  } finally {
    accountBootstrapInProgress = false
  }
  if (accountChangeDisposed) return
  logChatBootstrap('loadContacts:end', {
    selectedAccount: selectedAccount.value,
    contactCount: contacts.value.length
  })
  chatInitialized = true

  const deferInitialConversationBoot = isDesktopShell()
  await waitForNextPaint()
  logChatBootstrap('first render completion', {
    contactCount: contacts.value.length,
    deferInitialConversationBoot
  })

  logChatBootstrap('applyRouteSelection:start', {
    requestedUsername: routeUsername.value,
    deferLoadMessages: deferInitialConversationBoot
  })
  await applyRouteSelection({
    deferLoadMessages: deferInitialConversationBoot,
    reason: deferInitialConversationBoot ? 'initial-route-post-paint' : 'initial-route'
  })
  logChatBootstrap('applyRouteSelection:end', {
    selectedUsername: selectedContact.value?.username || '',
    requestedUsername: routeUsername.value
  })
  snapshotRefreshReady.value = true

})

onUnmounted(() => {
  if (!process.client) return

  accountChangeDisposed = true
  accountChangeQueued = false

  detachChatViewListeners()
  window.removeEventListener(PROJECT_VOICE_TRANSCRIPTS_INVALIDATED_EVENT, onProjectVoiceTranscriptsInvalidated)

  if (locateServerIdTimer) clearTimeout(locateServerIdTimer)
  locateServerIdTimer = null
  if (reportedInsightsAnalyzing) {
    reportedInsightsAnalyzing = false
    fluidStatusStore?.setAiAnalyzing?.(false, '')
  }
  stopVoiceBatchPolling()
  stopSessionListResize()
  stopExportPolling()
})

watch(
  () => selectedContact.value?.username,
  (username) => {
    void loadGroupAnnouncement(username)
  }
)

watch(messageTypeFilter, async (next, prev) => {
  if (String(next || '') === String(prev || '')) return
  if (!selectedContact.value?.username) return
  await refreshSelectedMessages()
})

watch(
  selectedAccount,
  async (next, prev) => {
    if (!process.client) return
    if (accountBootstrapInProgress) return
    if (String(next || '') === String(prev || '')) return
    await onAccountChange()
    if (voiceSidebarOpen.value) await refreshVoicePanel()
  }
)

watch(
  routeUsername,
  async (next, prev) => {
    if (!process.client) return
    if (isLoadingContacts.value) return
    if (!contacts.value.length) return
    logChatBootstrap('routeUsername:change', {
      previousUsername: prev || '',
      nextUsername: next || ''
    })
    await applyRouteSelection({
      reason: 'route-watch'
    })
  }
)

const aiSidebarOpen = ref(false)
const insightsPanelOpen = ref(false)
const insightsSettingsOpen = ref(false)
const insightsState = useChatInsights({ account: selectedAccount, contact: selectedContact, open: insightsPanelOpen, api: useAiApi() })
const recognitionState = useMessageRecognition({ account: selectedAccount, contact: selectedContact, messages,
  modelChoice: insightsState.recognitionChoice, api: useAiApi() })
const toggleInsightsPanel = (showSettings = false) => {
  insightsSettingsOpen.value = showSettings === true
  insightsPanelOpen.value = !insightsPanelOpen.value
  if (insightsPanelOpen.value) {
    aiSidebarOpen.value = false
    closeVoiceSidebar()
    messageState.closeResourceSidebar()
    searchState.closeMessageSearch('insights-panel')
    searchState.closeTimeSidebar()
    groupMembersSidebarOpen.value = false
  }
}
watch([aiSidebarOpen, voiceSidebarOpen, messageState.resourceSidebarOpen, searchState.messageSearchOpen, searchState.timeSidebarOpen], opened => {
  if (opened.some(Boolean)) insightsPanelOpen.value = false
})
const groupMembersSidebarOpen = ref(false)
const sessionDetailDrawerOpen = ref(false)
let sessionDetailRequest = 0
let sessionDetailTarget = ''

function closeSessionDetailDrawer() {
  sessionDetailRequest += 1
  sessionDetailTarget = ''
  sessionDetailDrawerOpen.value = false
}

function canOpenSessionDetailForContact(contact) {
  return !!selectedAccount.value && !!contact?.username &&
    (!isPopoutMode.value || (contact.username === chatAccounts.sessionTarget?.username &&
      selectedAccount.value === chatAccounts.sessionTarget?.account))
}

async function openSessionDetailForContact(contact) {
  if (!chatPageActive.value || !snapshotRefreshReady.value || !canOpenSessionDetailForContact(contact)) return
  lookup.value = null
  const account = selectedAccount.value
  const username = contact.username
  const request = ++sessionDetailRequest
  sessionDetailTarget = username
  sessionDetailDrawerOpen.value = false
  try {
    if (selectedContact.value?.username !== username) {
      await selectContact(contacts.value.find(item => item.username === username) || contact, {
        reason: 'session-detail', expectedAccount: account
      })
    }
    if (request !== sessionDetailRequest || !chatPageActive.value || !snapshotRefreshReady.value ||
        selectedAccount.value !== account || selectedContact.value?.username !== username) return
    insightsPanelOpen.value = false
    aiSidebarOpen.value = false
    closeVoiceSidebar()
    messageState.closeResourceSidebar()
    searchState.closeMessageSearch('session-detail')
    searchState.closeTimeSidebar()
    groupMembersSidebarOpen.value = false
    sessionDetailDrawerOpen.value = true
  } catch (error) {
    if (request === sessionDetailRequest) {
      closeSessionDetailDrawer()
      showErrorAlert(error.message)
    }
  }
}

function toggleSessionDetailDrawer() {
  if (sessionDetailDrawerOpen.value) closeSessionDetailDrawer()
  else void openSessionDetailForContact(selectedContact.value)
}

function filterSessionDetailKind(kind) {
  if (!sessionDetailDrawerOpen.value || !messageTypeFilterOptions.some(item => item.value === kind)) return
  const nextKind = messageTypeFilter.value === kind ? 'all' : kind
  const request = sessionDetailRequest
  if (searchContext.value?.active) {
    void exitSearchContext().then(() => {
      if (request === sessionDetailRequest && sessionDetailDrawerOpen.value) messageTypeFilter.value = nextKind
    }).catch(error => {
      if (request === sessionDetailRequest) showErrorAlert(error.message)
    })
  } else {
    messageTypeFilter.value = nextKind
  }
}

async function openAllSessionDetailMessages() {
  if (!sessionDetailDrawerOpen.value) return
  const account = selectedAccount.value
  const username = sessionDetailTarget
  closeSessionDetailDrawer()
  const request = sessionDetailRequest
  if (searchContext.value?.active) await exitSearchContext()
  if (request !== sessionDetailRequest || !chatPageActive.value || selectedAccount.value !== account ||
    selectedContact.value?.username !== username) return

  if (messageTypeFilter.value !== 'all') {
    searchState.clearSenderFilter()
    messageTypeFilter.value = 'all' // The type watcher reloads once with both filters cleared.
  } else {
    clearActiveSenderFilter()
  }
}

function jumpToSessionDetailFirst() {
  if (!sessionDetailDrawerOpen.value) return
  closeSessionDetailDrawer()
  void searchState.jumpToConversationFirst()
}

function jumpToSessionDetailShard(anchorId, dbName) {
  if (!sessionDetailDrawerOpen.value) return
  const targetUsername = sessionDetailTarget
  closeSessionDetailDrawer()
  void searchState.locateByAnchorId({ targetUsername, anchorId, kind: 'shard', label: dbName })
}

async function openSessionDetailRelatedChat(group) {
  if (!sessionDetailDrawerOpen.value || isPopoutMode.value) return
  const account = selectedAccount.value
  const contact = contacts.value.find(item => item.username === group.username)
    || buildTransientContact({ ...group, name: group.displayName })
  closeSessionDetailDrawer()
  try {
    await selectContact(contact, { reason: 'session-detail-common-group', expectedAccount: account })
  } catch (error) {
    if (account === selectedAccount.value && chatPageActive.value) showErrorAlert(error.message)
  }
}

watch(selectedAccount, closeSessionDetailDrawer, { flush: 'sync' })
watch(() => selectedContact.value?.username, (username) => {
  if (sessionDetailTarget && username !== sessionDetailTarget) closeSessionDetailDrawer()
}, { flush: 'sync' })

const toggleGroupMembersSidebar = () => {
  if (groupMembersSidebarOpen.value) {
    groupMembersSidebarOpen.value = false
    return
  }
  if (!selectedContact.value?.isGroup) return
  insightsPanelOpen.value = false
  aiSidebarOpen.value = false
  closeVoiceSidebar()
  messageState.closeResourceSidebar()
  searchState.closeMessageSearch('group-members')
  searchState.closeTimeSidebar()
  groupMembersSidebarOpen.value = true
}
watch([selectedAccount, () => selectedContact.value?.username], () => {
  groupMembersSidebarOpen.value = false
})
watch([
  aiSidebarOpen,
  voiceSidebarOpen,
  messageState.resourceSidebarOpen,
  searchState.messageSearchOpen,
  searchState.timeSidebarOpen
], (opened) => {
  if (opened.some(Boolean)) {
    groupMembersSidebarOpen.value = false
    closeSessionDetailDrawer()
  }
})
watch([groupMembersSidebarOpen, insightsPanelOpen], opened => {
  if (opened.some(Boolean)) closeSessionDetailDrawer()
})
const aiFocusTaskId = ref('')
watch(selectedAccount, () => { aiFocusTaskId.value = '' })
const aiNavigation = useState('ai-navigation-target', () => null)
const aiDiagnosticApi = useAiApi()
const toggleAiSidebar = () => {
  aiSidebarOpen.value = !aiSidebarOpen.value
  if (aiSidebarOpen.value) {
    closeVoiceSidebar()
    messageState.closeResourceSidebar()
    searchState.closeMessageSearch('ai-panel')
    searchState.closeTimeSidebar()
  }
}
const switchDrawerToAi = () => {
  closeSessionDetailDrawer()
  closeVoiceSidebar()
  messageState.closeResourceSidebar()
  searchState.closeMessageSearch('ai-panel')
  searchState.closeTimeSidebar()
  groupMembersSidebarOpen.value = false
  insightsPanelOpen.value = false
  aiSidebarOpen.value = true
}
const switchDrawerToDetail = () => {
  aiSidebarOpen.value = false
  if (selectedContact.value) void openSessionDetailForContact(selectedContact.value)
}
const diagnoseAiSource = async (source, operation) => {
  const started = Date.now()
  try {
    const result = await operation()
    aiDiagnosticApi.diagnostic(result === false ? 'source.failed' : 'source.ready', { component: 'source', source_id: source.source, duration_ms: Date.now() - started })
    return result
  } catch (error) {
    aiDiagnosticApi.diagnostic('source.failed', { component: 'source', source_id: source.source, duration_ms: Date.now() - started, trace_id: error?.trace_id, diagnostic_id: error?.diagnostic_id })
    throw error
  }
}
const prepareAiSource = source => diagnoseAiSource(source, () => searchState.prepareAnchorContext({ targetUsername: source.username, anchorId: source.anchor }))
const locateAiSource = source => diagnoseAiSource(source, () => searchState.locateByAnchorId({ targetUsername: source.username, anchorId: source.anchor, kind: 'ai', label: 'AI 消息来源', throwOnError: true }))
const locateInsightSource = async source => {
  const account = selectedAccount.value, username = selectedContact.value.username
  // 定位要求消息真正进入可见区；先恢复聊天布局，保留输入组件和草稿。
  insightsPanelOpen.value = false
  await nextTick()
  try {
    const found = await locateAiSource(source)
    if (found === false) throw new Error('未定位到来源消息')
    return found
  } catch (error) {
    if (selectedAccount.value === account && selectedContact.value?.username === username) {
      insightsPanelOpen.value = true
      await nextTick()
    }
    throw error
  }
}
const consumeAiNavigation = createAiNavigationConsumer({
  navigation: aiNavigation,
  account: selectedAccount,
  isActive: () => chatPageActive.value,
  ensureLoaded: () => chatAccounts.ensureLoaded(),
  selectAccount: account => chatAccounts.setSelectedAccount(account),
  waitForAccount: async () => {
    await nextTick()
    // 等待现有账号切换流程结束，防止定位结果被初始会话加载覆盖。
    for (let i = 0; i < 100 && (!snapshotRefreshReady.value || accountBootstrapInProgress || accountChangeInProgress); i++) await new Promise(resolve => setTimeout(resolve, 100))
    if (!snapshotRefreshReady.value || accountBootstrapInProgress || accountChangeInProgress) throw new Error('聊天初始化或账号切换尚未完成，请稍后重试定位')
    // 桌面端首屏绘制后才重置会话并滚到底部，同会话定位必须排在这次重置之后。
    const target = aiNavigation.value
    if (target?.anchor && target.username === selectedContact.value?.username) await selectionLoad
  },
  showSourceChat: async () => {
    lookup.value = null
    searchState.closeMessageSearch('source-navigation')
    searchState.closeTimeSidebar()
    groupMembersSidebarOpen.value = false
    messageState.closeResourceSidebar()
    closeSessionDetailDrawer()
    closeVoiceSidebar()
    aiSidebarOpen.value = false
    insightsPanelOpen.value = false
    await nextTick()
  },
  openTask: taskId => {
    lookup.value = null
    aiSidebarOpen.value = true
    aiFocusTaskId.value = taskId
  },
  openScheduled: async target => {
    aiSidebarOpen.value = false
    insightsPanelOpen.value = false
    const contact = contacts.value.find(item => item.username === target.username)
      || buildTransientContact({ username: target.username })
    await selectContact(contact, { reason: 'desktop-notification', expectedAccount: target.account })
    await nextTick()
    if (aiNavigation.value !== target || !chatPageActive.value || selectedAccount.value !== target.account) return
    if (selectedContact.value?.username !== target.username) throw new Error('未能打开排程所属会话')
    pendingScheduleCommand.value = target
  },
  locateSource: source => source.origin === 'wrapped'
    ? searchState.locateByAnchorId({ targetUsername: source.username, anchorId: source.anchor, kind: 'wrapped', label: '年度总结来源', throwOnError: true })
    : source.origin === 'search'
      ? searchState.locateByAnchorId({ targetUsername: source.username, anchorId: source.anchor, kind: 'search', label: '搜索来源', throwOnError: true, signal: source.signal, snapshotGeneration: source.snapshotGeneration })
      : source.origin === 'export-missing'
        ? searchState.locateByAnchorId({ targetUsername: source.username, anchorId: source.anchor, kind: 'export', label: '导出缺件来源', throwOnError: true, signal: source.signal, snapshotGeneration: source.snapshotGeneration })
        : locateAiSource(source),
  diagnostic: (event, context) => aiDiagnosticApi.diagnostic(event, context),
  showError: showErrorAlert,
})
watch(aiNavigation, () => { void consumeAiNavigation() })
onMounted(() => { void consumeAiNavigation() })

const chatNotificationTarget = useState('chat-navigation-target', () => null)
const mediaPreviewLocateTarget = useState('media-preview-locate-target', () => null)
watch([quickSwitcherRequested, chatPageActive, snapshotRefreshReady], () => {
  if (!quickSwitcherRequested.value || !chatPageActive.value || !snapshotRefreshReady.value) return
  quickSwitcherRequested.value = false
  if (quickSwitcherOpen.value) return
  quickSwitcherOpener = document.activeElement
  quickSwitcherOpen.value = true
})
watch(selectedAccount, closeQuickSwitcher, { flush: 'sync' })

function closeQuickSwitcher() {
  quickSwitcherOpen.value = false
  const opener = quickSwitcherOpener
  quickSwitcherOpener = null
  if (opener?.isConnected) opener.focus()
}

async function selectQuickSwitcherContact(contact) {
  if (!snapshotRefreshReady.value || !contacts.value.includes(contact)) return
  await selectContact(contact, { reason: 'quick-switcher', expectedAccount: selectedAccount.value })
}

async function openSessionPopout(contact) {
  if (!canOpenSessionPopout.value || !contact?.username) return
  try {
    await window.wechatDesktop.openSessionChatWindow({
      account: selectedAccount.value, username: contact.username
    })
  } catch (error) {
    showErrorAlert(error.message)
  }
}

watch([chatPageActive, snapshotRefreshReady, selectedAccount, () => selectedContact.value?.username], () => {
  const bridge = process.client ? window.wechatDesktop : null
  if (!bridge?.setActiveChat || !chatAccounts.loaded) return
  const username = chatPageActive.value && snapshotRefreshReady.value ? selectedContact.value?.username : ''
  void bridge.setActiveChat({ account: selectedAccount.value || '', username: username || '' })
    .catch(error => console.error('同步桌面会话状态失败:', error))
})
watch([chatNotificationTarget, chatPageActive, snapshotRefreshReady, mediaSuspended, selectedAccount], async (_, __, cleanup) => {
  const target = chatNotificationTarget.value
  if (!target || !chatPageActive.value || !snapshotRefreshReady.value || mediaSuspended.value) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    if (target.account !== selectedAccount.value || !target.origin?.anchor) {
      throw new Error('账号已切换或通知缺少原消息位置。')
    }
    if (selectedContact.value?.username === target.username) await selectionLoad
    if (controller.signal.aborted) return
    lookup.value = null
    const found = await searchState.locateByAnchorId({
      targetUsername: target.username, anchorId: target.origin.anchor, kind: 'notification',
      label: '来信提醒', throwOnError: true, notification: target.origin, signal: controller.signal,
    })
    if (!found && !controller.signal.aborted) throw new Error('会话或快照已切换，请重新定位。')
  } catch (cause) {
    if (!controller.signal.aborted) showErrorAlert('无法打开来信提醒：' + cause.message)
  } finally {
    if (chatNotificationTarget.value === target) chatNotificationTarget.value = null
  }
}, { immediate: true })
watch([mediaPreviewLocateTarget, chatPageActive, snapshotRefreshReady, mediaSuspended, selectedAccount], async (_, __, cleanup) => {
  const target = mediaPreviewLocateTarget.value
  if (!target || isPopoutMode.value || !chatPageActive.value || !snapshotRefreshReady.value || mediaSuspended.value) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const account = String(target.account || '').trim()
    const username = String(target.username || '').trim()
    const messageId = String(target.messageId || '').trim()
    if (!account || !username || !messageId || account !== selectedAccount.value) {
      throw new Error('账号已切换或缺少原消息定位标识。')
    }
    lookup.value = null
    if (selectedContact.value?.username === username) {
      await selectionLoad
      if (controller.signal.aborted) return
      const alreadyLoaded = Array.isArray(allMessages.value[username])
        && allMessages.value[username].some(msg => String(msg?.id || '') === messageId)
      if (alreadyLoaded) {
        const scrolled = await scrollToMessageId(messageId)
        if (controller.signal.aborted) return
        if (scrolled) {
          flashMessage(messageId)
          return
        }
      }
    }
    const found = await searchState.locateByAnchorId({
      targetUsername: username,
      anchorId: messageId,
      kind: 'media-preview',
      label: '媒体预览原消息',
      throwOnError: true,
      signal: controller.signal,
    })
    if (!found && !controller.signal.aborted) {
      throw new Error('会话或快照已切换，请重新定位原消息。')
    }
  } catch (cause) {
    if (!controller.signal.aborted) showErrorAlert('无法在主窗口定位原消息：' + (cause?.message || cause))
  } finally {
    if (mediaPreviewLocateTarget.value === target) mediaPreviewLocateTarget.value = null
  }
}, { immediate: true })

const pendingQuoteCommand = ref(null)
const pendingMentionCommand = ref(null)
const pendingScheduleCommand = ref(null)
let composerCommandSeq = 0
let manualResendHandler = null

const registerManualResendHandler = (fn) => {
  manualResendHandler = typeof fn === 'function' ? fn : null
}

const manualResendOutgoing = (receipt) => {
  if (typeof manualResendHandler === 'function') {
    return manualResendHandler(receipt)
  }
  return Promise.resolve(false)
}

const onQuoteMessage = (message) => {
  if (!message) return
  insightsPanelOpen.value = false
  pendingQuoteCommand.value = { seq: ++composerCommandSeq, message }
}

const onMentionMember = (member) => {
  if (!member) return
  insightsPanelOpen.value = false
  pendingMentionCommand.value = { seq: ++composerCommandSeq, member }
}

const onFilterSender = (payload) => {
  const prevUsername = String(searchState.senderFilterUsername?.value || '').trim()
  if (typeof searchState.setSenderFilter === 'function') {
    searchState.setSenderFilter(payload)
  } else {
    senderFilter.value = payload || null
  }
  const nextUsername = String(searchState.senderFilterUsername?.value || '').trim()
  if (nextUsername !== prevUsername && selectedContact.value?.username) {
    void refreshSelectedMessages()
  }
}

const clearActiveSenderFilter = () => {
  const prevUsername = String(searchState.senderFilterUsername?.value || '').trim()
  if (typeof searchState.clearSenderFilter === 'function') {
    searchState.clearSenderFilter()
  } else {
    senderFilter.value = null
  }
  if (prevUsername && selectedContact.value?.username) {
    void refreshSelectedMessages()
  }
}

const groupPins = useGroupPins({
  api,
  account: selectedAccount,
  contact: selectedContact,
  active: computed(() => chatPageActive.value && snapshotRefreshReady.value && !mediaSuspended.value && !lookup.value && !insightsPanelOpen.value),
  revision: computed(() => profiles.revisions[selectedAccount.value]),
  snapshot: snapshotRefresh.status,
  locateByAnchorId: async options => {
    // The initial deferred load scrolls to the bottom; finish it before positioning a pin.
    await selectionLoad
    if (options.signal.aborted) return false
    return searchState.locateByAnchorId(options)
  }
})

let fluidStatusStore = null
try {
  fluidStatusStore = useFluidStatusStore()
} catch {
  fluidStatusStore = null
}

const accountNeedsReviewSummary = computed(() => {
  const account = String(selectedAccount.value || '').trim()
  if (!account) return { count: 0, username: '' }
  const activeUsername = String(selectedContact.value?.username || '').trim()
  const activeKey = activeUsername ? makeSessionDraftKey(account, activeUsername) : ''
  const activeCount = Array.isArray(messageState.activeSessionNeedsReviewOperations?.value)
    ? messageState.activeSessionNeedsReviewOperations.value.length
    : 0
  let total = activeCount
  let targetUsername = activeCount > 0 ? activeUsername : ''
  const prefix = `${account}::`
  const operationsMap = messageState.outgoingOperationsBySession?.value || {}
  for (const [key, list] of Object.entries(operationsMap)) {
    if (!key.startsWith(prefix) || key === activeKey || !Array.isArray(list)) continue
    const pending = list.filter((item) => item?.receiptState === 'needs_review').length
    if (pending > 0) {
      total += pending
      if (!targetUsername) targetUsername = key.slice(prefix.length)
    }
  }
  return { count: total, username: targetUsername }
})

const fluidSyncSnapshot = computed(() => {
  const err = String(snapshotRefresh.error.value || '').trim()
  const code = String(snapshotRefresh.errorCode.value || '').trim()
  const st = snapshotRefresh.status.value
  if (err) {
    return {
      phase: 'error',
      message: code ? `同步异常（${code}）` : '同步异常，请重试',
      newCount: 0,
      at: Date.now()
    }
  }
  if (st?.phase === 'source_busy') {
    return {
      phase: 'source_busy',
      message: '微信数据库被占用，等待同步',
      newCount: 0,
      at: Date.now()
    }
  }
  if (snapshotRefresh.syncing.value) {
    return {
      phase: 'syncing',
      message: '正在同步聊天数据…',
      newCount: 0,
      at: lastSyncSuccessAt.value
    }
  }
  const backendAt = typeof st?.last_success_at === 'number' && Number.isFinite(st.last_success_at) && st.last_success_at > 0
    ? (st.last_success_at < 1e12 ? st.last_success_at * 1000 : st.last_success_at)
    : 0
  const syncedAt = Math.max(lastSyncSuccessAt.value, backendAt)
  if (syncedAt > 0) {
    return {
      phase: 'success',
      message: '',
      newCount: lastSyncNewCount.value,
      at: syncedAt
    }
  }
  return { phase: 'idle', message: '', newCount: 0, at: 0 }
})

const insightsAnalyzing = computed(() => Boolean(insightsState.running.value || insightsState.busy.value))
let reportedInsightsAnalyzing = false
let lastHandledFluidActionSeq = 0

watch(selectedAccount, (account) => {
  lastSyncSuccessAt.value = 0
  lastSyncNewCount.value = 0
  if (!fluidStatusStore || isPopoutMode.value) return
  fluidStatusStore.setAccount?.(String(account || '').trim())
}, { immediate: true })

watch(accountNeedsReviewSummary, ({ count, username }) => {
  if (!fluidStatusStore || isPopoutMode.value) return
  fluidStatusStore.updateNeedsReview?.({ count, username })
}, { immediate: true })

watch(fluidSyncSnapshot, (snapshot) => {
  if (!fluidStatusStore || isPopoutMode.value) return
  fluidStatusStore.updateSyncStatus?.(snapshot)
}, { immediate: true })

watch(insightsAnalyzing, (active) => {
  if (!fluidStatusStore || isPopoutMode.value) return
  if (active) {
    reportedInsightsAnalyzing = true
    fluidStatusStore.setAiAnalyzing?.(true, '正在分析当前会话画像…')
  } else if (reportedInsightsAnalyzing) {
    reportedInsightsAnalyzing = false
    fluidStatusStore.setAiAnalyzing?.(false, '')
  }
}, { immediate: true })

const handleFluidPendingAction = async () => {
  if (!fluidStatusStore || isPopoutMode.value || !chatPageActive.value) return
  const action = fluidStatusStore.pendingAction
  if (!action || !action.seq || action.seq === lastHandledFluidActionSeq) return
  if (action.type === 'focus-needs-review' && !snapshotRefreshReady.value) return
  lastHandledFluidActionSeq = action.seq
  fluidStatusStore.consumeAction?.(action.seq)

  if (action.type === 'focus-needs-review') {
    lookup.value = null
    insightsPanelOpen.value = false
    const targetUsername = String(action.username || accountNeedsReviewSummary.value.username || '').trim()
    if (targetUsername && selectedContact.value?.username !== targetUsername) {
      const targetContact = contacts.value.find((item) => item.username === targetUsername)
        || buildTransientContact({ username: targetUsername })
      try {
        await selectContact(targetContact, {
          reason: 'fluid-status-review',
          expectedAccount: selectedAccount.value
        })
      } catch (error) {
        showErrorAlert(error?.message || '无法切换到待核实会话')
        return
      }
    }
    await nextTick()
    const rootEl = chatPageRef.value || (typeof document !== 'undefined' ? document : null)
    const banner = rootEl?.querySelector?.('[data-testid="session-needs-review-banner"]')
    if (banner) {
      banner.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
      const focusable = banner.querySelector?.('button:not(:disabled), [tabindex]') || banner
      if (typeof focusable.focus === 'function') focusable.focus()
    }
    return
  }

  if (action.type === 'retry-sync') {
    void snapshotRefresh.retry()
    return
  }

  if (action.type === 'open-ai-drawer') {
    lookup.value = null
    switchDrawerToAi()
    return
  }

  if (action.type === 'trigger-refresh') {
    void refreshChatFromWechat()
  }
}

if (fluidStatusStore) {
  watch(
    [() => fluidStatusStore.pendingAction, chatPageActive, snapshotRefreshReady],
    () => { void handleFluidPendingAction() },
    { immediate: true }
  )
}

const overlaysMounted = ref(false)
watch(
  () => Boolean(
    searchState.timeSidebarOpen.value
    || searchState.messageSearchOpen.value
    || messageState.previewImageUrl.value
    || messageState.previewImageLoading.value
    || messageState.previewImageError.value
    || previewVideoUrl.value
    || historyState.chatHistoryModalVisible.value
    || (Array.isArray(historyState.floatingWindows.value) && historyState.floatingWindows.value.length > 0)
    || editingState.contextMenu.value?.visible
    || exportState.exportModalOpen.value
  ),
  (needed) => {
    if (needed) overlaysMounted.value = true
  },
  { immediate: true, flush: 'sync' }
)

useChatWarmup({
  rootRef: chatPageRef,
  active: chatPageActive,
  ready: snapshotRefreshReady,
  suspended: mediaSuspended,
  syncing: snapshotRefresh.syncing,
  loadingContacts: isLoadingContacts,
  loadingMessages: isLoadingMessages,
  detailDrawerOpen: sessionDetailDrawerOpen,
  selectedAccount,
  selectedContact,
  snapshotGeneration: computed(() => snapshotRefresh.status.value?.generation ?? 'legacy'),
  api,
  refreshVoiceTranscriptionStatus: messageState.refreshVoiceTranscriptionStatus,
  preload: useAppPreload(),
})

const chatState = {
  api,
  groupPins,
  insightsPanelOpen,
  insightLabels: computed(() => ({ ...insightsState.labels.value, ...recognitionState.labels.value })),
  recognitionState,
  draftUsesPlan: insightsState.draftUsesPlan,
  configureRecognition: () => openSettingsDialog('ai'),
  recognitionHeader: recognitionState.header,
  groupMembersSidebarOpen,
  toggleGroupMembersSidebar,
  sessionDetailDrawerOpen,
  toggleSessionDetailDrawer,
  openSessionDetailForContact,
  canOpenSessionDetailForContact,
  aiSidebarOpen,
  toggleAiSidebar,
  chatAccounts,
  snapshotRefresh,
  hasPendingSnapshotUpdate: snapshotRefresh.hasPendingUpdate,
  applyingPendingSnapshotUpdate: snapshotRefresh.applyingPendingUpdate,
  applyPendingSnapshotUpdate,
  refreshChatFromWechat,
  isRefreshingMessages: snapshotRefresh.manualRefreshing,
  selectedAccount,
  availableAccounts,
  contacts,
  selectedContact,
  searchContext,
  senderFilter,
  pendingQuoteCommand,
  pendingMentionCommand,
  pendingScheduleCommand,
  requestQuoteMessage: onQuoteMessage,
  requestMentionMember: onMentionMember,
  registerManualResendHandler,
  manualResendOutgoing,
  filteredContacts: computed(() => lookup.value?.q === searchQuery.value ? contacts.value : filteredContacts.value),
  searchQuery,
  showSearchAccountSwitcher,
  isLoadingContacts,
  contactsError,
  sessionListWidth,
  sessionListResizing,
  onSessionListResizerPointerDown,
  resetSessionListWidth,
  selectContact,
  isPopoutMode,
  canOpenSessionPopout,
  openSessionPopout,
  notifySendReceiptChanged,
  onAccountChange,
  privacyMode,
  parseTextWithEmoji,
  formatMessageFullTime,
  highlightKeyword,
  formatCount: formatSearchCount,
  formatTransferAmount,
  getChatHistoryPreviewLines,
  getRedPacketText,
  getTransferTitle,
  isTransferOverdue,
  isTransferReturned,
  ...messageState,
  ...searchState,
  setSenderFilter: onFilterSender,
  clearSenderFilter: clearActiveSenderFilter,
  ...exportState,
  ...editingState,
  ...historyState,
  groupAnnouncement,
  groupAnnouncementOpen,
  openGroupAnnouncement,
  closeGroupAnnouncement,
  voiceSidebarOpen,
  voicePanelBusy,
  voicePanelError,
  voiceBatchJob,
  voiceBatchConcurrency,
  openVoiceSidebar,
  closeVoiceSidebar,
  toggleVoiceSidebar,
  refreshVoicePanel,
  setVoicePanelDevice,
  setVoicePanelModel,
  setVoiceBatchConcurrency,
  startVoiceBatch,
  cancelVoiceBatch,
  openVoiceModelSettings,
  toggleResourceSidebar: toggleChatResourceSidebar,
  toggleMessageSearch: toggleChatMessageSearch,
  openMessageSearch: openChatMessageSearch,
  toggleTimeSidebar: toggleChatTimeSidebar
}
</script>

<style scoped>
.chat-page-shell {
  padding: 10px;
  gap: 10px;
  background: transparent;
}

.chat-page-shell.is-popout {
  padding: 0;
  gap: 0;
}

.chat-workspace {
  gap: 10px;
}

.chat-page-shell.is-popout .chat-workspace {
  gap: 0;
}
</style>
