import { flushPromises, mount } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useApi } from '~/composables/useApi'
import SnsPage from '~/pages/sns.vue'

let account, privacyMode, api, wrapper, lock
vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn() }) }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode, init: vi.fn() }) }))
vi.mock('~/composables/chat/useSnapshotRefresh', () => ({ useSnapshotRefresh: () => ({ syncing: ref(false) }) }))
vi.mock('~/lib/server-error-logging', () => ({ reportServerErrorFromError: vi.fn(), reportServerErrorFromResponse: vi.fn() }))

const postId = '18446744073709551613'
const event = {
  id: 'event', kind: 'comment', actor: 'friend', actorName: '好友甲', createTime: 1781263538,
  content: '评论正文', postState: 'available', postId,
}
const page = (changes = {}) => ({
  account: 'a', snapshotVersion: 'v1', kind: 'all', incomplete: 0, items: [event], nextCursor: null,
  ...changes,
})
const timeline = (changes = {}) => ({
  account: 'a', snapshotVersion: 'v1', snapshotGeneration: 'legacy', limit: 20, hasMore: false,
  timeline: [{ id: postId, username: 'friend', createTime: 1, type: 1, contentDesc: '原帖', media: [], likes: [], comments: [] }],
  ...changes,
})
const button = text => wrapper.findAll('button').find(b => b.text() === text)
const click = async text => {
  await button(text).trigger('click')
  await flushPromises()
}
const dialog = () => wrapper.get('dialog[aria-label="与我有关"]')
const open = async () => {
  wrapper = mount(SnsPage, { attachTo: document.body, global: {
    directives: { 'chat-lazy-src': {} },
    stubs: { LivePhotoIcon: true, SnapshotRefreshControl: true,
      ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' } },
  } })
  await flushPromises()
  await click('与我有关')
}

beforeEach(() => {
  process.client = true
  vi.useFakeTimers()
  account = ref('a')
  privacyMode = ref(false)
  window.wechatDesktop = {
    onAppLockChanged: fn => { lock = fn; return vi.fn() },
    onBackendChanging: () => vi.fn(),
  }
  api = {
    listSnsTimeline: vi.fn(async () => timeline()),
    listSnsUsers: vi.fn(async () => ({ items: [] })),
    listSnsInteractions: vi.fn(async () => page()),
    getSnsSnapshotStatus: vi.fn(async () => ({ status: 'ok', available: true, version: 'v1' })),
  }
  for (const [name, value] of Object.entries({
    ref, reactive, computed, watch, nextTick, onMounted, onUnmounted, useHead: vi.fn(), useApi: () => api,
    useState: () => ref(null), useApiBase: () => '/api', $fetch: vi.fn(async () => ({ wxid: 'a' })),
  })) vi.stubGlobal(name, value)
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete process.client
  delete window.wechatDesktop
})

it('传递账号、筛选、快照、游标和取消信号', async () => {
  const signal = new AbortController().signal
  const params = { account: 'a', kind: 'like', snapshot_version: 'v1', limit: '20', cursor: '20.hash' }
  await useApi().listSnsInteractions({ ...params, signal })
  const [raw, options] = $fetch.mock.calls[0]
  const url = new URL(raw, 'http://127.0.0.1')
  expect(options.baseURL + url.pathname).toBe('/api/sns/interactions')
  expect(Object.fromEntries(url.searchParams)).toEqual(params)
  expect(options).toMatchObject({ signal, retry: 0 })
})

it('互动分页保留同人评论、区分缺失原帖，筛选不残留', async () => {
  api.listSnsInteractions.mockResolvedValueOnce(page({ nextCursor: '20.next' }))
    .mockResolvedValueOnce(page({ items: [{ ...event, id: 'second', content: '第二条', postState: 'missing' }] }))
    .mockResolvedValueOnce(page({ items: [], kind: 'like' }))
  await open()
  expect(dialog().get('article').text()).toContain('评论正文')
  await click('加载更多')
  expect(api.listSnsInteractions.mock.lastCall[0]).toMatchObject({
    cursor: '20.next', snapshot_version: 'v1', account: 'a', kind: 'all', limit: 20,
  })
  expect(dialog().findAll('article')).toHaveLength(2)
  expect(dialog().text()).toContain('第二条')
  expect(dialog().text()).toContain('原动态不在本地缓存')
  expect(dialog().findAll('article button')).toHaveLength(1)
  privacyMode.value = true
  await nextTick()
  expect(dialog().get('article strong').classes()).toContain('privacy-blur')
  expect(dialog().get('article .comment').classes()).toContain('privacy-blur')
  await click('点赞')
  expect(api.listSnsInteractions.mock.lastCall[0]).not.toHaveProperty('cursor')
  expect(dialog().find('article').exists()).toBe(false)
  expect(dialog().text()).toContain('没有匹配的互动')
})

it('提及独立筛选、没有评论正文，按精确帖子标识定位', async () => {
  api.listSnsInteractions.mockResolvedValueOnce(page({ nextCursor: '20.next' }))
    .mockResolvedValueOnce(page({ kind: 'mention', items: [{ ...event, kind: 'mention', content: null }] }))
  await open()
  await click('提及')
  expect(button('提及').attributes('aria-pressed')).toBe('true')
  const args = api.listSnsInteractions.mock.lastCall[0]
  expect(args).toMatchObject({ account: 'a', snapshot_version: 'v1', kind: 'mention' })
  expect(args).not.toHaveProperty('cursor')
  expect(dialog().get('article').text()).toContain('提及')
  expect(dialog().find('.comment').exists()).toBe(false)
  await click('查看原动态')
  expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ account: 'a', post_id: postId })
  expect(document.activeElement).toBe(wrapper.get('[data-sns-post-id]').element)
})

