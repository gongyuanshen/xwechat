import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive, ref, toRefs } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PaymentsPage from '~/pages/payments.vue'
import RevokesPage from '~/pages/revokes.vue'
import SearchReturnBar from '~/components/search/SearchReturnBar.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { createAiNavigationConsumer } from '~/utils/createAiNavigationConsumer'

const BIG_TRANSFER_SID = '9007199254740993123'
const BIG_REVOKE_SID = '9007199254740993456'
const BIG_ANTI_REVOKE_SID = '9007199254740993789'

let chatStore, appAccounts, privacyStore, desktopSuspended, route, apiMock
let paymentRequests, revokeRequests, snapshotGeneration
const wrappers = []

vi.mock('pinia', () => ({ storeToRefs: store => toRefs(store) }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => chatStore }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => appAccounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => privacyStore }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => desktopSuspended }))
vi.mock('~/composables/useApi', () => ({ useApi: () => apiMock }))

const track = wrapper => {
  wrappers.push(wrapper)
  return wrapper
}

const dialogStubs = {
  ErrorNotice: { name: 'ErrorNotice', props: ['message', 'compact'], template: '<div role="alert">{{ message }}</div>' },
  RecordExportDialog: { name: 'RecordExportDialog', props: ['open', 'account', 'dataset'], template: '<div />' },
  MatterSaveDialog: {
    name: 'MatterSaveDialog',
    props: ['account', 'source', 'title'],
    emits: ['close', 'saved'],
    template: '<div data-testid="matter-save-dialog">{{ account }}|{{ source.username }}|{{ source.anchor }}|{{ title }}</div>',
  },
  LibrarySaveDialog: {
    name: 'LibrarySaveDialog',
    props: ['open', 'account', 'item'],
    emits: ['close', 'saved'],
    template: '<div data-testid="library-save-dialog">{{ account }}|{{ item.kind }}|{{ item.source.username }}|{{ item.source.anchor }}|{{ item.title }}</div>',
  },
}

const samplePaymentItems = () => [
  {
    kind: 'transfer',
    transferId: 'tr_deep_01',
    transactionId: 'tx_deep_01',
    messageServerId: BIG_TRANSFER_SID,
    secondMessageServerId: '9007199254740993124',
    sessionName: 'wxid_alice',
    paySubType: 3,
    transferState: 'received',
    transferStatus: '已收款',
    payPayer: 'wxid_alice',
    payReceiver: 'alice_acc',
    amount: '¥1688.00',
    amountText: '¥1688.00',
    transferMemo: '项目首付款',
    beginTransferTime: 1700000005,
    beginTransferTimeText: '2023-11-14 22:13:25',
    sessionContact: { username: 'wxid_alice', displayName: '林舟' },
    payerContact: { username: 'wxid_alice', displayName: '林舟' },
    receiverContact: { username: 'alice_acc', displayName: '我' },
    anchorId: 'message_0:Msg_alice:5',
    anchorStatus: 'available',
    anchorSource: 'message_db',
    anchorReason: '',
    canSaveSource: true,
  },
  {
    kind: 'transfer',
    transferId: 'tr_missing_02',
    transactionId: 'tx_missing_02',
    messageServerId: '9007199254740993555',
    secondMessageServerId: 0,
    sessionName: 'wxid_alice',
    paySubType: 2,
    transferState: 'pending',
    transferStatus: '待收款',
    payPayer: 'wxid_alice',
    payReceiver: 'alice_acc',
    beginTransferTime: 1700000010,
    beginTransferTimeText: '2023-11-14 22:13:30',
    sessionContact: { username: 'wxid_alice', displayName: '林舟' },
    anchorId: null,
    anchorStatus: 'missing',
    anchorSource: 'none',
    anchorReason: '当前快照的消息库中未找到该记录对应的唯一原消息。',
    canSaveSource: false,
  },
]

