import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Trends from '../components/AiUsageTrends.vue'

const request = vi.fn()
let wrapper, accounts
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => accounts }))
const button = text => wrapper.findAll('button').find(b => b.text() === text)
const select = async (name, value) => { await wrapper.get('select[aria-label="' + name + '"]').setValue(value); await flushPromises() }
const latest = () => request.mock.calls.at(-1)[1]
const response = ({ query: q }, count = 51) => {
  const totals = n => ({ calls: n, failed_calls: 0, unknown_usage_calls: n ? 1 : 0,
    input_tokens: n ? (n - 1) * 10 : 0, output_tokens: n ? (n - 1) * 4 : 0,
    statuses: { running: 0, success: n, failed: 0, cancelled: 0, interrupted: 0 } })
  const daily = Array.from({ length: q.days }, (_, i) => ({
    day: '2026-11-' + String(i + 1).padStart(2, '0'), ...totals(i === 0 ? count : 0) }))
  const options = { feature: ['agent'], model: ['retired'], service: ['chatgpt'] }
  const groups = Object.fromEntries(Object.entries(options).map(([key, [name]]) => [key, count ? [{ name, ...totals(count) }] : []]))
  const filters = Object.fromEntries(['day', 'feature', 'model', 'service'].map(k => [k, q[k] ?? null]))
  const visible = Math.max(0, count - 2)
  const items = Array.from({ length: Math.min(q.limit, visible - q.offset) }, (_, i) => ({
    id: String(q.offset + i), day: daily[0].day, started_at: 1793491200 + q.offset + i, status: 'success', usage_known: i !== 0,
    feature: 'agent', model: 'retired', service: 'chatgpt', input_tokens: i ? 10 : null, output_tokens: i ? 4 : null }))
  return { ...q, totals: totals(count), visible, items, filters, daily, options, groups, start: daily[0].day, end: daily.at(-1).day }
}
beforeEach(() => {
  accounts = reactive({ selectedAccount: 'A', accounts: ['A', 'B'], ensureLoaded: vi.fn() })
  request.mockReset().mockImplementation(async (_, opts) => response(opts))
  vi.stubGlobal('useAiApi', () => ({ request }))
  wrapper = mount(Trends, { props: { features: { agent: { label: '对话' } }, revision: 0 } })
})
afterEach(() => { wrapper.unmount(); vi.unstubAllGlobals() })

it('keeps totals across detail pages and filters the chart, breakdown and records by the same account', async () => {
  await flushPromises()
  expect(wrapper.findAll('.bars button')).toHaveLength(7)
  expect(wrapper.get('.metrics').text()).toContain('调用尝试51已知输入 tokens500已知输出 tokens200用量未知1 次')
  expect(wrapper.text()).toContain('2 条已隐藏')
  await button('下一页').trigger('click'); await flushPromises()
  expect(latest().query.offset).toBe(10)
  expect(wrapper.text()).toContain('第 2 页')
  await button('近 30 天').trigger('click'); await flushPromises()
  expect(wrapper.findAll('.bars button')).toHaveLength(30)
  await wrapper.get('.bars button').trigger('click'); await flushPromises()
  await select('筛选功能', 'agent')
  await select('筛选模型', 'retired')
  await select('筛选服务', 'chatgpt')
  expect(latest().query).toEqual({ account: 'A', days: 30, feature: 'agent', model: 'retired', service: 'chatgpt',
    day: '2026-11-01', offset: 0, limit: 10 })
  await button('按服务').trigger('click')
  expect(wrapper.get('table[aria-label="用量分组"]').text()).toContain('ChatGPT 套餐')
  expect(request.mock.calls.every(([path]) => path === '/usage/trends')).toBe(true)
})

