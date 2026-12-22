import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, defineComponent, effectScope, h, nextTick, onBeforeUnmount, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatExportDialog from '~/components/chat/ChatExportDialog.vue'
import ChatHistoryToolbar from '~/components/chat/ChatHistoryToolbar.vue'
import ChatOverlays from '~/components/chat/ChatOverlays.vue'
import MessageList from '~/components/chat/MessageList.vue'
import QuickSwitcher from '~/components/chat/QuickSwitcher.vue'
import SavedChatSetsBar from '~/components/chat/SavedChatSetsBar.vue'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'
import TodayOverviewPopover from '~/components/chat/TodayOverviewPopover.vue'
import LibrarySaveDialog from '~/components/library/LibrarySaveDialog.vue'
import SettingsDialog from '~/components/SettingsDialog.vue'
import { useChatExport } from '~/composables/chat/useChatExport'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { createEmptySearchContext, useChatSearch } from '~/composables/chat/useChatSearch'
import { useChatSessions } from '~/composables/chat/useChatSessions'
import FinderPage from '~/pages/finder.vue'
import MiniProgramsPage from '~/pages/mini-programs.vue'
import SnsPage from '~/pages/sns.vue'
import { isAbortError } from '~/utils/abort'
import { isImeComposing } from '~/utils/ime'
import { resetQuoteLayoutTestCache, useQuoteLayout } from '~/utils/quoteLayout'
import { parseSolitaireMessage } from '~/utils/solitaire'

vi.mock('~/lib/server-error-logging', () => ({
  reportServerError: vi.fn(),
  reportServerErrorFromError: vi.fn(),
  reportServerErrorFromResponse: vi.fn(),
}))