const sampleRevokeItems = () => [
  {
    kind: 'single',
    recordType: 'actual_revoke',
    recordTypeLabel: '已撤回',
    isActualRevoke: true,
    toUserName: 'wxid_alice',
    svrId: BIG_REVOKE_SID,
    messageType: 1,
    revokeTime: 1700000080,
    revokeTimeText: '2023-11-14 22:14:40',
    content: '林舟撤回了一条消息',
    messageSummary: '距最新页超30页的撤回原文',
    sessionContact: { username: 'wxid_alice', displayName: '林舟' },
    anchorId: 'message_0:Msg_alice:8',
    anchorStatus: 'available',
    anchorSource: 'message_db',
    anchorReason: '',
    canSaveSource: true,
  },
  {
    kind: 'single',
    recordType: 'actual_revoke',
    recordTypeLabel: '已撤回',
    isActualRevoke: true,
    toUserName: '12345@chatroom',
    svrId: BIG_ANTI_REVOKE_SID,
    messageType: 1,
    revokeTime: 1700000090,
    revokeTimeText: '2023-11-14 22:14:50',
    content: '对方撤回了一条消息',
    messageSummary: '仅在防撤回归档中的机密原文',
    sessionContact: { username: '12345@chatroom', displayName: '项目协作群', isGroup: true },
    anchorId: null,
    anchorStatus: 'anti_revoke_only',
    anchorSource: 'anti_revoke',
    antiRevokeId: `anti_revoke:12345@chatroom:${BIG_ANTI_REVOKE_SID}`,
    anchorReason: '原消息仅保存在防撤回归档（anti_revoke.db）中，已不在当前微信消息库分片内，无法按原消息锚点定位或直接存为可溯源事项/资料夹。',
    canSaveSource: false,
  },
]

