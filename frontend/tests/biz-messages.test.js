import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import BizMessages from '../components/BizMessages.vue'

const mocks = vi.hoisted(() => ({
  api: null,
  chatAccounts: null,
  privacy: null,
  suspended: null,
}))

vi.mock('~/composables/useApi', () => ({ useApi: () => mocks.api }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => mocks.chatAccounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => mocks.privacy }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => mocks.suspended }))
vi.mock('pinia', () => ({ storeToRefs: (store) => store }))

const BIZ_TECH = 'gh_tech_weekly'
const BIZ_TRAVEL = 'gh_airline_service'
const BIZ_PAY = 'gh_3dfda90e39d6'

const TECH_MAIN_ANCHOR = 'biz:biz_message_0:Msg_tech:10:0'
const TECH_SUB_ANCHOR = 'biz:biz_message_0:Msg_tech:10:1'
const TRAVEL_CARD_ANCHOR = 'biz:biz_message_0:Msg_travel:20:0'
const PAY_BILL_ANCHOR = 'biz:biz_message_0:Msg_pay:30:0'

const ACCOUNTS_A = [
  { username: BIZ_TECH, name: '深蓝技术观察', avatar: '', type: 0, last_time: 1750241100, formatted_last_time: '2025-06-18' },
  { username: BIZ_TRAVEL, name: '云端航旅服务', avatar: '', type: 1, last_time: 1750241300, formatted_last_time: '2025-06-18' },
  { username: BIZ_PAY, name: '微信支付', avatar: '', type: 1, last_time: 1750241400, formatted_last_time: '2025-06-18' },
]

const SEARCH_HITS_A = [
  {
    id: TRAVEL_CARD_ANCHOR,
    source: 'biz',
    anchor: TRAVEL_CARD_ANCHOR,
    username: BIZ_TRAVEL,
    biz_name: '云端航旅服务',
    conversation_name: '云端航旅服务',
    biz_type: 1,
    item_kind: 'service_card',
    local_id: 20,
    article_index: 0,
    title: '航班行程与电子账单提醒',
    summary: '您的 MU5101 行程已出票\n账单金额：￥1,280.00',
    snippet: '您的 MU5101 行程已出票 账单金额：￥1,280.00',
    url: 'https://service.example/itinerary/MU5101',
    timestamp: 1750241300,
    formatted_time: '2025-06-18 18:08:20',
    matched_fields: ['title', 'body'],
  },
  {
    id: TECH_SUB_ANCHOR,
    source: 'biz',
    anchor: TECH_SUB_ANCHOR,
    username: BIZ_TECH,
    biz_name: '深蓝技术观察',
    conversation_name: '深蓝技术观察',
    biz_type: 0,
    item_kind: 'article',
    local_id: 10,
    article_index: 1,
    title: '本地知识库备份避坑清单',
    summary: '详细解释 SQLite 只读隔离与云端账单归档。',
    snippet: '详细解释 SQLite 只读隔离与云端账单归档。',
    url: 'https://mp.weixin.qq.com/s/tech-sub-backup',
    timestamp: 1750241100,
    formatted_time: '2025-06-18 18:05:00',
    matched_fields: ['summary'],
  },
]

const TECH_MESSAGE_ROW = {
  local_id: 10,
  create_time: 1750241100,
  timestamp: 1750241100,
  formatted_time: '2025-06-18 18:05:00',
  db_stem: 'biz_message_0',
  table_name: 'Msg_tech',
  anchor: TECH_MAIN_ANCHOR,
  article_index: 0,
  item_kind: 'article',
  biz_name: '深蓝技术观察',
  title: '2025 季度账单与差旅核销指南',
  des: '整理企业差旅与云服务账单核对要点。',
  url: 'https://mp.weixin.qq.com/s/tech-invoice-2025',
  cover: '',
  content_list: [
    {
      title: '2025 季度账单与差旅核销指南',
      url: 'https://mp.weixin.qq.com/s/tech-invoice-2025',
      cover: '',
      summary: '整理企业差旅与云服务账单核对要点。',
      article_index: 0,
      anchor: TECH_MAIN_ANCHOR,
      formatted_time: '2025-06-18 18:05:00',
    },
    {
      title: '本地知识库备份避坑清单',
      url: 'https://mp.weixin.qq.com/s/tech-sub-backup',
      cover: '',
      summary: '详细解释 SQLite 只读隔离与云端账单归档。',
      article_index: 1,
      anchor: TECH_SUB_ANCHOR,
      formatted_time: '2025-06-18 18:05:00',
    },
  ],
}

