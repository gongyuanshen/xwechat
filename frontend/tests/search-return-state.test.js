import { mount } from '@vue/test-utils'
import { reactive, ref, toRefs } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SearchReturnBar from '../components/search/SearchReturnBar.vue'
import { useSearchVisit } from '../composables/useSearchVisit'

let chat, profiles, desktop, state, wrapper
vi.mock('pinia', () => ({ storeToRefs: store => toRefs(store) }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => profiles }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => chat }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => reactive({ privacyMode: false }) }))
vi.mock('~/composables/useDesktopSuspended', () => ({ useDesktopSuspended: () => desktop }))

beforeEach(() => {
  const data = {}
  vi.stubGlobal('useState', (key, init) => data[key] ??= ref(init()))
  vi.stubGlobal('useRoute', () => ({ path: '/chat/room' }))
  vi.stubGlobal('navigateTo', vi.fn())
  chat = reactive({ selectedAccount: 'alice' })
  profiles = reactive({ selectedAccount: 'alice', revisions: {} })
  desktop = ref(false)
  wrapper = mount(SearchReturnBar)
  state = useSearchVisit()
})
afterEach(() => { wrapper.unmount(); vi.unstubAllGlobals() })

async function startTrip() {
  state.lookup.value = { account: 'alice', q: 'secret' }
  const row = document.createElement('article')
  row.dataset.searchKey = 'doc'
  await state.open({
    props: { account: 'alice', revision: 0, embedded: true, q: 'secret' },
    target: { kind: 'source', account: 'alice', username: 'room', anchor: 'file-42' },
    row, view: 'all', path: '/chat', data: { sources: ['documents'] },
  })
  expect(state.lookup.value).toBeNull()
  expect(navigateTo).not.toHaveBeenCalled()
  return state.visit.value.target.signal
}

it.each(['lock', 'chat', 'profile', 'restore'])('invalidates the visit and its navigation on %s', async change => {
  const signal = await startTrip()
  profiles.revisions = { bob: 1 }
  expect(signal.aborted).toBe(false)
  if (change === 'lock') desktop.value = true
  if (change === 'chat') chat.selectedAccount = 'bob'
  if (change === 'profile') profiles.selectedAccount = 'bob'
  if (change === 'restore') profiles.revisions = { alice: 1 }
  expect(signal.aborted).toBe(true)
  expect(state.visit.value).toBeNull()
  expect(useState('ai-navigation-target').value).toBeNull()
})

it('keeps the in-chat return off the URL and clears the open workspace on lock', async () => {
  await startTrip()
  await wrapper.get('button').trigger('click')
  expect(state.lookup.value).toEqual({ account: 'alice', q: 'secret', view: 'all' })
  expect(navigateTo).not.toHaveBeenCalled()
  desktop.value = true
  expect(state.lookup.value).toBeNull()
  expect(state.epoch.value).toBe(1)
})

it('renders 返回导出任务 and 返回与我有关 return labels and preserves return routing', async () => {
  const row = document.createElement('li')
  row.dataset.searchKey = '3'
  await state.open({
    props: { account: 'alice', revision: 0, embedded: false },
    view: 'export-missing',
    path: '/chat',
    row,
    data: { exportId: 'exp-1', source: 'jobs', returnPath: '/contacts' },
    target: { kind: 'source', origin: 'export-missing', account: 'alice', username: 'room', anchor: 'm:t:3' },
  })
  await wrapper.vm.$nextTick()
  expect(wrapper.get('button').text()).toContain('返回导出任务')
  await wrapper.get('button').trigger('click')
  expect(state.visit.value.returning).toBe(true)
  expect(navigateTo).toHaveBeenLastCalledWith('/contacts')

  const snsRoute = reactive({ path: '/sns' })
  vi.stubGlobal('useRoute', () => snsRoute)
  const snsBar = mount(SearchReturnBar)
  try {
    const article = document.createElement('article')
    article.dataset.searchKey = 'ev-9'
    await state.open({
      props: { account: 'alice', revision: 0, embedded: true },
      view: 'sns-interactions',
      path: '/sns',
      row: article,
      data: { key: 'ev-9' },
      target: { origin: 'sns-interactions', account: 'alice', id: '99', version: 'v1' },
    })
    await snsBar.vm.$nextTick()
    expect(snsBar.get('button').text()).toContain('返回与我有关')
    navigateTo.mockClear()
    await snsBar.get('button').trigger('click')
    expect(state.visit.value.returning).toBe(true)
    expect(navigateTo).not.toHaveBeenCalled()
  } finally {
    snsBar.unmount()
  }
})

