<template>
    <div
      ref="panelRef"
      class="session-list-panel island island-list flex flex-col min-h-0 shrink-0 relative"
      data-testid="session-list-panel"
      :style="{ '--session-list-width': sessionListWidth + 'px' }"
    >
      <!-- 拖动调整会话列表宽度 -->
      <div
        class="session-list-resizer"
        :class="{ 'session-list-resizer-active': sessionListResizing }"
        title="拖动调整会话列表宽度"
        @pointerdown="onSessionListResizerPointerDown"
        @dblclick="resetSessionListWidth"
      />
      <!-- 聊天列表 -->
      <div class="session-list-inner relative z-10 h-full flex flex-col min-h-0 overflow-hidden rounded-[inherit]">
        <!-- 搜索栏 -->
        <div class="session-list-search px-3.5 pt-4 pb-3">
          <div class="mb-3 flex flex-wrap items-center gap-1">
            <h2 class="session-list-heading text-[21px] font-semibold tracking-tight">聊天</h2>
            <div class="ml-auto flex flex-wrap items-center justify-end gap-1 min-w-0" data-testid="session-list-header-actions">
              <slot name="inbox" />
              <button
                v-if="selectedAccount"
                ref="overviewTriggerRef"
                type="button"
                class="session-action-btn key-glass key-glass-btn flex items-center gap-1 whitespace-nowrap shrink-0"
                data-testid="today-overview-trigger"
                aria-haspopup="dialog"
                :aria-expanded="overviewOpen"
                :disabled="privacyMode || desktopSuspended"
                :title="desktopSuspended ? '应用已锁定' : privacyMode ? '隐私模式下已隐藏今日概览' : '查看今日确定性概览（零模型调用）'"
                @click.stop="toggleTodayOverview"
              >
                <span class="inline-flex items-center gap-1"><Layers :size="13" aria-hidden="true" />今日概览</span>
              </button>
              <button v-if="selectedAccount" type="button" class="session-action-btn key-glass key-glass-btn flex items-center gap-1 whitespace-nowrap shrink-0" @click="$emit('review')">
                <span class="inline-flex items-center gap-1"><History :size="13" aria-hidden="true" />消息回顾</span>
              </button>
            </div>
          </div>
          <div class="flex items-center gap-2">
            <div ref="searchInputWrapperRef" class="contact-search-wrapper frosted-track flex-1">
              <svg class="contact-search-icon" fill="none" stroke="currentColor" viewBox="0 0 16 16">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M7.33333 12.6667C10.2789 12.6667 12.6667 10.2789 12.6667 7.33333C12.6667 4.38781 10.2789 2 7.33333 2C4.38781 2 2 4.38781 2 7.33333C2 10.2789 4.38781 12.6667 7.33333 12.6667Z" />
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M14 14L11.1 11.1" />
              </svg>
              <input
                type="text"
                autocomplete="off"
                placeholder="查找会话、消息和文件"
                aria-label="统一搜索"
                v-model="searchQuery"
                class="contact-search-input min-w-0"
                :class="{ 'privacy-blur': privacyMode }"
                @focus="openGeneralSearchPanel"
                @input="generalSearchPanelOpen = false"
                @keydown.enter="submitLookup"
                @keydown.esc="onSearchInputEscape"
                @blur="scheduleCloseGeneralSearchPanel"
              >
              <button
                v-if="searchQuery"
                type="button"
                class="contact-search-clear"
                aria-label="清除搜索"
                @click="searchQuery = ''; $emit('close-lookup')"
              >
                <svg class="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
                </svg>
              </button>
              <button v-if="searchQuery" type="button" class="lookup-submit" title="查找全部内容 (Enter)" @click="submitLookup">查找</button>
            </div>

            <select
              v-if="showSearchAccountSwitcher"
              v-model="selectedAccount"
              @change="onAccountChange"
              class="account-select"
              aria-label="切换账号"
            >
              <option v-if="!availableAccounts.length" disabled value="">{{ chatAccounts.loading ? '加载中...' : (chatAccounts.error || '无账号') }}</option>
              <option v-for="acc in availableAccounts" :key="acc" :value="acc">{{ acc }}</option>
            </select>
          </div>
          <div class="session-filters frosted-track" role="group" aria-label="筛选会话">
            <button
              v-for="scope in sessionFilters"
              :key="scope.key"
              class="session-filter"
              :class="{ 'key-glass key-glass-accent key-glass-btn session-filter--active': sessionFilter === scope.key }"
              type="button"
              :aria-controls="sessionListId"
              :aria-pressed="sessionFilter === scope.key"
              @click="sessionFilter = scope.key"
            ><span>{{ scope.label }}</span></button>
          </div>
          <SnapshotRefreshControl v-if="state.snapshotRefresh && selectedAccount" :state="state.snapshotRefresh" />
        </div>

        <!-- 联系人列表 -->
        <div :id="sessionListId" ref="sessionScrollRef" class="session-list-scroll flex-1 overflow-y-auto min-h-0 px-2"
          @scroll.passive="scheduleSessionWindowSync">
          <div v-if="isLoadingContacts" class="px-3 py-4 h-full overflow-hidden">
            <div v-for="i in 15" :key="i" class="flex h-[64px] items-center gap-3">
              <div class="session-skeleton h-10 w-10 shrink-0 rounded-[13px] skeleton-pulse"></div>
              <div class="flex-1 space-y-2">
                <div class="session-skeleton h-3.5 rounded skeleton-pulse" :style="{ width: (60 + (i % 4) * 15) + 'px' }"></div>
                <div class="session-skeleton h-3 rounded skeleton-pulse" :style="{ width: (80 + (i % 3) * 20) + 'px' }"></div>
              </div>
            </div>
          </div>
          <ErrorNotice v-else-if="contactsError" :message="contactsError" compact class="session-list-status px-3 py-2 text-sm text-red-500" />
          <div v-else-if="contacts.length === 0" class="session-list-status px-3 py-2 text-sm">
            暂无会话
          </div>
          <div v-else-if="sessionContacts.length === 0" class="session-list-status px-3 py-2 text-sm" role="status">
            没有符合筛选条件的会话
          </div>
          <div v-else class="relative" role="list" aria-label="会话列表"
            :style="{ height: `${sessionListHeight}px` }">
            <div v-for="{ contact, index } in renderedSessions" :key="contact.id" class="absolute inset-x-0"
              :style="{ top: `${index * sessionRowStride}px` }"
              role="listitem" :aria-posinset="index + 1" :aria-setsize="sessionContacts.length">
              <div
              class="session-list-item relative flex cursor-pointer items-center rounded-[16px] px-3 transition-colors duration-150"
              role="button"
              :tabindex="contact.id === tabbableSessionId ? 0 : -1"
              :data-session-index="index"
              :aria-label="isContactBlurred(contact) ? '已隐藏会话' : contact.name"
              :aria-current="selectedContact?.id === contact.id ? 'true' : undefined"
              :class="{
                'session-list-item--top': contact.isTop,
                'session-list-item--selected key-glass key-glass-accent': selectedContact?.id === contact.id
              }"
              @click="selectContact(contact)"
              @contextmenu.prevent="openSessionContextMenu($event, contact)"
              @focus="focusedSessionId = contact.id"
              @blur="focusedSessionId = null"
              @keydown="onSessionRowKeydown($event, contact, index)">
              <span
                v-if="selectedContact?.id === contact.id"
                class="session-active-bar"
                aria-hidden="true"
              />
              <div class="relative z-[1] flex w-full min-w-0 items-center gap-3" :class="{ 'pl-1': selectedContact?.id === contact.id }">
                <!-- 联系人头像 -->
                <div class="relative flex-shrink-0" :class="{ 'privacy-blur': isContactBlurred(contact) }">
                  <div class="session-list-avatar h-10 w-10 overflow-hidden rounded-[12px]">
                    <div v-if="contact.avatar" class="w-full h-full">
                      <img :src="contact.avatar" :alt="contact.name" class="w-full h-full object-cover" loading="lazy" decoding="async" referrerpolicy="no-referrer" @error="onAvatarError($event, contact)">
                    </div>
                    <div v-else class="w-full h-full flex items-center justify-center text-white text-xs font-bold"
                      :style="{ backgroundColor: contact.avatarColor || '#475569' }">
                      {{ contact.name.charAt(0) }}
                    </div>
                  </div>
                  <span
                    v-if="contact.unreadCount > 0"
                    class="session-unread-dot absolute -right-1 -top-1 z-10 h-2.5 w-2.5 rounded-full"
                  ></span>
                </div>
                
                <!-- 联系人信息 -->
                <div class="flex-1 min-w-0">
                  <div class="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-2">
                    <h3 class="session-list-item-name flex min-w-0 items-center gap-1.5 text-[14px] leading-5">
                      <span class="min-w-0 truncate" :class="{ 'privacy-blur': isContactBlurred(contact) }">{{ contact.name }}</span>
                      <span
                        v-if="contact.enterpriseName"
                        class="session-enterprise-tag min-w-0 max-w-[8rem] truncate text-[12px]"
                        :class="{ 'privacy-blur': isContactBlurred(contact) }"
                      >@{{ contact.enterpriseName }}</span>
                      <img
                        v-if="contact.isEnterpriseGroup"
                        src="/assets/images/wechat/wecom.png"
                        alt="企业微信群"
                        title="企业微信群"
                        class="h-4 w-4 shrink-0"
                        loading="lazy"
                        decoding="async"
                      >
                    </h3>
                    <span
                      class="session-list-item-time max-w-[92px] truncate whitespace-nowrap text-[11px]"
                      :title="contact.lastMessageTime"
                    >{{ formatSessionListTime(contact.lastMessageTime) }}</span>
                  </div>
                  <p class="session-list-item-preview mt-1 truncate text-[12px] leading-5" :class="{ 'privacy-blur': isContactBlurred(contact) }">
                    <span
                      v-for="(seg, idx) in parseTextWithEmoji(
                        (contact.unreadCount > 0 ? `[${contact.unreadCount > 99 ? '99+' : contact.unreadCount}条] ` : '') +
                        String(contact.lastMessage || '')
                      )"
                      :key="idx"
                    >
                      <span v-if="seg.type === 'text'">{{ seg.content }}</span>
                      <img v-else :src="seg.emojiSrc" :alt="seg.content" class="inline-block w-[1.25em] h-[1.25em] align-text-bottom mx-px" loading="lazy" decoding="async" />
                    </span>
                  </p>
                </div>
              </div>
            </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 样式展示列表已移除 -->
    </div>

    <Teleport to="body">
      <AsyncTodayOverviewPopover
        v-if="overviewOpen && selectedAccount && !privacyMode && !desktopSuspended"
        :account="selectedAccount"
        :privacy-mode="Boolean(privacyMode)"
        :suspended="desktopSuspended"
        :anchor-el="overviewTriggerRef"
        @close="overviewOpen = false"
        @locked="overviewOpen = false"
        @open-review="handleOverviewReview"
      />
    </Teleport>

    <Teleport to="body">
      <div
        v-if="generalSearchPanelOpen"
        class="general-search-panel glass-modal-panel theme-scope fixed z-[140] overflow-hidden rounded-[18px]"
        :style="generalSearchPanelStyle"
        @mousedown.prevent
      >
        <div class="general-search-header flex items-center justify-between gap-3 px-4 py-3">
          <div class="min-w-0">
            <div class="general-search-title truncate text-[13px] font-semibold">搜索相关记录</div>
          </div>
          <button
            type="button"
            class="general-search-refresh key-glass key-glass-btn shrink-0 rounded-full px-2.5 py-1 text-[12px] font-medium disabled:opacity-60"
            :disabled="generalSearchLoading"
            @click="loadGeneralSearchRecords({ force: true })"
          >
            <span>{{ generalSearchLoading ? '刷新中' : '刷新' }}</span>
          </button>
        </div>

        <div class="general-search-tabs-bar px-3 py-2">
          <div class="general-search-tabs frosted-track inline-flex flex-wrap items-center gap-1 rounded-full p-1">
            <button
              v-for="tab in generalSearchSourceTabs"
              :key="tab.key"
              type="button"
              class="general-search-tab flex min-w-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-medium transition"
              :class="generalSearchActiveSource === tab.key ? 'key-glass key-glass-accent key-glass-btn general-search-tab--active' : ''"
              @click="generalSearchActiveSource = tab.key"
            >
              <span class="inline-flex items-center gap-1.5">
                <span>{{ tab.label }}</span>
                <span
                  class="general-search-count rounded-full px-1.5 py-0.5 text-[10px] tabular-nums"
                  :class="generalSearchActiveSource === tab.key ? 'general-search-count--active' : ''"
                >
                  {{ generalSearchSourceCounts[tab.key] || 0 }}
                </span>
              </span>
            </button>
          </div>
        </div>

        <div class="max-h-[340px] overflow-y-auto py-1">
          <div v-if="generalSearchLoading && !generalSearchRecords.length" class="general-search-muted px-4 py-4 text-[13px]">
            正在读取搜索记录…
          </div>
          <ErrorNotice v-else-if="generalSearchError" :message="generalSearchError" :class="{ 'privacy-blur': privacyMode }" compact class="general-search-error px-4 py-3 text-[13px] leading-5" />
          <div v-else-if="!filteredGeneralSearchRecords.length" class="general-search-muted px-4 py-4 text-[13px]">
            暂无匹配记录
          </div>
          <template v-else>
            <button
              v-for="item in filteredGeneralSearchRecords"
              :key="`${item.source}-${item.keyword}-${item.timestamp}-${item.username || ''}`"
              type="button"
              class="general-search-row grid w-full grid-cols-[minmax(0,1fr)_118px] items-center gap-3 px-4 py-2.5 text-left transition"
              @click="selectGeneralSearchRecord(item)"
            >
              <span class="flex min-w-0 items-center gap-2">
                <span
                  v-if="isGeneralChatSearchRecord(item)"
                  class="general-search-avatar flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-[10px] text-[12px] font-semibold text-white"
                  :class="{ 'privacy-blur': isGeneralSearchRecordBlurred(item) }"
                  :style="{ backgroundColor: generalSearchAvatar(item) ? 'var(--track-bg)' : generalSearchAvatarColor(item) }"
                >
                  <img
                    v-if="generalSearchAvatar(item)"
                    :src="generalSearchAvatar(item)"
                    :alt="generalSearchAvatarAlt(item)"
                    class="h-full w-full object-cover"
                    loading="lazy"
                    referrerpolicy="no-referrer"
                    @error="onGeneralSearchAvatarError($event, item)"
                  >
                  <span v-else>{{ generalSearchAvatarFallback(item) }}</span>
                </span>
                <span class="min-w-0" :class="{ 'privacy-blur': isGeneralSearchRecordBlurred(item) }">
                  <span class="general-search-keyword block truncate text-[13px]">{{ item.keyword || '（空关键词）' }}</span>
                  <span
                    v-if="generalSearchSubtitle(item)"
                    class="general-search-sub mt-0.5 block truncate text-[11px]"
                    :title="generalSearchSubtitleTitle(item)"
                  >
                    {{ generalSearchSubtitle(item) }}
                  </span>
                </span>
              </span>
              <span class="general-search-time shrink-0 text-right text-[11px]">{{ item.timeText || '—' }}</span>
            </button>
          </template>
        </div>
      </div>
    </Teleport>

    <Teleport to="body">
      <div
        v-if="sessionContextMenu.visible && sessionContextMenu.contact"
        ref="sessionMenuRef"
        class="session-context-menu glass-modal-panel theme-scope fixed z-[180] min-w-[184px] overflow-hidden rounded-[16px] p-1.5"
        :style="{ left: `${sessionContextMenu.x}px`, top: `${sessionContextMenu.y}px` }"
        role="menu"
        aria-label="会话操作菜单"
        data-testid="session-context-menu"
        @click.stop
        @contextmenu.prevent
        @keydown="onSessionMenuKeydown"
      >
        <button
          v-if="state.canOpenSessionPopout?.value"
          type="button"
          role="menuitem"
          class="session-context-item flex w-full items-center gap-2 rounded-[11px] px-3 py-2 text-left text-xs transition"
          data-testid="session-context-popout"
          @click="handleContextPopout"
        >
          <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M14 3h7v7" />
            <path d="M10 14 21 3" />
            <path d="M21 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5" />
          </svg>
          <span>在独立窗口中打开</span>
        </button>
        <button
          v-if="state.canOpenSessionDetailForContact?.(sessionContextMenu.contact)"
          type="button"
          role="menuitem"
          class="session-context-item flex w-full items-center gap-2 rounded-[11px] px-3 py-2 text-left text-xs transition"
          data-testid="session-context-detail"
          @click="handleContextDetail"
        >
          <svg class="h-3.5 w-3.5 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 16v-4M12 8h.01" />
          </svg>
          <span>会话详情与统计</span>
        </button>
      </div>
    </Teleport>