const TRAVEL_MESSAGE_ROW = {
  local_id: 20,
  create_time: 1750241300,
  timestamp: 1750241300,
  formatted_time: '2025-06-18 18:08:20',
  db_stem: 'biz_message_0',
  table_name: 'Msg_travel',
  anchor: TRAVEL_CARD_ANCHOR,
  article_index: 0,
  item_kind: 'service_card',
  biz_name: '云端航旅服务',
  title: '航班行程与电子账单提醒',
  des: '您的 MU5101 行程已出票，请核对报销凭证。',
  template_body: '航班号：MU5101 上海虹桥-北京首都\n账单金额：￥1,280.00',
  url: 'https://service.example/itinerary/MU5101',
  cover: '',
  content_list: [],
}

const PAY_MESSAGE_ROW = {
  local_id: 30,
  create_time: 1750241400,
  timestamp: 1750241400,
  formatted_time: '2025-06-18 18:10:00',
  db_stem: 'biz_message_0',
  table_name: 'Msg_pay',
  anchor: PAY_BILL_ANCHOR,
  article_index: 0,
  item_kind: 'pay_record',
  biz_name: '微信支付',
  title: '微信支付账单凭证',
  description: '付款金额：￥88.50\n商品：季度云端账单续费',
  merchant_name: '星辰云计算',
  merchant_icon: '',
  url: 'https://pay.weixin.qq.com/bill/9001',
}

const LibrarySaveDialogStub = {
  name: 'LibrarySaveDialog',
  props: ['open', 'account', 'item'],
  emits: ['close', 'saved'],
  template: `<div v-if="open" data-testid="library-dialog-stub" :data-account="account" :data-kind="item?.kind" :data-anchor="item?.source?.anchor" :data-title="item?.title">
    <button type="button" data-testid="library-stub-confirm" @click="$emit('saved', { id: 'lib-1', title: item?.title })">confirm</button>
    <button type="button" data-testid="library-stub-close" @click="$emit('close')">close</button>
  </div>`,
}

const MatterSaveDialogStub = {
  name: 'MatterSaveDialog',
  props: ['account', 'source', 'title', 'contextNote'],
  emits: ['close', 'saved', 'locked'],
  template: `<div data-testid="matter-dialog-stub" :data-account="account" :data-username="source?.username" :data-anchor="source?.anchor" :data-title="title" :data-context="contextNote">
    <button type="button" data-testid="matter-stub-confirm" @click="$emit('saved', { id: 'mat-1', title })">confirm</button>
    <button type="button" data-testid="matter-stub-close" @click="$emit('close')">close</button>
  </div>`,
}

const RecordExportDialogStub = {
  name: 'RecordExportDialog',
  props: ['open', 'dataset', 'title', 'account', 'username', 'subjectName'],
  emits: ['close'],
  template: '<div v-if="open" data-testid="export-dialog-stub" />',
}

let wrapper
let states
let scrollIntoViewSpy