it('读取失败、来源不完整及错号的结果均不显示为空列表', async () => {
  api.listSnsInteractions.mockRejectedValueOnce(new Error('读取互动失败'))
    .mockResolvedValueOnce(page({ items: [], incomplete: 3 }))
    .mockResolvedValueOnce(page({ account: 'b', kind: 'comment' }))
  await open()
  expect(dialog().get('[role="alert"]').text()).toContain('读取互动失败')
  expect(dialog().text()).not.toContain('没有匹配')
  await click('重新读取')
  expect(dialog().text()).toContain('互动来源不完整：3 条')
  expect(dialog().text()).not.toContain('没有匹配')
  await click('评论')
  expect(dialog().text()).not.toContain('评论正文')
  expect(dialog().get('[role="alert"]').text()).toContain('不一致')
})

it('切换账号、锁屏以及切换筛选会取消待处理的旧请求', async () => {
  let resolve
  api.listSnsInteractions.mockReturnValueOnce(new Promise(r => { resolve = r }))
    .mockResolvedValueOnce(page({ kind: 'comment', items: [] }))
  await open()
  const first = api.listSnsInteractions.mock.lastCall[0].signal
  await click('评论')
  expect(first.aborted).toBe(true)
  resolve(page())
  await flushPromises()
  expect(dialog().text()).not.toContain('评论正文')
  account.value = 'b'
  await flushPromises()
  expect(wrapper.find('dialog').exists()).toBe(false)
  api.listSnsInteractions.mockReturnValueOnce(new Promise(r => { resolve = r }))
  await click('与我有关')
  const pending = api.listSnsInteractions.mock.lastCall[0]
  expect(pending.account).toBe('b')
  lock(true)
  await nextTick()
  expect(pending.signal.aborted).toBe(true)
  resolve(page({ account: 'b' }))
  await flushPromises()
  expect(wrapper.find('dialog').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('评论正文')
  expect(button('与我有关').element.disabled).toBe(true)
})

it('从互动按大整数原始字符串跳转，聚焦且只展示对应原动态', async () => {
  await open()
  const scroll = vi.spyOn(HTMLElement.prototype, 'scrollIntoView')
  await click('查看原动态')
  expect(wrapper.find('dialog').exists()).toBe(false)
  expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ post_id: postId, account: 'a', offset: 0, usernames: [] })
  expect(wrapper.text()).toContain('已定位原动态')
  expect(document.activeElement).toBe(wrapper.get('[data-sns-post-id]').element)
  expect(scroll).toHaveBeenCalledOnce()
})

