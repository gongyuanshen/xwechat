<template>
  <div ref="paneRef" class="conversation-pane island island-chat flex-1 flex flex-col min-h-0 min-w-0">
    <div v-if="selectedContact" class="chat-island-body flex-1 flex flex-col min-h-0 min-w-0 relative">
      <div ref="topStackRef" class="chat-top-stack" data-testid="chat-top-stack">
        <div class="chat-header key-glass">
          <div class="chat-header-identity">
            <div class="chat-header-avatar" :class="{ 'privacy-blur': privacyMode }">
              <img v-if="selectedContact.avatar" :src="selectedContact.avatar" alt="" referrerpolicy="no-referrer" @error="onAvatarError($event, selectedContact)">
              <span v-else>{{ selectedContact.name.charAt(0) }}</span>
            </div>
            <div class="chat-header-heading">
            <h2 class="chat-header-title flex min-w-0 items-center gap-1.5 text-base font-medium">
              <span class="min-w-0 truncate" :class="{ 'privacy-blur': privacyMode }">{{ selectedContact.name }}</span>
              <span
                v-if="selectedContact.enterpriseName"
                class="min-w-0 max-w-[16rem] truncate text-[14px] text-[#ff8000]"
                :class="{ 'privacy-blur': privacyMode }"
              >@{{ selectedContact.enterpriseName }}</span>
              <img
                v-if="selectedContact.isEnterpriseGroup"
                src="/assets/images/wechat/wecom.png"
                alt="企业微信群"
                title="企业微信群"
                class="h-4 w-4 shrink-0"
              >
            </h2>
            <div class="chat-header-context">
              <span class="chat-header-kind">{{ selectedContact.isGroup ? '群聊' : '聊天记录' }}</span>
              <span v-if="recognitionHeader" class="recognition-mood" :class="{ 'privacy-blur': privacyMode }" :title="recognitionHeader.detail">{{ recognitionHeader.title }}：{{ recognitionHeader.label }}</span>
            </div>
            </div>
            <button
              v-if="groupAnnouncement"
              type="button"
              class="chat-announcement-btn inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium"
              aria-haspopup="dialog"
              title="查看群公告"
              @click="openGroupAnnouncement"
            >
              <svg class="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M4 13V7l12-3v12L4 13Z" />
                <path d="M8 13v6h3l1-5M19 8v4" />
              </svg>
              <span>群公告</span>
            </button>
          </div>
          <div class="chat-header-tools" aria-label="聊天工具">
            <button type="button" class="header-btn-icon header-ai-button" :class="{ 'header-btn-icon-active': aiSidebarOpen }" aria-label="从这段聊天提问" title="从这段聊天提问" :aria-pressed="aiSidebarOpen" @click="toggleAiSidebar">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4L12 3Z" /></svg>
              <span><span class="question-context">从这段聊天</span>提问</span>
            </button>
            <button type="button" class="header-btn-icon" data-testid="chat-refresh" @click="refreshChatFromWechat" :disabled="isRefreshingMessages" :aria-busy="isRefreshingMessages" aria-label="刷新消息" :title="isRefreshingMessages ? '正在刷新消息' : '刷新消息'">
              <svg class="w-4 h-4" :class="{ 'motion-safe:animate-spin': isRefreshingMessages }" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/>
              </svg>
            </button>
            <button
              type="button"
              class="header-btn-icon header-low-frequency"
              :class="{ 'header-btn-icon-active': voiceSidebarOpen }"
              :disabled="!selectedContact"
              :aria-pressed="voiceSidebarOpen"
              aria-label="语音转文字"
              title="语音转文字"
              @click="toggleVoiceSidebar"
            >
              <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="8" y="3" width="8" height="12" rx="4" />
                <path d="M5 11a7 7 0 0 0 14 0M12 18v3M9 21h6" />
              </svg>
            </button>
            <button type="button" class="header-btn-icon" :class="{ 'header-btn-icon-active': resourceSidebarOpen }" @click="toggleResourceSidebar" :disabled="!selectedContact" :aria-pressed="resourceSidebarOpen" aria-label="媒体资源" title="查看图片和视频资源">
              <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <circle cx="8.5" cy="9" r="1.5" />
                <path d="M21 15l-5-5L5 20" />
                <path d="M14 7l4 2.5-4 2.5V7z" />
              </svg>
            </button>
            <button type="button" class="header-btn-icon header-labelled" :aria-pressed="messageSearchOpen" :class="{ 'header-btn-icon-active': messageSearchOpen }" @click="toggleMessageSearch" :title="messageSearchOpen ? '关闭搜索 (Esc)' : '查本会话 (Ctrl+F)'">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 16 16">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.33333 12.6667C10.2789 12.6667 12.6667 10.2789 12.6667 7.33333C12.6667 4.38781 10.2789 2 7.33333 2C4.38781 2 2 4.38781 2 7.33333C2 10.2789 4.38781 12.6667 7.33333 12.6667Z" />
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14 14L11.1 11.1" />
              </svg>
              <span>查本会话</span>
            </button>
            <button
              type="button"
              class="header-btn-icon header-labelled"
              :class="{ 'header-btn-icon-active': sessionDetailDrawerOpen }"
              :disabled="!selectedContact"
              :aria-pressed="sessionDetailDrawerOpen"
              aria-label="会话详情与统计"
              title="会话详情与统计"
              data-testid="chat-session-detail-btn"
              @click="onToggleSessionDetailDrawer"
            >
              <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M4 19h16" />
                <rect x="6" y="11" width="3" height="8" rx="1" />
                <rect x="10.5" y="7" width="3" height="12" rx="1" />
                <rect x="15" y="4" width="3" height="15" rx="1" />
              </svg>
              <span>详情</span>
            </button>
            <button
              v-if="selectedContact.isGroup"
              type="button"
              class="header-btn-icon header-low-frequency"
              :class="{ 'header-btn-icon-active': groupMembersSidebarOpen }"
              :title="groupMembersSidebarOpen ? '关闭群成员' : '更多（群成员）'"
              :aria-label="groupMembersSidebarOpen ? '关闭群成员' : '更多（群成员）'"
              :aria-expanded="groupMembersSidebarOpen"
              aria-controls="group-members-sidebar"
              @click="toggleGroupMembersSidebar"
            >
              <svg class="h-5 w-5" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <circle cx="5" cy="12" r="1.8" />
                <circle cx="12" cy="12" r="1.8" />
                <circle cx="19" cy="12" r="1.8" />
              </svg>
            </button>
          </div>
        </div>

        <GroupPins
          v-if="selectedContact.isGroup && state.groupPins?.visible"
          :pins="state.groupPins"
          :privacy-mode="privacyMode"
          :jump-disabled="isLoadingMessages || isJumpingToFirst"
        />

        <div
          v-if="hasPendingSnapshotUpdate"
          class="chat-snapshot-pending-banner flex items-center justify-between gap-3 px-4 py-2 text-xs shrink-0"
          role="status"
          data-testid="snapshot-pending-banner"
        >
          <div class="flex items-center gap-2 min-w-0">
            <span class="chat-snapshot-pending-dot inline-block h-2 w-2 shrink-0 rounded-full" aria-hidden="true" />
            <span class="truncate">
              有新消息待更新，已暂缓拉回底部以保留当前浏览位置
            </span>
          </div>
          <button
            type="button"
            class="chat-snapshot-pending-btn key-glass key-glass-btn shrink-0 rounded-full px-2.5 py-1 text-xs font-medium"
            data-testid="apply-pending-snapshot-btn"
            :disabled="isLoadingMessages || applyingPendingSnapshotUpdate"
            @click="onApplyPendingSnapshotUpdate"
          >
            查看最新
          </button>
        </div>

        <div
          v-if="activeSenderFilterUsername && !searchContext.active"
          class="chat-sender-filter-banner flex items-center justify-between gap-3 px-4 py-2 text-xs shrink-0"
          role="status"
          data-testid="sender-filter-banner"
        >
          <div class="flex items-center gap-2 min-w-0">
            <span class="chat-sender-filter-badge inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full font-semibold text-[10px]">筛</span>
            <span class="truncate">
              正在仅查看「<strong :class="{ 'privacy-blur': privacyMode }">{{ activeSenderFilterDisplayName || activeSenderFilterUsername }}</strong>」的消息
            </span>
          </div>
          <button
            type="button"
            class="chat-sender-filter-clear key-glass key-glass-btn shrink-0 rounded-full px-2.5 py-1 text-xs font-medium"
            data-testid="clear-sender-filter-btn"
            @click="onClearSenderFilter"
          >
            清除筛选
          </button>
        </div>

        <button
          v-if="messageTypeFilter && messageTypeFilter !== 'all' && !searchContext.active"
          type="button"
          class="chat-type-filter-banner key-glass-btn px-3 py-1 text-xs font-medium"
          data-testid="type-filter-banner"
          :disabled="isLoadingMessages"
          @click="messageTypeFilter = 'all'"
        >
          仅看{{ messageTypeFilterOptions.find(item => item.value === messageTypeFilter).label }} · 清除类型筛选
        </button>
      </div>

      <MessageList :state="state" />

      <MessageInputWorkspace :state="state" />

      <button
        v-if="showJumpToBottom || searchContext.active || hasPendingSnapshotUpdate"
        type="button"
        class="jump-to-bottom-btn key-glass key-glass-btn right-6 w-10 h-10 rounded-full flex items-center justify-center"
        :title="hasPendingSnapshotUpdate ? '查看最新消息' : '回到最新'"
        :aria-label="hasPendingSnapshotUpdate ? '查看最新消息' : '回到最新'"
        @click="onJumpToLatestClick"
      >
        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
          <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
        </svg>
      </button>
    </div>

    <div v-else class="conversation-empty flex-1 flex items-center justify-center">
      <div class="text-center">
        <div class="w-20 h-20 mx-auto mb-5 rounded-2xl conversation-empty-icon flex items-center justify-center">
          <svg class="w-10 h-10" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <path d="M12 19.8C17.52 19.8 22 15.99 22 11.3C22 6.6 17.52 2.8 12 2.8C6.48 2.8 2 6.6 2 11.3C2 13.29 2.8 15.12 4.15 16.57C4.6 17.05 4.82 17.29 4.92 17.44C5.14 17.79 5.21 17.99 5.23 18.4C5.24 18.59 5.22 18.81 5.16 19.26C5.1 19.75 5.07 19.99 5.13 20.16C5.23 20.49 5.53 20.71 5.87 20.72C6.04 20.72 6.27 20.63 6.72 20.43L8.07 19.86C8.43 19.71 8.61 19.63 8.77 19.59C8.95 19.55 9.04 19.54 9.22 19.54C9.39 19.53 9.64 19.57 10.14 19.65C10.74 19.75 11.37 19.8 12 19.8Z"/>
          </svg>
        </div>
        <h3 class="conversation-empty-title text-base font-medium mb-1.5">选择会话，或查找消息和文件</h3>
      </div>
    </div>

    <AsyncGuideDialog
      v-if="groupAnnouncementOpen"
      :open="groupAnnouncementOpen"
      eyebrow=""
      title="群公告"
      description=""
      primary-label="关闭"
      tone="info"
      @primary="closeGroupAnnouncement"
      @close="closeGroupAnnouncement"
    >
      <p
        class="whitespace-pre-wrap break-words text-sm leading-7 text-[#3f4a44]"
        :class="{ 'privacy-blur': privacyMode }"
      >{{ groupAnnouncement }}</p>
    </AsyncGuideDialog>
  </div>