beforeEach(() => {
  states = {}
  mocks.suspended = ref(false)
  mocks.privacy = { privacyMode: ref(false) }
  mocks.chatAccounts = {
    selectedAccount: ref('wxid_a'),
    ensureLoaded: vi.fn(async () => true),
  }
  mocks.api = {
    getBizProxyImageUrl: (url) => `/api/biz/proxy_image?url=${encodeURIComponent(url)}`,
    listBizAccounts: vi.fn(async ({ account }) => ({
      status: 'success',
      account,
      snapshotGeneration: 'legacy',
      total: account === 'wxid_a' ? ACCOUNTS_A.length : 0,
      data: account === 'wxid_a' ? ACCOUNTS_A : [],
    })),
    searchBizMessages: vi.fn(async ({ account, q }) => ({
      status: 'ready',
      account,
      source: 'biz',
      snapshotGeneration: 'legacy',
      query: q,
      total: SEARCH_HITS_A.length,
      items: SEARCH_HITS_A,
      offset: 0,
      limit: 20,
      has_more: false,
      next_offset: SEARCH_HITS_A.length,
      coverage: {
        available: 30,
        searched: 30,
        accounts_scanned: 3,
        message: '已只读检索当前账号下 3 个公众号/服务号的文章标题、摘要与服务卡片正文。',
      },
    })),
    listBizMessages: vi.fn(async ({ account, username, target_local_id }) => {
      if (username === BIZ_TRAVEL) {
        return {
          status: 'success',
          account,
          snapshotGeneration: 'legacy',
          data: [TRAVEL_MESSAGE_ROW],
          scanned: 1,
          hasMore: false,
          ...(target_local_id != null ? { targetFound: true, windowOffset: 0, hasNewer: false } : {}),
        }
      }
      return {
        status: 'success',
        account,
        snapshotGeneration: 'legacy',
        data: [TECH_MESSAGE_ROW],
        scanned: 1,
        hasMore: false,
        ...(target_local_id != null ? { targetFound: true, windowOffset: 15, hasNewer: true } : {}),
      }
    }),
    listBizPayRecords: vi.fn(async ({ account, target_local_id }) => ({
      status: 'success',
      account,
      snapshotGeneration: 'legacy',
      data: [PAY_MESSAGE_ROW],
      scanned: 1,
      hasMore: false,
      ...(target_local_id != null ? { targetFound: true, windowOffset: 0, hasNewer: false } : {}),
    })),
  }

  scrollIntoViewSpy = vi.fn()
  if (typeof Element !== 'undefined') {
    Element.prototype.scrollIntoView = scrollIntoViewSpy
  }
  vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(init ? init() : null)))
})