beforeEach(() => {
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  route = reactive({ path: '/payments' })
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('navigateTo', vi.fn(target => {
    route.path = typeof target === 'string' ? target : target.path
  }))
  vi.stubGlobal('useHead', vi.fn())

  paymentRequests = []
  revokeRequests = []
  snapshotGeneration = 'gen-1'

  chatStore = reactive({
    selectedAccount: 'alice_acc',
    loaded: true,
    loading: false,
    ensureLoaded: vi.fn(async () => {}),
    setSelectedAccount: vi.fn(next => { chatStore.selectedAccount = next }),
  })
  appAccounts = reactive({
    selectedAccount: 'alice_acc',
    revisions: { alice_acc: 0, bob_acc: 0 },
  })
  privacyStore = reactive({
    privacyMode: false,
    init: vi.fn(),
  })
  desktopSuspended = ref(false)

  apiMock = {
    listPaymentRecords: vi.fn(params => new Promise((resolve, reject) => {
      paymentRequests.push({ params, resolve, reject })
    })),
    listRevokeRecords: vi.fn(params => new Promise((resolve, reject) => {
      revokeRequests.push({ params, resolve, reject })
    })),
    getSnapshotRefreshStatus: vi.fn(async ({ account }) => ({
      account,
      generation: snapshotGeneration,
    })),
  }
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('payments.vue 64-bit ID, deep anchor jump, return bar, save dialogs & safety boundaries', () => {
  it('preserves 64-bit messageServerId, jumps via locateByAnchorId, and restores filters & scroll on return', async () => {
    const returnBar = track(mount(SearchReturnBar))
    const page = track(mount(PaymentsPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    expect(paymentRequests).toHaveLength(1)
    paymentRequests[0].resolve({
      account: 'alice_acc',
      snapshotGeneration: 'gen-1',
      total: 2,
      hasMore: false,
      stats: { transferCount: 2, redPacketCount: 0 },
      items: samplePaymentItems(),
    })
    await flushPromises()

    // 64-bit ID preserved without JS precision loss.
    expect(page.text()).toContain(BIG_TRANSFER_SID)
    const rows = page.findAll('article')
    expect(rows[0].attributes('data-search-key')).toBe(`transfer-tr_deep_01-${BIG_TRANSFER_SID}`)

    // Missing anchor item disables locate and save buttons cleanly.
    expect(rows[1].get('[data-search-open]').attributes('disabled')).toBeDefined()
    expect(rows[1].get('[data-action="save-matter"]').attributes('disabled')).toBeDefined()
    expect(rows[1].get('[data-action="save-library"]').attributes('disabled')).toBeDefined()

    // Apply keyword + status filters and reload.
    vi.useFakeTimers()
    try {
      await page.get('input[aria-label="搜索转账和红包记录"]').setValue('首付款')
      vi.advanceTimersByTime(260)
      await flushPromises()
      expect(paymentRequests).toHaveLength(2)
      expect(paymentRequests[1].params).toMatchObject({ q: '首付款' })
      paymentRequests[1].resolve({
        account: 'alice_acc',
        snapshotGeneration: 'gen-1',
        total: 2,
        hasMore: false,
        stats: { transferCount: 2, redPacketCount: 0 },
        items: samplePaymentItems(),
      })
      await flushPromises()

      await page.get('select[aria-label="按转账状态筛选"]').setValue('received')
      await flushPromises()
      expect(paymentRequests).toHaveLength(3)
      expect(paymentRequests[2].params).toMatchObject({ q: '首付款', kind: 'transfer', status: 'received' })
      paymentRequests[2].resolve({
        account: 'alice_acc',
        snapshotGeneration: 'gen-1',
        total: 2,
        hasMore: false,
        stats: { transferCount: 2, redPacketCount: 0 },
        items: samplePaymentItems(),
      })
      await flushPromises()

      // Measure row geometry and locate original message (>30 pages old).
      const firstRow = page.findAll('article')[0]
      firstRow.element.getBoundingClientRect = () => ({ top: -145 })
      await firstRow.get('[data-search-open]').trigger('click')
      await flushPromises()

      expect(navigateTo).toHaveBeenCalledWith('/chat')
      expect(route.path).toBe('/chat')
      const { visit } = useSearchVisit()
      const navTarget = useState('ai-navigation-target')
      expect(navTarget.value).toMatchObject({
        kind: 'source',
        origin: 'search',
        account: 'alice_acc',
        username: 'wxid_alice',
        anchor: 'message_0:Msg_alice:5',
        snapshotGeneration: 'gen-1',
      })
      expect(navTarget.value.signal).toBeInstanceOf(AbortSignal)

      // Verify chat consumer dispatches exact anchor to locateByAnchorId.
      const locateByAnchorId = vi.fn(async () => true)
      const consume = createAiNavigationConsumer({
        navigation: navTarget,
        account: ref('alice_acc'),
        isActive: () => true,
        ensureLoaded: async () => {},
        selectAccount: () => {},
        waitForAccount: async () => {},
        showSourceChat: async () => {},
        openTask: () => {},
        openScheduled: async () => {},
        locateSource: source => locateByAnchorId({
          targetUsername: source.username,
          anchorId: source.anchor,
          kind: 'search',
          snapshotGeneration: source.snapshotGeneration,
          signal: source.signal,
        }),
        diagnostic: () => {},
        showError: () => {},
      })
      await consume()
      expect(locateByAnchorId).toHaveBeenCalledWith(expect.objectContaining({
        targetUsername: 'wxid_alice',
        anchorId: 'message_0:Msg_alice:5',
        kind: 'search',
        snapshotGeneration: 'gen-1',
      }))

      // Return bar displays 返回转账与红包 and returns to /payments.
      await returnBar.vm.$nextTick()
      expect(returnBar.get('button').text()).toContain('返回转账与红包')
      page.unmount()
      await returnBar.get('button').trigger('click')
      await flushPromises()
      expect(route.path).toBe('/payments')

      // Remount payments.vue and verify exact keyword/kind/status + scroll restoration without debounced refetch.
      const restored = track(mount(PaymentsPage, {
        attachTo: document.body,
        global: { stubs: dialogStubs },
      }))
      await flushPromises()
      await nextTick()
      vi.advanceTimersByTime(400)
      await flushPromises()
      expect(paymentRequests).toHaveLength(3)
      expect(restored.get('input[aria-label="搜索转账和红包记录"]').element.value).toBe('首付款')
      expect(restored.get('select[aria-label="按转账状态筛选"]').element.value).toBe('received')
      expect(restored.get('[data-search-scroll]').element.scrollTop).toBe(145)
      expect(restored.get('article.ledger-row--returned [data-search-open]').element).toBe(document.activeElement)
      expect(visit.value).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('mounts MatterSaveDialog & LibrarySaveDialog with full original source and clears on lock, switch & privacy', async () => {
    const page = track(mount(PaymentsPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    paymentRequests[0].resolve({
      account: 'alice_acc',
      snapshotGeneration: 'gen-1',
      total: 2,
      hasMore: false,
      stats: { transferCount: 2, redPacketCount: 0 },
      items: samplePaymentItems(),
    })
    await flushPromises()

    // Open MatterSaveDialog with exact source reference.
    await page.findAll('article')[0].get('[data-action="save-matter"]').trigger('click')
    const matterDlg = page.findComponent({ name: 'MatterSaveDialog' })
    expect(matterDlg.exists()).toBe(true)
    expect(matterDlg.props()).toMatchObject({
      account: 'alice_acc',
      source: { username: 'wxid_alice', anchor: 'message_0:Msg_alice:5' },
    })
    matterDlg.vm.$emit('saved', { id: 'm1' })
    await flushPromises()
    expect(page.findComponent({ name: 'MatterSaveDialog' }).exists()).toBe(false)
    expect(page.get('[role="status"]').text()).toContain('已存为事项')

    // Open LibrarySaveDialog with exact message source reference.
    await page.findAll('article')[0].get('[data-action="save-library"]').trigger('click')
    const libDlg = page.findComponent({ name: 'LibrarySaveDialog' })
    expect(libDlg.exists()).toBe(true)
    expect(libDlg.props()).toMatchObject({
      open: true,
      account: 'alice_acc',
      item: {
        kind: 'message',
        source: { username: 'wxid_alice', anchor: 'message_0:Msg_alice:5' },
      },
    })

    // Privacy mode immediately closes open save dialogs and blurs sensitive content.
    privacyStore.privacyMode = true
    await flushPromises()
    expect(page.findComponent({ name: 'LibrarySaveDialog' }).exists()).toBe(false)
    expect(page.get('.ledger-row__content').classes()).toContain('privacy-blur')
    expect(page.get('.ledger-row__amount').classes()).toContain('privacy-blur')

    // Account switch clears old rows, aborts pending request, and discards late response from old account.
    privacyStore.privacyMode = false
    chatStore.selectedAccount = 'bob_acc'
    await flushPromises()
    expect(paymentRequests).toHaveLength(2)
    expect(page.findAll('article')).toHaveLength(0)

    // Switch back before bob_acc responds -> bob_acc request aborted & late response discarded.
    chatStore.selectedAccount = 'alice_acc'
    await flushPromises()
    expect(paymentRequests[1].params.signal.aborted).toBe(true)
    paymentRequests[1].resolve({
      account: 'bob_acc',
      snapshotGeneration: 'gen-b',
      total: 1,
      hasMore: false,
      stats: {},
      items: samplePaymentItems(),
    })
    await flushPromises()
    expect(page.findAll('article')).toHaveLength(0)

    // Desktop lock aborts in-flight request and clears content.
    desktopSuspended.value = true
    await flushPromises()
    expect(paymentRequests[2].params.signal.aborted).toBe(true)
    expect(page.text()).toContain('资料已锁定')

    // Unlock triggers fresh load; HTTP 423 explicitly shows lock error without leaving stale items.
    desktopSuspended.value = false
    await flushPromises()
    expect(paymentRequests).toHaveLength(4)
    paymentRequests[3].reject(Object.assign(new Error('应用已锁定'), { status: 423 }))
    await flushPromises()
    expect(page.get('[role="alert"]').text()).toContain('应用已锁定')
    expect(page.findAll('article')).toHaveLength(0)
  })
})

describe('revokes.vue 64-bit svrId, deep anchor jump, anti_revoke.db provenance & safety boundaries', () => {
  it('jumps via anchor for shard-backed revokes, avoids 404 for anti_revoke-only rows, and restores return state', async () => {
    route.path = '/revokes'
    const returnBar = track(mount(SearchReturnBar))
    const page = track(mount(RevokesPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    expect(revokeRequests).toHaveLength(1)
    revokeRequests[0].resolve({
      account: 'alice_acc',
      snapshotGeneration: 'gen-1',
      total: 2,
      actualTotal: 2,
      candidateTotal: 0,
      hasMore: false,
      items: sampleRevokeItems(),
    })
    await flushPromises()

    // Both 64-bit svrIds render verbatim.
    expect(page.text()).toContain(BIG_REVOKE_SID)
    expect(page.text()).toContain(BIG_ANTI_REVOKE_SID)
    const rows = page.findAll('article')
    expect(rows).toHaveLength(2)

    // Row 0 (shard-backed): can save to Matter & Library with exact source reference.
    await rows[0].get('[data-action="save-matter"]').trigger('click')
    expect(page.findComponent({ name: 'MatterSaveDialog' }).props()).toMatchObject({
      account: 'alice_acc',
      source: { username: 'wxid_alice', anchor: 'message_0:Msg_alice:8' },
    })
    page.findComponent({ name: 'MatterSaveDialog' }).vm.$emit('close')
    await flushPromises()

    await rows[0].get('[data-action="save-library"]').trigger('click')
    expect(page.findComponent({ name: 'LibrarySaveDialog' }).props()).toMatchObject({
      open: true,
      account: 'alice_acc',
      item: {
        kind: 'message',
        source: { username: 'wxid_alice', anchor: 'message_0:Msg_alice:8' },
      },
    })
    page.findComponent({ name: 'LibrarySaveDialog' }).vm.$emit('close')
    await flushPromises()

    // Row 1 (anti_revoke_only): shows archived text & badge, disables save dialogs (never triggers 404),
    // and opens conversation cleanly without setting ai-navigation-target.
    expect(rows[1].text()).toContain('仅防撤回归档')
    expect(rows[1].text()).toContain('仅在防撤回归档中的机密原文')
    expect(rows[1].get('[data-action="save-matter"]').attributes('disabled')).toBeDefined()
    expect(rows[1].get('[data-action="save-library"]').attributes('disabled')).toBeDefined()

    rows[1].element.getBoundingClientRect = () => ({ top: -72 })
    await rows[1].get('[data-search-open]').trigger('click')
    await flushPromises()
    expect(navigateTo).toHaveBeenLastCalledWith('/chat/12345%40chatroom')
    expect(useState('ai-navigation-target').value).toBeNull()
    await returnBar.vm.$nextTick()
    expect(returnBar.get('button').text()).toContain('返回撤回记录')

    // Return to /revokes restores scroll & focus without refetching.
    page.unmount()
    await returnBar.get('button').trigger('click')
    await flushPromises()
    expect(route.path).toBe('/revokes')

    const restored = track(mount(RevokesPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    await nextTick()
    expect(revokeRequests).toHaveLength(1)
    expect(restored.get('[data-search-scroll]').element.scrollTop).toBe(72)
    expect(restored.findAll('article')[1].get('[data-search-open]').element).toBe(document.activeElement)

    // Snapshot change refuses to restore stale rows.
    const shardRow = restored.findAll('article')[0]
    await shardRow.get('[data-search-open]').trigger('click')
    await flushPromises()
    expect(useState('ai-navigation-target').value).toMatchObject({
      kind: 'source',
      origin: 'search',
      account: 'alice_acc',
      username: 'wxid_alice',
      anchor: 'message_0:Msg_alice:8',
      snapshotGeneration: 'gen-1',
    })
    snapshotGeneration = 'gen-2'
    restored.unmount()
    await returnBar.get('button').trigger('click')
    await flushPromises()
    const staleReturn = track(mount(RevokesPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    expect(staleReturn.get('[role="alert"]').text()).toContain('快照已变化')
    expect(staleReturn.findAll('article')).toHaveLength(0)
  })

  it('clears state, closes dialogs, aborts requests and applies privacy blur on lock/switch/privacy', async () => {
    route.path = '/revokes'
    const page = track(mount(RevokesPage, {
      attachTo: document.body,
      global: { stubs: dialogStubs },
    }))
    await flushPromises()
    revokeRequests[0].resolve({
      account: 'alice_acc',
      snapshotGeneration: 'gen-1',
      total: 2,
      actualTotal: 2,
      candidateTotal: 0,
      hasMore: false,
      items: sampleRevokeItems(),
    })
    await flushPromises()

    await page.findAll('article')[0].get('[data-action="save-matter"]').trigger('click')
    expect(page.findComponent({ name: 'MatterSaveDialog' }).exists()).toBe(true)

    privacyStore.privacyMode = true
    await flushPromises()
    expect(page.findComponent({ name: 'MatterSaveDialog' }).exists()).toBe(false)
    expect(page.findAll('.privacy-blur').length).toBeGreaterThan(2)

    privacyStore.privacyMode = false
    appAccounts.revisions.alice_acc = 1
    await flushPromises()
    expect(revokeRequests).toHaveLength(2)
    expect(page.findAll('article')).toHaveLength(0)

    desktopSuspended.value = true
    await flushPromises()
    expect(revokeRequests[1].params.signal.aborted).toBe(true)
    expect(page.text()).toContain('资料已锁定')
  })
})
