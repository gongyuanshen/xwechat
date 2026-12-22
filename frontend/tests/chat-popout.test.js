import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import App from '~/app.vue'
import { useSettingsDialog } from '~/composables/useSettingsDialog'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { useChatReceiptSync } from '~/composables/chat/useChatReceiptSync'

const windows = []
const savedClient = process.client
afterEach(() => {
  for (const wrapper of windows.splice(0)) wrapper.unmount()
  localStorage.clear()
  delete window.wechatDesktop
  process.client = savedClient
  vi.unstubAllGlobals()
})

it('loads only the assigned account and never changes the main window default', async () => {
  process.client = true
  window.wechatDesktop = {
    isSessionWindow: true,
    getSessionWindowContext: vi.fn(async () => ({ account: 'b', username: 'same-peer' })),
  }
  localStorage.setItem('ui.selected_account', 'a')
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: ['a', 'b'], default_account: 'a', accountInfos: [{ account: 'a' }, { account: 'b' }] })))
  const store = useChatAccountsStore()
  await store.ensureLoaded()
  expect(store.accounts).toEqual(['b'])
  expect(store.selectedAccount).toBe('b')
  expect(store.sessionTarget).toEqual({ account: 'b', username: 'same-peer' })
  expect(() => store.setSelectedAccount('a')).toThrow('不能切换账号')
  expect(localStorage.getItem('ui.selected_account')).toBe('a')
  $fetch.mockResolvedValueOnce({ accounts: ['a'], default_account: 'a' })
  await store.ensureLoaded({ force: true })
  expect(store.loaded).toBe(false)
  expect(store.selectedAccount).toBeNull()
  expect(store.error).toContain('固定会话或账号不可用')
  expect(localStorage.getItem('ui.selected_account')).toBe('a')
})

function installChannels() {
  const peers = new Set()
  const published = []
  vi.stubGlobal('BroadcastChannel', class {
    constructor(name) { this.name = name; peers.add(this) }
    close() { peers.delete(this) }
    postMessage(data) {
      published.push(data)
      for (const target of peers) {
        if (target !== this && target.name === this.name) queueMicrotask(() => target.onmessage({ data }))
      }
    }
  })
  return published
}

function mountChat(account, api) {
  let view
  const wrapper = mount(defineComponent({ setup() {
    const selectedAccount = ref(account)
    const active = ref(true)
    const selectedContact = ref({ username: 'same-peer' })
    const sync = useChatReceiptSync({
      account: selectedAccount, username: computed(() => selectedContact.value.username), active,
      onReceiptChanged: (...args) => state.refreshLedgerReceipt(...args),
    })
    const state = useChatMessages({
      api, apiBase: '/api', selectedAccount, selectedContact, privacyMode: ref(false),
      searchContext: ref({ active: false }), onSendReceiptChanged: sync,
    })
    view = { selectedAccount, active, state, publish: intent => sync(account, 'same-peer', intent),
      receipts: () => state.outgoingOperationsBySession.value[`${account}::same-peer`] || [] }
    return () => h('div')
  } }))
  windows.push(wrapper)
  return view
}

const unknown = {
  account: 'a', username: 'same-peer', operation_id: 'op-a', intent_id: 'intent-a',
  status: 'outcome_unknown', needs_review: true, created_at: 1,
}

it.each([
  ['confirmed_not_sent', 'reviewed_not_sent', 'rejected'],
  ['observed_sent', 'reviewed_sent', 'local_outgoing_observed'],
])('syncs the %s review by reading the ledger, without sending or relaying plaintext', async (resolution, status, receiptState) => {
  const published = installChannels()
  let record = unknown
  const aApi = { listChatSendOperations: vi.fn(async () => ({ operations: record ? [record] : [] })), sendChatMessage: vi.fn() }
  const bApi = {
    listChatSendOperations: vi.fn(async () => ({ operations: record ? [record] : [] })), sendChatMessage: vi.fn(),
    reviewChatSendOperation: vi.fn(async () => {
      record = { ...unknown, status, review_resolution: resolution, needs_review: false,
        error_code: 'WECHAT_NATIVE_SEND_UNKNOWN', confirmation: 'local_queued' }
      return { status: 'success', operation: record }
    }),
  }
  const cApi = { listChatSendOperations: vi.fn() }
  const a = mountChat('a', aApi), b = mountChat('a', bApi)
  mountChat('different-account', cApi)
  a.state.registerOptimisticOutgoing({ account: 'a', username: 'same-peer', intentId: 'intent-a', content: 'private text' })
  a.state.updateOptimisticOutgoing('a', 'same-peer', 'intent-a', { operationId: 'op-a', receiptState: 'needs_review' })

  a.publish('intent-a')
  await flushPromises()
  expect(bApi.listChatSendOperations).toHaveBeenCalledWith(expect.objectContaining({
    account: 'a', username: 'same-peer', intent_id: 'intent-a', limit: 1,
  }))
  expect(bApi.listChatSendOperations.mock.calls[0][0]).not.toHaveProperty('needs_review')
  expect(b.receipts()).toMatchObject([{ receiptState: 'needs_review', content: '' }])

  record = null
  a.publish('intent-a')
  await flushPromises()
  expect(b.receipts()[0].receiptState).toBe('needs_review')
  expect(b.state.sendOperationsError.value).toContain('没有返回')
  record = unknown
  await b.state.reviewSendOperation({ operationId: 'op-a', intentId: 'intent-a', resolution })
  await flushPromises()
  expect(a.receipts()).toMatchObject([{ receiptState, content: 'private text', reviewResolution: resolution }])
  if (resolution === 'observed_sent') expect(a.receipts()[0].errorCode).toBe('')
  expect(bApi.reviewChatSendOperation).toHaveBeenCalledTimes(1)
  expect(aApi.sendChatMessage).not.toHaveBeenCalled()
  expect(bApi.sendChatMessage).not.toHaveBeenCalled()
  expect(cApi.listChatSendOperations).not.toHaveBeenCalled()
  expect(published).toEqual(['intent-a', 'intent-a', 'intent-a'])
})