afterEach(() => {
  wrapper?.unmount()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const mountBiz = async () => {
  wrapper = mount(BizMessages, {
    attachTo: document.body,
    global: {
      stubs: {
        LibrarySaveDialog: LibrarySaveDialogStub,
        MatterSaveDialog: MatterSaveDialogStub,
        RecordExportDialog: RecordExportDialogStub,
      },
    },
  })
  await flushPromises()
}

it('searches across different official accounts, jumps directly to service card and sub-article, and highlights exact items', async () => {
  await mountBiz()

  await wrapper.get('[data-testid="biz-content-search-input"]').setValue('账单')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(mocks.api.searchBizMessages).toHaveBeenCalledWith(
    expect.objectContaining({ account: 'wxid_a', q: '账单', offset: 0, limit: 20 }),
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  )
  const hits = wrapper.findAll('[data-testid="biz-search-hit"]')
  expect(hits).toHaveLength(2)
  expect(hits[0].text()).toContain('云端航旅服务')
  expect(hits[0].text()).toContain('服务通知')
  expect(hits[1].text()).toContain('深蓝技术观察')
  expect(hits[1].text()).toContain('本地知识库备份避坑清单')

  // Jump to service notification card in BIZ_TRAVEL
  await hits[0].get('[data-testid="biz-hit-locate"]').trigger('click')
  await flushPromises()

  expect(mocks.api.listBizMessages).toHaveBeenCalledWith(
    expect.objectContaining({
      account: 'wxid_a',
      username: BIZ_TRAVEL,
      target_local_id: 20,
      target_db_stem: 'biz_message_0',
    }),
    expect.anything(),
  )
  const travelNode = wrapper.get(`[data-biz-anchor="${TRAVEL_CARD_ANCHOR}"]`)
  expect(travelNode.classes()).toContain('biz-item-highlighted')
  expect(travelNode.attributes('data-search-original')).toBe('true')
  expect(travelNode.text()).toContain('MU5101')
  expect(scrollIntoViewSpy).toHaveBeenCalled()

  // Re-expand results and jump to sub-article (article_index=1) in BIZ_TECH
  await wrapper.get('[data-testid="biz-content-search-toggle"]').trigger('click')
  await wrapper.findAll('[data-testid="biz-search-hit"]')[1].get('[data-testid="biz-hit-locate"]').trigger('click')
  await flushPromises()

  expect(mocks.api.listBizMessages).toHaveBeenCalledWith(
    expect.objectContaining({
      account: 'wxid_a',
      username: BIZ_TECH,
      target_local_id: 10,
      target_db_stem: 'biz_message_0',
    }),
    expect.anything(),
  )
  const subNode = wrapper.get(`[data-biz-anchor="${TECH_SUB_ANCHOR}"]`)
  expect(subNode.classes()).toContain('biz-item-highlighted')
  expect(subNode.attributes('data-search-original')).toBe('true')
  expect(wrapper.get(`[data-biz-anchor="${TECH_MAIN_ANCHOR}"]`).classes()).not.toContain('biz-item-highlighted')
  expect(wrapper.find('[data-testid="biz-back-latest"]').exists()).toBe(true)
})

it('opens MatterSaveDialog and LibrarySaveDialog with full biz provenance on articles, sub-articles, and service cards', async () => {
  await mountBiz()

  // Select BIZ_TECH and open dialogs on sub-article (index 1)
  await wrapper.get(`[data-biz-account="${BIZ_TECH}"]`).trigger('click')
  await flushPromises()

  await wrapper.get('[data-testid="biz-subcard-save-matter"]').trigger('click')
  const matterStub = wrapper.get('[data-testid="matter-dialog-stub"]')
  expect(matterStub.attributes('data-account')).toBe('wxid_a')
  expect(matterStub.attributes('data-username')).toBe(BIZ_TECH)
  expect(matterStub.attributes('data-anchor')).toBe(TECH_SUB_ANCHOR)
  expect(matterStub.attributes('data-title')).toBe('本地知识库备份避坑清单')
  expect(matterStub.attributes('data-context')).toContain('深蓝技术观察')
  expect(matterStub.attributes('data-context')).toContain('2025-06-18 18:05:00')
  expect(matterStub.attributes('data-context')).toContain('https://mp.weixin.qq.com/s/tech-sub-backup')
  await wrapper.get('[data-testid="matter-stub-confirm"]').trigger('click')
  expect(wrapper.get('[data-testid="biz-archive-notice"]').text()).toContain('保存为事项')

  await wrapper.get('[data-testid="biz-subcard-save-library"]').trigger('click')
  const libStub = wrapper.get('[data-testid="library-dialog-stub"]')
  expect(libStub.attributes('data-account')).toBe('wxid_a')
  expect(libStub.attributes('data-kind')).toBe('biz')
  expect(libStub.attributes('data-anchor')).toBe(TECH_SUB_ANCHOR)
  expect(libStub.attributes('data-title')).toBe('本地知识库备份避坑清单')
  await wrapper.get('[data-testid="library-stub-confirm"]').trigger('click')
  expect(wrapper.get('[data-testid="biz-archive-notice"]').text()).toContain('存入本地资料夹')

  // Select service card account BIZ_TRAVEL and save to Library & Matter
  await wrapper.get(`[data-biz-account="${BIZ_TRAVEL}"]`).trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="biz-card-save-matter"]').trigger('click')
  expect(wrapper.get('[data-testid="matter-dialog-stub"]').attributes('data-anchor')).toBe(TRAVEL_CARD_ANCHOR)
  expect(wrapper.get('[data-testid="matter-dialog-stub"]').attributes('data-context')).toContain('https://service.example/itinerary/MU5101')
  await wrapper.get('[data-testid="matter-stub-close"]').trigger('click')

  // Select WeChat Pay account and verify pay bill archive actions
  await wrapper.get(`[data-biz-account="${BIZ_PAY}"]`).trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="biz-card-save-library"]').trigger('click')
  expect(wrapper.get('[data-testid="library-dialog-stub"]').attributes('data-anchor')).toBe(PAY_BILL_ANCHOR)
})