</template>

<script>
import { computed, defineComponent, getCurrentInstance, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, unref, useId, watch } from 'vue'
import { History, Layers } from '@lucide/vue'
import { useApi } from '~/composables/useApi'
import { useDesktopSuspended } from '~/composables/useDesktopSuspended'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { formatSessionListTime } from '~/lib/chat/formatters'
import { isImeComposing } from '~/utils/ime'
import { useThemeStore } from '~/stores/theme'
import SnapshotRefreshControl from '~/components/chat/SnapshotRefreshControl.vue'
import { defineNamedAsyncComponent } from '~/utils/asyncComponent'
import { CHAT_PANEL_LOADERS } from '~/composables/useAppPreload'

const TodayOverviewPopover = defineNamedAsyncComponent('TodayOverviewPopover', CHAT_PANEL_LOADERS.TodayOverviewPopover)

const SESSION_ROW_STRIDE = 68 // A 64px item and a 4px gap.
const SESSION_OVERSCAN = 4
const SESSION_BOTTOM_PADDING = 16
const SESSION_FILTERS = [
  { key: 'all', label: '全部' },
  { key: 'unread', label: '未读', matches: contact => contact.unreadCount > 0 },
  { key: 'group', label: '群聊', matches: contact => contact.isGroup || contact.isEnterpriseGroup },
  { key: 'direct', label: '私聊', matches: contact => !contact.isGroup && !contact.isEnterpriseGroup },
  { key: 'pinned', label: '置顶', matches: contact => contact.isTop }
]