it('recovers a missed review on re-entry instead of interpreting absence as success', async () => {
  installChannels()
  const a = mountChat('a', {})
  let record = unknown
  const api = { listChatSendOperations: vi.fn(async ({ needs_review }) => ({
    operations: needs_review && !record.needs_review ? [] : [record],
  })) }
  const b = mountChat('a', api)
  a.publish('intent-a')
  await flushPromises()
  expect(b.receipts()[0].receiptState).toBe('needs_review')
  b.active.value = false
  record = { ...unknown, status: 'reviewed_sent', review_resolution: 'observed_sent', needs_review: false }
  a.publish('intent-a')
  await flushPromises()
  expect(b.receipts()[0].receiptState).toBe('needs_review')
  await b.state.loadSessionSendOperations()
  expect(api.listChatSendOperations.mock.calls.at(-1)[0].intent_id).toBe('intent-a')
  expect(b.receipts()[0].receiptState).toBe('local_outgoing_observed')
})

it('cancels pending exact reads when the receiving window changes accounts and back', async () => {
  installChannels()
  let finishRead
  const api = { listChatSendOperations: vi.fn(() => new Promise(resolve => { finishRead = resolve })) }
  const a = mountChat('a', {}), b = mountChat('a', api)
  a.publish('intent-a')
  await flushPromises()
  const request = api.listChatSendOperations.mock.calls[0][0]
  b.selectedAccount.value = 'other-account'
  await nextTick()
  b.selectedAccount.value = 'a'
  await nextTick()
  expect(request.signal.aborted).toBe(true)
  finishRead({ operations: [unknown] })
  await flushPromises()
  expect(b.receipts()).toEqual([])
})

it('isolates forward-viewer standalone child window in app.vue without sidebar, quick switcher, or account loading', async () => {
  process.client = true
  const states = {}
  const route = reactive({ path: '/forward-viewer', query: { popout: '1' } })
  const guards = []
  const routerPush = vi.fn()
  const fetchSpy = vi.fn()
  const globals = {
    computed,
    ref,
    watch,
    onMounted,
    onBeforeUnmount,
    storeToRefs,
    useState: (key, init) => (states[key] ??= ref(init())),
    useRoute: () => route,
    useRouter: () => ({
      currentRoute: ref(route),
      push: routerPush,
      beforeEach: (fn) => {
        guards.push(fn)
        return () => {}
      },
    }),
    useSettingsDialog,
    useApiBase: () => '/api',
    $fetch: fetchSpy,
    navigateTo: vi.fn(),
  }
  for (const [k, v] of Object.entries(globals)) vi.stubGlobal(k, v)
  Object.defineProperty(navigator, 'userAgent', { value: 'Electron/45.0', configurable: true })
  window.wechatDesktop = {
    __brand: 'xwechat',
    isForwardWindow: true,
    onOpenSettings: vi.fn(),
  }

  const wrapper = mount(App, {
    global: {
      components: {
        SidebarRail: defineComponent({ render: () => h('aside', { 'data-testid': 'sidebar-rail' }) }),
        DesktopTitleBar: defineComponent({ render: () => h('div', { 'data-testid': 'desktop-titlebar' }) }),
        NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', { 'data-testid': 'forward-page' }, 'viewer') }),
      },
      stubs: {
        SearchReturnBar: { template: '<div data-testid="search-return-bar" />' },
      },
    },
  })
  windows.push(wrapper)
  await flushPromises()

  expect(wrapper.find('[data-testid="sidebar-rail"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="search-return-bar"]').exists()).toBe(false)
  expect(wrapper.find('[data-testid="desktop-titlebar"]').exists()).toBe(true)
  expect(wrapper.find('[data-testid="forward-page"]').exists()).toBe(true)
  expect(fetchSpy).not.toHaveBeenCalled()

  // Route guard pins navigation strictly to /forward-viewer.
  expect(guards).toHaveLength(1)
  expect(guards[0]({ path: '/forward-viewer' })).toBe(true)
  expect(guards[0]({ path: '/chat' })).toBe(false)
  expect(guards[0]({ path: '/library' })).toBe(false)

  // Ctrl+K quick switcher is disabled in standalone forward viewer window.
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, cancelable: true }))
  await flushPromises()
  expect(routerPush).not.toHaveBeenCalled()
})
