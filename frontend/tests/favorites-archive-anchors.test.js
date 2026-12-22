import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive, ref, toRefs } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import FavoritesPage from '~/pages/favorites.vue'
import SearchReturnBar from '~/components/search/SearchReturnBar.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'

const BIG_FAV_SID = '9007199254740993111'
const BIG_MISSING_SID = '9007199254740993117'
const BIG_NOTE_SID = '9007199254740993115'

let chatStore, appAccounts, privacyStore, desktopSuspended, route, apiMock
let favoriteRequests, snapshotGeneration
const wrappers = []

vi.mock('pinia', () => ({ storeToRefs: store => toRefs(store) }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => chatStore }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => appAccounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => privacyStore }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => desktopSuspended }))
vi.mock('~/composables/useApi', () => ({ useApi: () => apiMock }))
vi.mock('~/composables/useApiBase', () => ({ useApiBase: () => '/api' }))

const track = wrapper => {
  wrappers.push(wrapper)
  return wrapper
}

const stubs = {
  ErrorNotice: { name: 'ErrorNotice', props: ['message', 'compact'], template: '<div role="alert">{{ message }}</div>' },
  RecordExportDialog: { name: 'RecordExportDialog', props: ['open', 'account', 'dataset'], template: '<div />' },
  ChatHistoryFloatingWindows: { name: 'ChatHistoryFloatingWindows', props: ['state'], template: '<div />' },
  MessageContent: { name: 'MessageContent', props: ['message', 'state'], template: '<div class="stub-msg">{{ message.content }}</div>' },
  LibrarySaveDialog: {
    name: 'LibrarySaveDialog',
    props: ['open', 'account', 'item'],
    emits: ['close', 'saved', 'locked'],
    template: '<div data-testid="library-save-dialog">{{ account }}|{{ item.kind }}|{{ item.source.username }}|{{ item.source.anchor }}|{{ item.title }}|{{ (item.tags || []).join(",") }}<button type="button" data-testid="emit-lib-saved" @click="$emit(\'saved\', { id: \'lib-1\' })">ok</button></div>',
  },
  MatterSaveDialog: {
    name: 'MatterSaveDialog',
    props: ['account', 'source', 'title'],
    emits: ['close', 'saved', 'locked'],
    template: '<div data-testid="matter-save-dialog">{{ account }}|{{ source.username }}|{{ source.anchor }}|{{ title }}<button type="button" data-testid="emit-matter-saved" @click="$emit(\'saved\', { id: \'mat-1\' })">ok</button></div>',
  },
}

const sampleFavorites = () => [
  {
    localId: 1,
    serverId: BIG_FAV_SID,
    serverIdStr: BIG_FAV_SID,
    favoriteId: `1:${BIG_FAV_SID}`,
    favoriteAnchor: `favorite:1:${BIG_FAV_SID}`,
    favoriteSourceUsername: 'wxid_peer_lin',
    type: 1,
    typeLabel: '文本',
    title: '重要合同条款',
    summary: '重要合同条款已确认，请周五前签字。',
    textBlocks: ['重要合同条款已确认，请周五前签字。'],
    attachments: [],
    displayItems: [],
    updateTime: 1700000900,
    updateTimeText: '2023-11-14 22:28',
    conversationUsername: 'wxid_peer_lin',
    senderUsername: 'wxid_peer_lin',
    senderContact: { username: 'wxid_peer_lin', displayName: '林舟' },
    sourceId: '9007199254740993501',
    sourceMessageServerId: '9007199254740993501',
    anchorId: 'message_0:Msg_peer:5',
    anchorUsername: 'wxid_peer_lin',
    anchorStatus: 'available',
    anchorSource: 'message_db',
    anchorReason: '',
    tags: [{ localId: 1, serverId: 101, name: '项目重点', seq: 1 }],
    tagIds: [1],
  },
  {
    localId: 5,
    serverId: BIG_NOTE_SID,
    serverIdStr: BIG_NOTE_SID,
    favoriteId: `5:${BIG_NOTE_SID}`,
    favoriteAnchor: `favorite:5:${BIG_NOTE_SID}`,
    favoriteSourceUsername: 'alice_acc',
    type: 18,
    typeLabel: '笔记',
    title: '周五评审清单',
    summary: '核对安全红线与性能基线',
    textBlocks: ['核对安全红线与性能基线'],
    attachments: [],
    displayItems: [],
    updateTime: 1700000860,
    updateTimeText: '2023-11-14 22:27',
    conversationUsername: 'alice_acc',
    senderUsername: 'alice_acc',
    sourceId: 'Note_local_only',
    sourceMessageServerId: '',
    anchorId: null,
    anchorUsername: '',
    anchorStatus: 'missing',
    anchorSource: 'none',
    anchorReason: '该收藏为本地笔记，没有对应的单条聊天原消息。',
    tags: [],
    tagIds: [],
  },
  {
    localId: 7,
    serverId: BIG_MISSING_SID,
    serverIdStr: BIG_MISSING_SID,
    favoriteId: `7:${BIG_MISSING_SID}`,
    favoriteAnchor: `favorite:7:${BIG_MISSING_SID}`,
    favoriteSourceUsername: 'wxid_peer_lin',
    type: 1,
    typeLabel: '文本',
    title: '缺失原消息收藏',
    summary: '已被删除的原消息文本',
    textBlocks: ['已被删除的原消息文本'],
    attachments: [],
    displayItems: [],
    updateTime: 1700000840,
    updateTimeText: '2023-11-14 22:27',
    conversationUsername: 'wxid_peer_lin',
    senderUsername: 'wxid_peer_lin',
    senderContact: { username: 'wxid_peer_lin', displayName: '林舟' },
    sourceId: '9007199254740993599',
    sourceMessageServerId: '9007199254740993599',
    anchorId: null,
    anchorUsername: '',
    anchorStatus: 'missing',
    anchorSource: 'none',
    anchorReason: '当前快照的消息库中未找到该收藏对应的原消息（原消息可能已被删除或不在当前快照范围内）。',
    tags: [],
    tagIds: [],
  },
]

