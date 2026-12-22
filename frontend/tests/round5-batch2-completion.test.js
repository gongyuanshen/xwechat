import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h, nextTick, reactive, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import AppDialogHost from '~/components/AppDialogHost.vue'
import AiWaitingTasks from '~/components/AiWaitingTasks.vue'
import ContactProfileCard from '~/components/chat/ContactProfileCard.vue'
import ConversationPane from '~/components/chat/ConversationPane.vue'
import { useAccountRecordList } from '~/composables/useAccountRecordList'
import { appAlert, appConfirm, appDialog, appPrompt, cancelAllAppDialogs } from '~/composables/useAppDialog'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { createEmptySearchContext, useChatSearch } from '~/composables/chat/useChatSearch'
import { useSnapshotRefresh } from '~/composables/chat/useSnapshotRefresh'

vi.mock('~/lib/server-error-logging', () => ({ reportServerError: vi.fn() }))

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(__dirname, '..')

const wrappers = []
const track = (w) => {
  wrappers.push(w)
  return w
}

const makeStatus = (overrides = {}) => ({
  account: 'acc',
  active_account: null,
  enabled: true,
  running: false,
  phase: 'waiting',
  interval_seconds: 30,
  probe_interval_seconds: 0.5,
  revision: 1,
  generation: 'g1',
  archive_generation: null,
  error: null,
  refresh_available: true,
  unavailable_reason: '',
  ...overrides,
})

const makeMessage = (id, content = id) => ({
  id,
  localId: 1,
  type: 1,
  renderType: 'text',
  content,
  createTime: 1700000000,
})

let originalClient
let originalVisibilityDescriptor

beforeEach(() => {
  originalClient = process.client
  process.client = true
  originalVisibilityDescriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.spyOn(console, 'info').mockImplementation(() => {})
})

afterEach(() => {
  while (wrappers.length) wrappers.pop().unmount()
  cancelAllAppDialogs()
  if (originalVisibilityDescriptor) {
    Object.defineProperty(document, 'visibilityState', originalVisibilityDescriptor)
  } else {
    delete document.visibilityState
  }
  process.client = originalClient
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const setDocumentVisibility = (state) => {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => state,
  })
  document.dispatchEvent(new Event('visibilitychange'))
}