</template>

<script>
import { computed, defineComponent, onBeforeUnmount, ref, toRef, unref, watch } from 'vue'
import GroupPins from '~/components/chat/GroupPins.vue'
import MessageList from '~/components/chat/MessageList.vue'
import MessageInputWorkspace from '~/components/chat/MessageInputWorkspace.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'

const GuideDialog = defineNamedAsyncComponent('GuideDialog', () => import('~/components/GuideDialog.vue'))

export default defineComponent({
  name: 'ConversationPane',
  components: { GroupPins, AsyncGuideDialog: GuideDialog, MessageList, MessageInputWorkspace },
  props: {
    state: { type: Object, required: true }
  },
  setup(props) {
    const activeSenderFilterUsername = computed(() => String(unref(props.state?.senderFilterUsername) || '').trim())
    const activeSenderFilterDisplayName = computed(() => String(unref(props.state?.senderFilterDisplayName) || '').trim())
    const sessionDetailDrawerOpen = computed(() => !!unref(props.state?.sessionDetailDrawerOpen))
    const hasPendingSnapshotUpdate = computed(() => Boolean(unref(props.state?.hasPendingSnapshotUpdate)))
    const applyingPendingSnapshotUpdate = computed(() => Boolean(unref(props.state?.applyingPendingSnapshotUpdate)))
    const onClearSenderFilter = () => {
      if (typeof props.state?.clearSenderFilter === 'function') {
        props.state.clearSenderFilter()
      }
    }
    const onApplyPendingSnapshotUpdate = () => {
      if (typeof props.state?.applyPendingSnapshotUpdate === 'function') {
        void props.state.applyPendingSnapshotUpdate()
      }
    }
    const onJumpToLatestClick = async () => {
      if (hasPendingSnapshotUpdate.value && typeof props.state?.applyPendingSnapshotUpdate === 'function') {
        const applied = await props.state.applyPendingSnapshotUpdate()
        if (applied !== false) return
      }
      if (unref(props.state?.searchContext)?.active) {
        props.state?.refreshSelectedMessages?.()
      } else {
        props.state?.scrollToBottom?.()
      }
    }
    const onToggleSessionDetailDrawer = () => {
      if (typeof props.state?.toggleSessionDetailDrawer === 'function') {
        props.state.toggleSessionDetailDrawer()
      }
    }

    // The floating header stack overlays the message stream; publish how much of the island
    // it occupies so the stream padding keeps the first message clear of header and banners.
    const paneRef = ref(null)
    const topStackRef = ref(null)
    let topStackObserver = null
    const publishTopStackHeight = () => {
      const pane = paneRef.value
      const stack = topStackRef.value
      if (!pane || !stack) return
      const height = stack.offsetHeight
      if (!height) return
      pane.style.setProperty('--chat-top-occupied-height', `${stack.offsetTop + height}px`)
    }
    watch(topStackRef, (stack) => {
      topStackObserver?.disconnect()
      topStackObserver = null
      if (!stack) return
      publishTopStackHeight()
      if (typeof ResizeObserver !== 'function') return
      topStackObserver = new ResizeObserver(publishTopStackHeight)
      topStackObserver.observe(stack)
    }, { flush: 'post' })
    onBeforeUnmount(() => {
      topStackObserver?.disconnect()
      topStackObserver = null
    })

    return {
      ...props.state,
      isRefreshingMessages: toRef(props.state, 'isRefreshingMessages'),
      recognitionHeader: toRef(props.state, 'recognitionHeader'),
      activeSenderFilterUsername,
      activeSenderFilterDisplayName,
      sessionDetailDrawerOpen,
      hasPendingSnapshotUpdate,
      applyingPendingSnapshotUpdate,
      onClearSenderFilter,
      onApplyPendingSnapshotUpdate,
      onJumpToLatestClick,
      onToggleSessionDetailDrawer,
      paneRef,
      topStackRef
    }
  }
})
</script>

