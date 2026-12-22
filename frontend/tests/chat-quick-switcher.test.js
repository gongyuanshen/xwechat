import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, storeToRefs } from 'pinia'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import QuickSwitcher from '~/components/chat/QuickSwitcher.vue'
import App from '../app.vue'
import { useSettingsDialog } from '~/composables/useSettingsDialog'

const hoisted = vi.hoisted(() => ({
  privacyMode: null,
}))

vi.mock('~/composables/usePrivacyText', () => ({
  usePrivacyText: () => ({ isContactWhitelisted: () => false }),
}))

vi.mock('~/stores/theme', () => ({
  useThemeStore: () => ({ init: vi.fn() }),
}))

vi.mock('~/stores/privacy', () => ({
  usePrivacyStore: () => ({
    privacyMode: hoisted.privacyMode ?? (hoisted.privacyMode = ref(false)),
    init: vi.fn(),
    syncFromStorage: vi.fn(),
  }),
}))

vi.mock('~/components/search/SearchReturnBar.vue', () => ({
  default: defineComponent({ render: () => null }),
}))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

it('focuses the search input, ignores IME confirmation, and selects with arrows and Enter', async () => {
  const contacts = [
    { username: 'one', name: 'First' },
    { username: 'two', name: 'Second' },
  ]
  wrapper = mount(QuickSwitcher, {
    attachTo: document.body,
    props: { account: 'demo', contacts, open: false },
    global: { stubs: { teleport: true } },
  })
  await wrapper.setProps({ open: true })
  await nextTick()
  const input = wrapper.get('[data-testid="quick-switcher-input"]')
  expect(document.activeElement).toBe(input.element)
  await input.trigger('keydown', { key: 'Enter', isComposing: true })
  expect(wrapper.emitted('select')).toBeUndefined()
  await input.trigger('keydown', { key: 'ArrowDown' })
  await input.trigger('keydown', { key: 'Enter' })
  expect(wrapper.emitted('select')).toEqual([[contacts[1]]])
  expect(wrapper.emitted('close')).toHaveLength(1)

  const bubbled = vi.fn()
  document.body.addEventListener('keydown', bubbled)
  try {
    await input.trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('close')).toHaveLength(2)
    expect(bubbled).not.toHaveBeenCalled()
  } finally {
    document.body.removeEventListener('keydown', bubbled)
  }
})