it('handles unified search destination jumps, verifies snapshotGeneration, and reports missing targets explicitly', async () => {
  const controller = new AbortController()
  const target = {
    account: 'wxid_a',
    id: TRAVEL_CARD_ANCHOR,
    username: BIZ_TRAVEL,
    localId: 20,
    articleIndex: 0,
    anchor: TRAVEL_CARD_ANCHOR,
    snapshotGeneration: 'legacy',
  }
  states['search-visit'] = ref({ path: '/biz', account: 'wxid_a', target, controller })

  await mountBiz()
  expect(wrapper.get(`[data-biz-anchor="${TRAVEL_CARD_ANCHOR}"]`).attributes('data-search-original')).toBe('true')
  expect(target.error).toBeUndefined()

  // Snapshot mismatch must set explicit error instead of highlighting
  wrapper.unmount()
  const mismatchTarget = { ...target, snapshotGeneration: 'generation-other' }
  states['search-visit'] = ref({ path: '/biz', account: 'wxid_a', target: mismatchTarget, controller: new AbortController() })
  await mountBiz()
  expect(mismatchTarget.error).toContain('快照已变化')

  // Missing item (targetFound: false) must surface explicit error, never silently land on another item
  wrapper.unmount()
  mocks.api.listBizMessages.mockResolvedValueOnce({
    status: 'success',
    account: 'wxid_a',
    snapshotGeneration: 'legacy',
    data: [],
    scanned: 0,
    hasMore: false,
    targetFound: false,
    message: '未找到指定服务卡片',
  })
  const missingTarget = { ...target, localId: 9999, anchor: 'biz:biz_message_0:Msg_travel:9999:0' }
  states['search-visit'] = ref({ path: '/biz', account: 'wxid_a', target: missingTarget, controller: new AbortController() })
  await mountBiz()
  expect(missingTarget.error).toContain('未找到指定服务卡片')
  expect(wrapper.find('[data-search-original="true"]').exists()).toBe(false)
})

it('purges state, aborts in-flight requests, closes dialogs, and discards late responses on account switch and lock screen', async () => {
  await mountBiz()
  await wrapper.get(`[data-biz-account="${BIZ_TRAVEL}"]`).trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="biz-card-save-library"]').trigger('click')
  expect(wrapper.find('[data-testid="library-dialog-stub"]').exists()).toBe(true)

  // Start a slow search, then switch account -> old search aborted & late result discarded
  let resolveSlowSearch
  mocks.api.searchBizMessages.mockImplementationOnce(
    (_params, opts) => new Promise((resolve) => { resolveSlowSearch = { resolve, signal: opts.signal } }),
  )
  await wrapper.get('[data-testid="biz-content-search-input"]').setValue('账单')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(resolveSlowSearch.signal.aborted).toBe(false)

  mocks.chatAccounts.selectedAccount.value = 'wxid_b'
  await flushPromises()

  expect(resolveSlowSearch.signal.aborted).toBe(true)
  expect(wrapper.find('[data-testid="library-dialog-stub"]').exists()).toBe(false)
  expect(wrapper.findAll('[data-testid="biz-search-hit"]')).toHaveLength(0)

  resolveSlowSearch.resolve({
    status: 'ready',
    account: 'wxid_a',
    snapshotGeneration: 'legacy',
    total: 1,
    items: [SEARCH_HITS_A[0]],
    has_more: false,
    next_offset: 1,
  })
  await flushPromises()
  expect(wrapper.text()).not.toContain('云端航旅服务')

  // Switch back to wxid_a, enable privacy mode, verify blur, then lock desktop -> all state cleared
  mocks.chatAccounts.selectedAccount.value = 'wxid_a'
  mocks.privacy.privacyMode.value = true
  await flushPromises()
  expect(wrapper.get('[data-testid="biz-content-search-input"]').classes()).toContain('privacy-blur')

  mocks.suspended.value = true
  await flushPromises()
  expect(wrapper.text()).toContain('桌面已锁定')
  expect(wrapper.findAll('[data-biz-account]')).toHaveLength(0)
  expect(wrapper.get('[data-testid="biz-content-search-input"]').element.disabled).toBe(true)
})