<style scoped>
.conversation-pane { container-type: inline-size; }
.chat-header { display: flex; align-items: center; height: auto; min-height: 58px; flex-shrink: 0; flex-wrap: wrap; gap: 8px 12px; padding: 8px 10px 8px 14px; border-radius: 20px; }
.chat-header-identity { display: flex; flex: 1 1 220px; align-items: center; gap: 10px; min-width: 0; }
.chat-header-avatar { display: flex; flex: 0 0 38px; width: 38px; height: 38px; align-items: center; justify-content: center; overflow: hidden; border-radius: 12px; background: var(--accent-soft, var(--chat-subtle-bg)); color: var(--accent, var(--chat-accent)); font-size: 16px; font-weight: 600; }
.chat-header-avatar img { width: 100%; height: 100%; object-fit: cover; }
.chat-header-heading { flex: 1; min-width: 0; }
.chat-header-title { color: var(--txt-1, var(--chat-header-title)); font-size: 16px; font-weight: 650; line-height: 1.4; }
.chat-header-context { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 9px; margin-top: 1px; color: var(--txt-2, var(--app-text-secondary)); font-size: 11px; line-height: 1.5; }
.chat-header-kind { flex-shrink: 0; }
.recognition-mood { min-width: 0; max-width: 320px; overflow-wrap: anywhere; }
.chat-announcement-btn { flex-shrink: 0; color: var(--accent, var(--chat-accent)); border-radius: 999px; }
.chat-announcement-btn:hover { background: var(--accent-soft, var(--chat-subtle-bg)); }
.chat-header-tools { display: flex; align-items: center; gap: 4px; min-width: 0; max-width: 100%; margin-left: auto; padding: 2px; }
.header-btn-icon { display: inline-flex; flex-shrink: 0; align-items: center; justify-content: center; width: 32px; height: 32px; border: 1px solid transparent; border-radius: 999px; color: var(--txt-1, var(--chat-header-icon)); transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease; }
.header-btn-icon svg { width: 17px; height: 17px; }
.header-btn-icon:hover:not(:disabled), .header-btn-icon-active { border-color: var(--key-border, transparent); background: var(--key-fill-accent, var(--chat-subtle-bg)); color: var(--accent, var(--chat-accent)); }
.header-ai-button, .header-labelled { width: auto; gap: 5px; padding: 0 11px; white-space: nowrap; font-size: 12px; font-weight: 600; }
/* 暖杏玻璃胶囊：从这段聊天提问 */
.header-ai-button { margin-right: 3px; border-color: var(--key-border, transparent); background: var(--ai-pill-bg, var(--chat-ai-bg)); color: var(--ai-accent, var(--chat-ai-text)); box-shadow: var(--key-shadow, none); }
.header-ai-button:hover:not(:disabled), .header-ai-button.header-btn-icon-active { background: var(--ai-pill-bg, var(--chat-ai-bg)); color: var(--ai-accent, var(--chat-ai-text)); filter: brightness(1.04); }
.header-btn-icon:focus-visible, .chat-announcement-btn:focus-visible { outline: 2px solid var(--accent, var(--chat-focus-ring)); outline-offset: 2px; }
.conversation-empty-icon { background: var(--accent-soft, var(--chat-subtle-bg)); color: var(--accent, var(--chat-accent)); }
@container (max-width: 840px) {
  .chat-header { gap: 6px; padding: 8px 10px; }
  .chat-header-identity { flex-basis: 100%; }
  .chat-header-tools { width: 100%; margin-left: 0; flex-wrap: wrap; }
}
@container (max-width: 480px) {
  .question-context, .header-labelled svg { display: none; }
  .header-btn-icon { width: 28px; height: 28px; }
  .header-labelled, .header-ai-button { width: auto; padding: 0 7px; }
  .header-low-frequency { width: 26px; }
  .chat-header-tools { gap: 2px; }
  .chat-header-avatar { flex-basis: 32px; width: 32px; height: 32px; border-radius: 10px; }
  .chat-header-title { font-size: 15px; }
  .chat-announcement-btn { padding-right: 0; }
}
</style>