describe('Round 3 advanced UX & code-logic optimizations', () => {
  let wrapper = null
  const scopes = []
  let originalClient

  beforeEach(() => {
    originalClient = process.client
    setActivePinia(createPinia())
    localStorage.clear()
    resetQuoteLayoutTestCache()
    vi.stubGlobal('process', { ...process, client: true })
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('reactive', reactive)
    vi.stubGlobal('watch', watch)
    vi.stubGlobal('nextTick', nextTick)
    vi.stubGlobal('onMounted', onMounted)
    vi.stubGlobal('onBeforeUnmount', onBeforeUnmount)
    vi.stubGlobal('onUnmounted', onUnmounted)
    vi.stubGlobal('useHead', vi.fn())
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    for (const scope of scopes.splice(0)) scope.stop()
    process.client = originalClient
    localStorage.clear()
    resetQuoteLayoutTestCache()
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
    document.body.style.overflow = ''
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('UX-02: isImeComposing detects composition flags and guards ChatHistoryToolbar & SavedChatSetsBar', async () => {
    expect(isImeComposing({ isComposing: true })).toBe(true)
    expect(isImeComposing({ keyCode: 229 })).toBe(true)
    expect(isImeComposing({ which: 229 })).toBe(true)
    expect(isImeComposing({ target: { composing: true } })).toBe(true)
    expect(isImeComposing({ isComposing: false, keyCode: 13 })).toBe(false)

    // 1. ChatHistoryToolbar ignores Enter/Escape during IME composition
    wrapper = mount(ChatHistoryToolbar, {
      props: { keyword: '拼音', totalCount: 5, hasFilter: true, matchedCount: 2, activeMatchIndex: 0 },
    })
    const toolbarInput = wrapper.get('[data-testid="forward-search-input"]')
    const composingEnter = new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, cancelable: true })
    toolbarInput.element.dispatchEvent(composingEnter)
    expect(composingEnter.defaultPrevented).toBe(false)
    expect(wrapper.emitted('next-match')).toBeUndefined()

    const composingEsc = new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, cancelable: true })
    toolbarInput.element.dispatchEvent(composingEsc)
    expect(wrapper.emitted('update:keyword')).toBeUndefined()

    const normalEnter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true })
    toolbarInput.element.dispatchEvent(normalEnter)
    expect(normalEnter.defaultPrevented).toBe(true)
    expect(wrapper.emitted('next-match')).toHaveLength(1)
    wrapper.unmount()

    // 2. SavedChatSetsBar ignores IME Enter while creating a chat set
    const aiRequest = vi.fn(async (path, opts) => {
      if (opts?.method === 'POST') return { id: 's1', name: '工作组', usernames: ['u1'], revision: 1 }
      return []
    })
    vi.stubGlobal('useAiApi', () => ({ request: aiRequest }))
    wrapper = mount(SavedChatSetsBar, {
      props: {
        account: 'acc',
        candidates: [{ username: 'u1', name: '张三', isGroup: false, supported: true }],
        selected: ['u1'],
      },
    })
    await flushPromises()
    await wrapper.get('[aria-label="保存当前选择为会话组合"]').trigger('click')
    const nameInput = wrapper.get('[aria-label="新会话组合名称"]')
    await nameInput.setValue('gongzuo')
    const imeKey = new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, cancelable: true })
    nameInput.element.dispatchEvent(imeKey)
    await flushPromises()
    expect(imeKey.defaultPrevented).toBe(false)
    expect(aiRequest.mock.calls.filter(([, o]) => o?.method === 'POST')).toHaveLength(0)
    expect(wrapper.find('[data-testid="chat-set-create-panel"]').exists()).toBe(true)
  })

  it('UX-03: SettingsDialog (including hotkey recording) and ChatExportDialog handle Escape on document without leaking to window', async () => {
    const windowEscSpy = vi.fn()
    window.addEventListener('keydown', windowEscSpy)
    try {
      for (const [name, value] of Object.entries({
        useApi: () => ({
          listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
          getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
          getSavedKeys: vi.fn(async () => ({ keys: {} })),
        }),
        useApiBase: () => '/api',
        $fetch: vi.fn(async () => ({})),
      })) {
        vi.stubGlobal(name, value)
      }

      // 1. SettingsDialog stops Escape propagation so page-level window handler never sees it
      const origUserAgent = navigator.userAgent
      Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 Electron/45.0', configurable: true })
      vi.stubGlobal('wechatDesktop', {
        getGlobalHotkey: vi.fn(async () => ({ ok: true, accelerator: '' })),
        getSilentStart: vi.fn(async () => ({ ok: true, enabled: false })),
        getBackendPort: vi.fn(async () => ({ ok: true, port: 10392 })),
      })
      try {
        wrapper = shallowMount(SettingsDialog, {
          props: { open: true, focusTarget: '' },
          attachTo: document.body,
          global: {
            stubs: {
              ErrorNotice: true, AiSettings: true, LocalAccelerationSettings: true,
              StorageSettings: true, ApplicationBackupSettings: true,
              NotificationSettings: true, DiagnosticsPanel: true, McpClientScopes: true,
            },
          },
        })
        await flushPromises()

        // Verify SettingsDialog root matches chat page blocking-modal selector (.settings-dialog)
        expect(document.querySelector('.settings-dialog')).not.toBeNull()

        // IME Escape does NOT close SettingsDialog
        document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true, cancelable: true }))
        expect(wrapper.emitted('close')).toBeUndefined()

        // Escape while recording global hotkey cancels recording ONLY, without closing SettingsDialog
        const recordBtn = wrapper.get('[data-testid="desktop-hotkey-record-btn"]')
        await recordBtn.trigger('click')
        await nextTick()
        expect(recordBtn.text()).toContain('请按下组合键')
        windowEscSpy.mockClear()
        const cancelRecEsc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
        document.body.dispatchEvent(cancelRecEsc)
        await nextTick()
        expect(wrapper.emitted('close')).toBeUndefined()
        expect(recordBtn.text()).not.toContain('请按下组合键')
        expect(windowEscSpy).not.toHaveBeenCalled()

        // Normal Escape closes SettingsDialog and stops propagation to window
        windowEscSpy.mockClear()
        const escEvent = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
        document.body.dispatchEvent(escEvent)
        expect(wrapper.emitted('close')).toHaveLength(1)
        expect(escEvent.defaultPrevented).toBe(true)
        expect(windowEscSpy).not.toHaveBeenCalled()
        wrapper.unmount()
      } finally {
        Object.defineProperty(navigator, 'userAgent', { value: origUserAgent, configurable: true })
      }

      // 2. ChatExportDialog closes on document Escape even without focus inside dialog and stops propagation
      const exportApi = {
        getChatExportTargets: vi.fn(async () => ({ targets: [] })),
        listContactLabels: vi.fn(async () => ({ status: 'success', account: 'acc', labels: [] })),
      }
      const scope = effectScope()
      scopes.push(scope)
      const exportState = scope.run(() =>
        useChatExport({
          api: exportApi,
          apiBase: ref('/api'),
          contacts: ref([]),
          selectedAccount: ref('acc'),
          selectedContact: ref(null),
          privacyMode: ref(false),
        })
      )
      exportState.openExportModal()
      await flushPromises()
      expect(exportState.exportModalOpen.value).toBe(true)

      wrapper = shallowMount(ChatExportDialog, {
        props: { state: { ...exportState, privacyMode: ref(false), selectedContact: ref(null) } },
        attachTo: document.body,
        global: { stubs: { ErrorNotice: true, ChatExportMissing: true, SavedChatSetsBar: true } },
      })
      await nextTick()
      windowEscSpy.mockClear()
      const exportEsc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
      document.body.dispatchEvent(exportEsc)
      expect(exportState.exportModalOpen.value).toBe(false)
      expect(exportEsc.defaultPrevented).toBe(true)
      expect(windowEscSpy).not.toHaveBeenCalled()
    } finally {
      window.removeEventListener('keydown', windowEscSpy)
    }
  })

  it('UX-04: MessageList load-more button is clickable, short-list scroll does not deadlock autoLoadReady, and search index polling does not overlap', async () => {
    const loadMoreMessages = vi.fn()
    class MockRO { observe() {} unobserve() {} disconnect() {} }
    vi.stubGlobal('ResizeObserver', MockRO)
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('useSettingsDialog', () => ({ openSettings: vi.fn() }))
    vi.stubGlobal('useAiApi', () => ({ request: vi.fn(async () => ({})) }))

    wrapper = mount(MessageList, {
      props: {
        state: {
          selectedAccount: ref('acc'),
          selectedContact: ref({ username: 'friend' }),
          hasMoreMessages: ref(true),
          isLoadingMessages: ref(false),
          messagesError: ref(''),
          renderMessages: ref([]),
          messageContainerRef: ref(null),
          messageWindow: ref(null),
          positioningMessage: ref(null),
          searchContext: ref({ active: false }),
          onMessageScroll: vi.fn(),
          loadMoreMessages,
        },
      },
      global: { stubs: { ErrorNotice: true, MessageItem: true } },
    })

    const btn = wrapper.get('button.message-list-load-more')
    await btn.trigger('click')
    expect(loadMoreMessages).toHaveBeenCalledTimes(1)
    wrapper.unmount()

    // Short list (scrollHeight <= clientHeight + 300) resets autoLoadReady so repeated top scrolls work
    const account = ref('acc')
    const contact = ref({ username: 'friend' })
    const searchContext = ref(createEmptySearchContext())
    const loadMoreSpy = vi.fn(async () => {})
    const container = document.createElement('div')
    Object.defineProperties(container, {
      scrollHeight: { configurable: true, get: () => 500 },
      clientHeight: { configurable: true, get: () => 400 },
      scrollTop: { configurable: true, get: () => 0 },
    })

    // Also verify non-overlapping search index polling when status request is slow
    vi.useFakeTimers()
    let resolvePoll = null
    const getChatSearchIndexStatus = vi.fn(() => new Promise((resolve) => {
      resolvePoll = () => resolve({ exists: true, ready: false, inProgress: true })
    }))
    const buildChatSearchIndex = vi.fn(async () => ({
      index: { exists: true, ready: false, inProgress: true },
    }))
    let searchState
    wrapper = mount(defineComponent({
      setup() {
        searchState = useChatSearch({
          api: { getChatSearchIndexStatus, buildChatSearchIndex },
          contacts: ref([]),
          selectedAccount: account,
          selectedContact: contact,
          privacyMode: ref(false),
          allMessages: ref({ friend: [] }),
          messagesMeta: ref({}),
          messages: ref([]),
          messageContainerRef: ref(container),
          messageWindow: ref(null),
          positioningMessage: ref(null),
          messagePageSize: 50,
          hasMoreMessages: ref(true),
          isLoadingMessages: ref(false),
          normalizeMessage: (m) => m,
          updateJumpToBottomState: vi.fn(),
          scrollToMessageId: vi.fn(),
          flashMessage: vi.fn(),
          highlightMessageId: ref(''),
          searchContext,
          selectContact: vi.fn(),
          loadMoreMessages: loadMoreSpy,
          refreshSelectedMessages: vi.fn(),
        })
        return () => h('div')
      },
    }))

    await searchState.onMessageScroll()
    await searchState.onMessageScroll()
    expect(loadMoreSpy).toHaveBeenCalledTimes(2)

    // Start polling via public build action; advancing timers multiple intervals while request is in-flight must NOT overlap
    searchState.messageSearchOpen.value = true
    await searchState.onMessageSearchIndexAction()
    await vi.advanceTimersByTimeAsync(1600)
    expect(getChatSearchIndexStatus).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5000)
    expect(getChatSearchIndexStatus).toHaveBeenCalledTimes(1)
    resolvePoll?.()
    await flushPromises()
    searchState.closeMessageSearch()
  })

  it('UX-05: ChatOverlays image preview responds to ArrowLeft/ArrowRight/zoom/rotate keyboard shortcuts and ignores inputs', async () => {
    vi.stubGlobal('useApiBase', () => '/api')
    const showPrevPreviewImage = vi.fn()
    const showNextPreviewImage = vi.fn()
    const previewImageUrl = ref('blob:preview-1')

    wrapper = shallowMount(ChatOverlays, {
      props: {
        state: {
          selectedAccount: ref('acc'),
          selectedContact: ref({ username: 'friend' }),
          privacyMode: ref(false),
          contextMenu: ref({ visible: false }),
          previewImageUrl,
          previewImageLoading: ref(false),
          previewImageError: ref(''),
          previewImageItems: ref([{ id: '1', url: 'blob:1' }, { id: '2', url: 'blob:2' }]),
          previewImageIndex: ref(0),
          previewImageCounterText: ref('1 / 2'),
          canSwitchPreviewImage: ref(true),
          previewImageCanSaveLibrary: ref(false),
          previewImageSaveLibraryBusy: ref(false),
          previewImageMessageId: ref(''),
          showPrevPreviewImage,
          showNextPreviewImage,
          closeImagePreview: vi.fn(),
          previewVideoUrl: ref(''),
          messageSearchOpen: ref(false),
          timeSidebarOpen: ref(false),
          chatHistoryModalVisible: ref(false),
          floatingWindows: ref([]),
          exportModalOpen: ref(false),
          groupAnnouncementOpen: ref(false),
          librarySaveDialogOpen: ref(false),
          verifyFileDialogOpen: ref(false),
          matterSaveDialogOpen: ref(false),
          messageInfoDialogOpen: ref(false),
          closeContextMenu: vi.fn(),
        },
      },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, SavedSearches: true, LibrarySaveDialog: true, VerifyFileDialog: true, MatterSaveDialog: true, MessageInfoDialog: true, ChatHistoryToolbar: true, ChatExportDialog: true, ChatHistoryFloatingWindows: true } },
    })
    await nextTick()

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', cancelable: true }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', cancelable: true }))
    expect(showNextPreviewImage).toHaveBeenCalledTimes(1)
    expect(showPrevPreviewImage).toHaveBeenCalledTimes(1)

    const scaleBefore = wrapper.vm.previewImageScale
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '+', cancelable: true }))
    expect(wrapper.vm.previewImageScale).toBeGreaterThan(scaleBefore)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '0', cancelable: true }))
    expect(wrapper.vm.previewImageScale).toBe(1)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', cancelable: true }))
    expect(wrapper.vm.previewImageRotation).toBe(90)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'R', shiftKey: true, cancelable: true }))
    expect(wrapper.vm.previewImageRotation).toBe(0)

    // Typing inside an input element must not trigger lightbox hotkeys
    const input = document.createElement('input')
    document.body.appendChild(input)
    try {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }))
      expect(showNextPreviewImage).toHaveBeenCalledTimes(1)
    } finally {
      input.remove()
    }
  })

  it('UX-05 & UX-07 (SNS): multi-media lightbox supports prev/next + keyboard navigation, resets body overflow on unmount, and export polling surfaces error after 3 consecutive failures', async () => {
    vi.useFakeTimers()
    const getSnsExport = vi.fn(async () => {
      throw new Error('后端暂不可用')
    })
    const snsApi = {
      listSnsUsers: vi.fn(async () => ({ items: [{ username: 'friend', displayName: '测试好友', postCount: 1 }] })),
      listSnsTimeline: vi.fn(async () => ({
        timeline: [{
          id: 'post-1',
          username: 'friend',
          type: 1,
          contentDesc: '双图动态',
          createTime: 1700000000,
          likes: [],
          comments: [],
          media: [
            { id: 'm1', type: 2, url: 'https://example.com/1.jpg', thumb: 'https://example.com/1t.jpg' },
            { id: 'm2', type: 2, url: 'https://example.com/2.jpg', thumb: 'https://example.com/2t.jpg' },
          ],
        }],
        limit: 20,
        hasMore: false,
        snapshotGeneration: 'legacy',
        snapshotVersion: 'v1',
      })),
      getSnsSnapshotStatus: vi.fn(async () => ({ status: 'ok', available: true, version: 'v1' })),
      getSnapshotRefreshStatus: vi.fn(async ({ account }) => ({
        account, active_account: null, enabled: true, running: false, phase: 'waiting',
        interval_seconds: 30, probe_interval_seconds: 0.5, revision: 0, generation: null,
        archive_generation: null, error: null, refresh_available: true, unavailable_reason: '',
      })),
      subscribeSnapshotRefresh: vi.fn(() => ({ close: vi.fn() })),
      startSnapshotRefresh: vi.fn(async () => ({})),
      getSnsRetentionStatus: vi.fn(async () => ({ enabled: false, retainedCount: 0, disappearedCount: 0 })),
      createSnsExport: vi.fn(async () => ({ job: { exportId: 'exp-fail', status: 'running' } })),
      getSnsExport,
    }
    vi.stubGlobal('useState', () => ref(null))
    vi.stubGlobal('useApi', () => snsApi)
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(async (url) => {
      if (String(url).includes('/chat/accounts')) return { accounts: ['acc'], default_account: 'acc' }
      return { wxid: 'acc', nickname: '自己' }
    }))
    // Disable EventSource to exercise HTTP polling fallback path directly
    vi.stubGlobal('EventSource', undefined)

    wrapper = mount(SnsPage, {
      attachTo: document.body,
      global: {
        directives: { 'chat-lazy-src': {} },
        stubs: {
          LivePhotoIcon: true,
          ErrorNotice: { props: ['message'], template: '<div data-testid="error-notice" role="alert">{{ message }}</div>' },
        },
      },
    })
    await flushPromises()

    // Open image preview by clicking the first post media tile
    const mediaTiles = wrapper.findAll('.sns-media-tile')
    expect(mediaTiles.length).toBeGreaterThanOrEqual(2)
    await mediaTiles[0].trigger('click')
    await nextTick()

    expect(document.body.style.overflow).toBe('hidden')
    expect(wrapper.get('[data-testid="sns-preview-counter"]').text().trim()).toBe('1 / 2')

    // Click next button and verify switch to 2 / 2
    await wrapper.get('[data-testid="sns-preview-next"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="sns-preview-counter"]').text().trim()).toBe('2 / 2')

    // Keyboard ArrowLeft returns to 1 / 2
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', cancelable: true }))
    await nextTick()
    expect(wrapper.get('[data-testid="sns-preview-counter"]').text().trim()).toBe('1 / 2')

    // Unmounting while preview is open MUST restore document.body.style.overflow
    wrapper.unmount()
    wrapper = null
    expect(document.body.style.overflow).toBe('')

    // Re-mount and test HTTP export polling stops & surfaces error after 3 consecutive failures
    wrapper = mount(SnsPage, {
      attachTo: document.body,
      global: {
        directives: { 'chat-lazy-src': {} },
        stubs: {
          LivePhotoIcon: true,
          ErrorNotice: { props: ['message'], template: '<div data-testid="error-notice" role="alert">{{ message }}</div>' },
        },
      },
    })
    await flushPromises()

    // Select a contact so export modal pre-selects it, open export modal, and start export
    const friendRow = wrapper.findAll('.sns-user-row').find((el) => el.text().includes('测试好友'))
    expect(friendRow).toBeTruthy()
    await friendRow.trigger('click')
    await flushPromises()

    const openExportBtn = wrapper.findAll('button').find((b) => b.text().includes('导出朋友圈'))
    expect(openExportBtn).toBeTruthy()
    await openExportBtn.trigger('click')
    await nextTick()
    const startBtn = wrapper.findAll('button').find((b) => b.text().includes('开始导出'))
    expect(startBtn).toBeTruthy()
    await startBtn.trigger('click')
    await flushPromises()

    await vi.advanceTimersByTimeAsync(1200)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1200)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(1200)
    await flushPromises()
    expect(getSnsExport).toHaveBeenCalledTimes(3)
    expect(wrapper.text()).toContain('后端暂不可用')

    // Advancing further must NOT trigger a 4th poll after stopping
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(getSnsExport).toHaveBeenCalledTimes(3)
  })

  it('UX-06 & CODE-05: useChatMessages evicts LRU conversations past 16, memoizes large-image prefs, solitaire uses fast path, quoteLayout shares refs, and resize cleans up on blur/pointercancel/unmount', async () => {
    // 1. LRU eviction + localStorage memoization in useChatMessages
    const account = ref('acc')
    const contact = ref({ username: 'u0' })
    const searchContext = ref(createEmptySearchContext())
    const api = {
      listChatMessages: vi.fn(async ({ username }) => ({
        snapshotGeneration: 'g1',
        total: 1,
        hasMore: false,
        messages: [{ id: `${username}:1`, localId: 1, type: 1, renderType: 'text', content: 'hi', createTime: 1000 }],
      })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
    }
    let state
    wrapper = mount(defineComponent({
      setup() {
        state = useChatMessages({
          api, apiBase: '/api', selectedAccount: account, selectedContact: contact,
          privacyMode: ref(false), searchContext,
        })
        return () => h('div')
      },
    }))

    const parseSpy = vi.spyOn(JSON, 'parse')
    for (let i = 0; i < 20; i += 1) {
      contact.value = { username: `u${i}` }
      await state.loadMessages({ username: `u${i}`, reset: true })
    }
    const cachedKeys = Object.keys(state.allMessages.value)
    expect(cachedKeys.length).toBeLessThanOrEqual(16)
    expect(cachedKeys).toContain('u19')
    expect(cachedKeys).not.toContain('u0')
    // Empty localStorage across 20 contacts must do ZERO large-image preference JSON.parse calls
    expect(parseSpy).toHaveBeenCalledTimes(0)

    // Non-empty stored preference parses ONCE across repeated loads on same contact
    localStorage.setItem('wechatda:large_image_preferences:acc:u19', JSON.stringify({ 'id:u19:1': 1700000000 }))
    await state.loadMessages({ username: 'u19', reset: true })
    await state.loadMessages({ username: 'u19', reset: true })
    expect(parseSpy).toHaveBeenCalledTimes(1)
    parseSpy.mockRestore()
    wrapper.unmount()

    // 2. Solitaire fast path preserves exact normalization & totalLines without regex/split on normal messages
    const fast = parseSolitaireMessage('普通聊天消息\r\n第二行')
    expect(fast.isSolitaire).toBe(false)
    expect(fast.shouldFold).toBe(false)
    expect(fast.totalLines).toBe(2)
    expect(fast.previewText).toBe('普通聊天消息\n第二行')
    expect(fast.fullText).toBe('普通聊天消息\n第二行')
    expect(parseSolitaireMessage('   \r\n  ').totalLines).toBe(0)
    expect(parseSolitaireMessage('\n\n第一行\n\n第三行\n\n').totalLines).toBe(3)

    const realSolitaire = parseSolitaireMessage('#接龙\n周末聚餐\n\n1. 张三\n2. 李四')
    expect(realSolitaire.isSolitaire).toBe(true)
    expect(realSolitaire.itemCount).toBe(2)

    // 3. useQuoteLayout reuses shared computed references & API object
    const firstQL = useQuoteLayout()
    const secondQL = useQuoteLayout()
    expect(firstQL.quoteLayout).toBe(secondQL.quoteLayout)
    expect(firstQL).toBe(secondQL)

    // 4. useChatSessions cleans up resize cursor & listeners on window blur, pointercancel, and unmount
    let sessions
    wrapper = mount(defineComponent({
      setup() {
        sessions = useChatSessions({ chatAccounts: { accounts: [] }, selectedAccount: ref('acc'), api: {} })
        return () => h('div')
      },
    }))
    sessions.onSessionListResizerPointerDown({ clientX: 300, preventDefault: vi.fn() })
    expect(sessions.sessionListResizing.value).toBe(true)
    expect(document.body.style.cursor).toBe('col-resize')
    window.dispatchEvent(new Event('blur'))
    expect(sessions.sessionListResizing.value).toBe(false)
    expect(document.body.style.cursor).toBe('')

    sessions.onSessionListResizerPointerDown({ clientX: 300, preventDefault: vi.fn() })
    window.dispatchEvent(new Event('pointercancel'))
    expect(sessions.sessionListResizing.value).toBe(false)
    expect(document.body.style.cursor).toBe('')

    sessions.onSessionListResizerPointerDown({ clientX: 300, preventDefault: vi.fn() })
    expect(sessions.sessionListResizing.value).toBe(true)
    wrapper.unmount()
    wrapper = null
    expect(document.body.style.cursor).toBe('')
    expect(document.body.style.userSelect).toBe('')
  })

  it('UX-07: finder.vue and mini-programs.vue fetch once on mount, abort & clear DOM data on app lock suspension, and reload on unlock', async () => {
    let lockListener = null
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: ['acc'], default_account: 'acc' })))
    vi.stubGlobal('wechatDesktop', {
      onAppLockChanged: (cb) => { lockListener = cb; return () => {} },
      onBackendChanging: () => () => {},
    })

    const listFinderRecords = vi.fn(async () => ({
      items: [{ finderLiveId: 'l1', finderUsername: '主播甲', liveStatus: 1, description: '直播中介绍' }],
      total: 1, openableTotal: 1, hasMore: false,
    }))
    const listMiniPrograms = vi.fn(async () => ({
      items: [{ userName: 'gh_1', titles: ['小程序A'], summary: {} }],
      total: 1, hasMore: false,
    }))
    vi.stubGlobal('useApi', () => ({ listFinderRecords, listMiniPrograms }))

    const recordExportStub = { props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'], template: '<div />' }
    wrapper = shallowMount(FinderPage, { global: { stubs: { ErrorNotice: true, RecordExportDialog: recordExportStub } } })
    await flushPromises()
    expect(listFinderRecords).toHaveBeenCalledTimes(1)
    expect(listFinderRecords.mock.calls[0][0].signal).toBeInstanceOf(AbortSignal)
    expect(wrapper.findAll('.finder-entry')).toHaveLength(1)
    expect(wrapper.text()).toContain('直播中介绍')

    // Locking app immediately clears rendered DOM items
    lockListener?.(true)
    await nextTick()
    expect(wrapper.findAll('.finder-entry')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('直播中介绍')

    // Unlocking reloads cleanly
    lockListener?.(false)
    await flushPromises()
    expect(listFinderRecords).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('.finder-entry')).toHaveLength(1)
    wrapper.unmount()

    lockListener = null
    wrapper = shallowMount(MiniProgramsPage, { global: { stubs: { ErrorNotice: true, RecordExportDialog: recordExportStub } } })
    await flushPromises()
    expect(listMiniPrograms).toHaveBeenCalledTimes(1)
    expect(listMiniPrograms.mock.calls[0][0].signal).toBeInstanceOf(AbortSignal)
    expect(wrapper.findAll('.mini-entry')).toHaveLength(1)
    expect(wrapper.text()).toContain('小程序A')

    lockListener?.(true)
    await nextTick()
    expect(wrapper.findAll('.mini-entry')).toHaveLength(0)
    expect(wrapper.text()).not.toContain('小程序A')

    lockListener?.(false)
    await flushPromises()
    expect(listMiniPrograms).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('.mini-entry')).toHaveLength(1)
  })

  it('CODE-03: shared isAbortError handles AbortController, DOMException, nested cause, and standard message', () => {
    const controller = new AbortController()
    expect(isAbortError(new Error('network'), controller)).toBe(false)
    controller.abort()
    expect(isAbortError(new Error('network'), controller)).toBe(true)
    expect(isAbortError(Object.assign(new Error('x'), { name: 'AbortError' }))).toBe(true)
    expect(isAbortError({ cause: { name: 'AbortError' } })).toBe(true)
    expect(isAbortError({ message: 'This operation was aborted' })).toBe(true)
    expect(isAbortError(null)).toBe(false)
  })

  it('UX-03 & UX-05 review fixes: nested modals yield Escape cleanly, unfocused dialogs still close on Escape, and lightbox hotkeys block behind modals & on video focus', async () => {
    for (const [name, value] of Object.entries({
      useApi: () => ({
        listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
        getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
        getSavedKeys: vi.fn(async () => ({ keys: {} })),
      }),
      useApiBase: () => '/api',
      $fetch: vi.fn(async () => ({})),
    })) {
      vi.stubGlobal(name, value)
    }

    // 1. SettingsDialog yields Escape when a nested sub-modal (.ais-dialog-overlay / .lss-overlay / dialog[open]) is open above it
    wrapper = shallowMount(SettingsDialog, {
      props: { open: true, focusTarget: '' },
      attachTo: document.body,
      global: {
        stubs: {
          ErrorNotice: true, AiSettings: true, LocalAccelerationSettings: true,
          StorageSettings: true, ApplicationBackupSettings: true,
          NotificationSettings: true, DiagnosticsPanel: true, McpClientScopes: true,
        },
      },
    })
    await flushPromises()
    const subOverlay = document.createElement('div')
    subOverlay.className = 'ais-dialog-overlay'
    document.body.appendChild(subOverlay)
    try {
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(wrapper.emitted('close')).toBeUndefined()
    } finally {
      subOverlay.remove()
    }
    wrapper.unmount()

    // 2. QuickSwitcher closes on document Escape even when focus leaves input, and ignores IME Escape
    wrapper = mount(QuickSwitcher, {
      props: { open: true, contacts: [{ username: 'u1', name: 'Alice' }], selectedUsername: '', account: 'acc' },
      attachTo: document.body,
    })
    await nextTick()
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true, cancelable: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()

    // 3. LibrarySaveDialog ignores IME Escape inside form AND closes on document Escape when unfocused
    vi.stubGlobal('useLibraryApi', () => ({ listFolders: vi.fn(async () => []) }))
    wrapper = mount(LibrarySaveDialog, {
      props: { open: true, account: 'acc', item: { kind: 'message', title: '测试' } },
      attachTo: document.body,
    })
    await flushPromises()
    const form = wrapper.get('form')
    form.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true, cancelable: true }))
    expect(wrapper.emitted('close')).toBeUndefined()
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()

    // 4. TodayOverviewPopover consumes Escape (defaultPrevented=true) so parent chat listener does not double-close
    vi.stubGlobal('useAiApi', () => ({ request: vi.fn(async () => ({ items: [] })) }))
    vi.stubGlobal('useMattersApi', () => ({ list: vi.fn(async () => ({ items: [] })) }))
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
    vi.stubGlobal('useApi', () => ({
      reviewChatMessages: vi.fn(async () => ({ status: 'success', account: 'acc', view: 'direct', days: 1, items: [] })),
      listScheduledSends: vi.fn(async () => ({ items: [] })),
    }))
    wrapper = shallowMount(TodayOverviewPopover, {
      props: { account: 'acc', privacyMode: false, suspended: false },
      attachTo: document.body,
    })
    await flushPromises()
    const overviewEsc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    document.body.dispatchEvent(overviewEsc)
    expect(overviewEsc.defaultPrevented).toBe(true)
    expect(wrapper.emitted('close')).toHaveLength(1)
    wrapper.unmount()

    // 5. SessionListPanel search dropdown Escape ignores IME and prevents parent double-close
    class MockRO { observe() {} unobserve() {} disconnect() {} }
    vi.stubGlobal('ResizeObserver', MockRO)
    vi.stubGlobal('useId', () => 'test-id')
    vi.stubGlobal('useRoute', () => ({ path: '/chat', query: {} }))
    vi.stubGlobal('useDesktopSuspended', () => ref(false))
    vi.stubGlobal('onActivated', () => {})
    vi.stubGlobal('onDeactivated', () => {})
    const sessionPanel = shallowMount(SessionListPanel, {
      props: {
        state: {
          contacts: ref([{ id: 'u1', username: 'u1', name: 'Alice', unreadCount: 0 }]),
          filteredContacts: ref([{ id: 'u1', username: 'u1', name: 'Alice', unreadCount: 0 }]),
          sessionListWidth: ref(280),
          sessionListResizing: ref(false),
          selectedAccount: ref('acc'),
          selectedContact: ref(null),
          searchQuery: ref(''),
          privacyMode: ref(false),
          canOpenSessionPopout: ref(true),
          canOpenSessionDetailForContact: () => true,
          isLoadingContacts: ref(false),
          contactsError: ref(''),
          showSearchAccountSwitcher: ref(false),
          availableAccounts: ref(['acc']),
          parseTextWithEmoji: (text) => [{ type: 'text', content: String(text || '') }],
          getAvatarColor: () => '#666',
        },
      },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, TodayOverviewPopover: true } },
    })
    await nextTick()
    const searchInput = sessionPanel.get('input.contact-search-input')
    await searchInput.trigger('focus')
    await nextTick()
    expect(sessionPanel.vm.generalSearchPanelOpen).toBe(true)
    const imeEsc = new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true, cancelable: true })
    searchInput.element.dispatchEvent(imeEsc)
    expect(sessionPanel.vm.generalSearchPanelOpen).toBe(true)
    const realSearchEsc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    searchInput.element.dispatchEvent(realSearchEsc)
    expect(realSearchEsc.defaultPrevented).toBe(true)
    expect(sessionPanel.vm.generalSearchPanelOpen).toBe(false)

    // Session right-click context menu Escape consumes defaultPrevented so ChatPage does not also close its sidebar
    const sessionRow = sessionPanel.get('[data-session-index="0"]')
    await sessionRow.trigger('contextmenu', { clientX: 40, clientY: 60 })
    await nextTick()
    expect(sessionPanel.vm.sessionContextMenu.visible).toBe(true)
    const ctxEsc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    document.body.dispatchEvent(ctxEsc)
    expect(ctxEsc.defaultPrevented).toBe(true)
    expect(sessionPanel.vm.sessionContextMenu.visible).toBe(false)
    sessionPanel.unmount()

    // 6. ChatOverlays image preview hotkeys are suppressed while a top modal or <video> is active
    const showNextPreviewImage = vi.fn()
    const librarySaveDialogOpen = ref(false)
    wrapper = shallowMount(ChatOverlays, {
      props: {
        state: {
          selectedAccount: ref('acc'),
          selectedContact: ref({ username: 'friend' }),
          privacyMode: ref(false),
          contextMenu: ref({ visible: false }),
          previewImageUrl: ref('blob:preview-1'),
          previewImageLoading: ref(false),
          previewImageError: ref(''),
          previewImageItems: ref([{ id: '1', url: 'blob:1' }, { id: '2', url: 'blob:2' }]),
          previewImageIndex: ref(0),
          previewImageCounterText: ref('1 / 2'),
          canSwitchPreviewImage: ref(true),
          previewImageCanSaveLibrary: ref(true),
          previewImageSaveLibraryBusy: ref(false),
          previewImageMessageId: ref('m1'),
          showPrevPreviewImage: vi.fn(),
          showNextPreviewImage,
          closeImagePreview: vi.fn(),
          previewVideoUrl: ref(''),
          messageSearchOpen: ref(false),
          timeSidebarOpen: ref(false),
          chatHistoryModalVisible: ref(false),
          floatingWindows: ref([]),
          exportModalOpen: ref(false),
          groupAnnouncementOpen: ref(false),
          librarySaveDialogOpen,
          verifyFileDialogOpen: ref(false),
          matterSaveDialogOpen: ref(false),
          messageInfoDialogOpen: ref(false),
          closeContextMenu: vi.fn(),
        },
      },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, SavedSearches: true, LibrarySaveDialog: true, VerifyFileDialog: true, MatterSaveDialog: true, MessageInfoDialog: true, ChatHistoryToolbar: true, ChatExportDialog: true, ChatHistoryFloatingWindows: true } },
    })
    await nextTick()
    librarySaveDialogOpen.value = true
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', cancelable: true }))
    expect(showNextPreviewImage).toHaveBeenCalledTimes(0)

    librarySaveDialogOpen.value = false
    const modalEl = document.createElement('div')
    modalEl.className = 'settings-dialog'
    document.body.appendChild(modalEl)
    try {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', cancelable: true }))
      expect(showNextPreviewImage).toHaveBeenCalledTimes(0)
    } finally {
      modalEl.remove()
    }

    const videoEl = document.createElement('video')
    document.body.appendChild(videoEl)
    try {
      videoEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }))
      expect(showNextPreviewImage).toHaveBeenCalledTimes(0)
    } finally {
      videoEl.remove()
    }
  })

  it('UX-06 & UX-07 review fixes: useChatMessages enforces true LRU on revisit + external writes, search index polling mutex prevents re-entry while in-flight, and finder/mini-programs abort post-unmount loads', async () => {
    // 1. True LRU on revisit & external allMessages writes
    const account = ref('acc')
    const contact = ref({ username: 'u0' })
    const searchContext = ref(createEmptySearchContext())
    const api = {
      listChatMessages: vi.fn(async ({ username }) => ({
        snapshotGeneration: 'g1',
        total: 1,
        hasMore: false,
        messages: [{ id: `${username}:1`, localId: 1, type: 1, renderType: 'text', content: 'hi', createTime: 1000 }],
      })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
    }
    let state
    wrapper = mount(defineComponent({
      setup() {
        state = useChatMessages({
          api, apiBase: '/api', selectedAccount: account, selectedContact: contact,
          privacyMode: ref(false), searchContext,
        })
        return () => h('div')
      },
    }))
    for (let i = 0; i < 16; i += 1) {
      contact.value = { username: `u${i}` }
      await state.loadMessages({ username: `u${i}`, reset: true })
    }
    // Revisit u0 via cache hit (no loadMessages call) so u0 becomes MRU
    contact.value = { username: 'u0' }
    await nextTick()
    // Now load u16 -> u1 (oldest unused) should be evicted, u0 MUST remain cached!
    contact.value = { username: 'u16' }
    await state.loadMessages({ username: 'u16', reset: true })
    expect(Object.keys(state.allMessages.value)).toContain('u0')
    expect(Object.keys(state.allMessages.value)).not.toContain('u1')

    // Simulate external writes (e.g., useChatSearch jump caches 5 extra chats) -> next touch trims back to <=16
    const extra = { ...state.allMessages.value }
    for (let j = 100; j < 105; j += 1) {
      extra[`ext_${j}`] = [{ id: `ext_${j}:1`, content: 'jump' }]
    }
    state.allMessages.value = extra
    contact.value = { username: 'u16' }
    await state.loadMessages({ username: 'u16', reset: true })
    expect(Object.keys(state.allMessages.value).length).toBeLessThanOrEqual(16)
    wrapper.unmount()

    // 2. Search index polling mutex prevents overlap if re-entered while status request is in-flight
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
    vi.stubGlobal('useAiApi', () => ({ request: vi.fn(async () => ({})) }))
    vi.useFakeTimers()
    let resolvePoll = null
    const getChatSearchIndexStatus = vi.fn(() => new Promise((resolve) => {
      resolvePoll = () => resolve({ exists: true, ready: false, inProgress: true })
    }))
    const buildChatSearchIndex = vi.fn(async () => ({
      index: { exists: true, ready: false, inProgress: true },
    }))
    let searchState
    wrapper = mount(defineComponent({
      setup() {
        searchState = useChatSearch({
          api: { getChatSearchIndexStatus, buildChatSearchIndex },
          contacts: ref([]),
          selectedAccount: ref('acc'),
          selectedContact: ref({ username: 'friend' }),
          privacyMode: ref(false),
          allMessages: ref({ friend: [] }),
          messagesMeta: ref({}),
          messages: ref([]),
          messageContainerRef: ref(null),
          messageWindow: ref(null),
          positioningMessage: ref(null),
          messagePageSize: 50,
          hasMoreMessages: ref(false),
          isLoadingMessages: ref(false),
          normalizeMessage: (m) => m,
          updateJumpToBottomState: vi.fn(),
          scrollToMessageId: vi.fn(),
          flashMessage: vi.fn(),
          highlightMessageId: ref(''),
          searchContext: ref(createEmptySearchContext()),
          selectContact: vi.fn(),
          loadMoreMessages: vi.fn(),
          refreshSelectedMessages: vi.fn(),
        })
        return () => h('div')
      },
    }))
    searchState.messageSearchOpen.value = true
    await searchState.onMessageSearchIndexAction()
    await vi.advanceTimersByTimeAsync(1200)
    expect(getChatSearchIndexStatus).toHaveBeenCalledTimes(1)
    // While poll #1 is in-flight (timer is null), triggering build again must NOT schedule a second overlapping poll
    await searchState.onMessageSearchIndexAction()
    await vi.advanceTimersByTimeAsync(3600)
    expect(getChatSearchIndexStatus).toHaveBeenCalledTimes(1)
    resolvePoll?.()
    await flushPromises()
    searchState.closeMessageSearch()
    wrapper.unmount()
    vi.useRealTimers()

    // 3. finder.vue and mini-programs.vue do NOT fire API requests if unmounted while ensureLoaded is pending
    let resolveAccounts = null
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(() => new Promise((resolve) => {
      resolveAccounts = () => resolve({ accounts: ['acc'], default_account: 'acc' })
    })))
    const listFinderRecords = vi.fn(async () => ({ items: [], total: 0, openableTotal: 0, hasMore: false }))
    const listMiniPrograms = vi.fn(async () => ({ items: [], total: 0, hasMore: false }))
    vi.stubGlobal('useApi', () => ({ listFinderRecords, listMiniPrograms }))
    const recordExportStub = { props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'], template: '<div />' }

    setActivePinia(createPinia())
    const finderWrapper = shallowMount(FinderPage, { global: { stubs: { ErrorNotice: true, RecordExportDialog: recordExportStub } } })
    finderWrapper.unmount()
    resolveAccounts?.()
    await flushPromises()
    expect(listFinderRecords).toHaveBeenCalledTimes(0)

    setActivePinia(createPinia())
    resolveAccounts = null
    const miniWrapper = shallowMount(MiniProgramsPage, { global: { stubs: { ErrorNotice: true, RecordExportDialog: recordExportStub } } })
    miniWrapper.unmount()
    resolveAccounts?.()
    await flushPromises()
    expect(listMiniPrograms).toHaveBeenCalledTimes(0)
  })
})