it('clears view state when backend responds with HTTP 423 app lock', async () => {
  await mountBiz()
  const err423 = new Error('应用已锁定，请先在桌面端解锁')
  err423.status = 423
  mocks.api.searchBizMessages.mockRejectedValueOnce(err423)

  await wrapper.get('[data-testid="biz-content-search-input"]').setValue('账单')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(wrapper.findAll('[data-biz-account]')).toHaveLength(0)
  expect(wrapper.findAll('[data-testid="biz-search-hit"]')).toHaveLength(0)
  expect(wrapper.text()).toContain('应用已锁定')
})

it('supports direct archive from search hits, pagination snapshot guard, filters, and rejects non-http URLs', async () => {
  mocks.api.searchBizMessages
    .mockResolvedValueOnce({
      status: 'ready',
      account: 'wxid_a',
      source: 'biz',
      snapshotGeneration: 'legacy',
      query: '账单',
      total: 2,
      items: [SEARCH_HITS_A[0]],
      offset: 0,
      limit: 20,
      has_more: true,
      next_offset: 1,
      coverage: { available: 10, searched: 10, accounts_scanned: 2, message: '跨号检索完成' },
    })
    .mockResolvedValueOnce({
      status: 'ready',
      account: 'wxid_a',
      source: 'biz',
      snapshotGeneration: 'generation-changed',
      query: '账单',
      total: 2,
      items: [SEARCH_HITS_A[1]],
      offset: 1,
      limit: 20,
      has_more: false,
      next_offset: 2,
      coverage: { available: 10, searched: 10, accounts_scanned: 2, message: '跨号检索完成' },
    })

  await mountBiz()
  await wrapper.get('[data-testid="biz-content-search-kind"]').setValue('service_card')
  await wrapper.get('[data-testid="biz-content-search-input"]').setValue('账单')
  await wrapper.get('form').trigger('submit')
  await flushPromises()

  expect(mocks.api.searchBizMessages).toHaveBeenCalledWith(
    expect.objectContaining({ item_kind: 'service_card', q: '账单' }),
    expect.anything(),
  )

  // Archive directly from search hit card
  const hit = wrapper.get('[data-testid="biz-search-hit"]')
  await hit.get('[data-testid="biz-hit-save-matter"]').trigger('click')
  expect(wrapper.get('[data-testid="matter-dialog-stub"]').attributes('data-anchor')).toBe(TRAVEL_CARD_ANCHOR)
  await wrapper.get('[data-testid="matter-stub-close"]').trigger('click')

  await hit.get('[data-testid="biz-hit-save-library"]').trigger('click')
  expect(wrapper.get('[data-testid="library-dialog-stub"]').attributes('data-anchor')).toBe(TRAVEL_CARD_ANCHOR)
  await wrapper.get('[data-testid="library-stub-close"]').trigger('click')

  // Loading next page when snapshotGeneration changed must report an explicit error
  await wrapper.get('[data-testid="biz-content-search-more"]').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('资料快照已变化')

  // Reject javascript: URLs in rendered cards
  mocks.api.listBizMessages.mockResolvedValueOnce({
    status: 'success',
    account: 'wxid_a',
    snapshotGeneration: 'legacy',
    data: [{ ...TRAVEL_MESSAGE_ROW, url: 'javascript:alert(1)' }],
    scanned: 1,
    hasMore: false,
  })
  await wrapper.get(`[data-biz-account="${BIZ_TRAVEL}"]`).trigger('click')
  await flushPromises()
  expect(wrapper.find('a[href^="javascript:"]').exists()).toBe(false)
})
