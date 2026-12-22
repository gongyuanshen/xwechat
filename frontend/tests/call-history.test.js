import { flushPromises, mount } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Calls from '~/pages/calls.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'
import { featureById, defaultPins } from '~/lib/sidebar-layout'

const requests = []
let wrapper, profiles, privacy, state, generation
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => profiles }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: 'A' }) }))
vi.mock('~/composables/usePrivacyText', () => ({ usePrivacyText: () => ({
  privacyMode: privacy, starName: name => privacy.value ? '***' : name,
}) }))
vi.mock('~/composables/useApi', () => ({ useApi: () => ({
  listCallHistory: input => new Promise((resolve, reject) => requests.push({ input, resolve, reject })),
  getSnapshotRefreshStatus: async ({ account }) => ({ account, generation }),
}) }))

function respond(index, anchor, extra = {}) {
  requests[index].resolve({
    account: requests[index].input.account, snapshotGeneration: 'g1', status: 'success',
    items: [{ username: 'peer', anchor, conversationName: '林舟', media: 'video', direction: 'unknown',
      timestamp: 1750240800, result: 'connected', durationSeconds: null }],
    summary: { total: 2, connected: 2, unknownDuration: 2, knownSeconds: 0, unknownResult: 0 },
    nextCursor: 'v1:1', ...extra,
  })
  return flushPromises()
}

beforeEach(() => {
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  vi.stubGlobal('navigateTo', vi.fn())
  requests.length = 0
  profiles = reactive({ accounts: ['A', 'B', 'C'], chatAccounts: ['A', 'B'], selectedAccount: 'A',
    revisions: {}, loaded: true, ensureLoaded: vi.fn() })
  state = useSearchVisit()
  generation = 'g1'
  privacy = ref(false)
  wrapper = mount(Calls, { attachTo: document.body })
})
afterEach(() => { wrapper.unmount(); vi.unstubAllGlobals() })

it('exposes calls in More, hides private names and does not turn an unknown duration into zero', async () => {
  expect(featureById.get('calls')).toMatchObject({ name: '通话记录', path: '/calls' })
  expect(defaultPins).not.toContain('calls')
  privacy.value = true
  await respond(0, 'row')
  expect(wrapper.get('article').text()).toContain('方向未知')
  expect(wrapper.get('article').text()).toContain('时长未知')
  expect(wrapper.text()).not.toMatch(/林舟|00:00:00/)
  expect(wrapper.get('.summary').text()).toContain('已知时长 —')
})

it('submits inclusive local dates and exact facets; rejects a reversed range before fetching', async () => {
  await wrapper.get('[aria-label=开始日期]').setValue('2026-06-12')
  await wrapper.get('[aria-label=结束日期]').setValue('2026-06-11')
  await wrapper.get('form').trigger('submit')
  expect(requests).toHaveLength(1)
  expect(wrapper.get('[role=alert]').text()).toContain('开始日期')
  await wrapper.get('[aria-label=结束日期]').setValue('2026-06-12')
  await wrapper.get('[aria-label=全部类型]').setValue('audio')
  await wrapper.get('[aria-label=全部方向]').setValue('incoming')
  await wrapper.get('[aria-label=全部结果]').setValue('missed')
  await wrapper.get('form').trigger('submit')
  expect(requests[1].input).toMatchObject({ account: 'A', media: 'audio', direction: 'incoming', result: 'missed',
    start_time: new Date(2026, 5, 12).getTime() / 1000, end_time: new Date(2026, 5, 12, 23, 59, 59).getTime() / 1000 })
  await respond(0, 'stale')
  expect(wrapper.find('article').exists()).toBe(false)
  await respond(1, '', { status: 'index_stale', message: '需要重建' })
  expect(wrapper.get('[role=alert]').text()).toContain('更新索引')
})

it('cancels A-B-A, a restored account, a lock and non-chat sources', async () => {
  profiles.selectedAccount = 'B'
  profiles.selectedAccount = 'A'
  profiles.revisions.A = 1
  expect(requests.map(r => r.input.signal.aborted)).toEqual([true, true, true, false])
  await respond(3, 'present')
  await respond(0, 'old')
  requests[1].reject(new Error('late error'))
  await flushPromises()
  expect(wrapper.get('article').attributes('data-search-key')).toBe('present')
  expect(wrapper.text()).not.toContain('late error')
  await wrapper.get('.more').trigger('click')
  state.suspended.value = true
  await respond(4, 'locked')
  expect(wrapper.find('article').exists()).toBe(false)
  profiles.selectedAccount = 'C'
  state.suspended.value = false
  await flushPromises()
  expect(requests).toHaveLength(5)
  expect(wrapper.text()).toContain('已导入聊天记录')
})

it('keeps loaded pages, filters and the exact scroll anchor for a return from chat', async () => {
  await wrapper.get('[aria-label=联系人]').setValue('  舟  ')
  await wrapper.get('form').trigger('submit')
  await respond(1, 'first')
  await wrapper.get('.more').trigger('click')
  expect(requests[2].input).toMatchObject({ account: 'A', q: '舟', cursor: 'v1:1' })
  await respond(2, 'second', { nextCursor: null })
  const row = wrapper.findAll('article')[1]
  row.element.getBoundingClientRect = () => ({ top: -91 })
  await row.get('button').trigger('click')
  expect(navigateTo).toHaveBeenCalledWith('/chat')
  expect(state.visit.value.target).toMatchObject({ username: 'peer', anchor: 'second', account: 'A', snapshotGeneration: 'g1' })
  wrapper.unmount()
  wrapper = mount(Calls, { attachTo: document.body })
  await flushPromises()
  expect(wrapper.get('[aria-label=联系人]').element.value.trim()).toBe('舟')
  expect(wrapper.get('[data-search-scroll]').element.scrollTop).toBe(91)
  expect(wrapper.get('article.returned button').element).toBe(document.activeElement)
  expect(requests).toHaveLength(3)
  expect(state.visit.value).toBeNull()
})

it('does not restore results or append a page from a changed snapshot', async () => {
  await respond(0, 'old')
  await wrapper.get('.more').trigger('click')
  await respond(1, 'new', { snapshotGeneration: 'g2' })
  expect(wrapper.find('article').exists()).toBe(false)
  expect(wrapper.get('[role=alert]').text()).toContain('快照')
  await wrapper.get('form').trigger('submit')
  await respond(2, 'old')
  await wrapper.get('article button').trigger('click')
  generation = 'g2'
  wrapper.unmount()
  wrapper = mount(Calls)
  await flushPromises()
  expect(wrapper.find('article').exists()).toBe(false)
  expect(wrapper.get('[role=alert]').text()).toContain('快照')
  expect(state.visit.value).toBeNull()
})