export default defineComponent({
  name: 'SessionListPanel',
  emits: ['lookup', 'close-lookup', 'review'],
  components: { SnapshotRefreshControl, AsyncTodayOverviewPopover: TodayOverviewPopover, History, Layers },
  props: {
    state: { type: Object, required: true }
  },
  setup(props, { emit }) {
    const api = useApi()
    const desktopSuspended = useDesktopSuspended()
    const { isContactWhitelisted } = usePrivacyText()
    const providedPinia = getCurrentInstance()?.appContext?.config?.globalProperties?.$pinia
    const themeStore = providedPinia ? useThemeStore(providedPinia) : null
    const panelRef = ref(null)
    const isPanelActive = ref(false)
    const domBaseSurface = ref(
      typeof document !== 'undefined' ? (document.documentElement?.dataset?.baseSurface || 'clear') : 'clear'
    )
    const domCompositor = ref(
      typeof document !== 'undefined' ? (document.documentElement?.dataset?.compositor || '') : ''
    )
    const isSolidSurface = computed(() => {
      const storeSurface = themeStore?.effectiveBaseSurface ?? themeStore?.baseSurface
      if (storeSurface) return storeSurface === 'solid'
      return domBaseSurface.value === 'solid'
    })
    const isSoftwareCompositing = computed(() => (
      themeStore?.isSoftwareCompositing === true || domCompositor.value === 'software'
    ))
    let glintRafId = 0
    let pendingGlintCoords = null
    let glintBoundEl = null
    let glintCachedRect = null
    let surfaceAttrObserver = null
    let floatingScrollBound = false
    const overviewOpen = ref(false)
    const overviewTriggerRef = ref(null)
    const generalSearchPanelOpen = ref(false)
    const generalSearchLoading = ref(false)
    let generalSearchRequest = 0
    const generalSearchError = ref('')
    const generalSearchRecords = ref([])
    const generalSearchLoadedAccount = ref('')
    const generalSearchPanelStyle = ref({})
    const generalSearchBrokenAvatarKeys = ref(new Set())
    const searchInputWrapperRef = ref(null)
    const sessionContextMenu = ref({ visible: false, x: 0, y: 0, contact: null })
    const sessionMenuRef = ref(null)
    const sessionListId = `chat-sessions-${useId()}`
    const sessionFilter = ref('all')
    const sessionScrollRef = ref(null)
    const sessionScrollTop = ref(0)
    const sessionViewport = ref(SESSION_ROW_STRIDE)
    const focusedSessionId = ref(null)
    let sessionResizeObserver
    let closePanelTimer = null

    const sessionContacts = computed(() => {
      const sessions = unref(props.state.filteredContacts)
      const matches = SESSION_FILTERS.find(scope => scope.key === sessionFilter.value).matches
      return matches ? sessions.filter(matches) : sessions
    })
    const sessionIndexes = computed(() => new Map(sessionContacts.value.map((contact, index) => [contact.id, index])))
    const sessionListHeight = computed(() => sessionContacts.value.length * SESSION_ROW_STRIDE + SESSION_BOTTOM_PADDING)
    const windowOffset = computed(() => Math.min(sessionScrollTop.value,
      Math.max(0, sessionListHeight.value - sessionViewport.value)))
    const firstVisibleSession = computed(() => Math.min(
      Math.max(0, sessionContacts.value.length - 1),
      Math.floor(windowOffset.value / SESSION_ROW_STRIDE)
    ))
    const lastVisibleSession = computed(() => Math.min(sessionContacts.value.length,
      Math.ceil((windowOffset.value + sessionViewport.value) / SESSION_ROW_STRIDE)))
    const renderedSessions = computed(() => {
      const rows = sessionContacts.value
      const start = Math.max(0, firstVisibleSession.value - SESSION_OVERSCAN)
      const end = Math.min(rows.length, lastVisibleSession.value + SESSION_OVERSCAN)
      const visible = rows.slice(start, end).map((contact, offset) => ({ contact, index: start + offset }))
      // Wheel scrolling must not detach the row that still owns keyboard focus.
      const focused = sessionIndexes.value.get(focusedSessionId.value)
      if (focused !== undefined && (focused < start || focused >= end)) {
        const row = { contact: rows[focused], index: focused }
        if (focused < start) visible.unshift(row)
        else visible.push(row)
      }
      return visible
    })
    const tabbableSessionId = computed(() => {
      if (sessionIndexes.value.has(focusedSessionId.value)) return focusedSessionId.value
      const selected = unref(props.state.selectedContact)?.id
      const index = sessionIndexes.value.get(selected)
      if (index >= firstVisibleSession.value && index < lastVisibleSession.value) return selected
      return sessionContacts.value[firstVisibleSession.value]?.id
    })
    let sessionWindowSyncPending = false
    const syncSessionWindow = () => {
      sessionWindowSyncPending = false
      const viewport = sessionScrollRef.value
      if (!viewport) return
      const nextTop = viewport.scrollTop
      const nextHeight = Math.max(SESSION_ROW_STRIDE, viewport.clientHeight)
      if (sessionScrollTop.value !== nextTop) sessionScrollTop.value = nextTop
      if (sessionViewport.value !== nextHeight) sessionViewport.value = nextHeight
    }
    const scheduleSessionWindowSync = () => {
      if (sessionWindowSyncPending) return
      sessionWindowSyncPending = true
      queueMicrotask(syncSessionWindow)
    }
    const focusSessionAt = index => {
      const viewport = sessionScrollRef.value
      if (!viewport || index < 0 || index >= sessionContacts.value.length) return
      const first = index * SESSION_ROW_STRIDE
      if (first < viewport.scrollTop) viewport.scrollTop = first
      else if (first + SESSION_ROW_STRIDE > viewport.scrollTop + sessionViewport.value) {
        viewport.scrollTop = first + SESSION_ROW_STRIDE - sessionViewport.value
      }
      syncSessionWindow()
      const id = sessionContacts.value[index].id
      const account = currentAccount()
      void nextTick(() => {
        if (currentAccount() !== account) return
        const currentIndex = sessionIndexes.value.get(id)
        if (currentIndex !== undefined) viewport.querySelector(`[data-session-index="${currentIndex}"]`)?.focus({ preventScroll: true })
      })
    }
    const resetSessionWindow = () => {
      if (sessionScrollRef.value) sessionScrollRef.value.scrollTop = 0
      syncSessionWindow()
      closeSessionContextMenu()
    }

    const closeSessionContextMenu = () => {
      if (!sessionContextMenu.value.visible) return
      sessionContextMenu.value = { visible: false, x: 0, y: 0, contact: null }
    }

    const openSessionContextMenu = (event, contact, keyboard = false) => {
      if (!unref(props.state.canOpenSessionPopout) && !props.state.canOpenSessionDetailForContact?.(contact)) return
      const menuWidth = 192
      const menuHeight = 88
      const viewportW = typeof window !== 'undefined' ? (window.innerWidth || 1280) : 1280
      const viewportH = typeof window !== 'undefined' ? (window.innerHeight || 720) : 720
      const bounds = keyboard ? event.currentTarget.getBoundingClientRect() : null
      const rawX = bounds?.left ?? event.clientX
      const rawY = bounds?.bottom ?? event.clientY
      const x = Math.max(8, Math.min(rawX, viewportW - menuWidth - 8))
      const y = Math.max(8, Math.min(rawY, viewportH - menuHeight - 8))
      sessionContextMenu.value = { visible: true, x, y, contact }
      if (keyboard) void nextTick(() => sessionMenuRef.value?.querySelector('[role="menuitem"]')?.focus())
    }
    const onSessionRowKeydown = (event, contact, index) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        props.state.selectContact(contact)
        return
      }
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
        event.preventDefault()
        openSessionContextMenu(event, contact, true)
        return
      }
      const to = { ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: sessionContacts.value.length - 1 }[event.key]
      if (to === undefined) return
      event.preventDefault()
      focusSessionAt(to)
    }
    const onSessionMenuKeydown = event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        const index = sessionIndexes.value.get(sessionContextMenu.value.contact.id)
        closeSessionContextMenu()
        if (index !== undefined) focusSessionAt(index)
      } else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        event.preventDefault()
        const actions = Array.from(sessionMenuRef.value.querySelectorAll('[role="menuitem"]'))
        const index = actions.indexOf(document.activeElement)
        actions[(index + (event.key === 'ArrowDown' ? 1 : -1) + actions.length) % actions.length]?.focus()
      }
    }

    const handleContextPopout = () => {
      const target = sessionContextMenu.value.contact
      closeSessionContextMenu()
      if (!target) return
      if (typeof props.state?.openSessionPopout === 'function') {
        void props.state.openSessionPopout(target)
      }
    }

    const handleContextDetail = () => {
      const target = sessionContextMenu.value.contact
      closeSessionContextMenu()
      if (props.state?.canOpenSessionDetailForContact?.(target)) {
        void props.state.openSessionDetailForContact(target)
      }
    }

    const PANEL_MIN_WIDTH = 360
    const PANEL_WIDTH = 460
    const PANEL_MAX_WIDTH = 520
    const PANEL_VIEWPORT_MARGIN = 16
    const PANEL_GAP = 8
    const generalSearchActiveSource = ref('聊天搜索')
    const generalSearchSourceTabs = [
      { key: '聊天搜索', label: '聊天搜索' },
      { key: '品牌搜索', label: '品牌搜索' },
      { key: '网页搜索', label: '网页搜索' }
    ]

    const currentAccount = () => {
      const raw = props.state?.selectedAccount
      const val = raw && typeof raw === 'object' && 'value' in raw ? raw.value : raw
      return String(val || '').trim()
    }
    const isPrivacyActive = () => {
      const raw = props.state?.privacyMode
      return Boolean(raw && typeof raw === 'object' && 'value' in raw ? raw.value : raw)
    }
    const isContactBlurred = (contactOrUsername) => {
      if (!isPrivacyActive()) return false
      const account = currentAccount()
      return !account || !isContactWhitelisted(contactOrUsername, account)
    }
    const isGeneralSearchRecordBlurred = (item) => {
      if (!isPrivacyActive()) return false
      if (!isGeneralChatSearchRecord(item)) return true
      return isContactBlurred(item.username)
    }
    const normalizeUsername = (value) => String(value || '').trim().toLowerCase()
    const isUsefulResolvedName = (name, username) => {
      const n = String(name || '').trim()
      const u = String(username || '').trim()
      return !!n && (!u || n.toLowerCase() !== u.toLowerCase())
    }

    const contactByUsername = computed(() => {
      const out = new Map()
      for (const contact of Array.isArray(props.state?.contacts?.value) ? props.state.contacts.value : []) {
        const username = normalizeUsername(contact?.username || contact?.id)
        if (!username) continue
        out.set(username, contact)
      }
      return out
    })

    const updateGeneralSearchPanelPosition = () => {
      if (typeof window === 'undefined') return
      const anchorEl = searchInputWrapperRef.value
      if (!anchorEl || typeof anchorEl.getBoundingClientRect !== 'function') return

      const rect = anchorEl.getBoundingClientRect()
      const viewportWidth = Math.max(window.innerWidth || 0, 320)
      const maxUsableWidth = Math.max(viewportWidth - PANEL_VIEWPORT_MARGIN * 2, 280)
      const preferredWidth = Math.min(PANEL_WIDTH, PANEL_MAX_WIDTH, maxUsableWidth)
      const minWidth = Math.min(PANEL_MIN_WIDTH, maxUsableWidth)
      let width = Math.max(minWidth, preferredWidth)
      width = Math.min(width, maxUsableWidth)

      let left = rect.left
      const maxLeft = viewportWidth - PANEL_VIEWPORT_MARGIN - width
      if (left > maxLeft) {
        left = Math.max(PANEL_VIEWPORT_MARGIN, maxLeft)
      }

      generalSearchPanelStyle.value = {
        left: `${Math.round(left)}px`,
        top: `${Math.round(rect.bottom + PANEL_GAP)}px`,
        width: `${Math.round(width)}px`,
      }
    }

    const generalSearchSourceCounts = computed(() => {
      const out = {}
      for (const tab of generalSearchSourceTabs) out[tab.key] = 0
      for (const item of Array.isArray(generalSearchRecords.value) ? generalSearchRecords.value : []) {
        const source = String(item?.source || '')
        out[source] = (out[source] || 0) + 1
      }
      return out
    })

    const filteredGeneralSearchRecords = computed(() => {
      const keyword = String(props.state?.searchQuery?.value || '').trim().toLowerCase()
      const rows = Array.isArray(generalSearchRecords.value) ? generalSearchRecords.value : []
      const source = String(generalSearchActiveSource.value || '')
      const scopedRows = source ? rows.filter((item) => String(item?.source || '') === source) : rows
      if (!keyword) return scopedRows.slice(0, 12)
      return scopedRows
        .filter((item) => {
          const resolved = resolveGeneralSearchContact(item)
          const summary = item?.summaryText || item?.payloadSummary?.summaryText || ''
          const hay = `${item?.keyword || ''} ${item?.source || ''} ${item?.username || ''} ${resolved?.name || ''} ${summary}`.toLowerCase()
          return hay.includes(keyword)
        })
        .slice(0, 12)
    })

    const generalSearchBadgeClass = (source) => {
      if (source === '聊天搜索') return 'bg-sky-500/12 text-sky-700 dark:text-sky-300'
      if (source === '品牌搜索') return 'bg-amber-500/12 text-amber-700 dark:text-amber-300'
      return 'bg-emerald-500/12 text-emerald-700 dark:text-emerald-300'
    }

    const generalSearchSubtitle = (item) => {
      const source = String(item?.source || '')
      if (source === '聊天搜索') {
        const username = String(item?.username || '').trim()
        const resolved = resolveGeneralSearchContact(item)
        if (resolved?.hasResolvedName && resolved?.name) {
          return `${resolved.isGroup ? '群聊' : '会话'}：${resolved.name}`
        }
        return username ? `${username.includes('@chatroom') ? '群聊ID' : '会话ID'}：${username}` : ''
      }

      return ''
    }

    const generalSearchSubtitleTitle = (item) => {
      const source = String(item?.source || '')
      if (source === '聊天搜索') {
        const username = String(item?.username || '').trim()
        const resolved = resolveGeneralSearchContact(item)
        if (resolved?.hasResolvedName && resolved?.name && username) {
          return `${resolved.name} · ${username}`
        }
        return username
      }
      return ''
    }

    const resolveGeneralSearchContact = (item) => {
      const username = normalizeUsername(item?.username)
      if (!username) return null
      const contact = contactByUsername.value.get(username)
      const backend = (item?.contact && typeof item.contact === 'object') ? item.contact : {}
      const rawUsername = String(
        contact?.username || contact?.id || backend?.username || item?.username || ''
      ).trim()
      const candidates = [
        contact?.name,
        contact?.displayName,
        backend?.displayName,
        backend?.name,
        backend?.nickname,
        backend?.remark,
      ]
      const resolvedName = candidates.map((value) => String(value || '').trim()).find((value) => {
        return isUsefulResolvedName(value, rawUsername)
      })
      const fallbackName = String(candidates.find((value) => String(value || '').trim()) || rawUsername).trim()
      const avatar = String(contact?.avatar || backend?.avatar || backend?.avatarUrl || '').trim()
      const isGroup = !!contact?.isGroup || !!backend?.isGroup || rawUsername.includes('@chatroom')
      return {
        name: resolvedName || fallbackName || rawUsername,
        username: rawUsername,
        avatar,
        isGroup,
        hasResolvedName: !!resolvedName || !!backend?.hasResolvedName
      }
    }

    const isGeneralChatSearchRecord = (item) => String(item?.source || '') === '聊天搜索'

    const generalSearchAvatarKey = (item) => {
      return `${item?.source || ''}::${item?.username || ''}::${item?.timestamp || ''}`
    }

    const generalSearchAvatar = (item) => {
      if (!isGeneralChatSearchRecord(item)) return ''
      const key = generalSearchAvatarKey(item)
      if (generalSearchBrokenAvatarKeys.value.has(key)) return ''
      const resolved = resolveGeneralSearchContact(item)
      return String(resolved?.avatar || '').trim()
    }

    const generalSearchAvatarFallback = (item) => {
      const resolved = resolveGeneralSearchContact(item)
      if (resolved?.isGroup) return '群'
      const name = String(resolved?.name || item?.keyword || '').trim()
      return name ? name.charAt(0) : '会'
    }

    const generalSearchAvatarAlt = (item) => {
      const resolved = resolveGeneralSearchContact(item)
      return String(resolved?.name || item?.keyword || 'avatar')
    }

    const generalSearchAvatarColor = (item) => {
      const resolved = resolveGeneralSearchContact(item)
      return resolved?.isGroup ? '#0e8254' : '#475569'
    }

    const onGeneralSearchAvatarError = (event, item) => {
      try { event?.target && (event.target.style.display = 'none') } catch {}
      const key = generalSearchAvatarKey(item)
      const next = new Set(generalSearchBrokenAvatarKeys.value)
      next.add(key)
      generalSearchBrokenAvatarKeys.value = next
    }

    const syncActiveGeneralSearchSource = () => {
      const counts = generalSearchSourceCounts.value || {}
      if (counts[generalSearchActiveSource.value] > 0) return
      const next = generalSearchSourceTabs.find((tab) => counts[tab.key] > 0)
      if (next) generalSearchActiveSource.value = next.key
    }

    const loadGeneralSearchRecords = async (options = {}) => {
      const account = currentAccount()
      if (!account) {
        generalSearchRecords.value = []
        generalSearchLoadedAccount.value = ''
        generalSearchError.value = '未找到可用账号，先完成检测或导入。'
        return
      }
      if (!options.force && generalSearchLoadedAccount.value === account && generalSearchRecords.value.length) return

      const request = ++generalSearchRequest
      generalSearchLoading.value = true
      generalSearchError.value = ''
      try {
        const resp = await api.listGeneralSearchRecords({ account, limit: 50 })
        if (request !== generalSearchRequest) return
        if (resp?.status !== 'success' || resp.account !== account || !Array.isArray(resp.items) ||
            resp.items.some(item => typeof item?.source !== 'string' || typeof item.keyword !== 'string' ||
              (isGeneralChatSearchRecord(item) && typeof item.username !== 'string'))) {
          throw new Error('搜索记录响应无效，请重新刷新')
        }
        generalSearchRecords.value = resp.items
        generalSearchBrokenAvatarKeys.value = new Set()
        generalSearchLoadedAccount.value = account
        syncActiveGeneralSearchSource()
      } catch (e) {
        if (request !== generalSearchRequest) return
        generalSearchRecords.value = []
        generalSearchLoadedAccount.value = ''
        generalSearchError.value = e?.message || '读取搜索记录失败'
      } finally {
        if (request === generalSearchRequest) generalSearchLoading.value = false
      }
    }

    const submitLookup = event => {
      if (event.isComposing || event.keyCode === 229 || event.target.composing) return
      event.preventDefault()
      generalSearchPanelOpen.value = false
      emit('lookup')
    }

    const toggleTodayOverview = () => {
      if (isPrivacyActive() || desktopSuspended.value || !currentAccount()) {
        overviewOpen.value = false
        return
      }
      if (!overviewOpen.value) {
        generalSearchPanelOpen.value = false
        closeSessionContextMenu()
      }
      overviewOpen.value = !overviewOpen.value
    }

    const handleOverviewReview = () => {
      overviewOpen.value = false
      emit('review')
    }

    const openGeneralSearchPanel = async () => {
      if (closePanelTimer) clearTimeout(closePanelTimer)
      overviewOpen.value = false
      generalSearchPanelOpen.value = true
      await nextTick()
      updateGeneralSearchPanelPosition()
      await loadGeneralSearchRecords()
    }

    const scheduleCloseGeneralSearchPanel = () => {
      if (closePanelTimer) clearTimeout(closePanelTimer)
      closePanelTimer = setTimeout(() => {
        generalSearchPanelOpen.value = false
      }, 140)
    }

    const selectGeneralSearchRecord = (item) => {
      if (isGeneralChatSearchRecord(item)) {
        const username = String(item?.username || item?.contact?.username || '').trim()
        if (username) {
          const resolved = resolveGeneralSearchContact(item) || {}
          const existing = contactByUsername.value.get(normalizeUsername(username))
          const targetContact = existing || {
            id: username,
            username,
            name: String(resolved?.name || item?.keyword || username).trim(),
            avatar: String(resolved?.avatar || '').trim() || null,
            avatarColor: resolved?.isGroup ? '#0e8254' : '#475569',
            lastMessage: '',
            lastMessageTime: '',
            unreadCount: 0,
            isGroup: !!resolved?.isGroup || username.includes('@chatroom'),
            isTop: false
          }
          if (typeof props.state?.selectContact === 'function') {
            void props.state.selectContact(targetContact, { reason: 'general-search-record' })
          } else {
            void navigateTo(`/chat/${encodeURIComponent(username)}`)
          }
          generalSearchPanelOpen.value = false
          return
        }
      }
      const keyword = String(item?.keyword || '').trim()
      if (keyword && props.state?.searchQuery) {
        props.state.searchQuery.value = keyword
      }
      generalSearchPanelOpen.value = false
    }

    watch(
      () => currentAccount(),
      () => {
        sessionFilter.value = 'all'
        focusedSessionId.value = null
        overviewOpen.value = false
        resetSessionWindow()
        generalSearchRequest++
        generalSearchLoading.value = false
        generalSearchError.value = ''
        generalSearchRecords.value = []
        generalSearchBrokenAvatarKeys.value = new Set()
        generalSearchLoadedAccount.value = ''
        if (generalSearchPanelOpen.value) {
          void loadGeneralSearchRecords({ force: true })
        }
      },
      { flush: 'sync' }
    )
    watch(
      [() => isPrivacyActive(), desktopSuspended],
      ([isPrivate, isBlocked]) => {
        if (isPrivate || isBlocked) {
          overviewOpen.value = false
        }
      },
      { immediate: true, flush: 'sync' }
    )
    watch([sessionFilter, () => unref(props.state.searchQuery)], resetSessionWindow)
    watch(sessionIndexes, indexes => {
      if (focusedSessionId.value !== null && !indexes.has(focusedSessionId.value)) {
        focusedSessionId.value = null
        void nextTick(() => {
          if (document.activeElement === document.body) focusSessionAt(firstVisibleSession.value)
        })
      }
    })

    watch(
      () => props.state?.sessionListWidth?.value,
      () => {
        if (!generalSearchPanelOpen.value) return
        void nextTick(() => {
          updateGeneralSearchPanelPosition()
        })
      }
    )

    const onWindowResize = () => {
      glintCachedRect = null
      closeSessionContextMenu()
      if (!generalSearchPanelOpen.value) return
      updateGeneralSearchPanelPosition()
    }

    const onContextDismissClick = () => {
      closeSessionContextMenu()
    }

    const onSearchInputEscape = (event) => {
      if (isImeComposing(event)) return
      if (generalSearchPanelOpen.value) {
        event.preventDefault()
        event.stopPropagation()
        generalSearchPanelOpen.value = false
      }
    }

    const onContextDismissKeydown = (event) => {
      if (event?.key !== 'Escape' || event.defaultPrevented || isImeComposing(event)) return
      if (!sessionContextMenu.value.visible) return
      event.preventDefault()
      event.stopPropagation()
      closeSessionContextMenu()
    }

    const flushGlint = () => {
      glintRafId = 0
      const el = panelRef.value
      const coords = pendingGlintCoords
      pendingGlintCoords = null
      if (!el || !coords) return
      el.style.setProperty('--mx', `${coords.x}px`)
      el.style.setProperty('--my', `${coords.y}px`)
    }

    const onPanelPointerEnter = () => {
      const el = panelRef.value
      glintCachedRect = el ? el.getBoundingClientRect() : null
    }

    const onPanelPointerMove = (event) => {
      const el = panelRef.value
      if (!el) return
      const rect = glintCachedRect || (glintCachedRect = el.getBoundingClientRect())
      pendingGlintCoords = {
        x: Math.round(event.clientX - rect.left),
        y: Math.round(event.clientY - rect.top),
      }
      if (!glintRafId && typeof requestAnimationFrame === 'function') {
        glintRafId = requestAnimationFrame(flushGlint)
      }
    }

    const onPanelPointerLeave = () => {
      if (glintRafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(glintRafId)
        glintRafId = 0
      }
      pendingGlintCoords = null
      glintCachedRect = null
      if (panelRef.value) {
        panelRef.value.style.removeProperty('--mx')
        panelRef.value.style.removeProperty('--my')
      }
    }

    const unbindGlintListener = () => {
      if (glintRafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(glintRafId)
        glintRafId = 0
      }
      pendingGlintCoords = null
      glintCachedRect = null
      if (glintBoundEl) {
        glintBoundEl.removeEventListener('pointerenter', onPanelPointerEnter)
        glintBoundEl.removeEventListener('pointermove', onPanelPointerMove)
        glintBoundEl.removeEventListener('pointerleave', onPanelPointerLeave)
        glintBoundEl.style.removeProperty('--mx')
        glintBoundEl.style.removeProperty('--my')
        glintBoundEl = null
      }
    }

    const syncGlintListener = () => {
      const el = panelRef.value
      if (!isPanelActive.value || !el || isSolidSurface.value || isSoftwareCompositing.value) {
        unbindGlintListener()
        return
      }
      if (glintBoundEl === el) return
      unbindGlintListener()
      el.addEventListener('pointerenter', onPanelPointerEnter, { passive: true })
      el.addEventListener('pointermove', onPanelPointerMove, { passive: true })
      el.addEventListener('pointerleave', onPanelPointerLeave, { passive: true })
      glintBoundEl = el
    }

    const bindSurfaceAttrObserver = () => {
      if (themeStore || surfaceAttrObserver || typeof MutationObserver === 'undefined' || typeof document === 'undefined') return
      const root = document.documentElement
      if (!root) return
      domBaseSurface.value = root.dataset?.baseSurface || 'clear'
      domCompositor.value = root.dataset?.compositor || ''
      surfaceAttrObserver = new MutationObserver(() => {
        domBaseSurface.value = root.dataset?.baseSurface || 'clear'
        domCompositor.value = root.dataset?.compositor || ''
      })
      surfaceAttrObserver.observe(root, { attributes: true, attributeFilter: ['data-base-surface', 'data-compositor'] })
    }

    const disconnectSurfaceAttrObserver = () => {
      surfaceAttrObserver?.disconnect()
      surfaceAttrObserver = null
    }

    watch([isSolidSurface, isSoftwareCompositing], () => {
      syncGlintListener()
    })

    const syncFloatingScrollListener = () => {
      if (typeof window === 'undefined') return
      const needScroll = isPanelActive.value && (generalSearchPanelOpen.value || sessionContextMenu.value.visible)
      if (needScroll && !floatingScrollBound) {
        window.addEventListener('scroll', onWindowResize, { capture: true, passive: true })
        floatingScrollBound = true
      } else if (!needScroll && floatingScrollBound) {
        window.removeEventListener('scroll', onWindowResize, true)
        floatingScrollBound = false
      }
    }

    watch([isPanelActive, generalSearchPanelOpen, () => sessionContextMenu.value.visible], syncFloatingScrollListener)

    const bindPanelPositioning = () => {
      if (typeof window === 'undefined') return
      window.addEventListener('resize', onWindowResize)
      document.addEventListener('click', onContextDismissClick)
      document.addEventListener('keydown', onContextDismissKeydown)
      syncFloatingScrollListener()
    }

    const suspendSearchPanel = () => {
      isPanelActive.value = false
      unbindGlintListener()
      disconnectSurfaceAttrObserver()
      generalSearchRequest++
      generalSearchLoading.value = false
      if (closePanelTimer) clearTimeout(closePanelTimer)
      closePanelTimer = null
      overviewOpen.value = false
      generalSearchPanelOpen.value = false
      closeSessionContextMenu()
      syncFloatingScrollListener()
      if (typeof window !== 'undefined') {
        window.removeEventListener('resize', onWindowResize)
        document.removeEventListener('click', onContextDismissClick)
        document.removeEventListener('keydown', onContextDismissKeydown)
      }
    }
    onMounted(() => {
      isPanelActive.value = true
      bindSurfaceAttrObserver()
      syncGlintListener()
      bindPanelPositioning()
      syncSessionWindow()
      sessionResizeObserver = new ResizeObserver(syncSessionWindow)
      sessionResizeObserver.observe(sessionScrollRef.value)
    })
    onActivated(() => {
      isPanelActive.value = true
      bindSurfaceAttrObserver()
      syncGlintListener()
      bindPanelPositioning()
      syncSessionWindow()
    })
    onDeactivated(suspendSearchPanel)
    onBeforeUnmount(() => {
      suspendSearchPanel()
      sessionResizeObserver?.disconnect()
    })

    return {
      ...props.state,
      panelRef,
      sessionFilters: SESSION_FILTERS,
      sessionFilter,
      sessionListId,
      sessionScrollRef,
      sessionRowStride: SESSION_ROW_STRIDE,
      sessionListHeight,
      sessionContacts,
      renderedSessions,
      focusedSessionId,
      tabbableSessionId,
      syncSessionWindow,
      scheduleSessionWindowSync,
      onSessionRowKeydown,
      onSearchInputEscape,
      sessionMenuRef,
      onSessionMenuKeydown,
      desktopSuspended,
      overviewOpen,
      overviewTriggerRef,
      toggleTodayOverview,
      handleOverviewReview,
      generalSearchPanelOpen,
      generalSearchLoading,
      generalSearchError,
      generalSearchRecords,
      generalSearchPanelStyle,
      searchInputWrapperRef,
      generalSearchActiveSource,
      generalSearchSourceTabs,
      generalSearchSourceCounts,
      filteredGeneralSearchRecords,
      generalSearchBadgeClass,
      generalSearchSubtitle,
      generalSearchSubtitleTitle,
      isGeneralChatSearchRecord,
      generalSearchAvatar,
      generalSearchAvatarFallback,
      generalSearchAvatarAlt,
      generalSearchAvatarColor,
      onGeneralSearchAvatarError,
      formatSessionListTime,
      isContactBlurred,
      isGeneralSearchRecordBlurred,
      loadGeneralSearchRecords,
      submitLookup,
      openGeneralSearchPanel,
      scheduleCloseGeneralSearchPanel,
      selectGeneralSearchRecord,
      sessionContextMenu,
      openSessionContextMenu,
      closeSessionContextMenu,
      handleContextPopout,
      handleContextDetail
    }
  }
})
</script>

