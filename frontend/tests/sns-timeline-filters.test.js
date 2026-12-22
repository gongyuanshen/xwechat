import { mount, flushPromises } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useApi } from '~/composables/useApi'
import SnsPage from '~/pages/sns.vue'

let account, api, wrapper
vi.mock('pinia', () => ({ storeToRefs: value => value }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn() }) }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode: ref(false), init: vi.fn() }) }))
vi.mock('~/lib/server-error-logging', () => ({ reportServerError: vi.fn(), reportServerErrorFromError: vi.fn(), reportServerErrorFromResponse: vi.fn() }))

const status = (changes = {}) => ({ account: 'a', active_account: null, enabled: true, running: false,
  phase: 'waiting', interval_seconds: 30, probe_interval_seconds: 0.5, revision: 0, generation: null, archive_generation: null,
  error: null, refresh_available: true, unavailable_reason: '', ...changes })
const page = (text, { id = '1', more = false, generation = 'legacy' } = {}) => ({
  timeline: [{ id, username: 'friend', type: 1, contentDesc: text, media: [], likes: [], comments: [], createTime: 1 }],
  limit: 20, hasMore: more, snapshotGeneration: generation, snapshotVersion: generation + "-v",
})
const filter = () => wrapper.get('form[aria-label="筛选朋友圈动态"]')
const keyword = () => filter().get('input[type="search"]')
const dates = () => filter().findAll('input[type="date"]')
const apply = async () => {
  await filter().trigger('submit')
  await flushPromises()
}

beforeEach(() => {
  process.client = true
  vi.useFakeTimers()
  account = ref('a')
  api = {
    listSnsUsers: vi.fn(async () => ({ items: [{ username: 'friend', displayName: '测试好友', postCount: 66 }] })),
    listSnsTimeline: vi.fn(async () => page('未筛选的动态')),
    getSnsSnapshotStatus: vi.fn(async () => ({ status: 'ok', available: true, version: 'v0' })),
    getSnapshotRefreshStatus: vi.fn(async ({ account }) => status({ account })),
    subscribeSnapshotRefresh: vi.fn(() => ({ close: vi.fn() })),
    startSnapshotRefresh: vi.fn(async () => status()),
  }
  for (const [name, value] of Object.entries({ ref, reactive, computed, watch, nextTick, onMounted, onUnmounted,
    useState: () => ref(null), useHead: vi.fn(), useApi: () => api, useApiBase: () => '/api', $fetch: vi.fn(async () => ({ wxid: 'a', nickname: '测试' })) })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.useRealTimers()
  vi.unstubAllGlobals()
  delete process.client
})

const open = async () => {
  wrapper = mount(SnsPage, { global: { directives: { 'chat-lazy-src': {} }, stubs: {
    LivePhotoIcon: true,
    ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
  } } })
  await flushPromises()
}

it('通过真实 API 序列化关键词、两端秒数和可取消请求', async () => {
  const signal = new AbortController().signal
  await useApi().listSnsTimeline({ account: 'a', usernames: ['friend'], keyword: '春 & 夏', start_time: 0, end_time: 25, signal })
  const [url, options] = $fetch.mock.calls[0]
  expect(Object.fromEntries(new URL(url, 'http://127.0.0.1').searchParams)).toEqual({
    account: 'a', usernames: 'friend', keyword: '春 & 夏', start_time: '0', end_time: '25',
  })
  expect(options).toMatchObject({ signal, retry: 0 })
})

it('应用本地自然日的闭区间，保留所选联系人，清空时只去掉时间线筛选', async () => {
  await open()
  await wrapper.findAll('div.cursor-pointer').find(node => node.text().includes('测试好友')).trigger('click')
  await flushPromises()
  await keyword().setValue('  春游 ')
  await dates()[0].setValue('2026-03-08')
  await dates()[1].setValue('2026-03-08')
  const callsBeforeApply = api.listSnsTimeline.mock.calls.length
  api.listSnsTimeline.mockResolvedValue(page('筛选后的动态'))
  await apply()
  expect(api.listSnsTimeline).toHaveBeenCalledTimes(callsBeforeApply + 1)
  expect(api.listSnsTimeline.mock.lastCall[0]).toEqual({
    account: 'a', usernames: ['friend'], limit: 20, offset: 0, source: 'decrypted', keyword: '春游',
    start_time: new Date(2026, 2, 8, 0, 0, 0).getTime() / 1000,
    end_time: new Date(2026, 2, 8, 23, 59, 59).getTime() / 1000,
  })
  expect(wrapper.text()).toContain('已加载 1 条匹配动态')
  expect(wrapper.text()).not.toContain('未筛选的动态')
  expect(wrapper.text()).not.toContain('所以会出现')
  const scroll = wrapper.vm.$refs.timelineScrollEl
  const scrollContainer = wrapper.findAll('.overflow-auto').find(node => node.element === scroll)
  await scrollContainer.trigger('scroll')
  await flushPromises()
  expect(api.listSnsTimeline).toHaveBeenCalledTimes(callsBeforeApply + 1)

  await filter().get('button[type="button"]').trigger('click')
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toEqual({
    account: 'a', usernames: ['friend'], limit: 20, offset: 0, source: 'decrypted',
  })
  expect(keyword().element.value).toBe('')
})

it('拒绝倒置日期，也支持不填任何一端的日期范围', async () => {
  await open()
  await dates()[0].setValue('2026-05-03')
  await dates()[1].setValue('2026-05-02')
  await apply()
  expect(filter().get('[role="alert"]').text()).toBe('开始日期不能晚于结束日期。')
  expect(api.listSnsTimeline).toHaveBeenCalledTimes(1)
  await dates()[0].setValue('')
  api.listSnsTimeline.mockResolvedValue({ timeline: [], limit: 20, hasMore: false, snapshotGeneration: 'legacy' })
  await apply()
  expect(filter().find('[role="alert"]').exists()).toBe(false)
  expect(api.listSnsTimeline.mock.lastCall[0]).not.toHaveProperty('start_time')
  expect(api.listSnsTimeline.mock.lastCall[0].end_time).toBe(new Date(2026, 4, 2, 23, 59, 59).getTime() / 1000)
  expect(wrapper.text()).toContain('没有符合筛选条件的动态')
})

it('保留后端分页窗口，下一页继续发送同一组筛选', async () => {
  await open()
  await keyword().setValue('票')
  api.listSnsTimeline.mockResolvedValueOnce(page('第一页', { more: true })).mockResolvedValueOnce(page('第二页', { id: '2' }))
  await apply()
  const scroll = wrapper.vm.$refs.timelineScrollEl
  const scrollContainer = wrapper.findAll('.overflow-auto').find(node => node.element === scroll)
  await scrollContainer.trigger('scroll')
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ keyword: '票', offset: 20, limit: 20 })
  expect(wrapper.text()).toContain('第一页')
  expect(wrapper.text()).toContain('第二页')
})