it('aborts late date and A/B/A reads and clears results on error or mismatched response', async () => {
  await flushPromises()
  let resolve, finish
  request.mockImplementationOnce(() => new Promise(done => { resolve = done }))
  await button('近 30 天').trigger('click')
  const oldA = latest()
  request.mockImplementationOnce(() => new Promise(done => { finish = done }))
  await select('用量账号', 'B')
  const oldB = latest()
  expect(wrapper.find('.metrics').exists()).toBe(false)
  await select('用量账号', 'A')
  expect(oldA.signal.aborted && oldB.signal.aborted).toBe(true)
  resolve(response(oldA, 301)); finish(response(oldB, 302))
  await flushPromises()
  expect(wrapper.get('.metrics').text()).toContain('调用尝试51')
  request.mockResolvedValueOnce(response(oldB))
  await wrapper.setProps({ revision: 1 }); await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('不符')
  expect(wrapper.find('.metrics').exists()).toBe(false)
  request.mockRejectedValueOnce(new Error('记录损坏'))
  await button('刷新趋势').trigger('click'); await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('记录损坏')
  request.mockImplementationOnce(async (_, opts) => response(opts, 0))
  accounts.selectedAccount = 'B'
  await flushPromises()
  expect(latest().query.account).toBe('B')
  expect(wrapper.text()).toContain('当前范围内没有调用')
})

it('preserves chart, summary tables and button focus during detail pagination while aborting stale paging on filter/account change', async () => {
  wrapper.unmount()
  wrapper = mount(Trends, { attachTo: document.body, props: { features: { agent: { label: '对话' } }, revision: 0 } })
  await flushPromises()

  const barsEl = wrapper.get('.bars').element
  const groupTableEl = wrapper.get('table[aria-label="用量分组"]').element
  const nextBtn = button('下一页')
  nextBtn.element.focus()
  expect(document.activeElement).toBe(nextBtn.element)

  let resolvePage2
  request.mockImplementationOnce(() => new Promise(done => { resolvePage2 = done }))
  const callsBeforePage2 = request.mock.calls.length
  await nextBtn.trigger('click')
  const page2Req = latest()
  expect(page2Req.query.offset).toBe(10)

  // During pagination: chart and group table stay mounted (same DOM nodes), only detail section shows loading, focus stays on button.
  expect(wrapper.get('.bars').element).toBe(barsEl)
  expect(wrapper.get('table[aria-label="用量分组"]').element).toBe(groupTableEl)
  expect(wrapper.text()).not.toContain('正在读取本地用量记录')
  expect(wrapper.get('.detail-section').attributes('aria-busy')).toBe('true')
  expect(wrapper.get('.detail-section').text()).toContain('正在读取明细')
  expect(document.activeElement).toBe(nextBtn.element)

  // Duplicate click on the same in-flight offset does not issue another request.
  await nextBtn.trigger('click')
  expect(request.mock.calls).toHaveLength(callsBeforePage2 + 1)

  resolvePage2(response(page2Req))
  await flushPromises()
  expect(wrapper.get('.bars').element).toBe(barsEl)
  expect(wrapper.get('table[aria-label="用量分组"]').element).toBe(groupTableEl)
  expect(wrapper.get('.detail-section').attributes('aria-busy')).toBe('false')
  expect(wrapper.text()).toContain('第 2 页')
  expect(document.activeElement).toBe(nextBtn.element)

  // Pagination error or mismatched response displays error without corrupting the existing page.
  request.mockRejectedValueOnce(new Error('明细读取失败'))
  await button('下一页').trigger('click')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('明细读取失败')
  expect(wrapper.text()).toContain('第 2 页')
  expect(wrapper.get('.bars').element).toBe(barsEl)

  // Switching account while pagination is in flight aborts stale pagination and clears result as before.
  let resolveStalePage3
  request.mockImplementationOnce(() => new Promise(done => { resolveStalePage3 = done }))
  await button('下一页').trigger('click')
  const page3Req = latest()
  let resolveAccountB
  request.mockImplementationOnce(() => new Promise(done => { resolveAccountB = done }))
  await select('用量账号', 'B')
  const accountBReq = latest()
  expect(page3Req.signal.aborted).toBe(true)
  expect(wrapper.find('.metrics').exists()).toBe(false)
  resolveStalePage3(response(page3Req, 999))
  await flushPromises()
  expect(wrapper.find('.metrics').exists()).toBe(false)
  resolveAccountB(response(accountBReq, 12))
  await flushPromises()
  expect(wrapper.get('.metrics').text()).toContain('调用尝试12')
})