<style scoped>
.session-list-panel {
  border-radius: 20px;
  background: var(--list-bg, rgba(249, 253, 251, 0.56));
  border: 1px solid var(--island-border, rgba(255, 255, 255, 0.86));
  overflow: visible;
}

.session-list-panel::after {
  border-radius: inherit;
}

.session-list-search,
.session-list-scroll {
  background: transparent;
}

.session-list-resizer {
  position: absolute;
  top: 16px;
  bottom: 16px;
  right: -9px;
  width: 10px;
  height: auto;
  cursor: col-resize;
  z-index: 30;
}

.session-list-resizer::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 4px;
  width: 2px;
  border-radius: 999px;
  background: transparent;
  transition: background-color 0.16s ease, box-shadow 0.16s ease;
}

.session-list-resizer:hover::after,
.session-list-resizer-active::after {
  background: var(--accent, #0e8254);
  box-shadow: 0 0 8px color-mix(in srgb, var(--accent, #0e8254) 42%, transparent);
}

.session-list-heading {
  color: var(--txt-1, #132921);
}

.session-action-btn {
  border-radius: 999px;
  padding: 4px 9px;
  font-size: 12px;
  line-height: 16px;
  font-weight: 500;
  color: var(--txt-2, #466359);
  cursor: pointer;
}

.session-action-btn:hover:not(:disabled) {
  color: var(--txt-1, #132921);
}

.session-action-btn:disabled {
  opacity: 0.48;
  cursor: default;
}

.session-action-btn:focus-visible {
  outline: 2px solid var(--accent, #0e8254);
  outline-offset: 1px;
}

[data-testid='session-list-header-actions'] :deep(.inbox-trigger) {
  position: relative;
  overflow: hidden;
  border-radius: 999px;
  padding: 4px 9px;
  font-size: 12px;
  line-height: 16px;
  font-weight: 500;
  color: var(--txt-2, #466359);
  background: var(--key-fill, rgba(255, 255, 255, 0.56));
  -webkit-backdrop-filter: blur(var(--key-blur, 9px)) saturate(var(--key-sat, 215%)) brightness(var(--key-bright, 1.06)) contrast(var(--key-contrast, 1.05));
  backdrop-filter: blur(var(--key-blur, 9px)) saturate(var(--key-sat, 215%)) brightness(var(--key-bright, 1.06)) contrast(var(--key-contrast, 1.05));
  border: 1px solid var(--key-border, rgba(255, 255, 255, 0.9));
  box-shadow: var(--key-shadow, 0 6px 16px rgba(14, 114, 82, 0.14));
  transition: transform 0.18s cubic-bezier(0.22, 1, 0.36, 1), color 0.16s ease, box-shadow 0.16s ease;
}

[data-testid='session-list-header-actions'] :deep(.inbox-trigger:hover) {
  color: var(--txt-1, #132921);
  background: var(--key-fill, rgba(255, 255, 255, 0.56));
  transform: translateY(-1px);
}

html[data-compositor='software'] [data-testid='session-list-header-actions'] :deep(.inbox-trigger) {
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
  background-color: var(--key-software-bg, rgba(240, 250, 246, 0.05));
  background-image: var(--key-fill, linear-gradient(160deg, rgba(255, 255, 255, 0.50) 0%, rgba(255, 255, 255, 0.23) 52%, rgba(206, 246, 232, 0.32) 100%));
}

html[data-compositor='software'][data-theme='dark'] [data-testid='session-list-header-actions'] :deep(.inbox-trigger) {
  background-color: var(--key-software-bg, rgba(22, 36, 31, 0.07));
  background-image: var(--key-fill, linear-gradient(160deg, rgba(52, 78, 68, 0.41) 0%, rgba(28, 46, 40, 0.25) 52%, rgba(42, 84, 68, 0.31) 100%));
}

.session-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px;
  margin-top: 8px;
  padding: 3px;
  border-radius: 999px;
}

.session-filter {
  border-radius: 999px;
  padding: 3px 8px;
  font-size: 12px;
  line-height: 16px;
  color: var(--txt-3, #69837a);
  cursor: pointer;
}

.session-filter:not(.session-filter--active) {
  border: 1px solid transparent;
  background: transparent;
  transition: color 0.16s ease, background-color 0.16s ease;
}

.session-filter:hover:not(.session-filter--active) {
  color: var(--txt-1, #132921);
  background: rgba(255, 255, 255, 0.28);
}

html[data-theme='dark'] .session-filter:hover:not(.session-filter--active) {
  background: rgba(255, 255, 255, 0.08);
}

.session-filter--active,
.session-filter[aria-pressed='true'] {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.session-filter:focus-visible {
  outline: 2px solid var(--accent, #0e8254);
  outline-offset: 1px;
}

.contact-search-wrapper {
  min-width: 0;
  height: 36px;
  border-radius: 999px;
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  border: 1px solid var(--rail-well-border, rgba(20, 74, 58, 0.12));
  box-shadow: var(--track-shadow, inset 0 1.5px 4px rgba(16, 62, 50, 0.09));
}

.contact-search-wrapper:focus-within {
  background: var(--bento-bg, rgba(255, 255, 255, 0.68));
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.contact-search-icon {
  color: var(--txt-3, #69837a);
}

.contact-search-input {
  height: 36px;
  font-size: 13px;
  background: transparent;
  color: var(--txt-1, #132921);
}

.contact-search-input::placeholder {
  color: var(--txt-3, #69837a);
}

.contact-search-clear {
  color: var(--txt-3, #69837a);
}

.contact-search-clear:hover {
  color: var(--txt-1, #132921);
}

.lookup-submit {
  padding: 6px 10px 6px 4px;
  color: var(--accent, #0e8254);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.account-select {
  border-radius: 999px;
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  border: 1px solid var(--rail-well-border, rgba(20, 74, 58, 0.12));
  color: var(--txt-1, #132921);
}

.account-select:focus {
  border-color: var(--accent, #0e8254);
  box-shadow: 0 0 0 2px var(--accent-soft, rgba(18, 158, 104, 0.14));
}

.session-skeleton {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
}

.session-list-status {
  color: var(--txt-3, #69837a);
}

.session-list-item {
  height: 64px;
  border-radius: 16px;
}

.session-list-item:not(.session-list-item--selected) {
  border-bottom: 0;
  background: transparent;
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}

.session-list-item:not(.session-list-item--selected):hover {
  background: rgba(255, 255, 255, 0.34);
}

html[data-theme='dark'] .session-list-item:not(.session-list-item--selected):hover {
  background: rgba(255, 255, 255, 0.06);
}

.session-list-item--top:not(.session-list-item--selected) {
  background: color-mix(in srgb, var(--accent, #0e8254) 7%, transparent);
}

.session-list-item--top:not(.session-list-item--selected):hover {
  background: color-mix(in srgb, var(--accent, #0e8254) 12%, transparent);
}

.session-list-item--selected,
.session-list-item--top.session-list-item--selected {
  background: var(--key-fill-accent, linear-gradient(155deg, rgba(255, 255, 255, 0.62) 0%, rgba(212, 248, 234, 0.32) 54%, rgba(142, 232, 198, 0.38) 100%));
}

.session-list-item--selected:hover,
.session-list-item--top.session-list-item--selected:hover {
  background: var(--key-fill-accent, linear-gradient(155deg, rgba(255, 255, 255, 0.62) 0%, rgba(212, 248, 234, 0.32) 54%, rgba(142, 232, 198, 0.38) 100%));
}

html[data-compositor='software'] .session-list-item--selected,
html[data-compositor='software'] .session-list-item--top.session-list-item--selected,
html[data-compositor='software'] .session-list-item--selected:hover,
html[data-compositor='software'] .session-list-item--top.session-list-item--selected:hover {
  background-color: var(--key-software-bg-accent, rgba(212, 246, 231, 0.07));
  background-image: var(--key-fill-accent, linear-gradient(155deg, rgba(255, 255, 255, 0.61) 0%, rgba(212, 248, 234, 0.33) 54%, rgba(142, 232, 198, 0.40) 100%));
}

html[data-compositor='software'][data-theme='dark'] .session-list-item--selected,
html[data-compositor='software'][data-theme='dark'] .session-list-item--top.session-list-item--selected,
html[data-compositor='software'][data-theme='dark'] .session-list-item--selected:hover,
html[data-compositor='software'][data-theme='dark'] .session-list-item--top.session-list-item--selected:hover {
  background-color: var(--key-software-bg-accent, rgba(24, 70, 52, 0.09));
  background-image: var(--key-fill-accent, linear-gradient(155deg, rgba(64, 136, 108, 0.53) 0%, rgba(24, 84, 62, 0.39) 100%));
}

.session-active-bar {
  position: absolute;
  left: 4px;
  top: 14px;
  bottom: 14px;
  width: 3px;
  border-radius: 999px;
  background: var(--accent, #0e8254);
  box-shadow: 0 0 8px color-mix(in srgb, var(--accent, #0e8254) 55%, transparent);
  z-index: 2;
  pointer-events: none;
}

.session-list-avatar {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
}

.session-unread-dot {
  background: var(--danger-color, #fa5151);
  box-shadow: 0 0 0 2px var(--list-bg, rgba(249, 253, 251, 0.8));
}

.session-enterprise-tag {
  color: var(--ai-accent, #b5611a);
}

.session-list-item-name {
  color: var(--txt-1, #132921);
  font-weight: 600;
}

.session-list-item--selected .session-list-item-name {
  font-weight: 700;
}

.session-list-item-time {
  color: var(--txt-3, #69837a);
}

.session-list-item-preview {
  color: var(--txt-3, #69837a);
}

.session-list-item--selected .session-list-item-preview {
  color: var(--txt-2, #466359);
}

.session-list-item:focus-visible {
  outline: 2px solid var(--accent, #0e8254);
  outline-offset: -2px;
}

/* Teleported General Search Panel (z-[140]) */
.general-search-panel {
  border-radius: 18px;
  color: var(--txt-1, #132921);
}

.general-search-header {
  border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}

.general-search-title,
.general-search-keyword {
  color: var(--txt-1, #132921);
}

.general-search-refresh {
  color: var(--accent, #0e8254);
}

.general-search-tabs-bar {
  border-bottom: 1px solid var(--hairline, rgba(22, 70, 56, 0.09));
}

.general-search-tab {
  color: var(--txt-2, #466359);
}

.general-search-tab:hover:not(.general-search-tab--active) {
  color: var(--txt-1, #132921);
  background: rgba(255, 255, 255, 0.28);
}

html[data-theme='dark'] .general-search-tab:hover:not(.general-search-tab--active) {
  background: rgba(255, 255, 255, 0.08);
}

.general-search-tab--active {
  color: var(--accent, #0e8254);
  font-weight: 600;
}

.general-search-count {
  background: var(--track-bg, rgba(202, 228, 220, 0.46));
  color: var(--txt-2, #466359);
}

.general-search-count--active {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
}

.general-search-muted,
.general-search-sub,
.general-search-time {
  color: var(--txt-3, #69837a);
}

.general-search-error {
  color: var(--danger-color, #dc2626);
}

.general-search-row:hover {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
}

/* Teleported Session Context Menu (z-[180]) */
.session-context-menu {
  border-radius: 16px;
  color: var(--txt-1, #132921);
}

.session-context-item {
  color: var(--txt-1, #132921);
}

.session-context-item:hover,
.session-context-item:focus-visible {
  background: var(--accent-soft, rgba(18, 158, 104, 0.14));
  color: var(--accent, #0e8254);
  outline: none;
}
</style>