it('下一页进入新快照时从零重读完整筛选前缀，不混入任何旧页', async () => {
  await open()
  await keyword().setValue('票')
  api.listSnsTimeline.mockResolvedValueOnce(page('旧快照第一页', { more: true }))
  await apply()
  // Isolate the pagination race from the separate snapshot publication watcher.
  api.getSnsSnapshotStatus.mockResolvedValue({ status: 'ok', available: false })
  api.listSnsTimeline.mockResolvedValueOnce(page('不能直接拼接的第二页', { id: '2', generation: 'new' }))
    .mockResolvedValueOnce(page('重读后的新快照', { id: '9', generation: 'new' }))
  const scroll = wrapper.vm.$refs.timelineScrollEl
  await wrapper.findAll('.overflow-auto').find(node => node.element === scroll).trigger('scroll')
  await flushPromises()
  expect(api.listSnsTimeline.mock.calls.slice(-2).map(([args]) => [args.offset, args.limit, args.keyword])).toEqual([
    [20, 20, '票'],
    [0, 40, '票'],
  ])
  expect(wrapper.text()).toContain('重读后的新快照')
  expect(wrapper.text()).not.toContain('旧快照第一页')
  expect(wrapper.text()).not.toContain('不能直接拼接的第二页')
})

it('丢弃旧筛选的迟到响应，并在换账号时清空条件与结果', async () => {
  await open()
  let resolveOld
  api.listSnsTimeline.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
  await keyword().setValue('旧搜索')
  await apply()
  api.listSnsTimeline.mockResolvedValueOnce(page('新搜索结果'))
  await keyword().setValue('新搜索')
  await apply()
  resolveOld(page('旧搜索结果'))
  await flushPromises()
  expect(wrapper.text()).toContain('新搜索结果')
  expect(wrapper.text()).not.toContain('旧搜索结果')
  api.listSnsTimeline.mockResolvedValueOnce(page('另一账号的数据'))
  account.value = 'b'
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toEqual({ account: 'b', usernames: [], offset: 0, limit: 20, source: 'decrypted' })
  expect(keyword().element.value).toBe('')
  expect(wrapper.text()).toContain('另一账号的数据')
  account.value = ''
  await flushPromises()
  expect(wrapper.text()).not.toContain('另一账号的数据')
  expect(keyword().element.disabled).toBe(true)
})