beforeEach(() => {
  const states = {}
  vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(init())))
  route = reactive({ path: '/favorites' })
  vi.stubGlobal('useRoute', () => route)
  vi.stubGlobal('useHead', vi.fn())
  vi.stubGlobal('navigateTo', vi.fn(async target => {
    route.path = typeof target === 'string' ? target : target.path
    return true
  }))

  snapshotGeneration = 'snap-fav-1'
  favoriteRequests = []
  chatStore = reactive({
    selectedAccount: 'alice_acc',
    ensureLoaded: vi.fn(async () => true),
    setSelectedAccount: vi.fn(v => { chatStore.selectedAccount = v }),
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
    listFavorites: vi.fn(async params => {
      favoriteRequests.push(params)
      return {
        status: 'success',
        account: params.account,
        snapshotGeneration,
        total: 3,
        databaseTotal: 3,
        hasMore: false,
        items: sampleFavorites(),
        tags: [{ localId: 1, serverId: 101, name: '项目重点', seq: 1 }],
        typeCounts: { 1: 2, 18: 1 },
      }
    }),
    getSnapshotRefreshStatus: vi.fn(async ({ account }) => ({ account, generation: snapshotGeneration })),
    openChatMediaFolder: vi.fn(),
  }
})

afterEach(() => {
  while (wrappers.length) wrappers.pop().unmount()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('Favorites archiving, exact anchor jump, return bar, and redlines', () => {
  it('mounts LibrarySaveDialog and MatterSaveDialog with stable favorite provenance for chat and note items', async () => {
    const wrapper = track(mount(FavoritesPage, { global: { stubs } }))
    await flushPromises()

    const rows = wrapper.findAll('article.favorite-message-row')
    expect(rows).toHaveLength(3)

    // Save chat-backed favorite #1 into Local Library.
    await rows[0].get('[data-action="save-library"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="library-save-dialog"]').text()).toContain(
      `alice_acc|favorite|wxid_peer_lin|favorite:1:${BIG_FAV_SID}|重要合同条款|项目重点`
    )
    await wrapper.get('[data-testid="emit-lib-saved"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="library-save-dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('已归入本地资料夹')

    // Save standalone note #5 as a Matter.
    await rows[1].get('[data-action="save-matter"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="matter-save-dialog"]').text()).toContain(
      `alice_acc|alice_acc|favorite:5:${BIG_NOTE_SID}|周五评审清单`
    )
    await wrapper.get('[data-testid="emit-matter-saved"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="matter-save-dialog"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('已存为事项')
  })

  it('jumps directly to exact original message anchor and restores filters, scroll position, and focus via SearchReturnBar', async () => {
    const returnBar = track(mount(SearchReturnBar))
    const page1 = track(mount(FavoritesPage, { attachTo: document.body, global: { stubs } }))
    await flushPromises()

    // Set filters before jumping.
    await page1.get('select[aria-label="按收藏标签筛选"]').setValue('1')
    await flushPromises()
    const scrollContainer = page1.get('[data-search-scroll]').element
    scrollContainer.scrollTop = 240
    const row0 = page1.findAll('article.favorite-message-row')[0]

    await row0.get('[data-action="locate-source"]').trigger('click')
    await flushPromises()

    expect(navigateTo).toHaveBeenCalledWith('/chat')
    expect(useState('ai-navigation-target').value).toMatchObject({
      kind: 'source',
      origin: 'search',
      account: 'alice_acc',
      username: 'wxid_peer_lin',
      anchor: 'message_0:Msg_peer:5',
      snapshotGeneration: 'snap-fav-1',
    })

    // Return bar on /chat displays "返回收藏" and returns cleanly.
    await nextTick()
    expect(returnBar.get('button').text()).toContain('返回收藏')
    await returnBar.get('button').trigger('click')
    await flushPromises()
    expect(route.path).toBe('/favorites')

    // Unmount first instance and remount to simulate full page return restoration.
    page1.unmount()
    const callsBeforeReturn = apiMock.listFavorites.mock.calls.length
    const page2 = track(mount(FavoritesPage, { attachTo: document.body, global: { stubs } }))
    await flushPromises()

    // Restoration uses saved snapshot + verifies snapshotGeneration without wiping filters.
    expect(apiMock.getSnapshotRefreshStatus).toHaveBeenCalledWith(expect.objectContaining({ account: 'alice_acc' }))
    expect(apiMock.listFavorites.mock.calls.length).toBe(callsBeforeReturn)
    expect(page2.get('select[aria-label="按收藏标签筛选"]').element.value).toBe('1')
    expect(page2.findAll('article.favorite-message-row')[0].classes()).toContain('is-returned')
    expect(useSearchVisit().visit.value).toBeNull()
  })

  it('shows explicit reason and never navigates to chat bottom when original message is missing or note-only', async () => {
    const wrapper = track(mount(FavoritesPage, { global: { stubs } }))
    await flushPromises()

    const rows = wrapper.findAll('article.favorite-message-row')
    // Inline anchor reasons displayed for note (#5) and missing (#7).
    expect(rows[1].get('[data-testid="favorite-anchor-reason"]').text()).toContain('本地笔记')
    expect(rows[2].get('[data-testid="favorite-anchor-reason"]').text()).toContain('未找到该收藏对应的原消息')

    // Clicking "定位原消息" or avatar on missing item displays explicit alert and NEVER calls navigateTo!
    await rows[2].get('[data-action="locate-source"]').trigger('click')
    await flushPromises()
    expect(navigateTo).not.toHaveBeenCalled()
    expect(wrapper.get('[role="alert"]').text()).toContain('未找到该收藏对应的原消息')

    await rows[2].get('.favorite-avatar').trigger('click')
    await flushPromises()
    expect(navigateTo).not.toHaveBeenCalled()
  })

  it('discards stale responses on account switch, clears state on lock/423, and closes dialogs on privacy mode', async () => {
    let resolveOld
    let oldSignal
    apiMock.listFavorites.mockImplementationOnce(params => {
      oldSignal = params.signal
      return new Promise(resolve => { resolveOld = resolve })
    })
    const wrapper = track(mount(FavoritesPage, { global: { stubs } }))
    await flushPromises()
    expect(oldSignal?.aborted).toBe(false)

    // Switch account before first request finishes -> aborts old signal & ignores late old response.
    apiMock.listFavorites.mockResolvedValueOnce({
      status: 'success',
      account: 'bob_acc',
      snapshotGeneration: 'snap-bob',
      total: 1,
      databaseTotal: 1,
      hasMore: false,
      items: [{ ...sampleFavorites()[1], localId: 99, title: '鲍勃专属收藏', textBlocks: ['鲍勃专属正文'], favoriteSourceUsername: 'bob_acc' }],
      tags: [],
      typeCounts: { 18: 1 },
    })
    chatStore.selectedAccount = 'bob_acc'
    await flushPromises()
    expect(oldSignal?.aborted).toBe(true)

    resolveOld({
      status: 'success',
      account: 'alice_acc',
      snapshotGeneration: 'snap-fav-1',
      total: 1,
      databaseTotal: 1,
      hasMore: false,
      items: [sampleFavorites()[0]],
      tags: [],
      typeCounts: { 1: 1 },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('鲍勃专属正文')
    expect(wrapper.text()).not.toContain('重要合同条款已确认')

    // Open library save dialog, then toggle privacy mode -> dialog closes and alerts blur.
    await wrapper.get('[data-action="save-library"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="library-save-dialog"]').exists()).toBe(true)
    privacyStore.privacyMode = true
    await nextTick()
    expect(wrapper.find('[data-testid="library-save-dialog"]').exists()).toBe(false)

    // Desktop lock clears all items and displays lock screen status.
    desktopSuspended.value = true
    await nextTick()
    expect(wrapper.findAll('article.favorite-message-row')).toHaveLength(0)
    expect(wrapper.text()).toContain('资料已锁定')

    // Unlock and simulate HTTP 423 response -> clears items and surfaces 423 detail.
    apiMock.listFavorites.mockRejectedValueOnce(Object.assign(new Error('应用已锁定'), { status: 423, data: { detail: '应用已锁定，请解锁后重试。' } }))
    desktopSuspended.value = false
    await flushPromises()
    expect(wrapper.findAll('article.favorite-message-row')).toHaveLength(0)
    expect(wrapper.get('[role="alert"]').text()).toContain('应用已锁定')
  })
})