it('原帖快照变更不展示错误的动态', async () => {
  await open()
  api.listSnsTimeline.mockResolvedValueOnce(timeline({ snapshotVersion: 'v2' }))
  await click('查看原动态')
  expect(wrapper.get('[role="alert"]').text()).toContain('快照已变化')
  expect(wrapper.find('[data-sns-post-id]').exists()).toBe(false)
})

it('从与我有关跳转原动态记录返回状态，返回时恢复原筛选、时间线滚动位和互动弹窗标签与滚动位', async () => {
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  api.listSnsUsers.mockResolvedValue({ items: [{ username: 'friend', displayName: '测试好友', postCount: 10 }] })
  api.listSnsInteractions
    .mockResolvedValueOnce(page({ items: [event] }))
    .mockResolvedValueOnce(page({
      kind: 'mention',
      items: [
        { ...event, id: 'mention-1', kind: 'mention', content: null, postId: '100' },
        { ...event, id: 'mention-2', kind: 'mention', content: null, postId },
      ],
    }))
  wrapper = mount(SnsPage, { attachTo: document.body, global: {
    directives: { 'chat-lazy-src': {} },
    stubs: { LivePhotoIcon: true, SnapshotRefreshControl: true,
      ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' } },
  } })
  await flushPromises()

  // Apply author + keyword + date filters and scroll timeline before opening "与我有关".
  await wrapper.findAll('div.cursor-pointer').find(node => node.text().includes('测试好友')).trigger('click')
  await flushPromises()
  const filterForm = wrapper.get('form[aria-label="筛选朋友圈动态"]')
  await filterForm.get('input[type="search"]').setValue('西湖')
  const dateInputs = filterForm.findAll('input[type="date"]')
  await dateInputs[0].setValue('2024-02-01')
  await dateInputs[1].setValue('2024-03-01')
  api.listSnsTimeline.mockResolvedValueOnce(timeline({
    timeline: [{ id: 'filtered-1', username: 'friend', createTime: 1706745600, type: 1, contentDesc: '西湖游记', media: [], likes: [], comments: [] }],
  }))
  await filterForm.trigger('submit')
  await flushPromises()
  wrapper.vm.$refs.timelineScrollEl.scrollTop = 240

  await click('与我有关')
  await click('提及')
  const eventsContainer = dialog().get('.events').element
  eventsContainer.scrollTop = 120

  api.listSnsTimeline.mockResolvedValueOnce(timeline())
  const locateButtons = dialog().findAll('article button')
  await locateButtons[1].trigger('click')
  await flushPromises()

  expect(wrapper.find('dialog').exists()).toBe(false)
  const visit = states['search-visit'].value
  expect(visit).toMatchObject({
    view: 'sns-interactions',
    path: '/sns',
    account: 'a',
    key: 'mention-2',
    target: { origin: 'sns-interactions', account: 'a', id: postId, version: 'v1' },
  })
  expect(wrapper.text()).toContain('已定位原动态')

  // Trigger return (as SearchReturnBar's "返回与我有关" button does).
  const interactionCallsBeforeReturn = api.listSnsInteractions.mock.calls.length
  visit.returning = true
  await flushPromises()
  await nextTick()

  expect(filterForm.get('input[type="search"]').element.value).toBe('西湖')
  expect(dateInputs.map(n => n.element.value)).toEqual(['2024-02-01', '2024-03-01'])
  expect(wrapper.text()).toContain('西湖游记')
  expect(wrapper.vm.$refs.timelineScrollEl.scrollTop).toBe(240)

  expect(dialog().exists()).toBe(true)
  expect(button('提及').attributes('aria-pressed')).toBe('true')
  expect(dialog().findAll('article')).toHaveLength(2)
  expect(dialog().findAll('article')[1].classes()).toContain('returned')
  expect(dialog().get('.events').element.scrollTop).toBe(120)
  expect(document.activeElement).toBe(dialog().findAll('article button')[1].element)
  expect(api.listSnsInteractions).toHaveBeenCalledTimes(interactionCallsBeforeReturn)
  expect(states['search-visit'].value).toBeNull()
})