it('renders 返回转账与红包 and 返回撤回记录 labels, preserves visit on return route, and clears on unrelated navigation', async () => {
  const route = reactive({ path: '/chat' })
  vi.stubGlobal('useRoute', () => route)
  const nav = vi.fn(target => { route.path = typeof target === 'string' ? target : target.path })
  vi.stubGlobal('navigateTo', nav)
  const bar = mount(SearchReturnBar)
  try {
    const payRow = document.createElement('article')
    payRow.dataset.searchKey = 'transfer-tr_1-9007199254740993123'
    await state.open({
      props: { account: 'alice', revision: 0, embedded: false },
      view: 'payments',
      path: '/chat',
      row: payRow,
      data: { filters: { keyword: '房租', kindFilter: 'transfer', statusFilter: 'received' } },
      target: { kind: 'source', origin: 'search', account: 'alice', username: 'room', anchor: 'message_0:Msg_r:5', snapshotGeneration: 'g1' },
    })
    await bar.vm.$nextTick()
    expect(bar.get('button').text()).toContain('返回转账与红包')
    await bar.get('button').trigger('click')
    expect(nav).toHaveBeenLastCalledWith('/payments')
    expect(state.visit.value?.view).toBe('payments')

    // Navigating away to an unrelated route clears stale return visit.
    route.path = '/contacts'
    await bar.vm.$nextTick()
    expect(state.visit.value).toBeNull()

    // Anti-revoke-only session open uses /chat/<encoded-username> and returns to /revokes.
    const revRow = document.createElement('article')
    revRow.dataset.searchKey = 'single-9007199254740993789-1700000090'
    await state.open({
      props: { account: 'alice', revision: 0, embedded: false },
      view: 'revokes',
      path: '/chat/12345%40chatroom',
      row: revRow,
      data: { filters: { keyword: '机密' } },
      target: { account: 'alice', username: '12345@chatroom', snapshotGeneration: 'g1' },
    })
    route.path = '/chat/12345@chatroom'
    await bar.vm.$nextTick()
    expect(bar.get('button').text()).toContain('返回撤回记录')
    await bar.get('button').trigger('click')
    expect(nav).toHaveBeenLastCalledWith('/revokes')
    expect(state.visit.value?.view).toBe('revokes')

    // Favorites exact anchor jump returns cleanly to /favorites with "返回收藏".
    const favRow = document.createElement('article')
    favRow.dataset.searchKey = '1-9007199254740993111'
    await state.open({
      props: { account: 'alice', revision: 0, embedded: false },
      view: 'favorites',
      path: '/chat',
      row: favRow,
      data: { filters: { keyword: '合同', kindFilter: '1', tagFilter: '1' } },
      target: { kind: 'source', origin: 'search', account: 'alice', username: 'wxid_peer', anchor: 'message_0:Msg_p:5', snapshotGeneration: 'g1' },
    })
    route.path = '/chat'
    await bar.vm.$nextTick()
    expect(bar.get('button').text()).toContain('返回收藏')
    await bar.get('button').trigger('click')
    expect(nav).toHaveBeenLastCalledWith('/favorites')
    expect(state.visit.value?.view).toBe('favorites')

    // Returning from /favorites to /library or /matters clears search-visit so subsequent /favorites visits aren't hijacked.
    for (const [viewName, label, expectedRoute] of [
      ['library', '返回本地资料夹', '/library'],
      ['matters', '返回事项状态面板', '/matters'],
    ]) {
      await state.open({
        props: { account: 'alice', revision: 0, embedded: false },
        view: viewName,
        path: '/favorites',
        target: { origin: viewName, account: 'alice', localId: 1, serverId: '6001' },
      })
      route.path = '/favorites'
      await bar.vm.$nextTick()
      expect(bar.get('button').text()).toContain(label)
      await bar.get('button').trigger('click')
      expect(nav).toHaveBeenLastCalledWith(expectedRoute)
      expect(state.visit.value).toBeNull()
    }
  } finally {
    bar.unmount()
  }
})