describe('Ctrl+Shift+F global cross-source search overlay & Ctrl+K preservation', () => {
  let route
  let states
  let routerPush
  let navigateToMock
  let fetchMock
  let lockListeners
  let backendChangeListeners
  let pinia

  const emitLock = (value) => {
    for (const cb of [...lockListeners]) cb(value)
  }
  const emitBackendChanging = (value) => {
    for (const cb of [...backendChangeListeners]) cb(value)
  }

  const makeSearchResult = (source, items, extra = {}) => ({
    account: 'acc_1',
    query: '合同',
    snapshotGeneration: 'snap-gen-1',
    source,
    status: 'ready',
    items,
    has_more: false,
    next_offset: items.length,
    coverage: { available: items.length, searched: items.length, message: `${source} 覆盖` },
    elapsed_ms: 2.1,
    ...extra,
  })

  const mountAppAt = async (initialPath, customFetch) => {
    route = reactive({ path: initialPath, query: {} })
    states = {}
    routerPush = vi.fn(async (target) => {
      route.path = typeof target === 'string' ? target : target.path
    })
    navigateToMock = vi.fn(async (target) => {
      route.path = typeof target === 'string' ? target : target.path
      return true
    })
    fetchMock = vi.fn(customFetch || (async (url, options = {}) => {
      if (url === '/chat/accounts' || url === '/api/chat/accounts' || url === '/api/library/accounts') {
        return { accounts: ['acc_1', 'acc_2'], chat_accounts: ['acc_1', 'acc_2'] }
      }
      if (url === '/api/matters') {
        return [
          {
            id: 'matter-99',
            account: options.query?.account || 'acc_1',
            revision: 1,
            title: '签署年度合同',
            status: 'in_progress',
            due_at: 1800000000,
            source: { username: 'room_1', anchor: 'msg:t:10', sender: 'Alice', text: '本周五前确认合同' },
          },
        ]
      }
      if (url === '/api/search') {
        const src = options.query?.source
        if (src === 'chat') {
          return makeSearchResult('chat', [{
            id: 'msg:t:10',
            source: 'chat',
            title: '合同审批确认',
            snippet: '<img src=x onerror=alert(1)> 请确认合同条款',
            matched_fields: ['content'],
            timestamp: 1700000000,
            username: 'room_1',
            anchor: 'msg:t:10',
            conversation_name: '法务群',
            sender: 'alice',
            sender_name: 'Alice',
          }])
        }
        if (src === 'documents') {
          return makeSearchResult('documents', [{
            id: 'msg:t:22',
            source: 'documents',
            title: '采购合同.pdf',
            snippet: '合同金额 120000',
            matched_fields: ['filename', 'extracted_text'],
            timestamp: 1700000100,
            username: 'room_2',
            anchor: 'msg:t:22',
            conversation_name: '商务群',
            sender: 'bob',
            sender_name: 'Bob',
          }])
        }
        if (src === 'notes') {
          return makeSearchResult('notes', [{
            id: 'lib-7',
            library_item_id: 'lib-7',
            source: 'notes',
            title: '合同归档笔记',
            snippet: '重点条款摘录',
            matched_fields: ['title'],
            timestamp: 1700000200,
            folder_id: 'f1',
            folder_name: '法务资料夹',
            item_kind: 'report',
          }])
        }
        if (src === 'voice') {
          return makeSearchResult('voice', [{
            id: 'msg:t:33',
            source: 'voice',
            title: '语音转写 · 合同报价',
            snippet: '这个合同报价明天发你',
            matched_fields: ['voice_transcript'],
            timestamp: 1700000300,
            username: 'room_1',
            anchor: 'msg:t:33',
            conversation_name: '法务群',
            sender: 'alice',
            sender_name: 'Alice',
            duration_seconds: 12,
            transcript_source: 'local_asr',
            transcript_model_label: 'Whisper',
          }])
        }
        if (src === 'biz') {
          return makeSearchResult('biz', [{
            id: 'biz:msg0:Msg_abc:88:1',
            source: 'biz',
            anchor: 'biz:msg0:Msg_abc:88:1',
            username: 'gh_official_1',
            biz_name: '法务观察',
            conversation_name: '法务观察',
            sender: 'gh_official_1',
            sender_name: '法务观察',
            biz_type: 0,
            item_kind: 'article',
            local_id: 88,
            article_index: 1,
            title: '2026 合同合规指南',
            snippet: '最新合同合规要点解析',
            matched_fields: ['title'],
            timestamp: 1700000400,
          }])
        }
        return makeSearchResult(src, [])
      }
      return {}
    }))

    process.client = true
    hoisted.privacyMode = ref(false)
    lockListeners = new Set()
    backendChangeListeners = new Set()
    pinia = createPinia()

    const globals = {
      computed,
      ref,
      watch,
      onMounted,
      onBeforeUnmount,
      storeToRefs,
      useState: (key, init) => (states[key] ??= ref(init ? init() : null)),
      useRoute: () => route,
      useRouter: () => ({ currentRoute: ref(route), push: routerPush, beforeEach: vi.fn(() => vi.fn()) }),
      useSettingsDialog,
      useApiBase: () => '/api',
      $fetch: fetchMock,
      navigateTo: navigateToMock,
    }
    for (const [k, v] of Object.entries(globals)) vi.stubGlobal(k, v)
    Object.defineProperty(navigator, 'userAgent', { value: 'Electron/45.0', configurable: true })
    window.wechatDesktop = {
      isSessionWindow: false,
      onOpenSettings: () => vi.fn(),
      onAppLockChanged: (cb) => {
        cb(false)
        lockListeners.add(cb)
        return () => lockListeners.delete(cb)
      },
      onBackendChanging: (cb) => {
        cb(false)
        backendChangeListeners.add(cb)
        return () => backendChangeListeners.delete(cb)
      },
    }

    const StubEmpty = defineComponent({ render: () => null })
    wrapper = mount(App, {
      attachTo: document.body,
      global: {
        plugins: [pinia],
        stubs: { teleport: true },
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', `route:${route.path}`) }),
        },
      },
    })
    await flushPromises()
    await nextTick()
  }

  const openGlobalSearch = async (key = 'F') => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key, ctrlKey: true, shiftKey: true, cancelable: true }))
    await vi.dynamicImportSettled()
    await flushPromises()
    await nextTick()
  }

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    delete window.wechatDesktop
    delete process.client
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('preserves Ctrl+K quick session switcher and blocks Ctrl+K while GlobalSearchDialog is open', async () => {
    await mountAppAt('/library')
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    await flushPromises()
    expect(states['quick-switcher-requested'].value).toBe(true)
    expect(routerPush).toHaveBeenCalledWith('/chat')

    // Now open Ctrl+Shift+F and ensure Ctrl+K is ignored while global search overlay is open.
    routerPush.mockClear()
    states['quick-switcher-requested'].value = false
    route.path = '/library'
    await openGlobalSearch('F')
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
    await flushPromises()
    expect(routerPush).not.toHaveBeenCalled()
    expect(states['quick-switcher-requested'].value).toBe(false)
  })

  it('opens in-place from /library via Ctrl+Shift+F, queries all sources including voice/biz/matters, supports keyboard navigation, and jumps to exact anchor', async () => {
    await mountAppAt('/library')
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    await openGlobalSearch('F')

    expect(route.path).toBe('/library')
    const input = wrapper.get('[data-testid="global-search-input"]')
    expect(document.activeElement).toBe(input.element)

    await input.setValue('合同')
    await input.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/search')).toHaveLength(0)

    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await nextTick()

    const queriedSources = fetchMock.mock.calls
      .filter(([url]) => url === '/api/search')
      .map(([, opts]) => opts.query.source)
    for (const expected of ['chat', 'documents', 'ocr', 'notes', 'contacts', 'favorites', 'sns', 'voice', 'biz']) {
      expect(queriedSources).toContain(expected)
    }
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/matters')).toBe(true)

    // XSS safety: snippet HTML must be rendered as text, never an <img> node.
    expect(wrapper.find('[data-testid="global-search-list"] img').exists()).toBe(false)

    const options = wrapper.findAll('[data-testid="global-search-option"]')
    expect(options.length).toBe(6)
    expect(options[0].attributes('aria-selected')).toBe('true')
    expect(options[0].attributes('data-source')).toBe('chat')

    // ArrowDown moves selection to documents hit (index 1); Enter jumps directly to /chat with exact anchor.
    await input.trigger('keydown', { key: 'ArrowDown' })
    expect(wrapper.findAll('[data-testid="global-search-option"]')[1].attributes('aria-selected')).toBe('true')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    expect(navigateToMock).toHaveBeenCalledWith('/chat')
    expect(states['ai-navigation-target'].value).toMatchObject({
      kind: 'source',
      origin: 'search',
      account: 'acc_1',
      username: 'room_2',
      anchor: 'msg:t:22',
      snapshotGeneration: 'snap-gen-1',
    })
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)
  })

  it('opens from /matters, switches source filter tabs with Tab/Shift+Tab, and jumps to matter, voice, and biz targets', async () => {
    await mountAppAt('/matters')
    await openGlobalSearch('f')

    vi.useFakeTimers()
    const input = wrapper.get('[data-testid="global-search-input"]')
    await input.setValue('合同')
    await vi.advanceTimersByTimeAsync(200)
    await flushPromises()
    await nextTick()
    vi.useRealTimers()

    // Tab cycles from 'all' -> 'chat' -> 'documents' -> 'ocr' -> 'notes' -> 'matters'
    for (let i = 0; i < 5; i++) {
      await input.trigger('keydown', { key: 'Tab' })
    }
    expect(wrapper.get('[data-source-tab="matters"]').attributes('aria-selected')).toBe('true')
    expect(wrapper.findAll('[data-testid="global-search-option"]')).toHaveLength(1)
    expect(wrapper.get('[data-testid="global-search-option"]').text()).toContain('签署年度合同')

    // Jump to matter sets ai-navigation-target with matter_id and clears search-visit (no broken /search return bar).
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledWith('/matters')
    expect(states['ai-navigation-target'].value).toEqual({ account: 'acc_1', matter_id: 'matter-99' })
    expect(states['search-visit'].value).toBeNull()

    // Reopen and jump to 'biz' hit using Shift+Tab from 'all' (wraps to last tab 'biz').
    await openGlobalSearch('F')
    const input2 = wrapper.get('[data-testid="global-search-input"]')
    await input2.setValue('合同')
    await input2.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await input2.trigger('keydown', { key: 'Tab', shiftKey: true })
    expect(wrapper.get('[data-source-tab="biz"]').attributes('aria-selected')).toBe('true')
    await input2.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledWith('/biz')
    expect(states['search-visit'].value).toMatchObject({
      path: '/biz',
      account: 'acc_1',
      target: {
        account: 'acc_1',
        id: 'biz:msg0:Msg_abc:88:1',
        username: 'gh_official_1',
        localId: 88,
        articleIndex: 1,
        anchor: 'biz:msg0:Msg_abc:88:1',
        snapshotGeneration: 'snap-gen-1',
      },
    })

    // Reopen and jump to 'voice' hit (exact /chat anchor).
    await openGlobalSearch('F')
    const input3 = wrapper.get('[data-testid="global-search-input"]')
    await input3.setValue('合同')
    await input3.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.get('[data-source-tab="voice"]').trigger('click')
    expect(wrapper.get('[data-testid="global-search-option"]').text()).toContain('Whisper')
    await input3.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(states['ai-navigation-target'].value).toMatchObject({
      kind: 'source',
      origin: 'search',
      account: 'acc_1',
      username: 'room_1',
      anchor: 'msg:t:33',
      snapshotGeneration: 'snap-gen-1',
    })
  })

  it('intercepts opening and immediately closes, aborts in-flight requests, and clears results on app lock, 423, account switch, and privacy mode', async () => {
    let pendingSignal = null
    let resolvePending = null

    await mountAppAt('/library', async (url, options = {}) => {
      if (url === '/chat/accounts' || url === '/api/chat/accounts' || url === '/api/library/accounts') {
        return { accounts: ['acc_1', 'acc_2'], chat_accounts: ['acc_1', 'acc_2'] }
      }
      if (url === '/api/search' && options.query?.source === 'chat') {
        pendingSignal = options.signal
        return new Promise(resolve => { resolvePending = resolve })
      }
      if (url === '/api/matters') return []
      return makeSearchResult(options.query?.source || 'notes', [])
    })

    // 1. App lock aborts in-flight search, closes dialog, and blocks reopening while locked.
    await openGlobalSearch('F')
    const input = wrapper.get('[data-testid="global-search-input"]')
    await input.setValue('机密')
    await input.trigger('keydown', { key: 'Enter' })
    expect(pendingSignal).toBeTruthy()
    expect(pendingSignal.aborted).toBe(false)

    emitLock(true)
    await flushPromises()
    expect(pendingSignal.aborted).toBe(true)
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    // Late response after lock is discarded.
    resolvePending(makeSearchResult('chat', [{ id: 'x', source: 'chat', title: '机密泄露', snippet: '绝密', matched_fields: ['content'], username: 'u', anchor: 'a:b:1' }]))
    await flushPromises()

    // While locked, Ctrl+Shift+F is blocked.
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    // Unlock -> Privacy mode blocks opening & closes open dialog.
    emitLock(false)
    await flushPromises()
    hoisted.privacyMode.value = true
    await flushPromises()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, cancelable: true }))
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    // Disable privacy mode, open dialog, then switch account -> closes immediately & clears state.
    hoisted.privacyMode.value = false
    await flushPromises()
    await openGlobalSearch('F')
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(true)

    const { useChatAccountsStore } = await import('~/stores/chatAccounts')
    const chatStore = useChatAccountsStore(pinia)
    chatStore.setSelectedAccount('acc_2')
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    // Backend HTTP 423 also immediately closes dialog and aborts remaining requests.
    fetchMock.mockImplementation(async (url) => {
      if (url === '/chat/accounts' || url === '/api/chat/accounts' || url === '/api/library/accounts') {
        return { accounts: ['acc_1', 'acc_2'], chat_accounts: ['acc_1', 'acc_2'] }
      }
      if (url === '/api/search') {
        const err = new Error('应用已锁定')
        err.statusCode = 423
        throw err
      }
      return []
    })
    await openGlobalSearch('F')
    const input423 = wrapper.get('[data-testid="global-search-input"]')
    await input423.setValue('锁屏测试')
    await input423.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)

    // Backend changing also closes dialog.
    await openGlobalSearch('F')
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(true)
    emitBackendChanging(true)
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)
  })

  it('classifies pre-merge optional source 422 explicitly without swallowing real 500 errors and closes cleanly on Escape', async () => {
    await mountAppAt('/library', async (url, options = {}) => {
      if (url === '/chat/accounts' || url === '/api/chat/accounts' || url === '/api/library/accounts') {
        return { accounts: ['acc_1'], chat_accounts: ['acc_1'] }
      }
      if (url === '/api/matters') return []
      if (url === '/api/search') {
        const src = options.query?.source
        if (src === 'voice' || src === 'biz') {
          const err = new Error('Unprocessable Entity')
          err.statusCode = 422
          err.data = { detail: [{ type: 'literal_error', loc: ['query', 'source'], msg: 'Input should be ...' }] }
          throw err
        }
        if (src === 'chat') {
          const err = new Error('Server Error')
          err.statusCode = 500
          err.data = { detail: '聊天索引读取失败' }
          throw err
        }
        return makeSearchResult(src, [])
      }
      return {}
    })

    await openGlobalSearch('F')

    const input = wrapper.get('[data-testid="global-search-input"]')
    await input.setValue('测试')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    // Real 500 on chat is surfaced clearly, while optional 422 on voice/biz does not pollute error banner.
    const errText = wrapper.get('[data-testid="global-search-source-errors"]').text()
    expect(errText).toContain('聊天索引读取失败')
    expect(errText).not.toContain('Unprocessable Entity')

    // Selecting voice tab explicitly displays unsupported status rather than silent empty success.
    await wrapper.get('[data-source-tab="voice"]').trigger('click')
    expect(wrapper.get('[data-testid="global-search-status"]').text()).toContain('暂未启用')

    await input.trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('[data-testid="global-search-dialog"]').exists()).toBe(false)
  })

  it('aligns notes search-key with ContentSearchResults, expands snapshot groups for index >= 3, and rolls back failed matter navigation', async () => {
    const fourChats = Array.from({ length: 4 }, (_, i) => ({
      id: `msg:t:${i + 1}`,
      source: 'chat',
      title: `合同记录 ${i + 1}`,
      snippet: `正文 ${i + 1}`,
      matched_fields: ['content'],
      timestamp: 1700000000 + i,
      username: 'room_1',
      anchor: `msg:t:${i + 1}`,
      conversation_name: '法务群',
      sender: 'alice',
      sender_name: 'Alice',
    }))

    await mountAppAt('/library', async (url, options = {}) => {
      if (url === '/chat/accounts' || url === '/api/chat/accounts' || url === '/api/library/accounts') {
        return { accounts: ['acc_1'], chat_accounts: ['acc_1'] }
      }
      if (url === '/api/matters') {
        return [{
          id: 'matter-fail',
          account: 'acc_1',
          revision: 1,
          title: '失败回滚事项合同',
          status: 'todo',
          source: { username: 'room_1', anchor: 'msg:t:1', sender: 'Alice', text: '合同' },
        }]
      }
      if (url === '/api/search') {
        const src = options.query?.source
        if (src === 'chat') return makeSearchResult('chat', fourChats)
        if (src === 'notes') {
          return makeSearchResult('notes', [{
            id: 'lib-7',
            library_item_id: 'lib-7',
            source: 'notes',
            title: '合同归档笔记',
            snippet: '重点条款',
            matched_fields: ['title'],
            timestamp: 1700000200,
            folder_id: 'f1',
            folder_name: '法务资料夹',
            item_kind: 'report',
          }])
        }
        return makeSearchResult(src, [])
      }
      return {}
    })

    // 1. Notes item emits ["notes",null,"lib-7"] matching ContentSearchResults.vue:82.
    await openGlobalSearch('F')
    const input = wrapper.get('[data-testid="global-search-input"]')
    await input.setValue('合同')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.get('[data-source-tab="notes"]').trigger('click')
    const noteRow = wrapper.get('[data-testid="global-search-option"]')
    expect(noteRow.attributes('data-search-key')).toBe('["notes",null,"lib-7"]')
    await noteRow.trigger('click')
    await flushPromises()
    expect(states['search-visit'].value.key).toBe('["notes",null,"lib-7"]')
    expect(states['library-navigation-target'].value).toEqual({ account: 'acc_1', item_id: 'lib-7' })

    // 2. Opening a unified hit at index >= 3 (4th chat item) marks chat group expanded in visit snapshot.
    await openGlobalSearch('F')
    const input2 = wrapper.get('[data-testid="global-search-input"]')
    await input2.setValue('合同')
    await input2.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.get('[data-source-tab="chat"]').trigger('click')
    const chatRows = wrapper.findAll('[data-testid="global-search-option"]')
    expect(chatRows).toHaveLength(4)
    await chatRows[3].trigger('click')
    await flushPromises()
    expect(states['search-visit'].value.key).toBe('["chat","room_1","msg:t:4"]')
    expect(states['search-visit'].value.data.groups.chat.expanded).toBe(true)

    // 3. Opening a matter hit clears prior search-visit; if navigateTo fails, ai-navigation-target is rolled back.
    navigateToMock.mockResolvedValueOnce(false)
    await openGlobalSearch('F')
    const input3 = wrapper.get('[data-testid="global-search-input"]')
    await input3.setValue('合同')
    await input3.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    await wrapper.get('[data-source-tab="matters"]').trigger('click')
    await wrapper.get('[data-testid="global-search-option"]').trigger('click')
    await flushPromises()
    expect(states['search-visit'].value).toBeNull()
    expect(states['ai-navigation-target'].value).toBeNull()
    expect(wrapper.get('[data-testid="global-search-error"]').text()).toContain('未能打开事项')
  })
})