describe('Round 5 Batch 2 completion (UX-08 #1, UX-08 #2, CODE-06 #2, CODE-06 #3)', () => {
  it('UX-08 #1a: defers background snapshot updates while browsing history or search, blocks stale paging, and applies on banner click, scroll-to-bottom, search close, or manual refresh', async () => {
    const account = ref('acc')
    const contact = ref({ username: 'friend', name: '好友' })
    const searchContext = ref(createEmptySearchContext())
    let statusResp = makeStatus({ revision: 1, generation: 'g1' })
    let subHandlers = null

    const api = {
      getSnapshotRefreshStatus: vi.fn(async () => statusResp),
      subscribeSnapshotRefresh: vi.fn((opts) => {
        subHandlers = opts
        return { close: vi.fn(), readyState: 1 }
      }),
      startSnapshotRefresh: vi.fn(async () => statusResp),
      stopSnapshotRefresh: vi.fn(async () => statusResp),
      refreshSnapshotOnce: vi.fn(async () => ({ ...statusResp, running: false })),
      listChatMessages: vi.fn(async ({ offset }) => ({
        snapshotGeneration: statusResp.generation,
        total: 1,
        hasMore: false,
        messages: [makeMessage(`${statusResp.generation}:latest:${offset}`, `msg-${statusResp.generation}`)],
      })),
      getChatMessagesAround: vi.fn(async () => ({
        snapshotGeneration: statusResp.generation,
        messages: [makeMessage('anchor', 'ctx')],
        anchorId: 'anchor',
        anchorIndex: 0,
      })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
    }

    let messages, search, snapshot
    track(mount(defineComponent({
      setup() {
        messages = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount: account,
          selectedContact: contact,
          privacyMode: ref(false),
          searchContext,
          onSnapshotChanged: () => snapshot.refreshView(),
        })
        search = useChatSearch({
          api,
          contacts: ref([]),
          selectedAccount: account,
          selectedContact: contact,
          privacyMode: ref(false),
          searchContext,
          selectContact: vi.fn(),
          ...messages,
          hasPendingSnapshotUpdate: () => Boolean(snapshot?.hasPendingUpdate?.value),
          onApplyPendingSnapshotUpdate: () => snapshot?.applyPendingUpdate?.(),
          onSnapshotChanged: () => snapshot.refreshView(),
        })
        snapshot = useSnapshotRefresh({
          api,
          selectedAccount: account,
          active: ref(true),
          getDisplayedGeneration: () => messages.messagesMeta.value[contact.value?.username]?.snapshotGeneration ?? null,
          shouldDeferViewUpdate: () => search.isBrowsingHistoryOrSearch(),
          onDeferred: () => search.deferSnapshotWindow(),
          onPublished: async ({ signal }) => {
            await search.refreshSnapshotWindow({ signal })
          },
        })
        return () => h('div')
      },
    })))

    // Seed scrolled-up historical view (g1) + cached other conversation.
    const container = document.createElement('div')
    Object.defineProperties(container, {
      scrollHeight: { value: 1200, configurable: true },
      clientHeight: { value: 400, configurable: true },
    })
    container.scrollTop = 200 // 600px away from bottom -> browsing history
    messages.messageContainerRef.value = container
    messages.allMessages.value = {
      friend: [makeMessage('g1:old', 'old-history')],
      other: [makeMessage('other:stale', 'stale-other')],
    }
    messages.messagesMeta.value = {
      friend: { total: 50, hasMore: true, snapshotGeneration: 'g1' },
      other: { total: 10, hasMore: true, snapshotGeneration: 'g1' },
    }
    messages.updateJumpToBottomState()
    expect(messages.showJumpToBottom.value).toBe(true)

    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(false)

    // Background snapshot g2 arrives while user is scrolled up reading history.
    statusResp = makeStatus({ revision: 2, generation: 'g2' })
    subHandlers.onChange()
    await flushPromises()

    // Reading position & visible messages stay untouched; stale paging & other cache are blocked.
    expect(snapshot.hasPendingUpdate.value).toBe(true)
    expect(snapshot.pendingUpdate.value?.generation).toBe('g2')
    expect(api.listChatMessages).not.toHaveBeenCalled()
    expect(container.scrollTop).toBe(200)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g1:old'])
    expect(messages.allMessages.value.other).toBeUndefined()
    expect(messages.hasMoreMessages.value).toBe(false)

    // A third snapshot g3 arrives while still scrolled up -> updates pendingUpdate without yanking.
    statusResp = makeStatus({ revision: 3, generation: 'g3' })
    subHandlers.onChange()
    await flushPromises()
    expect(snapshot.pendingUpdate.value?.generation).toBe('g3')
    expect(api.listChatMessages).not.toHaveBeenCalled()

    // Mount ConversationPane with pending state -> banner renders and clicking "查看最新" applies g3!
    const pane = track(mount(ConversationPane, {
      props: {
        state: {
          selectedContact: contact,
          privacyMode: ref(false),
          isRefreshingMessages: ref(false),
          isLoadingMessages: messages.isLoadingMessages,
          showJumpToBottom: messages.showJumpToBottom,
          searchContext,
          messageTypeFilter: ref('all'),
          messageTypeFilterOptions: [{ value: 'all', label: '全部' }],
          hasPendingSnapshotUpdate: snapshot.hasPendingUpdate,
          applyPendingSnapshotUpdate: () => snapshot.applyPendingUpdate(),
          refreshSelectedMessages: messages.refreshSelectedMessages,
          scrollToBottom: messages.scrollToBottom,
          aiSidebarOpen: ref(false),
          voiceSidebarOpen: ref(false),
          resourceSidebarOpen: ref(false),
          messageSearchOpen: ref(false),
          groupMembersSidebarOpen: ref(false),
          groupAnnouncement: ref(''),
          groupAnnouncementOpen: ref(false),
          isJumpingToFirst: ref(false),
          toggleAiSidebar: vi.fn(),
          refreshChatFromWechat: vi.fn(),
          toggleVoiceSidebar: vi.fn(),
          toggleResourceSidebar: vi.fn(),
          toggleMessageSearch: vi.fn(),
          toggleGroupMembersSidebar: vi.fn(),
          openGroupAnnouncement: vi.fn(),
          closeGroupAnnouncement: vi.fn(),
          onAvatarError: vi.fn(),
        },
      },
      global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true, GroupPins: true } },
    }))
    expect(pane.find('[data-testid="snapshot-pending-banner"]').exists()).toBe(true)
    await pane.get('[data-testid="apply-pending-snapshot-btn"]').trigger('click')
    await flushPromises()

    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(pane.find('[data-testid="snapshot-pending-banner"]').exists()).toBe(false)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g3:latest:0'])

    // Now test scrolling back to bottom auto-applies pending update.
    container.scrollTop = 100
    messages.updateJumpToBottomState()
    statusResp = makeStatus({ revision: 4, generation: 'g4' })
    subHandlers.onChange()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(true)

    container.scrollTop = 800 // at bottom (1200 - 800 - 400 = 0 <= 160)
    await search.onMessageScroll()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g4:latest:0'])

    // Test searchContext deferral: exiting searchContext applies g5 instead of restoring stale g4 savedMessages!
    searchContext.value = {
      ...createEmptySearchContext(),
      active: true,
      username: 'friend',
      hasMoreBefore: true,
      hasMoreAfter: true,
      savedMessages: [makeMessage('g4:saved')],
      savedMeta: { total: 50, hasMore: true, snapshotGeneration: 'g4' },
    }
    statusResp = makeStatus({ revision: 5, generation: 'g5' })
    subHandlers.onChange()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(true)
    expect(searchContext.value.hasMoreBefore).toBe(false)
    expect(searchContext.value.hasMoreAfter).toBe(false)
    expect(searchContext.value.savedMessages).toBeNull()

    await search.exitSearchContext()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g5:latest:0'])

    // Test active message search panel with results: preserved during background g6, auto-applied on close!
    container.scrollTop = 800
    messages.updateJumpToBottomState()
    search.messageSearchOpen.value = true
    search.messageSearchQuery.value = '合同'
    search.messageSearchResults.value = [{ id: 'hit-1', content: '合同条款' }]
    statusResp = makeStatus({ revision: 6, generation: 'g6' })
    subHandlers.onChange()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(true)
    expect(search.messageSearchResults.value).toHaveLength(1)

    search.closeMessageSearch()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g6:latest:0'])

    // Manual refresh ALWAYS applies immediately even while scrolled up.
    container.scrollTop = 100
    messages.updateJumpToBottomState()
    statusResp = makeStatus({ revision: 7, generation: 'g7' })
    await snapshot.refreshOnce()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(messages.messages.value.map((m) => m.id)).toEqual(['g7:latest:0'])
  })

  it('UX-08 #1b: stretches idle polling to 15s when SSE is healthy, pauses while page is hidden, and resumes on visible without auto-retrying paused errors', async () => {
    vi.useFakeTimers()
    let subHandlers = null
    const subClose = vi.fn()
    const streamObj = { close: subClose, readyState: 0 }
    const api = {
      getSnapshotRefreshStatus: vi.fn(async () => makeStatus({ revision: 1, generation: 'g1' })),
      subscribeSnapshotRefresh: vi.fn((opts) => {
        subHandlers = opts
        return streamObj
      }),
      startSnapshotRefresh: vi.fn(async () => makeStatus()),
      stopSnapshotRefresh: vi.fn(async () => makeStatus()),
      refreshSnapshotOnce: vi.fn(async () => makeStatus()),
    }
    const onPublished = vi.fn(async () => {})
    let state
    const host = track(mount(defineComponent({
      setup() {
        state = useSnapshotRefresh({
          api,
          selectedAccount: ref('acc'),
          active: ref(true),
          onPublished,
        })
        return () => h('div')
      },
    })))
    await flushPromises()
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(1)

    // Simulate SSE opening -> healthy SSE stretches idle waiting interval to 15s.
    streamObj.readyState = 1
    subHandlers.onOpen()
    await vi.advanceTimersByTimeAsync(10000)
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(2)

    // Hide page -> pauses non-active polling and defers idle SSE notifications until visible.
    setDocumentVisibility('hidden')
    await vi.advanceTimersByTimeAsync(60000)
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(2)
    subHandlers.onChange()
    await flushPromises()
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(2)

    // Return to visible -> immediately catches up!
    setDocumentVisibility('visible')
    await flushPromises()
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(3)

    // On error (paused = true), visibilitychange to visible MUST NOT auto-retry.
    subHandlers.onError(new Error('SSE 断开'))
    expect(state.paused.value).toBe(true)
    setDocumentVisibility('hidden')
    setDocumentVisibility('visible')
    await flushPromises()
    expect(api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(3)

    host.unmount()
  })

  it('UX-08 #2: AppDialogHost handles alert/confirm/prompt, IME-safe Enter/Escape, FIFO queue with opener focus restore, and app-lock cancellation', async () => {
    const lockListeners = []
    vi.stubGlobal('wechatDesktop', {
      onAppLockChanged: (cb) => {
        lockListeners.push(cb)
        return () => {
          const i = lockListeners.indexOf(cb)
          if (i >= 0) lockListeners.splice(i, 1)
        }
      },
    })

    const triggerBtn = document.createElement('button')
    triggerBtn.textContent = 'opener'
    document.body.appendChild(triggerBtn)
    triggerBtn.focus()

    try {
      track(mount(AppDialogHost, { attachTo: document.body }))

      // Queue two dialogs concurrently: confirm #1 then prompt #2
      const pConfirm = appConfirm('删除此项不可恢复？')
      const pPrompt = appPrompt('请输入目录路径:', 'C:\\default', { title: '输入路径' })
      await nextTick()
      await nextTick()

      const dialog = document.querySelector('[data-testid="app-dialog-host"]')
      expect(dialog).not.toBeNull()
      expect(document.querySelector('[data-testid="app-dialog-message"]').textContent.trim()).toBe('删除此项不可恢复？')

      // IME Escape does NOT cancel
      dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: true, bubbles: true, cancelable: true }))
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

      // Confirm #1 resolves true and advances queue to prompt #2
      document.querySelector('[data-testid="app-dialog-confirm-btn"]').click()
      expect(await pConfirm).toBe(true)
      await nextTick()
      await nextTick()

      const promptInput = document.querySelector('[data-testid="app-dialog-prompt-input"]')
      expect(promptInput).not.toBeNull()
      expect(promptInput.value).toBe('C:\\default')

      // IME Enter inside prompt input does NOT submit
      promptInput.value = 'D:\\WeChat'
      promptInput.dispatchEvent(new Event('input'))
      promptInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true }))
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-prompt-input"]')).not.toBeNull()

      // Normal Enter submits prompt value and restores focus to original triggerBtn
      promptInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
      expect(await pPrompt).toBe('D:\\WeChat')
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()
      expect(document.activeElement).toBe(triggerBtn)

      // Escape cancels confirm with false
      const pEsc = appConfirm('继续吗？')
      await nextTick()
      await nextTick()
      const dialog2 = document.querySelector('[data-testid="app-dialog-host"]')
      dialog2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(await pEsc).toBe(false)
      await nextTick()

      // App lock immediately cancels pending alert & confirm dialogs
      const pLockedConfirm = appConfirm('敏感草稿发送确认')
      const pLockedAlert = appAlert('敏感提示')
      await nextTick()
      await nextTick()
      for (const cb of [...lockListeners]) cb(true)
      expect(await pLockedConfirm).toBe(false)
      expect(await pLockedAlert).toBeUndefined()
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-host"]')).toBeNull()
    } finally {
      triggerBtn.remove()
    }
  })

  it('UX-08 #2 static guard: zero native window.alert / window.confirm / window.prompt calls remain in production frontend sources', () => {
    const scanDirs = ['components', 'composables', 'pages', 'lib', 'utils', 'stores', 'plugins', 'layouts']
    const violations = []
    const nativePattern = /\b(?:window|globalThis)\.(?:alert|confirm|prompt)\s*\(/g

    const walk = (dir) => {
      if (!fs.existsSync(dir)) return
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name)
        if (entry.isDirectory()) {
          walk(full)
        } else if (/\.(?:js|ts|vue|mjs|cjs)$/.test(entry.name)) {
          const content = fs.readFileSync(full, 'utf8')
          if (nativePattern.test(content)) {
            violations.push(path.relative(FRONTEND_ROOT, full))
          }
          nativePattern.lastIndex = 0
        }
      }
    }
    for (const d of scanDirs) walk(path.join(FRONTEND_ROOT, d))
    const appVue = fs.readFileSync(path.join(FRONTEND_ROOT, 'app.vue'), 'utf8')
    if (nativePattern.test(appVue)) violations.push('app.vue')

    expect(violations).toEqual([])
  })

  it('CODE-06 #2: useAccountRecordList enforces keyword debounce, cross-generation append guard, account mismatch protection, 423 clearing, and post-unmount abort', async () => {
    vi.useFakeTimers()
    const selectedAccount = ref('alice')
    const isSuspended = ref(false)
    const kindFilter = ref('all')
    const chatAccounts = { ensureLoaded: vi.fn(async () => true) }
    const privacyStore = { init: vi.fn() }
    const fetchPage = vi.fn(async ({ account, offset }) => ({
      account,
      snapshotGeneration: offset === 0 ? 'gen-1' : 'gen-2',
      items: [{ id: `${account}-${offset}` }],
      total: 2,
      hasMore: offset === 0,
    }))

    let state
    const host = track(mount(defineComponent({
      setup() {
        state = useAccountRecordList({
          api: {},
          chatAccounts,
          selectedAccount,
          privacyStore,
          isSuspended,
          pageSize: 20,
          filterRefs: [kindFilter],
          fetchPage,
          snapshotChangeMessage: '快照已变化，请刷新',
          loadErrorMessage: '加载失败',
        })
        return () => h('div')
      },
    })))
    await flushPromises()
    expect(state.items.value).toEqual([{ id: 'alice-0' }])
    expect(state.hasMore.value).toBe(true)

    // Cross-generation append refuses stale merge and resets with error
    await state.loadItems({ append: true })
    await flushPromises()
    expect(state.items.value).toEqual([])
    expect(state.error.value).toBe('快照已变化，请刷新')

    // Keyword debounce reloads once after 250ms
    fetchPage.mockResolvedValueOnce({ account: 'alice', snapshotGeneration: 'gen-2', items: [{ id: 'kw-1' }], total: 1, hasMore: false })
    state.keyword.value = 'a'
    state.keyword.value = 'ab'
    vi.advanceTimersByTime(249)
    expect(fetchPage).toHaveBeenCalledTimes(2)
    vi.advanceTimersByTime(1)
    await flushPromises()
    expect(fetchPage).toHaveBeenCalledTimes(3)
    expect(state.items.value).toEqual([{ id: 'kw-1' }])

    // HTTP 423 clears items and surfaces detail
    fetchPage.mockRejectedValueOnce(Object.assign(new Error('locked'), { status: 423, data: { detail: '应用已锁定' } }))
    kindFilter.value = 'transfer'
    await flushPromises()
    expect(state.items.value).toEqual([])
    expect(state.error.value).toBe('应用已锁定')

    // Unmount aborts any in-flight request
    let pendingSignal
    fetchPage.mockImplementationOnce(({ signal }) => {
      pendingSignal = signal
      return new Promise(() => {})
    })
    void state.loadItems()
    await flushPromises()
    expect(pendingSignal?.aborted).toBe(false)
    host.unmount()
    expect(pendingSignal?.aborted).toBe(true)
  })

  it('CODE-06 #3: ContactProfileCard surfaces clipboard failure instead of silently reporting copied state', async () => {
    const alertSpy = vi.spyOn(appDialog, 'alert').mockResolvedValue(undefined)
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {})
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(new Error('剪贴板被拒'))

    const card = track(mount(ContactProfileCard, {
      props: {
        state: reactive({
          privacyMode: false,
          contactProfileCardOpen: true,
          contactProfileCardStyle: {},
          contactProfileCardLoading: false,
          contactProfileCardError: '',
          contactProfileResolvedUsername: 'wxid_demo',
          contactProfileResolvedName: '测试联系人',
          contactProfileResolvedAvatar: '',
          contactProfileResolvedGender: '',
          contactProfileResolvedAlias: 'alias_demo',
          contactProfileResolvedRegion: '',
          contactProfileResolvedSignature: '',
          contactProfileResolvedNickname: '',
          contactProfileResolvedSource: '',
          contactProfileResolvedAddTime: '',
          contactProfileResolvedCommonChatrooms: [],
          contactProfileResolvedCommonChatroomCount: 0,
          contactProfileVerifications: [],
          contactProfileVerificationsLoading: false,
          contactProfileVerificationsError: '',
          onContactCardMouseEnter: vi.fn(),
          onContactCardMouseLeave: vi.fn(),
          closeContactProfileCard: vi.fn(),
          canOpenSessionDetailForContact: () => false,
        }),
      },
      global: {
        mocks: { $router: { push: vi.fn() } },
      },
    }))

    await card.vm.copyContactProfileText('alias_demo', 'alias')
    await flushPromises()
    expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('剪贴板被拒'))
    expect(warnSpy).toHaveBeenCalled()
    expect(card.vm.copiedField).toBe('')
  })

  it('UX-08 #1 review fixes: cross-conversation locateSearchHit succeeds while snapshot update is pending, and concurrent applyPendingUpdate calls coalesce into a single refresh', async () => {
    const account = ref('acc')
    const contact = ref({ username: 'alice', name: 'Alice' })
    const searchContext = ref(createEmptySearchContext())
    let statusResp = makeStatus({ revision: 1, generation: 'g1' })
    let subHandlers = null
    let statusDelayResolve = null

    const api = {
      getSnapshotRefreshStatus: vi.fn(() => {
        if (statusDelayResolve) {
          return new Promise((resolve) => {
            const cb = statusDelayResolve
            statusDelayResolve = null
            cb(() => resolve(statusResp))
          })
        }
        return Promise.resolve(statusResp)
      }),
      subscribeSnapshotRefresh: vi.fn((opts) => {
        subHandlers = opts
        return { close: vi.fn(), readyState: 1 }
      }),
      startSnapshotRefresh: vi.fn(async () => statusResp),
      stopSnapshotRefresh: vi.fn(async () => statusResp),
      refreshSnapshotOnce: vi.fn(async () => statusResp),
      listChatMessages: vi.fn(async ({ username }) => ({
        snapshotGeneration: statusResp.generation,
        total: 1,
        hasMore: false,
        messages: [makeMessage(`${statusResp.generation}:${username}:latest`)],
      })),
      getChatMessagesAround: vi.fn(async ({ username, anchor_id }) => ({
        snapshotGeneration: statusResp.generation,
        messages: [makeMessage(anchor_id, `located-${username}`)],
        anchorId: anchor_id,
        anchorIndex: 0,
      })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
    }

    const onPublishedSpy = vi.fn(async ({ signal }) => {
      await search.refreshSnapshotWindow({ signal })
    })
    let messages, search, snapshot
    const selectContact = vi.fn(async (nextContact, options = {}) => {
      if (searchContext.value?.active && searchContext.value.username !== nextContact.username) {
        await search.exitSearchContext({ applyPending: false })
      }
      contact.value = nextContact
      if (!options.skipLoadMessages && snapshot.hasPendingUpdate.value && !search.isViewingSearchResults()) {
        await snapshot.applyPendingUpdate()
      }
    })

    track(mount(defineComponent({
      setup() {
        messages = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount: account,
          selectedContact: contact,
          privacyMode: ref(false),
          searchContext,
          onSnapshotChanged: () => snapshot.refreshView(),
        })
        search = useChatSearch({
          api,
          contacts: ref([
            { username: 'alice', name: 'Alice' },
            { username: 'bob', name: 'Bob' },
          ]),
          selectedAccount: account,
          selectedContact: contact,
          privacyMode: ref(false),
          searchContext,
          selectContact,
          ...messages,
          hasPendingSnapshotUpdate: () => Boolean(snapshot?.hasPendingUpdate?.value),
          onApplyPendingSnapshotUpdate: () => snapshot?.applyPendingUpdate?.(),
          onSnapshotChanged: () => snapshot.refreshView(),
        })
        snapshot = useSnapshotRefresh({
          api,
          selectedAccount: account,
          active: ref(true),
          getDisplayedGeneration: () => messages.messagesMeta.value[contact.value?.username]?.snapshotGeneration ?? null,
          shouldDeferViewUpdate: () => search.isBrowsingHistoryOrSearch(),
          onDeferred: () => search.deferSnapshotWindow(),
          onPublished: onPublishedSpy,
        })
        return () => h('div')
      },
    })))
    await flushPromises()

    // Active searchContext in alice + messageSearchOpen with cross-chat results, then g2 arrives and defers.
    search.messageSearchOpen.value = true
    search.messageSearchQuery.value = '合同'
    search.messageSearchResults.value = [{ id: 'bob-hit-1', username: 'bob', content: '合同附件' }]
    searchContext.value = {
      ...createEmptySearchContext(),
      active: true,
      username: 'alice',
      anchorId: 'alice-old',
      hasMoreBefore: true,
      hasMoreAfter: true,
      savedMessages: [makeMessage('g1:alice')],
      savedMeta: { total: 10, hasMore: true, snapshotGeneration: 'g1' },
    }
    statusResp = makeStatus({ revision: 2, generation: 'g2' })
    subHandlers.onChange()
    await flushPromises()
    expect(snapshot.hasPendingUpdate.value).toBe(true)

    // Clicking a search hit in bob MUST succeed without aborting or wiping search results.
    await search.locateSearchHit({ id: 'bob-hit-1', username: 'bob', conversationName: 'Bob' })
    await flushPromises()
    expect(contact.value.username).toBe('bob')
    expect(searchContext.value.active).toBe(true)
    expect(searchContext.value.username).toBe('bob')
    expect(searchContext.value.anchorId).toBe('bob-hit-1')
    expect(messages.messages.value.map((m) => m.id)).toEqual(['bob-hit-1'])
    expect(search.messageSearchResults.value).toHaveLength(1)
    expect(onPublishedSpy).not.toHaveBeenCalled()

    // Now test concurrent applyPendingUpdate calls coalesce to ONE refresh.
    let releaseStatus
    statusDelayResolve = (fn) => { releaseStatus = fn }
    const p1 = snapshot.applyPendingUpdate()
    expect(snapshot.applyingPendingUpdate.value).toBe(true)
    const p2 = snapshot.applyPendingUpdate()
    expect(p2).toBe(p1)
    releaseStatus()
    await Promise.all([p1, p2])
    await flushPromises()
    expect(snapshot.applyingPendingUpdate.value).toBe(false)
    expect(snapshot.hasPendingUpdate.value).toBe(false)
    expect(onPublishedSpy).toHaveBeenCalledTimes(1)
  })

  it('UX-08 #2 review fixes: AppDialogHost ignores drag-select backdrop release & IME native cancel, wins capture Escape, and async callers prevent duplicate confirms/post-unmount writes', async () => {
    // 1. AppDialogHost drag-select & IME cancel & capture Escape ordering
    const lowerBubbleEsc = vi.fn()
    document.addEventListener('keydown', lowerBubbleEsc)
    try {
      track(mount(AppDialogHost, { attachTo: document.body }))
      const p1 = appConfirm('拖拽选中测试消息')
      await nextTick()
      await nextTick()

      const dialog = document.querySelector('[data-testid="app-dialog-host"]')
      const msgEl = document.querySelector('[data-testid="app-dialog-message"]')
      // Pointer down inside content, then click released on <dialog> self -> MUST NOT cancel
      msgEl.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      dialog.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

      // Native dialog cancel event during active IME composition -> MUST NOT cancel
      dialog.dispatchEvent(new Event('compositionstart', { bubbles: true }))
      dialog.dispatchEvent(new Event('cancel', { bubbles: false, cancelable: true }))
      dialog.dispatchEvent(new Event('compositionend', { bubbles: true }))
      await nextTick()
      expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

      // Genuine backdrop click (pointerdown on dialog self + click on dialog self) -> cancels
      dialog.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      dialog.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      expect(await p1).toBe(false)
      await nextTick()

      // Document-level Escape when focus is outside <dialog> is intercepted in capture phase before bubble listeners
      const p2 = appConfirm('全局 Esc 拦截测试')
      await nextTick()
      await nextTick()
      document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
      expect(await p2).toBe(false)
      expect(lowerBubbleEsc).not.toHaveBeenCalled()
      await nextTick()
    } finally {
      document.removeEventListener('keydown', lowerBubbleEsc)
    }

    // 2. Async confirm re-entrancy & post-unmount guard (AiWaitingTasks)
    let resolveConfirm
    const confirmSpy = vi.spyOn(appDialog, 'confirm').mockImplementation(() => new Promise((r) => { resolveConfirm = r }))
    const request = vi.fn(async (path) => (path === '/waiting' ? [
      { kind: 'job', id: 'w1', proof: 'p1', account: 'acc', label: '摘要', scope: '好友', destination: 'DeepSeek' },
    ] : {}))
    vi.stubGlobal('useAiApi', () => ({ request }))

    const w = track(mount(AiWaitingTasks, { props: { account: 'acc', version: 1 } }))
    const details = w.get('details')
    details.element.open = true
    await details.trigger('toggle')
    await flushPromises()

    const confirmBtn = w.findAll('button').find((b) => b.text().includes('确认处理此项'))
    expect(confirmBtn).toBeTruthy()
    // Double-clicking while first confirm is pending must only enqueue ONE confirm dialog.
    await confirmBtn.trigger('click')
    await confirmBtn.trigger('click')
    expect(confirmSpy).toHaveBeenCalledTimes(1)

    // Unmounting BEFORE user clicks confirm must prevent POST /waiting/confirm from firing!
    w.unmount()
    resolveConfirm(true)
    await flushPromises()
    expect(request.mock.calls.filter(([p]) => p === '/waiting/confirm')).toHaveLength(0)
  })

  it('CODE-06 #2 review fixes: useAccountRecordList survives initial ensureLoaded rejection and drops stale ensureLoaded waiters', async () => {
    const selectedAccount = ref('alice')
    const isSuspended = ref(false)
    let failEnsure = true
    const chatAccounts = {
      ensureLoaded: vi.fn(async () => {
        if (failEnsure) throw new Error('账号接口暂不可用')
        return true
      }),
    }
    const privacyStore = { init: vi.fn() }
    const fetchPage = vi.fn(async ({ account }) => ({
      account,
      snapshotGeneration: 'gen-1',
      items: [{ id: `${account}-ok` }],
      total: 1,
      hasMore: false,
    }))

    let state
    track(mount(defineComponent({
      setup() {
        state = useAccountRecordList({
          api: {},
          chatAccounts,
          selectedAccount,
          privacyStore,
          isSuspended,
          fetchPage,
          loadErrorMessage: '加载失败',
        })
        return () => h('div')
      },
    })))
    await flushPromises()
    expect(state.error.value).toBe('账号接口暂不可用')
    expect(fetchPage).not.toHaveBeenCalled()

    // Once backend recovers and account switches or unlocks, initialized MUST be true so reload works!
    failEnsure = false
    selectedAccount.value = 'bob'
    await flushPromises()
    expect(fetchPage).toHaveBeenCalledTimes(1)
    expect(state.items.value).toEqual([{ id: 'bob-ok' }])
    expect(state.error.value).toBe('')
  })

  it('UX-08 #1 selectContact fallback: switching conversations with a pending snapshot never leaves target blank when paused, failing, or aborted, and avoids duplicate loads when healthy', async () => {
    const chatPageSource = fs.readFileSync(path.join(FRONTEND_ROOT, 'pages/chat/[[username]].vue'), 'utf8')
    const scriptContent = parseSfc(chatPageSource).descriptor.scriptSetup.content
    const selectBlock = scriptContent.slice(
      scriptContent.indexOf('const runMessageLoad ='),
      scriptContent.indexOf('const applyRouteSelection ='),
    )
    const onPublishedStart = scriptContent.indexOf('onPublished: async ({ account, signal }) => {')
    const onPublishedEnd = scriptContent.indexOf('\n})\nconst lastSyncSuccessAt', onPublishedStart)
    const onPublishedExpr = scriptContent.slice(onPublishedStart + 'onPublished: '.length, onPublishedEnd)

    const buildHarness = () => {
      const account = ref('acc')
      const contact = ref({ username: 'alice', name: 'Alice' })
      const searchContext = ref(createEmptySearchContext())
      const chatPageActive = ref(true)
      const snapshotRefreshReady = ref(true)
      const mediaSuspended = ref(false)
      const isPopoutMode = ref(false)
      const lookup = ref(null)
      const routeUsername = ref('alice')
      const lastSyncNewCount = ref(0)
      const lastSyncSuccessAt = ref(0)
      let statusResp = makeStatus({ revision: 1, generation: 'g1' })
      let statusError = null
      let statusGate = null
      let messageGate = null
      let subHandlers = null

      const api = {
        getSnapshotRefreshStatus: vi.fn(() => {
          if (statusGate) {
            return new Promise((resolve, reject) => {
              const gate = statusGate
              statusGate = null
              gate({ resolve: (override) => resolve(override ?? statusResp), reject })
            })
          }
          if (statusError) {
            const err = statusError
            statusError = null
            return Promise.reject(err)
          }
          return Promise.resolve(statusResp)
        }),
        subscribeSnapshotRefresh: vi.fn((opts) => {
          subHandlers = opts
          return { close: vi.fn(), readyState: 1 }
        }),
        startSnapshotRefresh: vi.fn(async () => statusResp),
        stopSnapshotRefresh: vi.fn(async () => statusResp),
        refreshSnapshotOnce: vi.fn(async () => statusResp),
        listChatMessages: vi.fn(({ username, signal }) => {
          const buildResp = () => ({
            snapshotGeneration: statusResp.generation,
            total: 1,
            hasMore: false,
            messages: [makeMessage(`${statusResp.generation}:${username}:msg`, `hello-${username}`)],
          })
          if (messageGate) {
            return new Promise((resolve, reject) => {
              const gate = messageGate
              messageGate = null
              signal?.addEventListener('abort', () => reject(Object.assign(new Error('Aborted'), { name: 'AbortError' })), { once: true })
              gate({ resolve: () => resolve(buildResp()), reject })
            })
          }
          return Promise.resolve(buildResp())
        }),
        getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      }

      const refreshSessionsForSelectedAccount = vi.fn(async () => {})
      const groupPins = { refresh: vi.fn() }
      let messages, search, snapshot, wired

      track(mount(defineComponent({
        setup() {
          messages = useChatMessages({
            api,
            apiBase: '/api',
            selectedAccount: account,
            selectedContact: contact,
            privacyMode: ref(false),
            searchContext,
            onSnapshotChanged: () => snapshot.refreshView(),
          })

          // Wire the real selectContact + onPublished definitions from pages/chat/[[username]].vue.
          const factory = new Function(
            'deps',
            `
              let {
                isPopoutMode, chatAccounts, selectedAccount, selectedContact, searchContext,
                chatPageActive, lookup, savedScrollPositions, firstSelectContactLogged,
                firstLoadMessagesLogged, messageLoadSequence, selectionLoad, messages,
                waitForNextPaint, loadMessages, logChatBootstrap, routeUsername, navigateTo,
                buildChatPath, snapshotRefreshReady, mediaSuspended, lastSyncNewCount,
                lastSyncSuccessAt, groupPins, refreshSessionsForSelectedAccount
              } = deps
              const nextMessageLoadToken = () => ++messageLoadSequence
              let exitSearchContext = (...args) => deps.searchState.exitSearchContext(...args)
              const getSearchState = () => deps.searchState
              const getSnapshotRefresh = () => deps.snapshotRefresh
              let searchState = new Proxy({}, { get: (_, prop) => getSearchState()?.[prop] })
              let snapshotRefresh = new Proxy({}, { get: (_, prop) => getSnapshotRefresh()?.[prop] })
              ${selectBlock}
              const onPublished = ${onPublishedExpr}
              return {
                selectContact,
                onPublished,
                getSelectionLoad: () => selectionLoad,
              }
            `,
          )

          const deps = {
            isPopoutMode,
            chatAccounts: { sessionTarget: null },
            selectedAccount: account,
            selectedContact: contact,
            searchContext,
            chatPageActive,
            lookup,
            savedScrollPositions: [],
            firstSelectContactLogged: false,
            firstLoadMessagesLogged: false,
            messageLoadSequence: 0,
            selectionLoad: null,
            messages: messages.messages,
            waitForNextPaint: async () => {},
            loadMessages: messages.loadMessages,
            logChatBootstrap: () => {},
            routeUsername,
            navigateTo: vi.fn(async () => {}),
            buildChatPath: (u) => `/chat/${u}`,
            snapshotRefreshReady,
            mediaSuspended,
            lastSyncNewCount,
            lastSyncSuccessAt,
            groupPins,
            refreshSessionsForSelectedAccount,
            searchState: null,
            snapshotRefresh: null,
          }
          wired = factory(deps)

          search = useChatSearch({
            api,
            contacts: ref([
              { username: 'alice', name: 'Alice' },
              { username: 'bob', name: 'Bob' },
              { username: 'charlie', name: 'Charlie' },
            ]),
            selectedAccount: account,
            selectedContact: contact,
            privacyMode: ref(false),
            searchContext,
            selectContact: wired.selectContact,
            ...messages,
            hasPendingSnapshotUpdate: () => Boolean(snapshot?.hasPendingUpdate?.value),
            onApplyPendingSnapshotUpdate: () => snapshot?.applyPendingUpdate?.(),
            onSnapshotChanged: () => snapshot.refreshView(),
          })
          deps.searchState = search

          snapshot = useSnapshotRefresh({
            api,
            selectedAccount: account,
            active: computed(() => chatPageActive.value && snapshotRefreshReady.value),
            getDisplayedGeneration: () => messages.messagesMeta.value[contact.value?.username]?.snapshotGeneration ?? null,
            shouldDeferViewUpdate: () => search.isBrowsingHistoryOrSearch(),
            onDeferred: () => search.deferSnapshotWindow(),
            onPublished: wired.onPublished,
          })
          deps.snapshotRefresh = snapshot
          return () => h('div')
        },
      })))

      const container = document.createElement('div')
      Object.defineProperties(container, {
        scrollHeight: { value: 1200, configurable: true },
        clientHeight: { value: 400, configurable: true },
      })
      container.scrollTop = 100
      messages.messageContainerRef.value = container
      messages.allMessages.value = { alice: [makeMessage('g1:alice:old', 'old')] }
      messages.messagesMeta.value = { alice: { total: 20, hasMore: true, snapshotGeneration: 'g1' } }
      messages.updateJumpToBottomState()

      const triggerPendingUpdate = async (revision, generation) => {
        statusResp = makeStatus({ revision, generation })
        subHandlers.onChange()
        await flushPromises()
        expect(snapshot.hasPendingUpdate.value).toBe(true)
      }

      return {
        api,
        contact,
        messages,
        search,
        searchContext,
        snapshot,
        container,
        refreshSessionsForSelectedAccount,
        selectContact: wired.selectContact,
        getSelectionLoad: wired.getSelectionLoad,
        triggerPendingUpdate,
        setStatusResp: (resp) => { statusResp = resp },
        setStatusError: (err) => { statusError = err },
        setStatusGate: (fn) => { statusGate = fn },
        setMessageGate: (fn) => { messageGate = fn },
        emitSseChange: () => subHandlers.onChange(),
        emitSseError: (err) => subHandlers.onError(err),
      }
    }

    // Case 1: snapshotRefresh.paused === true while hasPendingUpdate is true -> falls back directly to runMessageLoad.
    {
      const h1 = buildHarness()
      await flushPromises()
      await h1.triggerPendingUpdate(2, 'g2')
      h1.snapshot.paused.value = true

      await h1.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h1.getSelectionLoad()
      await flushPromises()

      expect(h1.contact.value.username).toBe('bob')
      expect(h1.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h1.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // Case 2: getSnapshotRefreshStatus throws inside applyPendingUpdate -> falls back to runMessageLoad, never blank.
    {
      const h2 = buildHarness()
      await flushPromises()
      await h2.triggerPendingUpdate(2, 'g2')
      h2.setStatusError(new Error('状态接口暂时不可用'))

      await h2.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h2.getSelectionLoad()
      await flushPromises()

      expect(h2.contact.value.username).toBe('bob')
      expect(h2.snapshot.paused.value).toBe(true)
      expect(h2.snapshot.error.value).toContain('状态接口暂时不可用')
      expect(h2.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h2.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // Case 3: Healthy applyPendingUpdate succeeds -> loads bob ONCE via onPublished (no duplicate listChatMessages).
    {
      const h3 = buildHarness()
      await flushPromises()
      await h3.triggerPendingUpdate(2, 'g2')

      await h3.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h3.getSelectionLoad()
      await flushPromises()

      expect(h3.contact.value.username).toBe('bob')
      expect(h3.snapshot.hasPendingUpdate.value).toBe(false)
      expect(h3.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h3.api.listChatMessages).toHaveBeenCalledTimes(1)
      expect(h3.refreshSessionsForSelectedAccount).toHaveBeenCalledTimes(1)
    }

    // Case 4: SSE onError aborts onPublished mid-flight -> selectContact still falls back and loads bob.
    {
      const h4 = buildHarness()
      await flushPromises()
      await h4.triggerPendingUpdate(2, 'g2')
      let abortGateReady
      h4.setMessageGate((gate) => { abortGateReady = gate })

      await h4.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await flushPromises()
      expect(abortGateReady).toBeTruthy()
      // SSE disconnects and cancels onPublished's signal while listChatMessages is in flight.
      h4.emitSseError(new Error('SSE 断开'))
      await h4.getSelectionLoad()
      await flushPromises()

      expect(h4.contact.value.username).toBe('bob')
      expect(h4.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
    }

    // Case 5: Rapid switch alice -> bob -> charlie while bob's applyPendingUpdate is pending and fails -> charlie wins, no stale bob load.
    {
      const h5 = buildHarness()
      await flushPromises()
      await h5.triggerPendingUpdate(2, 'g2')
      let rejectBobStatus
      h5.setStatusGate(({ reject }) => { rejectBobStatus = reject })

      await h5.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      const bobSelectionLoad = h5.getSelectionLoad()
      await h5.selectContact({ username: 'charlie', name: 'Charlie' }, { syncRoute: false })
      const charlieSelectionLoad = h5.getSelectionLoad()
      rejectBobStatus(new Error('状态检查超时'))
      await Promise.all([bobSelectionLoad, charlieSelectionLoad])
      await flushPromises()

      expect(h5.contact.value.username).toBe('charlie')
      expect(h5.messages.messages.value.map((m) => m.id)).toEqual(['g2:charlie:msg'])
      expect(h5.api.listChatMessages.mock.calls.every(([params]) => params.username === 'charlie')).toBe(true)
    }

    // Case 6: onPublished loads bob successfully, then refreshSessionsForSelectedAccount throws -> no duplicate listChatMessages call.
    {
      const h6 = buildHarness()
      await flushPromises()
      await h6.triggerPendingUpdate(2, 'g2')
      h6.refreshSessionsForSelectedAccount.mockRejectedValueOnce(new Error('会话列表刷新失败'))

      await h6.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h6.getSelectionLoad()
      await flushPromises()

      expect(h6.contact.value.username).toBe('bob')
      expect(h6.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h6.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // Case 7: onPublished attempts listChatMessages for bob and it fails with 500 -> preserves messagesError without implicit retry.
    {
      const h7 = buildHarness()
      await flushPromises()
      await h7.triggerPendingUpdate(2, 'g2')
      vi.spyOn(console, 'error').mockImplementation(() => {})
      h7.api.listChatMessages.mockRejectedValueOnce(new Error('消息读取 500'))

      await h7.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h7.getSelectionLoad()
      await flushPromises()

      expect(h7.contact.value.username).toBe('bob')
      expect(h7.messages.messagesError.value).toContain('消息读取 500')
      expect(h7.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // Case 8: Rapid switch alice -> bob -> charlie while bob's applyPendingUpdate is in flight and SUCCEEDS -> coalesces and loads charlie ONCE (zero abort thrash).
    {
      const h8 = buildHarness()
      await flushPromises()
      await h8.triggerPendingUpdate(2, 'g2')
      let resolveBobStatus
      h8.setStatusGate(({ resolve }) => { resolveBobStatus = resolve })

      await h8.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      const bobSelectionLoad = h8.getSelectionLoad()
      await h8.selectContact({ username: 'charlie', name: 'Charlie' }, { syncRoute: false })
      const charlieSelectionLoad = h8.getSelectionLoad()
      expect(h8.api.listChatMessages).toHaveBeenCalledTimes(0)

      resolveBobStatus()
      await Promise.all([bobSelectionLoad, charlieSelectionLoad])
      await flushPromises()

      expect(h8.contact.value.username).toBe('charlie')
      expect(h8.snapshot.hasPendingUpdate.value).toBe(false)
      expect(h8.messages.messages.value.map((m) => m.id)).toEqual(['g2:charlie:msg'])
      expect(h8.api.listChatMessages).toHaveBeenCalledTimes(1)
      expect(h8.api.listChatMessages.mock.calls[0][0].username).toBe('charlie')
    }

    // Case 9: manualRefreshPending === true && waitingForManualRefresh === true (source_busy/running) while hasPendingUpdate is true -> applyPendingUpdate resolves false and selectContact falls back to runMessageLoad.
    {
      const h9 = buildHarness()
      await flushPromises()
      await h9.triggerPendingUpdate(2, 'g2')

      // Trigger manual refresh while backend reports running: true (canApplyView === false).
      h9.setStatusResp(makeStatus({ revision: 2, generation: 'g2', running: true, phase: 'running' }))
      h9.api.refreshSnapshotOnce.mockResolvedValueOnce(makeStatus({ revision: 2, generation: 'g2', running: true, phase: 'running' }))
      await h9.snapshot.refreshOnce()
      await flushPromises()
      expect(h9.snapshot.manualRefreshing.value).toBe(true)
      expect(h9.snapshot.hasPendingUpdate.value).toBe(true)

      await h9.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      await h9.getSelectionLoad()
      await flushPromises()

      expect(h9.contact.value.username).toBe('bob')
      expect(h9.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h9.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // Case 10: In-flight background status poll + selectContact (after exiting searchContext) applies pending update ONCE without a redundant second onPublished pass, while preserving a concurrent SSE onChange.
    {
      const h10 = buildHarness()
      await flushPromises()
      h10.container.scrollTop = 800
      h10.messages.updateJumpToBottomState()
      h10.searchContext.value = {
        ...createEmptySearchContext(),
        active: true,
        username: 'alice',
        savedMessages: [makeMessage('g1:alice:old')],
        savedMeta: { total: 20, hasMore: true, snapshotGeneration: 'g1' },
      }
      await h10.triggerPendingUpdate(2, 'g2')

      let resolveBgPoll
      h10.setStatusGate(({ resolve }) => { resolveBgPoll = resolve })
      h10.emitSseChange() // Starts background request(false, false) inFlight

      await h10.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      const selLoad = h10.getSelectionLoad()
      const statusCallsBefore = h10.api.getSnapshotRefreshStatus.mock.calls.length
      resolveBgPoll()
      await selLoad
      await flushPromises()

      expect(h10.contact.value.username).toBe('bob')
      expect(h10.messages.messages.value.map((m) => m.id)).toEqual(['g2:bob:msg'])
      expect(h10.api.listChatMessages).toHaveBeenCalledTimes(1)
      expect(h10.refreshSessionsForSelectedAccount).toHaveBeenCalledTimes(1)
      expect(h10.api.getSnapshotRefreshStatus.mock.calls.length).toBe(statusCallsBefore)
    }

    // Case 11: SSE onChange for g3 arrives AFTER applyPendingUpdate queued behind inFlight g2 -> g3 is NOT dropped.
    {
      const h11 = buildHarness()
      await flushPromises()
      h11.container.scrollTop = 800
      h11.messages.updateJumpToBottomState()
      h11.searchContext.value = {
        ...createEmptySearchContext(),
        active: true,
        username: 'alice',
        savedMessages: [makeMessage('g1:alice:old')],
        savedMeta: { total: 20, hasMore: true, snapshotGeneration: 'g1' },
      }
      await h11.triggerPendingUpdate(2, 'g2')

      let resolveBgPoll
      h11.setStatusGate(({ resolve }) => { resolveBgPoll = resolve })
      h11.emitSseChange() // Starts background request inFlight for g2

      await h11.selectContact({ username: 'bob', name: 'Bob' }, { syncRoute: false })
      const selLoad = h11.getSelectionLoad()
      const statusCallsBefore = h11.api.getSnapshotRefreshStatus.mock.calls.length
      // Now a newer g3 SSE notification arrives while g2 status is still inFlight!
      h11.setStatusResp(makeStatus({ revision: 3, generation: 'g3' }))
      h11.emitSseChange()

      resolveBgPoll(makeStatus({ revision: 2, generation: 'g2' }))
      await selLoad
      await flushPromises()

      expect(h11.contact.value.username).toBe('bob')
      expect(h11.snapshot.hasPendingUpdate.value).toBe(false)
      expect(h11.api.getSnapshotRefreshStatus.mock.calls.length).toBeGreaterThan(statusCallsBefore)
      expect(h11.messages.messages.value.map((m) => m.id)).toEqual(['g3:bob:msg'])
    }
  })

  it('UX-08 #1 exitSearchContext & jump-to-latest fallbacks: never strands anchor slice when applyPendingUpdate fails/paused or pendingUpdate is cleared after deferSnapshotWindow, and avoids implicit retry on 500', async () => {
    const buildSearchHarness = () => {
      const account = ref('acc')
      const contact = ref({ username: 'alice', name: 'Alice' })
      const searchContext = ref(createEmptySearchContext())
      let statusResp = makeStatus({ revision: 1, generation: 'g1' })
      let statusError = null
      let subHandlers = null

      const api = {
        getSnapshotRefreshStatus: vi.fn(() => {
          if (statusError) {
            const err = statusError
            statusError = null
            return Promise.reject(err)
          }
          return Promise.resolve(statusResp)
        }),
        subscribeSnapshotRefresh: vi.fn((opts) => {
          subHandlers = opts
          return { close: vi.fn(), readyState: 1 }
        }),
        startSnapshotRefresh: vi.fn(async () => statusResp),
        stopSnapshotRefresh: vi.fn(async () => statusResp),
        refreshSnapshotOnce: vi.fn(async () => statusResp),
        listChatMessages: vi.fn(async ({ username }) => ({
          snapshotGeneration: statusResp.generation,
          total: 2,
          hasMore: true,
          messages: [makeMessage(`${statusResp.generation}:${username}:latest`, `latest-${username}`)],
        })),
        getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      }

      let messages, search, snapshot
      track(mount(defineComponent({
        setup() {
          messages = useChatMessages({
            api,
            apiBase: '/api',
            selectedAccount: account,
            selectedContact: contact,
            privacyMode: ref(false),
            searchContext,
            onSnapshotChanged: () => snapshot.refreshView(),
          })
          search = useChatSearch({
            api,
            contacts: ref([{ username: 'alice', name: 'Alice' }]),
            selectedAccount: account,
            selectedContact: contact,
            privacyMode: ref(false),
            searchContext,
            selectContact: vi.fn(),
            ...messages,
            hasPendingSnapshotUpdate: () => Boolean(snapshot?.hasPendingUpdate?.value),
            onApplyPendingSnapshotUpdate: () => snapshot?.applyPendingUpdate?.(),
            onSnapshotChanged: () => snapshot.refreshView(),
          })
          snapshot = useSnapshotRefresh({
            api,
            selectedAccount: account,
            active: ref(true),
            getDisplayedGeneration: () => messages.messagesMeta.value[contact.value?.username]?.snapshotGeneration ?? null,
            shouldDeferViewUpdate: () => search.isBrowsingHistoryOrSearch(),
            onDeferred: () => search.deferSnapshotWindow(),
            onPublished: async ({ signal }) => {
              await search.refreshSnapshotWindow({ signal })
            },
          })
          return () => h('div')
        },
      })))

      const enterAnchorAndDefer = async (revision = 2, generation = 'g2') => {
        messages.allMessages.value = { alice: [makeMessage('anchor-2023', 'historical-anchor')] }
        messages.messagesMeta.value = { alice: { total: 1, hasMore: false, snapshotGeneration: 'g1' } }
        searchContext.value = {
          ...createEmptySearchContext(),
          active: true,
          username: 'alice',
          anchorId: 'anchor-2023',
          hasMoreBefore: true,
          hasMoreAfter: true,
          savedMessages: [makeMessage('g1:alice:saved')],
          savedMeta: { total: 20, hasMore: true, snapshotGeneration: 'g1' },
        }
        statusResp = makeStatus({ revision, generation })
        subHandlers.onChange()
        await flushPromises()
        expect(snapshot.hasPendingUpdate.value).toBe(true)
        expect(searchContext.value.savedMessages).toBeNull()
      }

      return {
        api,
        messages,
        search,
        searchContext,
        snapshot,
        enterAnchorAndDefer,
        setStatusError: (err) => { statusError = err },
        emitSseError: (err) => subHandlers.onError(err),
      }
    }

    // 1. getSnapshotRefreshStatus throws during exitSearchContext -> falls back to refreshSelectedMessages, never stranded on anchor-2023.
    {
      const h1 = buildSearchHarness()
      await flushPromises()
      await h1.enterAnchorAndDefer(2, 'g2')
      h1.setStatusError(new Error('状态检查失败'))

      await h1.search.exitSearchContext()
      await flushPromises()

      expect(h1.searchContext.value.active).toBe(false)
      expect(h1.messages.messages.value.map((m) => m.id)).toEqual(['g2:alice:latest'])
      expect(h1.messages.hasMoreMessages.value).toBe(true)
      expect(h1.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // 2. SSE onError clears pendingUpdate AFTER deferSnapshotWindow already wiped savedMessages -> exitSearchContext still reloads latest messages.
    {
      const h2 = buildSearchHarness()
      await flushPromises()
      await h2.enterAnchorAndDefer(2, 'g2')
      h2.emitSseError(new Error('SSE 断连'))
      expect(h2.snapshot.hasPendingUpdate.value).toBe(false)
      expect(h2.searchContext.value.savedMessages).toBeNull()

      await h2.search.exitSearchContext()
      await flushPromises()

      expect(h2.searchContext.value.active).toBe(false)
      expect(h2.messages.messages.value.map((m) => m.id)).toEqual(['g2:alice:latest'])
      expect(h2.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // 3. refreshSnapshotWindow runs listChatMessages and gets HTTP 500 -> exitSearchContext preserves messagesError without implicit retry.
    {
      const h3 = buildSearchHarness()
      await flushPromises()
      await h3.enterAnchorAndDefer(2, 'g2')
      vi.spyOn(console, 'error').mockImplementation(() => {})
      h3.api.listChatMessages.mockRejectedValueOnce(new Error('退出定位 500'))

      await h3.search.exitSearchContext()
      await flushPromises()

      expect(h3.searchContext.value.active).toBe(false)
      expect(h3.messages.messagesError.value).toContain('退出定位 500')
      expect(h3.api.listChatMessages).toHaveBeenCalledTimes(1)
    }

    // 4. ConversationPane jump-to-latest button falls back to scrollToBottom / refreshSelectedMessages when applyPendingSnapshotUpdate returns false.
    {
      const scrollToBottom = vi.fn()
      const refreshSelectedMessages = vi.fn()
      const applyPendingSnapshotUpdate = vi.fn(async () => false)
      const sc = ref(createEmptySearchContext())
      const pane = track(mount(ConversationPane, {
        props: {
          state: {
            selectedContact: ref({ username: 'alice', name: 'Alice' }),
            privacyMode: ref(false),
            isRefreshingMessages: ref(false),
            isLoadingMessages: ref(false),
            showJumpToBottom: ref(true),
            searchContext: sc,
            messageTypeFilter: ref('all'),
            messageTypeFilterOptions: [{ value: 'all', label: '全部' }],
            hasPendingSnapshotUpdate: ref(true),
            applyPendingSnapshotUpdate,
            refreshSelectedMessages,
            scrollToBottom,
            aiSidebarOpen: ref(false),
            voiceSidebarOpen: ref(false),
            resourceSidebarOpen: ref(false),
            messageSearchOpen: ref(false),
            groupMembersSidebarOpen: ref(false),
            groupAnnouncement: ref(''),
            groupAnnouncementOpen: ref(false),
            isJumpingToFirst: ref(false),
            toggleAiSidebar: vi.fn(),
            refreshChatFromWechat: vi.fn(),
            toggleVoiceSidebar: vi.fn(),
            toggleResourceSidebar: vi.fn(),
            toggleMessageSearch: vi.fn(),
            toggleGroupMembersSidebar: vi.fn(),
            openGroupAnnouncement: vi.fn(),
            closeGroupAnnouncement: vi.fn(),
            onAvatarError: vi.fn(),
          },
        },
        global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true, GroupPins: true } },
      }))

      await pane.get('.jump-to-bottom-btn').trigger('click')
      await flushPromises()
      expect(applyPendingSnapshotUpdate).toHaveBeenCalledTimes(1)
      expect(scrollToBottom).toHaveBeenCalledTimes(1)
      expect(refreshSelectedMessages).not.toHaveBeenCalled()

      sc.value = { ...createEmptySearchContext(), active: true, username: 'alice' }
      await nextTick()
      await pane.get('.jump-to-bottom-btn').trigger('click')
      await flushPromises()
      expect(applyPendingSnapshotUpdate).toHaveBeenCalledTimes(2)
      expect(refreshSelectedMessages).toHaveBeenCalledTimes(1)
    }
  })

  it('UX-08 #2 AppDialogHost IME compositionstart state blocks Escape and prompt Enter even when event.isComposing is false', async () => {
    track(mount(AppDialogHost, { attachTo: document.body }))
    const pPrompt = appPrompt('输入中文备注:', '', { title: '中文输入法测试' })
    await nextTick()
    await nextTick()

    const dialog = document.querySelector('[data-testid="app-dialog-host"]')
    const input = document.querySelector('[data-testid="app-dialog-prompt-input"]')
    expect(dialog).not.toBeNull()
    expect(input).not.toBeNull()

    // Start IME composition, then dispatch Escape & Enter with event.isComposing === false (Chromium/WebKit quirk).
    input.dispatchEvent(new Event('compositionstart', { bubbles: true }))
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', isComposing: false, bubbles: true, cancelable: true }))
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: false, bubbles: true, cancelable: true }))
    await nextTick()
    expect(document.querySelector('[data-testid="app-dialog-host"]')).not.toBeNull()

    // End composition -> normal Enter submits cleanly.
    input.value = '已确认中文'
    input.dispatchEvent(new Event('input'))
    input.dispatchEvent(new Event('compositionend', { bubbles: true }))
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: false, bubbles: true, cancelable: true }))
    expect(await pPrompt).toBe('已确认中文')
  })
})