it('替换筛选结果和直接切换账号时关闭原动态的复制菜单', async () => {
  await open()
  const openMenu = async () => {
    await wrapper.get('[data-sns-post-index="0"] > div').trigger('contextmenu')
    expect(wrapper.text()).toContain('复制朋友圈 JSON')
  }
  await openMenu()
  await keyword().setValue('新搜索')
  await apply()
  expect(wrapper.text()).not.toContain('复制朋友圈 JSON')
  await openMenu()
  account.value = 'b'
  await flushPromises()
  expect(wrapper.text()).not.toContain('复制朋友圈 JSON')
})

it('新快照重新请求当前筛选，不保留已不匹配的旧动态', async () => {
  await open()
  await keyword().setValue('本地')
  api.listSnsTimeline.mockResolvedValueOnce(page('上一份快照匹配'))
  await apply()
  api.getSnapshotRefreshStatus.mockResolvedValue(status({ revision: 1, generation: 'g1' }))
  api.getSnsSnapshotStatus.mockResolvedValue({ status: 'ok', available: true, version: 'v1' })
  api.listSnsTimeline.mockResolvedValue(page('新快照匹配', { id: '9', generation: 'g1' }))
  await vi.advanceTimersByTimeAsync(1500)
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ offset: 0, keyword: '本地' })
  expect(wrapper.text()).toContain('新快照匹配')
  expect(wrapper.text()).not.toContain('上一份快照匹配')
})

it('筛选刷新重读原先已加载的列表前缀，不截回第一页', async () => {
  await open()
  await keyword().setValue('收藏')
  api.listSnsTimeline.mockResolvedValueOnce(page('旧视图第一页', { more: true }))
    .mockResolvedValueOnce(page('旧视图第二页', { id: '2' }))
  await apply()
  const scroll = wrapper.vm.$refs.timelineScrollEl
  await wrapper.findAll('.overflow-auto').find(node => node.element === scroll).trigger('scroll')
  await flushPromises()
  expect(wrapper.text()).toContain('旧视图第二页')

  api.getSnapshotRefreshStatus.mockResolvedValue(status({ revision: 1, generation: 'g1' }))
  api.getSnsSnapshotStatus.mockResolvedValue({ status: 'ok', available: true, version: 'v1' })
  api.listSnsTimeline.mockResolvedValue(page('新快照从零重查', { id: '9', generation: 'g1' }))
  await vi.advanceTimersByTimeAsync(1500)
  await flushPromises()
  // First response consumed 20 raw rows; the last previously consumed one more.
  expect(api.listSnsTimeline.mock.lastCall[0]).toMatchObject({ offset: 0, limit: 21, keyword: '收藏' })
  expect(wrapper.text()).toContain('新快照从零重查')
  expect(wrapper.text()).not.toContain('旧视图第二页')
})

const calendarResponse = ({ account, year, month, snapshot_version }, total = 21) => ({
  account, year, month, snapshotVersion: snapshot_version, total, activeDays: 1,
  counts: { [`${year}-${String(month).padStart(2, '0')}-01`]: total }, missingTime: 2, unreadable: 1,
})
const toggleCalendar = () => wrapper.findAll('button').find(node => node.text().includes('动态日历')).trigger('click')

it('月历共用已应用范围、作者和关键词，单日不改导出且可恢复原范围', async () => {
  api.listSnsCalendar = vi.fn(async p => calendarResponse(p))
  await open()
  await wrapper.findAll('div.cursor-pointer').find(node => node.text().includes('测试好友')).trigger('click')
  await keyword().setValue('西湖')
  await dates()[0].setValue('2024-02-01')
  await dates()[1].setValue('2024-03-01')
  await apply()
  wrapper.vm.exportSelectedUsernames = ['other']
  const before = api.listSnsTimeline.mock.lastCall[0]
  await keyword().setValue('未应用')
  await toggleCalendar()
  await flushPromises()
  expect(api.listSnsCalendar.mock.lastCall[0]).toMatchObject({
    account: 'a', usernames: ['friend'], source: 'decrypted', year: 2024, month: 2,
    snapshot_version: 'legacy-v', start_time: before.start_time, end_time: before.end_time, keyword: '西湖',
  })
  expect(wrapper.text()).toContain('2 条无发帖时间，1 条记录不可读')
  const day = wrapper.get('button[data-day="2024-02-01"]')
  expect(day.attributes('aria-label')).toBe('2024-02-01 21 条')
  await day.trigger('click')
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toEqual({ ...before, end_time: new Date(2024, 1, 2).getTime() / 1000 - 1 })
  expect(dates().map(node => node.element.value)).toEqual(['2024-02-01', '2024-02-01'])
  expect(api.listSnsCalendar).toHaveBeenCalledTimes(1)
  expect(keyword().element.value).toBe('西湖')
  expect(wrapper.vm.exportSelectedUsernames).toEqual(['other'])
  await wrapper.findAll('button').find(n => n.text().includes('清除单日')).trigger('click')
  await flushPromises()
  expect(api.listSnsTimeline.mock.lastCall[0]).toEqual(before)
  expect(dates()[1].element.value).toBe('2024-03-01')
})

