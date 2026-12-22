import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import {
  KeepAlive,
  computed,
  defineComponent,
  h,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ContactsPage from '~/pages/contacts.vue'
import QuickSwitcher from '~/components/chat/QuickSwitcher.vue'
import AutoReplyControl from '~/components/chat/AutoReplyControl.vue'
import ResourceSidebar from '~/components/chat/ResourceSidebar.vue'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { useChatSearch } from '~/composables/chat/useChatSearch'
import { useChatEditing } from '~/composables/chat/useChatEditing'
import { parseTextWithEmoji } from '~/lib/wechat-emojis'
import { useChatAccountsStore } from '~/stores/chatAccounts'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const readFrontendFile = (relPath) => fs.readFileSync(path.join(__dirname, '..', relPath), 'utf8')

describe('Chat & Contacts first-open and interaction performance regressions', () => {
  const mounted = []
  let originalClient

  const track = (wrapper) => {
    mounted.push(wrapper)
    return wrapper
  }

  beforeEach(() => {
    originalClient = process.client
    setActivePinia(createPinia())
    localStorage.clear()
    vi.stubGlobal('process', { ...process, client: true })
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('reactive', reactive)
    vi.stubGlobal('watch', watch)
    vi.stubGlobal('nextTick', nextTick)
    vi.stubGlobal('onMounted', onMounted)
    vi.stubGlobal('onBeforeUnmount', onBeforeUnmount)
    vi.stubGlobal('onUnmounted', onUnmounted)
    vi.stubGlobal('onActivated', onActivated)
    vi.stubGlobal('onDeactivated', onDeactivated)
    vi.stubGlobal('useHead', vi.fn())
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('useState', (_key, init) => ref(typeof init === 'function' ? init() : null))
    vi.stubGlobal('navigateTo', vi.fn(async () => {}))
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  })

  afterEach(() => {
    for (const w of mounted.splice(0).reverse()) w.unmount()
    process.client = originalClient
    localStorage.clear()
    delete window.wechatDesktop
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('ContactsPage avoids forced accounts reload and duplicate friend-verifications on cold open, and defers export section + RecordExportDialog', async () => {
    const accounts = useChatAccountsStore()
    accounts.accounts = []
    accounts.selectedAccount = null
    accounts.loaded = false

    const ensureLoadedSpy = vi.spyOn(accounts, 'ensureLoaded').mockImplementation(async () => {
      accounts.accounts = ['acc_cold']
      accounts.selectedAccount = 'acc_cold'
      accounts.loaded = true
    })

    const listChatContacts = vi.fn(async () => ({
      status: 'success',
      account: 'acc_cold',
      contacts: [
        { username: 'wxid_b', displayName: 'Bob', type: 'friend', pinyinKey: 'bob', pinyinInitial: 'B' },
        { username: 'wxid_1', displayName: '123', type: 'friend', pinyinKey: '123', pinyinInitial: '#' },
        { username: 'wxid_a2', displayName: 'A2', type: 'friend', pinyinKey: 'a2', pinyinInitial: 'A' },
        { username: 'wxid_a1', displayName: 'A1', type: 'friend', pinyinKey: 'a1', pinyinInitial: 'A' },
      ],
      counts: { friends: 4, total: 4 },
    }))
    const listFriendVerifications = vi.fn(async () => ({ items: [], total: 0, hasMore: false }))
    vi.stubGlobal('useApi', () => ({ listChatContacts, listFriendVerifications }))

    let exportDialogMounts = 0
    const RecordExportStub = defineComponent({
      name: 'RecordExportDialog',
      props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'],
      setup() {
        exportDialogMounts += 1
        return () => h('div', { 'data-testid': 'record-export-stub' })
      },
    })

    const wrapper = track(mount(ContactsPage, {
      global: {
        stubs: {
          ErrorNotice: true,
          ContactCardSelection: true,
          ContactLabelFilterBar: true,
          ContactSnapshotChanges: true,
          ReferralPanel: true,
          RecordExportDialog: RecordExportStub,
        },
      },
    }))
    await flushPromises()

    // No forced reload and ZERO duplicate API calls during mount
    expect(ensureLoadedSpy).toHaveBeenCalledTimes(1)
    expect(ensureLoadedSpy).toHaveBeenCalledWith({ force: false })
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    expect(listFriendVerifications).toHaveBeenCalledTimes(1)

    // Fast ASCII sort order matches Intl.Collator('zh-CN') with '#' bucket last
    const renderedNames = wrapper.findAll('.contact-list-item .text-sm').map((el) => el.text().trim())
    expect(renderedNames).toEqual(['A1', 'A2', 'Bob', '123'])

    // Export section and RecordExportDialog are not mounted until needed
    expect(wrapper.find('#contacts-export-title').exists()).toBe(false)
    expect(exportDialogMounts).toBe(0)

    // Clicking export tab mounts export section lazily
    const exportTab = wrapper.findAll('.contacts-view-switcher button').find((b) => b.text().trim() === '导出联系人')
    await exportTab.trigger('click')
    await nextTick()
    expect(wrapper.find('#contacts-export-title').exists()).toBe(true)

    // Clicking verification export mounts RecordExportDialog lazily
    await wrapper.find('button[aria-label="导出好友验证"]').trigger('click')
    await nextTick()
    expect(exportDialogMounts).toBe(1)
  })

  it('QuickSwitcher focuses search input immediately when lazily mounted with open=true', async () => {
    const focusSpy = vi.spyOn(HTMLInputElement.prototype, 'focus')
    const wrapper = track(mount(QuickSwitcher, {
      props: {
        open: true,
        contacts: [{ id: 'wxid_1', username: 'wxid_1', name: '张三' }],
        selectedUsername: 'wxid_1',
        account: 'acc_1',
      },
      global: { stubs: { Teleport: true } },
    }))
    await nextTick()
    expect(wrapper.find('[data-testid="quick-switcher-input"]').exists()).toBe(true)
    expect(focusSpy).toHaveBeenCalled()
  })

  it('useChatMessages skips getVoiceTranscriptionStatus on text-only chats and calls it when voice messages exist', async () => {
    const getVoiceTranscriptionStatus = vi.fn(async () => ({
      available: true,
      modelReady: true,
      currentModel: 'small',
      models: [],
    }))
    const lookupChatVoiceTranscriptionCache = vi.fn(async () => ({ items: {} }))
    const api = {
      getVoiceTranscriptionStatus,
      lookupChatVoiceTranscriptionCache,
    }
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: 'wxid_text' })
    const privacyMode = ref(false)
    let state
    track(mount(defineComponent({
      setup() {
        state = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount,
          selectedContact,
          privacyMode,
          searchContext: ref({ active: false }),
          senderFilter: ref(null),
        })
        return () => h('div')
      },
    })))

    state.allMessages.value = {
      wxid_text: [{ id: 'm1', renderType: 'text', content: '纯文本消息', serverIdStr: '100' }],
      wxid_voice: [{ id: 'm2', renderType: 'voice', serverIdStr: '101', voiceTranscriptStatus: 'idle' }],
    }

    await state.restoreVoiceTranscripts('wxid_text')
    await flushPromises()
    expect(getVoiceTranscriptionStatus).not.toHaveBeenCalled()
    expect(lookupChatVoiceTranscriptionCache).not.toHaveBeenCalled()

    await state.restoreVoiceTranscripts('wxid_voice')
    await flushPromises()
    expect(getVoiceTranscriptionStatus).toHaveBeenCalledTimes(1)
    expect(lookupChatVoiceTranscriptionCache).toHaveBeenCalledTimes(1)
  })

  it('AutoReplyControl reuses account config/status immediately on same-account session switch while silently refreshing once and still refetches cleanly on account switch', async () => {
    const makeConfig = (account, version = 1) => ({
      account,
      version,
      sessions: [
        { session_id: 'peer_1', target_name: '好友1', enabled: true, group_trigger: 'mentions' },
        { session_id: 'peer_2', target_name: '好友2', enabled: false, group_trigger: 'mentions' },
      ],
    })
    const makeStatus = (account) => ({
      account,
      state: 'running',
      sessions: [
        { session_id: 'peer_1', status: 'running' },
        { session_id: 'peer_2', status: 'paused' },
      ],
    })

    let resolveBgConfig
    let resolveBgStatus
    let acc1Calls = 0
    const request = vi.fn(async (url) => {
      const account = new URL(url, 'http://localhost').searchParams.get('account') || 'acc_1'
      if (account === 'acc_1') {
        acc1Calls += 1
        if (acc1Calls === 3) {
          return await new Promise((resolve) => { resolveBgConfig = () => resolve(makeConfig(account, 2)) })
        }
        if (acc1Calls === 4) {
          return await new Promise((resolve) => { resolveBgStatus = () => resolve(makeStatus(account)) })
        }
      }
      if (url.startsWith('/auto-reply/config')) return makeConfig(account)
      if (url.startsWith('/auto-reply/status')) return makeStatus(account)
      return {}
    })

    const wrapper = track(mount(AutoReplyControl, {
      props: {
        account: 'acc_1',
        sessionId: 'peer_1',
        targetName: '好友1',
        api: { request },
      },
    }))
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)
    expect(wrapper.get('button[role="switch"]').attributes('aria-checked')).toBe('true')

    // Same-account switch: keeps cached account state immediately (no '读取中' flicker), triggers a single silent refresh,
    // and deduplicates rapid switches while that background refresh is in flight.
    await wrapper.setProps({ sessionId: 'peer_2', targetName: '好友2' })
    expect(wrapper.get('[role="status"]').text()).not.toBe('读取中')
    expect(wrapper.get('button[role="switch"]').attributes('aria-checked')).toBe('false')
    expect(request).toHaveBeenCalledTimes(4)

    await wrapper.setProps({ sessionId: 'peer_3', targetName: '好友3' })
    expect(request).toHaveBeenCalledTimes(4)
    await wrapper.setProps({ sessionId: 'peer_2', targetName: '好友2' })

    resolveBgConfig()
    resolveBgStatus()
    await flushPromises()
    expect(wrapper.get('button[role="switch"]').attributes('aria-checked')).toBe('false')

    // Switching to another account clears & refetches cleanly (account isolation preserved)
    await wrapper.setProps({ account: 'acc_2', sessionId: 'peer_1', targetName: '好友1' })
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(6)
  })

  it('parseTextWithEmoji lazily initializes regex and parses both plain text and WeChat emoji tokens accurately', () => {
    expect(parseTextWithEmoji('纯文本消息 hello 123')).toEqual([
      { type: 'text', content: '纯文本消息 hello 123' },
    ])
    const parsed = parseTextWithEmoji('你好[微笑]世界')
    expect(parsed).toEqual([
      { type: 'text', content: '你好' },
      expect.objectContaining({ type: 'emoji', content: '[微笑]' }),
      { type: 'text', content: '世界' },
    ])
    // Second call hits LRU cache with identical segments
    expect(parseTextWithEmoji('你好[微笑]世界')).toEqual(parsed)
  })

  it('keeps lazy async-component splitting and v-if mount gates intact across Chat and Contacts pages', () => {
    const chatSrc = readFrontendFile('pages/chat/[[username]].vue')
    expect(chatSrc).toContain("defineNamedAsyncComponent('ChatOverlays'")
    expect(chatSrc).toContain("defineNamedAsyncComponent('ResourceSidebar'")
    expect(chatSrc).toContain("defineNamedAsyncComponent('VoiceTranscriptionSidebar'")
    expect(chatSrc).toContain("defineNamedAsyncComponent('QuickSwitcher'")
    expect(chatSrc).toMatch(/<ResourceSidebar\s+v-if="messageState\.resourceSidebarOpen\.value"/)
    expect(chatSrc).toMatch(/<VoiceTranscriptionSidebar\s+v-if="voiceSidebarOpen"/)
    expect(chatSrc).toMatch(/<ChatOverlays\s+v-if="overlaysMounted"/)
    expect(chatSrc).toMatch(/<QuickSwitcher\s+v-if="quickSwitcherOpen"/)

    const contactsSrc = readFrontendFile('pages/contacts.vue')
    expect(contactsSrc).toContain("defineOptions({ name: 'ContactsPage' })")
    expect(contactsSrc).toContain("defineNamedAsyncComponent('RecordExportDialog'")
    expect(contactsSrc).toContain("await import('~/lib/xlsx-export')")
    expect(contactsSrc).toContain('shallowRef([])')

    const sessionPanelSrc = readFrontendFile('components/chat/SessionListPanel.vue')
    expect(sessionPanelSrc).toContain("defineNamedAsyncComponent('TodayOverviewPopover'")
    expect(sessionPanelSrc).toContain('AsyncTodayOverviewPopover: TodayOverviewPopover')
    expect(sessionPanelSrc).toContain('<AsyncTodayOverviewPopover')

    const messageItemSrc = readFrontendFile('components/chat/MessageItem.vue')
    expect(messageItemSrc).toContain('AsyncContactProfileCard: ContactProfileCard')
    expect(messageItemSrc).toContain('AsyncMessageInsightLabel: MessageInsightLabel')
    expect(messageItemSrc).toContain('AsyncSendReceiptCapsule: SendReceiptCapsule')
    expect(messageItemSrc).toContain('<AsyncContactProfileCard')
    expect(messageItemSrc).toContain('<AsyncSendReceiptCapsule')
    expect(messageItemSrc).toContain('<AsyncMessageInsightLabel')

    const messageContentSrc = readFrontendFile('components/chat/MessageContent.vue')
    expect(messageContentSrc).toContain('AsyncChatLocationCard: ChatLocationCard')
    expect(messageContentSrc).toContain('AsyncImageGroupStack: ImageGroupStack')
    expect(messageContentSrc).toContain('<AsyncChatLocationCard')
    expect(messageContentSrc).toContain('<AsyncImageGroupStack')

    const convPaneSrc = readFrontendFile('components/chat/ConversationPane.vue')
    expect(convPaneSrc).toContain("defineNamedAsyncComponent('GuideDialog'")
    expect(convPaneSrc).toContain('AsyncGuideDialog: GuideDialog')
    expect(convPaneSrc).toMatch(/<AsyncGuideDialog\s+v-if="groupAnnouncementOpen"/)

    const overlaysSrc = readFrontendFile('components/chat/ChatOverlays.vue')
    expect(overlaysSrc).toContain("defineNamedAsyncComponent('ChatHistoryFloatingWindows'")
    expect(overlaysSrc).toContain("defineNamedAsyncComponent('SavedSearches'")
    expect(overlaysSrc).toContain('AsyncChatHistoryFloatingWindows: ChatHistoryFloatingWindows')
    expect(overlaysSrc).toContain('AsyncSavedSearches: SavedSearches')
    expect(overlaysSrc).toContain('AsyncLibrarySaveDialog: LibrarySaveDialog')
    expect(overlaysSrc).toContain('AsyncMatterSaveDialog: MatterSaveDialog')
    expect(overlaysSrc).toContain('<AsyncChatHistoryFloatingWindows')
    expect(overlaysSrc).toContain('<AsyncSavedSearches')
    expect(overlaysSrc).toContain('<AsyncLibrarySaveDialog')
    expect(overlaysSrc).toContain('<AsyncMatterSaveDialog')

    const exportDlgSrc = readFrontendFile('components/chat/ChatExportDialog.vue')
    expect(exportDlgSrc).toContain("defineNamedAsyncComponent('SavedChatSetsBar'")
    expect(exportDlgSrc).toContain("defineNamedAsyncComponent('ChatExportMissing'")
    expect(exportDlgSrc).toContain('AsyncSavedChatSetsBar: SavedChatSetsBar')
    expect(exportDlgSrc).toContain('AsyncChatExportMissing: ChatExportMissing')
    expect(exportDlgSrc).toContain('<AsyncSavedChatSetsBar')
    expect(exportDlgSrc).toContain('<AsyncChatExportMissing')

    const groupMembersSrc = readFrontendFile('components/chat/GroupMembersSidebar.vue')
    expect(groupMembersSrc).toContain("defineNamedAsyncComponent('ContactProfileCard'")
  })

  it('useChatSearch focuses search input even when messageSearchInputRef attaches asynchronously after lazy ChatOverlays load', async () => {
    let searchState
    track(mount(defineComponent({
      setup() {
        searchState = useChatSearch({
          api: {
            getChatSearchIndexStatus: vi.fn(async () => ({ index: { exists: true, ready: true, inProgress: false } })),
            listChatSearchSenders: vi.fn(async () => ({ senders: [] })),
            searchChatMessages: vi.fn(async () => ({ hits: [], total: 0, hasMore: false })),
          },
          heatColor: () => '',
          contacts: ref([]),
          selectedAccount: ref('acc_1'),
          selectedContact: ref({ username: 'wxid_peer', name: '好友' }),
          privacyMode: ref(false),
          allMessages: ref({}),
          messagesMeta: ref({}),
          messages: ref([]),
          messageContainerRef: ref(null),
          messageWindow: { reset: vi.fn() },
          positioningMessage: ref(false),
          messagePageSize: 50,
          hasMoreMessages: ref(false),
          isLoadingMessages: ref(false),
          loadMessages: vi.fn(),
          scrollToBottom: vi.fn(),
          normalizeMessage: (m) => m,
          restoreVoiceTranscripts: vi.fn(),
          selectContact: vi.fn(),
          onAvatarError: vi.fn(),
        })
        return () => h('div')
      },
    })))

    // Simulate first Ctrl+F while ChatOverlays async chunk is still loading (ref is still null)
    const openPromise = searchState.openMessageSearch()
    await nextTick()
    expect(searchState.messageSearchOpen.value).toBe(true)

    const fakeInput = { focus: vi.fn(), select: vi.fn() }
    searchState.messageSearchInputRef.value = fakeInput
    await nextTick()
    expect(fakeInput.focus).toHaveBeenCalledTimes(1)
    expect(fakeInput.select).toHaveBeenCalledTimes(1)
    await openPromise

    // Closing before ref attaches cancels deferred focus
    searchState.messageSearchInputRef.value = null
    searchState.closeMessageSearch('test')
    const p2 = searchState.openMessageSearch()
    searchState.closeMessageSearch('cancel-before-mount')
    const lateInput = { focus: vi.fn(), select: vi.fn() }
    searchState.messageSearchInputRef.value = lateInput
    await nextTick()
    await p2
    expect(lateInput.focus).not.toHaveBeenCalled()
  })

  it('useChatEditing clamps context menu within viewport when contextMenuElement attaches asynchronously after lazy ChatOverlays mount', async () => {
    const origW = window.innerWidth
    const origH = window.innerHeight
    const origRaf = window.requestAnimationFrame
    Object.defineProperty(window, 'innerWidth', { value: 800, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 600, configurable: true })
    window.requestAnimationFrame = (cb) => { cb(); return 1 }

    try {
      let editingState
      track(mount(defineComponent({
        setup() {
          editingState = useChatEditing({
            api: {},
            selectedAccount: ref('acc_1'),
            selectedContact: ref({ username: 'wxid_peer' }),
            locateMessageByServerId: vi.fn(),
          })
          return () => h('div')
        },
      })))

      // Right-click near bottom-right corner while ChatOverlays has not attached contextMenuElement yet
      editingState.openMediaContextMenu(
        { preventDefault: vi.fn(), stopPropagation: vi.fn(), clientX: 790, clientY: 590 },
        { id: 'm1', content: 'hello' },
        'message',
      )
      await nextTick()
      expect(editingState.contextMenu.value.x).toBe(790)
      expect(editingState.contextMenu.value.y).toBe(590)

      // Async ChatOverlays mounts and binds contextMenuElement -> must clamp immediately
      editingState.contextMenuElement.value = {
        getBoundingClientRect: () => ({ width: 200, height: 240 }),
      }
      await nextTick()
      await nextTick()
      expect(editingState.contextMenu.value.x).toBe(592) // 800 - 200 - 8
      expect(editingState.contextMenu.value.y).toBe(352) // 600 - 240 - 8
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: origW, configurable: true })
      Object.defineProperty(window, 'innerHeight', { value: origH, configurable: true })
      window.requestAnimationFrame = origRaf
    }
  })

  it('ResourceSidebar auto-fills viewport immediately on first v-if lazy mount when resourceSidebarOpen is already true', async () => {
    const origRaf = window.requestAnimationFrame
    window.requestAnimationFrame = (cb) => { cb(); return 1 }
    try {
      const loadResourceItems = vi.fn(async () => {
        hasMore.value = false
      })
      const hasMore = ref(true)
      const wrapper = track(mount(ResourceSidebar, {
        props: {
          state: {
            resourceSidebarOpen: ref(true),
            resourceTimeGroup: ref('day'),
            resourceGroupOptions: [{ value: 'day', label: '按天' }],
            resourceItems: ref([{ id: 'img1', kind: 'image', thumbUrl: '/img1.png', variant: '原图' }]),
            groupedResourceItems: ref([
              { key: 'd-1', type: 'divider', label: '2026-01-01' },
              { key: 'i-1', type: 'item', item: { id: 'img1', kind: 'image', thumbUrl: '/img1.png', variant: '原图' } },
            ]),
            resourceGridStyle: ref({}),
            resourceHasMore: hasMore,
            resourceLoading: ref(false),
            resourceError: ref(''),
            privacyMode: ref(false),
            loadResourceItems,
            formatMessageFullTime: () => '2026-01-01 12:00',
            closeResourceSidebar: vi.fn(),
            openResourcePreview: vi.fn(),
            onResourceSidebarScroll: vi.fn(),
          },
        },
        global: {
          directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} },
          stubs: { ErrorNotice: true },
        },
      }))
      await flushPromises()
      expect(wrapper.exists()).toBe(true)
      expect(loadResourceItems).toHaveBeenCalledTimes(1)
    } finally {
      window.requestAnimationFrame = origRaf
    }
  })

  it('ContactsPage KeepAlive lifecycle skips background fetches while deactivated and reloads only when invalidated', async () => {
    const accounts = useChatAccountsStore()
    accounts.accounts = ['acc_1', 'acc_2']
    accounts.selectedAccount = 'acc_1'
    accounts.loaded = true
    vi.spyOn(accounts, 'ensureLoaded').mockResolvedValue()

    const listChatContacts = vi.fn(async ({ account }) => ({
      status: 'success',
      account,
      contacts: [{ username: `wxid_${account}`, displayName: `Friend ${account}`, type: 'friend', pinyinKey: 'friend', pinyinInitial: 'F' }],
      counts: { friends: 1, total: 1 },
    }))
    const listFriendVerifications = vi.fn(async () => ({ items: [], total: 0, hasMore: false }))
    vi.stubGlobal('useApi', () => ({ listChatContacts, listFriendVerifications }))

    const showContacts = ref(true)
    const Host = defineComponent({
      setup() {
        return () => h(KeepAlive, { include: ['ContactsPage'] }, {
          default: () => (showContacts.value ? h(ContactsPage) : h('div', { 'data-testid': 'other-page' }, 'Chat')),
        })
      },
    })

    const wrapper = track(mount(Host, {
      global: {
        stubs: {
          ErrorNotice: true,
          ContactCardSelection: true,
          ContactLabelFilterBar: true,
          ContactSnapshotChanges: true,
          ReferralPanel: true,
          RecordExportDialog: true,
        },
      },
    }))
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    expect(listFriendVerifications).toHaveBeenCalledTimes(1)

    // Deactivate ContactsPage (navigate to /chat) and return with same account -> ZERO redundant fetches
    showContacts.value = false
    await flushPromises()
    showContacts.value = true
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    expect(listFriendVerifications).toHaveBeenCalledTimes(1)

    // Deactivate again, switch account while on /chat -> ZERO background fetches while deactivated!
    showContacts.value = false
    await flushPromises()
    accounts.selectedAccount = 'acc_2'
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    expect(listFriendVerifications).toHaveBeenCalledTimes(1)

    // Reactivate ContactsPage -> reloads once for acc_2!
    showContacts.value = true
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(2)
    expect(listChatContacts).toHaveBeenLastCalledWith(expect.objectContaining({ account: 'acc_2' }))
    expect(listFriendVerifications).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Friend acc_2')
  })

  it('ContactsPage KeepAlive clears stuck profileLoading, retries aborted profile fetch, and closes export dialog on deactivate', async () => {
    const accounts = useChatAccountsStore()
    accounts.accounts = ['acc_1']
    accounts.selectedAccount = 'acc_1'
    accounts.loaded = true
    vi.spyOn(accounts, 'ensureLoaded').mockResolvedValue()

    let firstProfileReject
    let profileCalls = 0
    const getChatContactProfile = vi.fn(({ signal }) => {
      profileCalls += 1
      if (profileCalls === 1) {
        return new Promise((_resolve, reject) => {
          firstProfileReject = reject
          signal?.addEventListener('abort', () => {
            const err = new Error('Aborted')
            err.name = 'AbortError'
            reject(err)
          })
        })
      }
      return Promise.resolve({
        account: 'acc_1',
        found: true,
        contact: {
          username: 'wxid_acc_1',
          displayName: 'Friend acc_1',
          nickname: 'Nick 1',
          remark: 'Remark 1',
          alias: 'alias_1',
        },
      })
    })
    const listChatContacts = vi.fn(async ({ account }) => ({
      status: 'success',
      account,
      contacts: [{ username: `wxid_${account}`, displayName: `Friend ${account}`, type: 'friend', pinyinKey: 'friend', pinyinInitial: 'F' }],
      counts: { friends: 1, total: 1 },
    }))
    const listFriendVerifications = vi.fn(async () => ({ items: [{ requestId: 'req_1', userName: 'wxid_req', remark: 'Hello' }], total: 1, hasMore: false }))
    vi.stubGlobal('useApi', () => ({ listChatContacts, listFriendVerifications, getChatContactProfile }))

    const showContacts = ref(true)
    const Host = defineComponent({
      setup() {
        return () => h(KeepAlive, { include: ['ContactsPage'] }, {
          default: () => (showContacts.value ? h(ContactsPage) : h('div', { 'data-testid': 'other-page' }, 'Chat')),
        })
      },
    })

    const wrapper = track(mount(Host, {
      global: {
        stubs: {
          Teleport: true,
          ErrorNotice: true,
          ContactCardSelection: true,
          ContactLabelFilterBar: true,
          ContactSnapshotChanges: true,
          ReferralPanel: true,
        },
      },
    }))
    await flushPromises()

    // 1. Click a contact -> profile request starts and stays pending
    const contactBtn = wrapper.find('button.contact-list-item')
    expect(contactBtn.exists()).toBe(true)
    await contactBtn.trigger('click')
    await nextTick()
    expect(getChatContactProfile).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('正在加载联系人资料')

    // 2. Also switch to friend verifications & open real lazy RecordExportDialog (keep selectedContact)
    const verificationTab = wrapper.findAll('.contacts-view-switcher button').find(b => b.text().includes('好友验证'))
    await verificationTab.trigger('click')
    await nextTick()
    const exportBtn = wrapper.find('button[aria-label="导出好友验证"]')
    expect(exportBtn.exists()).toBe(true)
    await exportBtn.trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('.record-export-dialog').exists()).toBe(true)
    })
    // Verify RecordExportDialog initialized its checkboxes immediately on open=true mount
    const checkedBoxes = wrapper.findAll('.record-export-dialog input[type="checkbox"]').filter(box => box.element.checked)
    expect(checkedBoxes.length).toBe(2)

    // 3. Deactivate ContactsPage while profile request is still pending & export dialog is open
    showContacts.value = false
    await flushPromises()
    expect(firstProfileReject).toBeTruthy()
    // Pressing Escape on another route must NOT be intercepted by a hidden KeepAlive RecordExportDialog
    const escWhileDeactivated = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })
    document.dispatchEvent(escWhileDeactivated)
    expect(escWhileDeactivated.defaultPrevented).toBe(false)

    // 4. Reactivate ContactsPage -> export dialog MUST be closed AND profile MUST automatically retry & load (not stuck loading)
    showContacts.value = true
    await flushPromises()
    expect(wrapper.find('.record-export-dialog').exists()).toBe(false)
    expect(getChatContactProfile).toHaveBeenCalledTimes(2)
    // Switch back to profile tab to verify loaded details and no stuck spinner
    const profileTab = wrapper.findAll('.contacts-view-switcher button').find(b => b.text().includes('资料'))
    if (profileTab) {
      await profileTab.trigger('click')
      await nextTick()
    }
    expect(wrapper.text()).not.toContain('正在加载联系人资料')
    expect(wrapper.text()).toContain('Nick 1')
  })
})