it('只采用最新月份、账号、条件和快照的统计，不把旧请求或错误当作零条', async () => {
  const pending = []
  api.listSnsCalendar = vi.fn(p => new Promise(resolve => pending.push({ p, resolve })))
  await open()
  await toggleCalendar()
  await wrapper.get('[aria-label="下个月"]').trigger('click')
  await keyword().setValue('新关键词')
  await apply()
  expect(pending.at(-1).p.keyword).toBe('新关键词')
  account.value = 'b'
  await flushPromises()
  expect(pending.at(-1).p.account).toBe('b')
  expect(pending.slice(0, -1).every(({ p }) => p.signal.aborted)).toBe(true)
  for (const { p, resolve } of [...pending].reverse()) resolve(calendarResponse(p, p.account === 'b' ? 3 : 99))
  await flushPromises()
  expect(wrapper.text()).toContain('本月 3 条')
  expect(wrapper.text()).not.toContain('99 条')
  api.listSnsTimeline.mockResolvedValue(page('新一代动态', { generation: 'g2' }))
  await keyword().setValue('另一个条件')
  await apply()
  const latest = pending.at(-1)
  expect(latest.p.snapshot_version).toBe('g2-v')
  latest.resolve({ ...calendarResponse(latest.p), snapshotVersion: 'legacy-v' })
  await flushPromises()
  expect(wrapper.text()).toContain('日历与当前时间线不一致')
  expect(wrapper.text()).not.toContain('本月 0 条')
  expect(wrapper.text()).toContain('新一代动态')
})

it('日历 API 序列化月份及快照并透传取消信号', async () => {
  const signal = new AbortController().signal
  await useApi().listSnsCalendar({ account: 'a', year: 2024, month: 2, usernames: ['a', 'b'], snapshot_version: 'v1', signal })
  const [url, options] = $fetch.mock.calls[0]
  expect(url).toBe('/sns/calendar?account=a&usernames=a%2Cb&year=2024&month=2&snapshot_version=v1')
  expect(options).toMatchObject({ signal, retry: 0 })
})

it('从与我有关定位原动态失败后仍可返回恢复原时间线筛选与滚动位', async () => {
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  api.listSnsInteractions = vi.fn(async () => ({
    account: 'a', snapshotVersion: 'legacy-v', kind: 'all', incomplete: 0, nextCursor: null,
    items: [{ id: 'ev-1', kind: 'comment', actor: 'friend', actorName: '测试好友', createTime: 1706745600, content: '评论', postState: 'available', postId: '99' }],
  }))
  await open()
  await wrapper.findAll('div.cursor-pointer').find(node => node.text().includes('测试好友')).trigger('click')
  await flushPromises()
  await keyword().setValue('春游')
  await dates()[0].setValue('2024-02-01')
  api.listSnsTimeline.mockResolvedValueOnce(page('春游记录', { id: '5' }))
  await apply()
  wrapper.vm.$refs.timelineScrollEl.scrollTop = 160

  await wrapper.findAll('button').find(b => b.text().trim() === '与我有关').trigger('click')
  await flushPromises()
  api.listSnsTimeline.mockResolvedValueOnce({ ...page('其他快照', { id: '99' }), account: 'a', snapshotVersion: 'newer-v' })
  await wrapper.get('dialog[aria-label="与我有关"] article button').trigger('click')
  await flushPromises()

  const visit = states['search-visit'].value
  expect(visit).toMatchObject({ view: 'sns-interactions', target: { origin: 'sns-interactions' } })
  expect(visit.target.error).toContain('快照已变化')

  visit.returning = true
  await flushPromises()
  await nextTick()
  expect(keyword().element.value).toBe('春游')
  expect(dates()[0].element.value).toBe('2024-02-01')
  expect(wrapper.text()).toContain('春游记录')
  expect(wrapper.vm.$refs.timelineScrollEl.scrollTop).toBe(160)
  expect(states['search-visit'].value).toBeNull()
})
