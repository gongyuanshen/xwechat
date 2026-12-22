import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SessionDetailDrawer from '~/components/chat/SessionDetailDrawer.vue'

const styleRequest = vi.hoisted(() => vi.fn())
const mattersList = vi.hoisted(() => vi.fn())
const mattersUpdate = vi.hoisted(() => vi.fn())
vi.mock('~/composables/useAiApi', () => ({ useAiApi: () => ({ request: styleRequest }) }))
vi.mock('~/composables/useMattersApi', () => ({
  useMattersApi: () => ({ list: mattersList, update: mattersUpdate }),
}))

const deferred = () => {
  let resolve, reject
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail })
  return { promise, resolve, reject }
}

const fast = (account = 'a', overrides = {}) => ({
  status: 'success', account, username: 'peer', snapshotGeneration: 'legacy',
  wxid: 'peer', displayName: `Contact ${account}`, isGroup: false, firstMessageTime: 100, lastMessageTime: 900, ...overrides,
})
const extra = (account = 'a', overrides = {}) => ({
  status: 'success', account, username: 'peer', snapshotGeneration: 'legacy',
  replyIntervals: null,
  isGroup: false, totalMessages: 12, myMessageCount: 3, myMessageRatio: 0.25, selfUsername: 'me',
  kindCounts: { text: (overrides.totalMessages ?? 12) - 4, image: 4, video: 0, emoji: 0, voice: 0, file: 0,
    link: 0, transfer: 0, redPacket: 0, call: 0, quote: 0, location: 0, system: 0, other: 0 },
  commonGroups: [], topSenders: [], shardDistribution: [{ dbName: 'message_1.db', tableName: 'Msg_abc',
    messageCount: overrides.totalMessages ?? 12, firstAnchorId: 'message_1:Msg_abc:7', ratio: 1, fileSizeBytes: 1024 }],
  ...overrides,
})

let wrapper
beforeEach(() => {
  mattersList.mockReset().mockResolvedValue([])
  mattersUpdate.mockReset()
})
afterEach(() => {
  wrapper?.unmount()
  styleRequest.mockReset()
  mattersList.mockReset()
  mattersUpdate.mockReset()
})
const openDrawer = (api, props = {}) => {
  wrapper = mount(SessionDetailDrawer, { props: { open: true, api, account: 'a', username: 'peer', ...props } })
  return wrapper
}

const scope = { account: 'a', owner: 'me', username: 'peer', snapshotGeneration: 'legacy' }
const preferences = { tone: '', phrasing: '', address: '', avoid: '', relationship: '' }
const style = {
  ...scope, version: 0, preferences,
  stats: { window: 200, samples: 3, average_length: 4.5, multiline: 1, with_emoji: 1, polite: 0, casual: 2, phrases: [['收到啦', 2]], punctuation: [['！', 2]] }
}
const toggle = '[data-testid=reply-style-toggle]'
const panel = 'section[aria-label="我的表达画像"]'
const openPrivate = async () => {
  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account, { commonGroups: [{ username: 'room@chatroom', displayName: '共同群' }] })
  })
  await flushPromises()
  expect(styleRequest).not.toHaveBeenCalled()
  await view.get(toggle).trigger('click')
  await flushPromises()
  return view
}

it('loads my style only on request and writes only manually entered preferences with the read version', async () => {
  const edited = { ...preferences, tone: '自然' }
  styleRequest.mockResolvedValueOnce(style).mockResolvedValueOnce({ ...scope, preferences: edited, version: 1 })
  const view = await openPrivate()
  const area = view.get(panel)
  expect(styleRequest).toHaveBeenCalledWith('/insights/reply-style', expect.objectContaining({ method: 'POST', retry: 0, body: scope }))
  expect(area.text()).toContain('收到啦 × 2')
  expect(area.get('fieldset button').attributes('disabled')).toBeDefined()
  await area.get('input').setValue('自然')
  await area.get('fieldset button').trigger('click')
  await flushPromises()
  expect(styleRequest).toHaveBeenLastCalledWith('/insights/reply-style', expect.objectContaining({
    method: 'PUT', retry: 0, body: { ...scope, version: 0, preferences: edited }
  }))
  expect(area.text()).toContain('已保存到本机')
  expect(area.get('fieldset button').attributes('disabled')).toBeDefined()
  await view.setProps({ privacyMode: true })
  expect(view.find(toggle).exists()).toBe(false)
  expect(view.text()).not.toContain('收到啦')
})

it('requires an explicit model and scope for a draft, and drops it on privacy changes', async () => {
  const profile = { id: 'service', revision: 3, model_id: 'writer' }
  styleRequest.mockResolvedValueOnce(style)
    .mockResolvedValueOnce({ routing: { version: 4, effective: {}, errors: { preview: '请选择试写模型' } }, profiles: [{ ...profile, name: '配置', model: 'writer', provider: 'chatgpt' }] })
    .mockResolvedValueOnce([{ username: 'other', name: '另一位' }, { username: 'peer', name: '对方' }])
    .mockResolvedValueOnce({ account: 'a', feature: 'preview', targets: [{ profile_id: 'service', revision: 3, granted: true }, { profile_id: 'writer', revision: 1, granted: true }] })
    .mockResolvedValueOnce({ ...scope, writing: { version: 0 }, evidence: [
      { source: 'e1', kind: '关联私聊1', time: 123, sender: '本人', text: '出发' }
    ], draft: '好呀' })
  const view = await openPrivate()
  await view.findAll('button').find(b => b.text() === '试写回复').trigger('click')
  await flushPromises()
  const draft = view.get('[aria-label=试写回复]')
  const [model, chats, images] = draft.findAll('select')
  const go = () => draft.findAll('button').find(b => b.text() === '生成草稿')
  expect(go().attributes('disabled')).toBeDefined()
  expect(chats.text()).not.toContain('对方')
  expect(images.element.value).toBe('off')
  model.element.selectedIndex = 1
  await model.trigger('change')
  expect(draft.text()).toContain('使用 ChatGPT 套餐')
  await chats.setValue('other')
  await draft.get('textarea').setValue('去吧？')
  expect(styleRequest).toHaveBeenCalledTimes(3)
  await go().trigger('click')
  await flushPromises()
  expect(styleRequest).toHaveBeenLastCalledWith('/insights/reply-style/preview', expect.objectContaining({
    method: 'POST', retry: 0, body: { ...scope, version: 0, routing_version: 4, profile, question: '去吧？', use_memory: false,
      sources: { sessions: ['other'], moments: false, images: 'off', vision: null } }
  }))
  expect(draft.text()).toContain('好呀')
  expect(draft.text()).toContain('出发')
  const options = styleRequest.mock.lastCall[1]
  await view.setProps({ privacyMode: true })
  expect(options.signal.aborted).toBe(true)
  expect(view.text()).not.toContain('好呀')
})

it('uses a preview-only specialist and an enabled pack by ID and invalidates the draft on deselection', async () => {
  const specialist = { id: 'p', title: '报价', goal: '先明确范围', relationship: '客户', boundaries: '不承诺折扣', approval: 'preview' }
  styleRequest.mockResolvedValueOnce(style)
    .mockResolvedValueOnce({ routing: { version: 4, effective: {}, errors: { preview: '请选择试写模型' } }, profiles: [{ id: 'writer', revision: 1, name: '试写配置', model: 'writer' }] })
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce({ account: 'a', revision: 1, packs: [
      { id: 'pricing', title: '报价协商', enabled: true }, { id: 'other', title: '未启用策略', enabled: false }
    ] })
    .mockResolvedValueOnce([specialist])
    .mockResolvedValueOnce({ account: 'a', feature: 'preview', targets: [{ profile_id: 'service', revision: 3, granted: true }, { profile_id: 'writer', revision: 1, granted: true }] })
    .mockResolvedValueOnce({ ...scope, writing: { version: 0 }, evidence: [], draft: '需要哪些项目？',
      knowledge: { revision: 1, titles: ['先问清报价范围'] } })
  const view = await openPrivate()
  const click = async text => {
    await view.findAll('button').find(b => b.text().startsWith(text)).trigger('click')
    await flushPromises()
  }
  await click('试写回复')
  const draft = view.get('[aria-label=试写回复]')
  const model = draft.get('select')
  model.element.selectedIndex = 1
  await model.trigger('change')
  await click('选择沟通专员')
  expect(draft.text()).not.toContain('未启用策略')
  await draft.findAll('select')[1].setValue('p')
  expect(draft.text()).toContain(specialist.boundaries)
  await draft.get('input[value=pricing]').setValue(true)
  await draft.get('textarea').setValue('可以报价吗？')
  await click('生成草稿')
  expect(styleRequest.mock.lastCall[1].body.guidance).toEqual({ specialist_id: 'p', pack_ids: ['pricing'] })
  expect(draft.text()).toContain('知识包版本 1 · 先问清报价范围')
  expect(draft.text()).toContain('需要哪些项目？')
  await click('清空选择')
  expect(draft.text()).not.toContain('需要哪些项目？')
})

it('previews only a selected shared group and rejects mismatched context without changing the style', async () => {
  const data = { ...scope, group: 'room@chatroom', window: 200, has_more: false, messages: [{ time: 24, text: '群里的话', truncated: false }] }
  styleRequest.mockResolvedValueOnce(style).mockResolvedValueOnce(data).mockResolvedValueOnce({ ...data, group: 'other@chatroom' })
  const view = await openPrivate()
  const area = view.get(panel)
  await area.get('select').setValue('room@chatroom')
  expect(styleRequest).toHaveBeenCalledTimes(1)
  const button = area.findAll('button').find(b => b.text() === '查看近期发言')
  await button.trigger('click')
  await flushPromises()
  expect(styleRequest).toHaveBeenLastCalledWith('/insights/reply-style/context', expect.objectContaining({
    method: 'POST', retry: 0, body: { ...scope, group: data.group }
  }))
  expect(area.text()).toContain('群里的话')
  await button.trigger('click')
  await flushPromises()
  expect(area.get('[role=alert]').text()).toContain('共同群发言响应无效')
  expect(area.text()).not.toContain('群里的话')
  expect(area.text()).toContain('收到啦')
})

it('aborts late style reads when the same username switches accounts', async () => {
  const pending = deferred()
  styleRequest.mockReturnValueOnce(pending.promise)
  const view = await openPrivate()
  const { signal } = styleRequest.mock.calls[0][1]
  await view.setProps({ account: 'b' })
  expect(signal.aborted).toBe(true)
  pending.resolve(style)
  await flushPromises()
  expect(view.find(panel).exists()).toBe(false)
  expect(view.text()).not.toContain('收到啦')
  expect(styleRequest).toHaveBeenCalledTimes(1)
})

it.each([{ account: 'b' }, { owner: 'other' }, { username: 'other' }, { snapshotGeneration: 'another' }, { stats: {} }])(
  'rejects invalid style data %o', async invalid => {
    styleRequest.mockResolvedValueOnce({ ...style, ...invalid })
    const view = await openPrivate()
    expect(view.get(panel).get('[role=alert]').exists()).toBe(true)
    expect(view.text()).not.toContain('收到啦')
  }
)

it.each(['lost', 'wrong receipt'])('retains edits and requires rereading after a %s save', async kind => {
  styleRequest.mockResolvedValueOnce(style)
  if (kind === 'lost') styleRequest.mockRejectedValueOnce(new Error('connection closed'))
  else styleRequest.mockResolvedValueOnce({ ...scope, version: 1, preferences })
  const view = await openPrivate()
  const area = view.get(panel)
  await area.get('input').setValue('保留修改')
  await area.get('fieldset button').trigger('click')
  await flushPromises()
  expect(area.get('[role=alert]').text()).toContain('保存未确认')
  expect(area.get('fieldset').attributes('disabled')).toBeDefined()
  expect(area.get('input').element.value).toBe('保留修改')
  expect(styleRequest).toHaveBeenCalledTimes(2)
})

it('shows fast details while statistics are pending and emits the conversation actions', async () => {
  const stats = deferred()
  const api = {
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast()),
    getChatSessionDetailExtra: vi.fn(() => stats.promise),
  }
  const view = openDrawer(api, { activeKindFilter: 'image', canPopout: true })
  await flushPromises()
  expect(view.get('[data-testid=session-detail-fast-section]').text()).toContain('Contact a')
  expect(view.find('[data-testid=session-detail-extra-loading]').exists()).toBe(true)
  expect(view.find('[data-testid=detail-metric-total]').exists()).toBe(false)
  stats.resolve(extra())
  await flushPromises()
  expect(view.get('[data-testid=detail-metric-total]').text()).toContain('12')
  expect(view.get('[data-testid=detail-kind-image]').attributes('aria-pressed')).toBe('true')
  await view.get('[data-testid=detail-kind-image]').trigger('click')
  await view.get('[data-testid=detail-metric-total]').trigger('click')
  expect(view.emitted('open-messages')).toEqual([[]])
  expect(view.find('[data-testid=session-detail-open-search-btn]').exists()).toBe(false)
  await view.get('[data-testid=session-detail-jump-first]').trigger('click')
  await view.get('[data-testid=session-detail-popout-btn]').trigger('click')
  expect(view.emitted('filter-kind')).toEqual([['image']])
  expect(view.emitted('jump-first')).toHaveLength(1)
  expect(view.emitted('open-popout')).toHaveLength(1)
})

it('shows alias and wxid, filters by actual self identity and opens the shard anchor', async () => {
  const view = openDrawer({
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast('a', { alias: 'public-alias' })),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra()),
  })
  await flushPromises()
  const basic = view.get('[data-testid=session-detail-fast-section]').text()
  expect(basic).toContain('public-alias')
  expect(basic).toContain('peer')
  const mine = view.get('[data-testid=detail-metric-mine]')
  await mine.trigger('click')
  expect(view.emitted('filter-sender')[0][0]).toMatchObject({ username: 'me', displayName: '我' })
  await view.setProps({ activeSenderFilter: 'me' })
  expect(mine.attributes('aria-pressed')).toBe('true')
  await mine.trigger('click')
  expect(view.emitted('filter-sender')[1]).toEqual([null])
  await view.get('[data-testid=detail-shard-row]').trigger('click')
  expect(view.emitted('jump-shard')).toEqual([['message_1:Msg_abc:7', 'message_1.db']])
})

it('makes unaddressable shards and an empty self selection visibly unavailable', async () => {
  const view = openDrawer({
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast()),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra('a', {
      myMessageCount: 0, myMessageRatio: 0,
      shardDistribution: [{ ...extra().shardDistribution[0], firstAnchorId: null }],
    })),
  })
  await flushPromises()
  expect(view.get('[data-testid=detail-shard-row]').attributes('disabled')).toBeDefined()
  expect(view.get('[data-testid=detail-metric-mine]').attributes('disabled')).toBeDefined()
})

it.each([
  { kindCounts: { image: 1 } }, { myMessageCount: -1 }, { myMessageRatio: null },
  { selfUsername: '' }, { shardDistribution: [{ messageCount: 12 }] }, { totalMessages: -2 },
  { topSenders: [{ username: 'peer', count: 'oops' }] }, { snapshotGeneration: '' },
])('rejects malformed statistics instead of showing zeros: %j', async invalid => {
  const view = openDrawer({
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast()),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra('a', invalid)),
  })
  await flushPromises()
  expect(view.get('[data-testid=session-detail-extra-error]').text()).toContain('响应无效')
  expect(view.find('[data-testid=detail-metric-total]').exists()).toBe(false)
})

it('keeps an avatar failure visible without retrying a raw contact URL or hiding another portrait', async () => {
  const main = '/api/chat/avatar?account=a&username=peer'
  const group = '/api/chat/avatar?account=a&username=group'
  const external = 'https://avatar.invalid/synthetic.png'
  const api = {
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast('a', { avatar: main, avatarLink: external })),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra('a', {
      commonGroups: [{ username: 'group', displayName: 'Group', avatar: group, memberCount: 2 }],
    })),
  }
  const view = openDrawer(api, { contact: { avatar: external } })
  await flushPromises()
  const first = view.get('[data-testid=session-detail-main-avatar]')
  const other = view.get('[data-testid=detail-common-group-row] [data-testid=session-detail-row-avatar]')
  expect(first.get('img').attributes('src')).toBe(main)
  expect(other.get('img').attributes('src')).toBe(group)

  await first.get('img').trigger('error')
  expect(first.find('img').exists()).toBe(false)
  expect(first.get('[aria-label="头像未能加载"]').exists()).toBe(true)
  expect(first.text()).toContain('C')
  expect(other.get('img').attributes('src')).toBe(group)
  expect(view.find(`img[src="${external}"]`).exists()).toBe(false)

  await view.get('[data-testid=session-detail-refresh-btn]').trigger('click')
  await flushPromises()
  const refreshed = view.get('[data-testid=session-detail-main-avatar]')
  expect(refreshed.get('img').attributes('src')).toBe(main)
  expect(refreshed.find('[aria-label="头像未能加载"]').exists()).toBe(false)
})

it('shows the missing state without constructing a request from the contact card or a raw avatar link', async () => {
  const external = 'https://avatar.invalid/synthetic.png'
  const view = openDrawer({
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast('a', { avatar: '', avatarLink: external })),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra()),
  }, { contact: { avatar: external } })
  await flushPromises()
  const portrait = view.get('[data-testid=session-detail-main-avatar]')
  expect(portrait.find('img').exists()).toBe(false)
  expect(portrait.get('[aria-label="未提供头像"]').exists()).toBe(true)
  expect(portrait.find('[aria-label="头像未能加载"]').exists()).toBe(false)
})

it('cancels both requests and discards late results for the same username in another account', async () => {
  const olderFast = deferred(), olderExtra = deferred()
  const newerFast = deferred(), newerExtra = deferred()
  const api = {
    getChatSessionDetailFast: vi.fn().mockReturnValueOnce(olderFast.promise).mockReturnValueOnce(newerFast.promise),
    getChatSessionDetailExtra: vi.fn().mockReturnValueOnce(olderExtra.promise).mockReturnValueOnce(newerExtra.promise),
  }
  const view = openDrawer(api)
  const original = [api.getChatSessionDetailFast.mock.calls[0][0], api.getChatSessionDetailExtra.mock.calls[0][0]]
  await view.setProps({ account: 'b' })
  expect(original.every(request => request.signal.aborted)).toBe(true)
  olderFast.resolve(fast('a'))
  olderExtra.resolve(extra('a', { totalMessages: 999 }))
  await flushPromises()
  expect(view.text()).not.toContain('Contact a')
  expect(view.text()).not.toContain('999')
  newerFast.resolve(fast('b'))
  await flushPromises()
  expect(view.text()).toContain('Contact b')
  expect(view.find('[data-testid=session-detail-extra-loading]').exists()).toBe(true)
  await view.setProps({ open: false })
  expect(api.getChatSessionDetailExtra.mock.calls[1][0].signal.aborted).toBe(true)
  newerExtra.resolve(extra('b'))
  await flushPromises()
  expect(view.find('[data-testid=session-detail-drawer]').exists()).toBe(false)
})

it('keeps one set of session actions during loading and failed statistics', async () => {
  const api = {
    getChatSessionDetailFast: vi.fn().mockRejectedValue(new Error('no identity')),
    getChatSessionDetailExtra: vi.fn().mockRejectedValue(new Error('no stats'))
  }
  const view = openDrawer(api, { canPopout: true, minutesEnabled: true })
  expect(view.get('[data-testid=session-detail-popout-btn]').isVisible()).toBe(true)
  await flushPromises()
  expect(view.text()).toContain('no stats')
  const controls = view.findAll('.session-detail-actions button')
  expect(controls.map(button => button.text())).toEqual(['定位首条消息', '独立窗口打开', '聊天画像', '生成聊天纪要', '导出所选聊天'])
  for (const button of controls) await button.trigger('click')
  for (const event of ['jump-first', 'open-popout', 'open-insights', 'open-chat-minutes', 'open-export']) {
    expect(view.emitted(event)).toEqual([[]])
  }
  await view.setProps({ jumpDisabled: true, exportDisabled: true, minutesEnabled: false, canPopout: false })
  expect(view.findAll('.session-detail-actions button:disabled').map(button => button.text())).toEqual(['定位首条消息', '导出所选聊天'])
  expect(view.findAll('.session-detail-actions button')).toHaveLength(3)
})

it('offers retry for basic-info errors and does not combine different snapshot generations', async () => {
  const api = {
    getChatSessionDetailFast: vi.fn()
      .mockRejectedValueOnce(new Error('broken profile'))
      .mockResolvedValue(fast('a', { snapshotGeneration: 'generation-next' })),
    getChatSessionDetailExtra: vi.fn()
      .mockResolvedValueOnce(extra('a', { snapshotGeneration: 'generation-previous' }))
      .mockResolvedValue(extra('a', { snapshotGeneration: 'generation-next' })),
  }
  const view = openDrawer(api)
  await flushPromises()
  const failure = view.get('[data-testid=session-detail-fast-error]')
  expect(failure.text()).toContain('broken profile')
  await failure.get('button').trigger('click')
  await flushPromises()
  expect(view.text()).toContain('Contact a')
  expect(view.get('[data-testid=session-detail-extra-error]').text()).toContain('快照在读取期间已更新')
  expect(view.find('[data-testid=detail-metric-total]').exists()).toBe(false)
  await view.get('[data-testid=session-detail-extra-retry-btn]').trigger('click')
  await flushPromises()
  expect(api.getChatSessionDetailExtra.mock.calls[1][0].refresh).toBe(true)
  expect(view.get('[data-testid=detail-metric-total]').text()).toContain('12')
})

it('waits for the new statistics rather than treating retained statistics as a completed mismatch', async () => {
  const pending = deferred()
  const api = {
    getChatSessionDetailFast: vi.fn().mockResolvedValueOnce(fast('a', { snapshotGeneration: 'previous' }))
      .mockResolvedValueOnce(fast('a', { snapshotGeneration: 'next' })),
    getChatSessionDetailExtra: vi.fn().mockResolvedValueOnce(extra('a', { snapshotGeneration: 'previous' }))
      .mockReturnValueOnce(pending.promise),
  }
  const view = openDrawer(api)
  await flushPromises()
  expect(view.get('[data-testid=detail-metric-total]').text()).toContain('12')
  await view.get('[data-testid=session-detail-refresh-btn]').trigger('click')
  await flushPromises()
  expect(view.find('[data-testid=session-detail-extra-loading]').exists()).toBe(true)
  expect(view.find('[data-testid=session-detail-extra-error]').exists()).toBe(false)
  expect(view.find('[data-testid=detail-metric-total]').exists()).toBe(false)
  pending.resolve(extra('a', { snapshotGeneration: 'next', totalMessages: 13 }))
  await flushPromises()
  expect(view.get('[data-testid=detail-metric-total]').text()).toContain('13')
})

it('rejects unscoped responses rather than rendering stats without a matching identity', async () => {
  const view = openDrawer({
    getChatSessionDetailFast: vi.fn().mockResolvedValue(fast('missing')),
    getChatSessionDetailExtra: vi.fn().mockResolvedValue(extra('a', { username: undefined })),
  })
  await flushPromises()
  expect(view.get('[data-testid=session-detail-fast-error]').text()).toContain('不匹配')
  expect(view.get('[data-testid=session-detail-extra-error]').text()).toContain('不匹配')
  expect(view.find('[data-testid=detail-metric-total]').exists()).toBe(false)
})

const replyIntervals = {
  mine: { samples: 3, medianSeconds: 180 }, theirs: { samples: 3, medianSeconds: 240 },
  first: 1705000000, last: 1705002175, undated: 1, unknownSenders: 1,
  unknownFirst: 1705002176, unknownLast: 1705002176,
}
const intervals = '[data-testid=session-reply-intervals]'
it('shows independent reply medians, coverage, missing data and an empty direction without zeroing it', async () => {
  const getStats = vi.fn().mockResolvedValueOnce(extra('a', { replyIntervals })).mockResolvedValueOnce(extra('a', {
    replyIntervals: { ...replyIntervals, mine: { samples: 0, medianSeconds: null }, theirs: { samples: 1, medianSeconds: 0 } },
  }))
  const view = openDrawer({ getChatSessionDetailFast: async () => fast(), getChatSessionDetailExtra: getStats })
  await flushPromises()
  const grid = view.get(intervals)
  for (const text of ['我回复对方', '3 分钟', '对方回复我', '4 分钟', '3 个样本', '覆盖 2024-']) expect(grid.text()).toContain(text)
  await grid.get('summary').trigger('click')
  for (const text of ['不是已读时间', '1 条发言人未知', '1 条缺少时间']) expect(grid.text()).toContain(text)
  await view.get('[data-testid=session-detail-refresh-btn]').trigger('click')
  await flushPromises()
  expect(view.get(intervals).text()).toContain('暂无样本')
  expect(view.get(intervals).text()).toContain('0 秒')
})

it('recomputes on snapshot publication and discards late results for the previous generation', async () => {
  const pending = deferred()
  const stats = vi.fn().mockImplementationOnce(() => pending.promise)
    .mockResolvedValueOnce(extra('a', { snapshotGeneration: 'second', replyIntervals }))
  const fastData = vi.fn().mockResolvedValueOnce(fast()).mockResolvedValueOnce(fast('a', { snapshotGeneration: 'second' }))
  const view = openDrawer({ getChatSessionDetailFast: fastData, getChatSessionDetailExtra: stats }, { snapshotGeneration: 'legacy' })
  await flushPromises()
  expect(view.text()).toContain('Contact a')
  await view.setProps({ snapshotGeneration: 'second' })
  await flushPromises()
  expect(stats.mock.calls[0][0].signal.aborted).toBe(true)
  pending.resolve(extra('a'))
  await flushPromises()
  expect(view.get(intervals).text()).toContain('4 分钟')
  expect(stats).toHaveBeenCalledTimes(2)
})

it('invalid or stale intervals are errors without blocking the contact profile', async () => {
  const stats = vi.fn().mockResolvedValueOnce(extra('a', { replyIntervals: { ...replyIntervals, mine: { samples: 1, medianSeconds: null } } }))
    .mockResolvedValueOnce(extra('a', { replyIntervals }))
  const view = openDrawer({ getChatSessionDetailFast: async () => fast(), getChatSessionDetailExtra: stats })
  await flushPromises()
  expect(view.text()).toContain('会话深度统计响应无效')
  await view.setProps({ snapshotGeneration: 'second' })
  await flushPromises()
  expect(view.text()).toContain('聊天快照在读取期间已更新')
  expect(view.text()).toContain('Contact a')
  expect(view.find(intervals).exists()).toBe(false)
})

const graphToggle = '[data-testid=contact-relation-graph-toggle]'
const memoryToggle = '[data-testid=contact-memory-toggle]'
const MEM_REV_1 = '1'.repeat(32)
const MEM_REV_2 = '2'.repeat(32)
const makeGraph = (overrides = {}) => {
  const nodes = overrides.nodes ?? [
    {
      kind: 'session', id: 'room1@chatroom', chat: 'room1@chatroom', version: 'v-room1', state: 'used',
      label: '获准项目群', basis: '已授权关联共同群（仅读取当前联系人发言）', validity: 'valid', available: true,
      message_count: 1, source_refs: [{ kind: 'session', chat: 'room1@chatroom', id: 'm1', version: 'vm1' }],
    },
    {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      basis: '从当前私聊确认的联系人记忆（已允许拟人回复参考）', validity: 'valid', available: true, has_original_source: true,
    },
    {
      kind: 'knowledge', id: 'pricing:1', version: 1, state: 'unused', label: '先问清报价范围',
      pack_id: 'pricing', pack_title: '报价协商', basis: '已授权知识包「报价协商」（版本 1）', validity: 'valid', available: true,
    },
    {
      kind: 'specialist', id: 'spec1', version: 'v-spec1', state: 'unused', label: '客户沟通',
      approval: 'manual', basis: '已授权沟通专员', validity: 'valid', available: true,
    },
  ]
  const edges = overrides.edges ?? nodes.map(node => ({
    id: `contact:peer->${node.kind}:${node.id}`, from_id: 'peer', to_kind: node.kind, to_id: node.id, relation: node.kind,
  }))
  return {
    ...scope,
    lock_epoch: 3,
    memory_revision: MEM_REV_1,
    memory_status: 'ready',
    config_version: 2,
    center: { kind: 'contact', id: 'peer', username: 'peer', label: 'Contact a' },
    nodes,
    edges,
    detail: null,
    ...overrides,
  }
}

const openPrivateTwoGroups = async (props = {}) => {
  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account, {
      commonGroups: [
        { username: 'room1@chatroom', displayName: '获准项目群' },
        { username: 'room2@chatroom', displayName: '未授权群' },
      ],
    }),
  }, props)
  await flushPromises()
  return view
}

it('renders relation graph SVG and keyboard-accessible list from one payload with 2-groups/1-authorized filtering', async () => {
  const baseGraph = makeGraph()
  const memDetail = {
    ...baseGraph,
    detail: {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      text: '我喜欢无糖乌龙茶', due_at: null, basis: '从当前私聊确认的联系人记忆（已允许拟人回复参考）',
      validity: 'valid', validity_label: '已确认且有效',
      original_message: {
        available: true, can_jump: true, chat: 'peer', source_id: 's1', version: 'vs1',
        anchor: 'message_0:Msg_peer:9', time: 1705000000, excerpt: '我喜欢无糖乌龙茶', text: '我喜欢无糖乌龙茶', truncated: false,
      },
    },
  }
  const groupDetail = {
    ...baseGraph,
    detail: {
      kind: 'session', id: 'room1@chatroom', chat: 'room1@chatroom', version: 'v-room1', state: 'used',
      label: '获准项目群', basis: '已授权关联共同群（仅读取当前联系人发言，不展开其他群成员对话）',
      validity: 'valid', validity_label: '已获准且可见', can_open_chat: true, truncated_window: false,
      messages: [{ kind: 'session', chat: 'room1@chatroom', id: 'm1', version: 'vm1', time: 1705000100, anchor: 'message_0:Msg_r1:1', excerpt: '群里只有对方这句话', text: '群里只有对方这句话', truncated: false }],
    },
  }
  styleRequest
    .mockResolvedValueOnce(baseGraph)
    .mockResolvedValueOnce(memDetail)
    .mockResolvedValueOnce(memDetail)
    .mockResolvedValueOnce(groupDetail)
    .mockResolvedValueOnce(groupDetail)

  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()

  expect(styleRequest).toHaveBeenCalledWith('/auto-reply/relation-graph', expect.objectContaining({
    method: 'POST', retry: 0, body: scope,
  }))
  const svgNodes = view.findAll('[data-testid=relation-graph-svg-node]')
  const listItems = view.findAll('[data-testid=relation-graph-list-item]')
  // Exact parity between SVG and keyboard list from the single payload.
  const signature = el => `${el.attributes('data-node-kind')}:${el.attributes('data-node-id')}:${el.attributes('data-node-state')}`
  expect(svgNodes.map(signature)).toEqual(listItems.map(signature))
  expect(svgNodes.map(signature)).toEqual([
    'session:room1@chatroom:used',
    'memory:1:used',
    'knowledge:pricing:1:unused',
    'specialist:spec1:unused',
  ])
  // Unauthorized 2nd common group MUST NOT appear in graph or list.
  const graphSection = view.get('[data-testid=contact-relation-graph]')
  expect(graphSection.text()).toContain('获准项目群')
  expect(graphSection.text()).not.toContain('未授权群')
  expect(graphSection.text()).not.toContain('room2@chatroom')

  // Keyboard navigation: ArrowDown focuses next list item, Enter inspects memory detail live.
  const focusSpy = vi.spyOn(listItems[1].element, 'focus')
  await listItems[0].trigger('keydown', { key: 'ArrowDown' })
  expect(focusSpy).toHaveBeenCalledTimes(1)
  await listItems[1].trigger('keydown', { key: 'Enter' })
  await flushPromises()

  expect(styleRequest).toHaveBeenNthCalledWith(2, '/auto-reply/relation-graph', expect.objectContaining({
    method: 'POST', retry: 0,
    body: { ...scope, lock_epoch: 3, memory_revision: MEM_REV_1, selected: { kind: 'memory', id: '1', version: MEM_REV_1 } },
  }))
  const detail = view.get('[data-testid=relation-graph-detail]')
  expect(detail.text()).toContain('我喜欢无糖乌龙茶')
  expect(detail.text()).toContain('已确认且有效')
  // Jumping to original message re-verifies live with backend before emitting jump-shard.
  await detail.get('[data-testid=relation-graph-jump-original]').trigger('click')
  await flushPromises()
  expect(styleRequest).toHaveBeenCalledTimes(3)
  expect(view.emitted('jump-shard')).toEqual([['message_0:Msg_peer:9', '关系图来源']])

  // Clicking SVG group node fetches verified group detail, and opening group re-verifies live before emitting open-chat.
  await svgNodes[0].trigger('click')
  await flushPromises()
  expect(view.get('[data-testid=relation-graph-detail]').text()).toContain('群里只有对方这句话')
  await view.get('[data-testid=relation-graph-open-group]').trigger('click')
  await flushPromises()
  expect(styleRequest).toHaveBeenCalledTimes(5)
  expect(view.emitted('open-chat')).toEqual([[{ username: 'room1@chatroom', displayName: '获准项目群', isGroup: true }]])
})

it('immediately purges memory node and closes stale detail when ContactMemoryPanel disables a memory', async () => {
  const initialGraph = makeGraph({
    nodes: [
      {
        kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
        basis: '手动确认的联系人记忆', validity: 'valid', available: true, has_original_source: false,
      },
      {
        kind: 'memory', id: '2', version: MEM_REV_1, state: 'unused', label: '居住地', category: 'fact',
        basis: '手动确认的联系人记忆', validity: 'valid', available: true, has_original_source: false,
      },
    ],
  })
  const mem1Detail = {
    ...initialGraph,
    detail: {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      text: 'SECRET_MEMORY_ONE', due_at: null, basis: '手动确认的联系人记忆', validity: 'valid', validity_label: '已确认且有效',
      original_message: null,
    },
  }
  const memoryStateBefore = {
    ...scope, revision: MEM_REV_1, observe: false, automatic: false, checked: null, can_rollback: false,
    history: [], health: { conflicts: [], expired: [], orphaned: [], invalid: [], damaged: false },
    items: [
      { id: 1, category: 'preference', label: '喜好', text: 'SECRET_MEMORY_ONE', due_at: null, status: 'active', source: null, quote: null, source_time: null, created: 100, updated: 100 },
      { id: 2, category: 'fact', label: '居住地', text: '住在上海', due_at: null, status: 'active', source: null, quote: null, source_time: null, created: 100, updated: 100 },
    ],
  }
  const memoryStateAfter = {
    ...memoryStateBefore,
    revision: MEM_REV_2,
    items: [
      { ...memoryStateBefore.items[0], status: 'rejected' },
      memoryStateBefore.items[1],
    ],
  }
  const refreshedGraphPending = deferred()

  styleRequest.mockImplementation((path, options) => {
    if (path === '/insights/contact-memory') {
      if (options.body.command.action === 'state') return Promise.resolve(memoryStateBefore)
      if (options.body.command.action === 'reject') return Promise.resolve(memoryStateAfter)
    }
    if (path === '/auto-reply/relation-graph') {
      if (options.body.selected?.id === '1') return Promise.resolve(mem1Detail)
      if (styleRequest.mock.calls.filter(c => c[0] === '/auto-reply/relation-graph').length === 1) {
        return Promise.resolve(initialGraph)
      }
      return refreshedGraphPending.promise
    }
    throw new Error(`unexpected ${path}`)
  })

  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()
  await view.get(memoryToggle).trigger('click')
  await flushPromises()

  // Open memory #1 detail in the relation graph.
  await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
  await flushPromises()
  expect(view.get('[data-testid=relation-graph-detail]').text()).toContain('SECRET_MEMORY_ONE')

  // Disable memory #1 via ContactMemoryPanel.
  const disableBtn = view.get('section[aria-label="联系人记忆"]').findAll('button').find(b => b.text() === '停用')
  await disableBtn.trigger('click')
  await flushPromises()

  // Even BEFORE the refreshed graph returns, memory #1 is synchronously purged and its detail panel closed!
  const graphSection = view.get('[data-testid=contact-relation-graph]')
  expect(graphSection.find('[data-testid=relation-graph-detail]').exists()).toBe(false)
  expect(graphSection.text()).not.toContain('SECRET_MEMORY_ONE')
  expect(graphSection.findAll('[data-testid=relation-graph-svg-node]').map(n => n.attributes('data-node-id'))).toEqual(['2'])
  expect(graphSection.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['2'])

  // Resolve refreshed graph with new revision.
  refreshedGraphPending.resolve(makeGraph({
    memory_revision: MEM_REV_2,
    nodes: [{
      kind: 'memory', id: '2', version: MEM_REV_2, state: 'unused', label: '居住地', category: 'fact',
      basis: '手动确认的联系人记忆', validity: 'valid', available: true, has_original_source: false,
    }],
  }))
  await flushPromises()
  expect(graphSection.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['2'])
})

it('rejects stale detail link on 403/409, immediately purges revoked node, and never returns cached detail', async () => {
  const initialGraph = makeGraph({
    nodes: [
      {
        kind: 'session', id: 'room1@chatroom', chat: 'room1@chatroom', version: 'v-room1', state: 'used',
        label: '获准项目群', basis: '已授权关联共同群（仅读取当前联系人发言）', validity: 'valid', available: true,
        message_count: 1, source_refs: [],
      },
      {
        kind: 'memory', id: '2', version: MEM_REV_1, state: 'unused', label: '居住地', category: 'fact',
        basis: '手动确认的联系人记忆', validity: 'valid', available: true, has_original_source: false,
      },
    ],
  })
  const afterRevokeGraph = makeGraph({ nodes: [initialGraph.nodes[1]] })
  const forbidden = Object.assign(new Error('该关联会话未获授权或已取消关联'), { status: 403 })

  styleRequest
    .mockResolvedValueOnce(initialGraph)
    .mockRejectedValueOnce(forbidden)
    .mockResolvedValueOnce(afterRevokeGraph)

  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()

  // Activate the group node after its permission was revoked server-side.
  await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
  await flushPromises()

  const graphSection = view.get('[data-testid=contact-relation-graph]')
  expect(graphSection.find('[data-testid=relation-graph-detail]').exists()).toBe(false)
  expect(graphSection.get('[data-testid=relation-graph-error]').text()).toContain('未获授权或已取消关联')
  expect(graphSection.findAll('[data-testid=relation-graph-svg-node]').map(n => n.attributes('data-node-id'))).toEqual(['2'])
  expect(graphSection.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['2'])
})

it('aborts and purges relation graph on account switch, privacyMode, and app lock (423 and desktop lock)', async () => {
  // 1. Account switch aborts in-flight graph request and discards late response.
  const pending = deferred()
  styleRequest.mockReturnValueOnce(pending.promise)
  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  const { signal } = styleRequest.mock.calls[0][1]
  await view.setProps({ account: 'b' })
  expect(signal.aborted).toBe(true)
  pending.resolve(makeGraph())
  await flushPromises()
  expect(view.find('[data-testid=contact-relation-graph]').exists()).toBe(false)
  expect(view.text()).not.toContain('先问清报价范围')
  expect(view.text()).not.toContain('客户沟通')

  // 2. privacyMode immediately closes graph and hides toggle.
  styleRequest.mockReset()
  styleRequest.mockResolvedValueOnce(makeGraph())
  await view.setProps({ account: 'a' })
  await flushPromises()
  await view.get(graphToggle).trigger('click')
  await flushPromises()
  expect(view.find('[data-testid=contact-relation-graph]').exists()).toBe(true)
  await view.setProps({ privacyMode: true })
  expect(view.find(graphToggle).exists()).toBe(false)
  expect(view.find('[data-testid=contact-relation-graph]').exists()).toBe(false)

  // 3. HTTP 423 app-lock response immediately purges graph & closes panel.
  await view.setProps({ privacyMode: false })
  await flushPromises()
  const lockedErr = Object.assign(new Error('应用已锁定'), { status: 423 })
  styleRequest.mockResolvedValueOnce(makeGraph()).mockRejectedValueOnce(lockedErr)
  await view.get(graphToggle).trigger('click')
  await flushPromises()
  await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
  await flushPromises()
  expect(view.find('[data-testid=contact-relation-graph]').exists()).toBe(false)
  expect(view.text()).not.toContain('先问清报价范围')

  // 4. Desktop app lock callback immediately unmounts & purges relation graph.
  const lockListeners = []
  const prevDesktop = window.wechatDesktop
  window.wechatDesktop = {
    onAppLockChanged: cb => {
      lockListeners.push(cb)
      return () => {
        const idx = lockListeners.indexOf(cb)
        if (idx >= 0) lockListeners.splice(idx, 1)
      }
    },
    onBackendChanging: () => () => {},
  }
  try {
    wrapper.unmount()
    styleRequest.mockReset()
    styleRequest.mockResolvedValueOnce(makeGraph())
    const lockedView = await openPrivateTwoGroups()
    await lockedView.get(graphToggle).trigger('click')
    await flushPromises()
    expect(lockedView.find('[data-testid=contact-relation-graph]').exists()).toBe(true)
    for (const cb of [...lockListeners]) cb(true)
    await flushPromises()
    expect(lockedView.find('[data-testid=contact-relation-graph]').exists()).toBe(false)
    expect(lockedView.find(graphToggle).exists()).toBe(false)
  } finally {
    window.wechatDesktop = prevDesktop
  }
})

it('does not show relation graph for group chats and re-verifies live on every node detail open', async () => {
  // Group chat should not expose the private-contact relation graph.
  const groupView = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account, { username: 'room1@chatroom', wxid: 'room1@chatroom', isGroup: true }),
    getChatSessionDetailExtra: async ({ account }) => extra(account, { username: 'room1@chatroom', isGroup: true }),
  }, { username: 'room1@chatroom' })
  await flushPromises()
  expect(groupView.find(graphToggle).exists()).toBe(false)
  groupView.unmount()

  // Repeated node detail opens ALWAYS re-verify with the backend (no stale detail caching).
  const g = makeGraph({ nodes: [makeGraph().nodes[1]] })
  const detailResp = {
    ...g,
    detail: {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      text: '无糖乌龙茶', due_at: null, basis: '手动确认的联系人记忆', validity: 'valid', validity_label: '已确认且有效',
      original_message: null,
    },
  }
  const staleErr = Object.assign(new Error('该条联系人记忆已停用'), { status: 409 })
  styleRequest
    .mockResolvedValueOnce(g)
    .mockResolvedValueOnce(detailResp)
    .mockRejectedValueOnce(staleErr)
    .mockResolvedValueOnce(makeGraph({ memory_revision: MEM_REV_2, nodes: [] }))

  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()
  const item = () => view.get('[data-testid=relation-graph-list-item]')
  await item().trigger('click')
  await flushPromises()
  expect(view.get('[data-testid=relation-graph-detail]').text()).toContain('无糖乌龙茶')
  // Clicking the same node again re-fetches live and rejects once disabled server-side.
  await item().trigger('click')
  await flushPromises()
  expect(view.find('[data-testid=relation-graph-detail]').exists()).toBe(false)
  expect(view.get('[data-testid=relation-graph-error]').text()).toContain('已停用')
  expect(view.findAll('[data-testid=relation-graph-list-item]')).toHaveLength(0)
  expect(styleRequest).toHaveBeenCalledTimes(4)
})

it('rejects malformed or scope-mismatched relation graph responses without rendering nodes', async () => {
  styleRequest.mockResolvedValueOnce(makeGraph({ account: 'other-account' }))
  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()
  const graphSection = view.get('[data-testid=contact-relation-graph]')
  expect(graphSection.get('[data-testid=relation-graph-error]').text()).toContain('不匹配')
  expect(graphSection.findAll('[data-testid=relation-graph-svg-node]')).toHaveLength(0)
  expect(graphSection.findAll('[data-testid=relation-graph-list-item]')).toHaveLength(0)
})

it('blocks stale open-chat and jump-message actions after server revocation or unlocatable original message', async () => {
  const baseGraph = makeGraph()
  const groupDetail = {
    ...baseGraph,
    detail: {
      kind: 'session', id: 'room1@chatroom', chat: 'room1@chatroom', version: 'v-room1', state: 'used',
      label: '获准项目群', basis: '已授权关联共同群（仅读取当前联系人发言，不展开其他群成员对话）',
      validity: 'valid', validity_label: '已获准且可见', can_open_chat: true, truncated_window: false,
      messages: [{ kind: 'session', chat: 'room1@chatroom', id: 'm1', version: 'vm1', time: 1705000100, anchor: 'message_0:Msg_r1:1', excerpt: '群里的话', text: '群里的话', truncated: false }],
    },
  }
  const memDetail = {
    ...baseGraph,
    nodes: [baseGraph.nodes[1]],
    edges: [baseGraph.edges[1]],
    detail: {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      text: '我喜欢无糖乌龙茶', due_at: null, basis: '从当前私聊确认的联系人记忆', validity: 'valid', validity_label: '已确认且有效',
      original_message: {
        available: true, can_jump: true, chat: 'peer', source_id: 's1', version: 'vs1',
        anchor: 'message_0:Msg_peer:9', time: 1705000000, excerpt: '我喜欢无糖乌龙茶', text: '我喜欢无糖乌龙茶', truncated: false,
      },
    },
  }
  const memDetailRevokedOrigin = {
    ...memDetail,
    detail: {
      ...memDetail.detail,
      original_message: {
        available: false, can_jump: false, chat: 'peer', source_id: 's1', anchor: null, time: 1705000000,
        excerpt: null, reason: '原消息已撤回、变更或超出近期可定位范围',
      },
    },
  }
  const afterGroupRevoke = makeGraph({ nodes: [baseGraph.nodes[1]], edges: [baseGraph.edges[1]] })
  const forbidden = Object.assign(new Error('该关联会话未获授权或已取消关联'), { status: 403 })

  styleRequest
    .mockResolvedValueOnce(baseGraph)
    .mockResolvedValueOnce(groupDetail)
    .mockRejectedValueOnce(forbidden)
    .mockResolvedValueOnce(afterGroupRevoke)
    .mockResolvedValueOnce(memDetail)
    .mockResolvedValueOnce(memDetailRevokedOrigin)

  const view = await openPrivateTwoGroups()
  await view.get(graphToggle).trigger('click')
  await flushPromises()

  // Open group detail, then revoke server-side before user clicks "打开该群聊".
  await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
  await flushPromises()
  await view.get('[data-testid=relation-graph-open-group]').trigger('click')
  await flushPromises()

  expect(view.emitted('open-chat')).toBeUndefined()
  expect(view.find('[data-testid=relation-graph-detail]').exists()).toBe(false)
  expect(view.get('[data-testid=relation-graph-error]').text()).toContain('未获授权或已取消关联')
  expect(view.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['1'])

  // Open memory detail with jump button, then original message is revoked before clicking "定位原消息".
  await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
  await flushPromises()
  await view.get('[data-testid=relation-graph-jump-original]').trigger('click')
  await flushPromises()

  expect(view.emitted('jump-shard')).toBeUndefined()
  expect(view.get('[data-testid=relation-graph-error]').text()).toContain('原消息已撤回')
})

it('closes detail and reloads live graph when SettingsDialog closes, and aborts in-flight load on node inspect', async () => {
  const { nextTick, ref: vueRef } = await import('vue')
  const settingsOpenRef = vueRef(false)
  vi.stubGlobal('useSettingsDialog', () => ({ open: settingsOpenRef }))

  const baseGraph = makeGraph()
  const groupDetail = {
    ...baseGraph,
    detail: {
      kind: 'session', id: 'room1@chatroom', chat: 'room1@chatroom', version: 'v-room1', state: 'used',
      label: '获准项目群', basis: '已授权关联共同群（仅读取当前联系人发言）',
      validity: 'valid', validity_label: '已获准且可见', can_open_chat: true, truncated_window: false, messages: [],
    },
  }
  const afterSettingsPending = deferred()
  const afterSettingsGraph = makeGraph({ nodes: [baseGraph.nodes[1]], edges: [baseGraph.edges[1]] })
  const pendingRefresh = deferred()
  const memDetail = {
    ...afterSettingsGraph,
    detail: {
      kind: 'memory', id: '1', version: MEM_REV_1, state: 'used', label: '喜好', category: 'preference',
      text: '无糖乌龙茶', due_at: null, basis: '手动确认的联系人记忆', validity: 'valid', validity_label: '已确认且有效',
      original_message: null,
    },
  }

  styleRequest
    .mockResolvedValueOnce(baseGraph)
    .mockResolvedValueOnce(groupDetail)
    .mockReturnValueOnce(afterSettingsPending.promise)
    .mockReturnValueOnce(pendingRefresh.promise)
    .mockResolvedValueOnce(memDetail)

  try {
    const view = await openPrivateTwoGroups()
    await view.get(graphToggle).trigger('click')
    await flushPromises()
    await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
    await flushPromises()
    expect(view.find('[data-testid=relation-graph-detail]').exists()).toBe(true)

    // User opens SettingsDialog (unlinks room1 in AutoReplySettings) and closes it.
    settingsOpenRef.value = true
    await flushPromises()
    settingsOpenRef.value = false
    await nextTick()
    // Detail closes immediately BEFORE the live refresh even settles!
    expect(view.find('[data-testid=relation-graph-detail]').exists()).toBe(false)
    afterSettingsPending.resolve(afterSettingsGraph)
    await flushPromises()
    expect(view.findAll('[data-testid=relation-graph-svg-node]').map(n => n.attributes('data-node-id'))).toEqual(['1'])
    expect(view.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['1'])

    // Triggering refresh and immediately inspecting a node aborts the in-flight loadController.
    await view.get('[data-testid=relation-graph-refresh]').trigger('click')
    const refreshSignal = styleRequest.mock.calls[3][1].signal
    expect(refreshSignal.aborted).toBe(false)
    await view.findAll('[data-testid=relation-graph-list-item]')[0].trigger('click')
    expect(refreshSignal.aborted).toBe(true)
    pendingRefresh.resolve(baseGraph)
    await flushPromises()
    expect(view.get('[data-testid=relation-graph-detail]').text()).toContain('无糖乌龙茶')
    expect(view.findAll('[data-testid=relation-graph-list-item]').map(n => n.attributes('data-node-id'))).toEqual(['1'])
  } finally {
    vi.unstubAllGlobals()
  }
})

const sessionMatter = (overrides = {}) => ({
  id: 'matter-1',
  account: 'a',
  title: '周五前发合同',
  status: 'todo',
  due_at: Math.floor(Date.now() / 1000) + 3600,
  reminder_enabled: true,
  revision: 1,
  reminder_revision: 1,
  notified_revision: null,
  updated_at: 100,
  source: {
    username: 'peer',
    anchor: 'message_1:Msg_peer:11',
    text: '记得周五前把合同发我',
    sender: 'peer',
    create_time: 100,
    render_type: 'text',
  },
  history: [{ kind: 'created', at: 100, due_at: null }],
  ...overrides,
})

it('shows unfinished and overdue session matters, supports completing and jumping back to original message', async () => {
  const nowSec = Math.floor(Date.now() / 1000)
  const upcoming = sessionMatter({
    id: 'm-upcoming',
    title: '准备方案报价',
    status: 'in_progress',
    due_at: nowSec + 7200,
    source: { ...sessionMatter().source, anchor: 'message_1:Msg_peer:22' },
  })
  const overdue = sessionMatter({
    id: 'm-overdue',
    title: '回传签字扫描件',
    status: 'todo',
    due_at: nowSec - 600,
    source: { ...sessionMatter().source, anchor: 'message_1:Msg_peer:15' },
  })
  const completed = sessionMatter({ id: 'm-done', title: '已完成历史事项', status: 'done', due_at: nowSec - 3600 })

  mattersList.mockResolvedValueOnce([upcoming, completed, overdue])
  mattersUpdate.mockResolvedValueOnce({ ...overdue, status: 'done', revision: 2 })

  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account),
  })
  await flushPromises()

  expect(mattersList).toHaveBeenCalledWith('a', { signal: expect.any(AbortSignal), username: 'peer' })
  const section = view.get('[data-testid=session-detail-matters-section]')
  expect(section.get('[data-testid=session-detail-matters-count]').text()).toBe('2 项')
  expect(section.get('[data-testid=session-detail-matters-overdue-badge]').text()).toContain('逾期 1')
  const rows = section.findAll('[data-testid=session-detail-matter-row]')
  expect(rows).toHaveLength(2)
  // Overdue item is sorted first and completed items are excluded.
  expect(rows[0].text()).toContain('回传签字扫描件')
  expect(rows[0].text()).toContain('已逾期')
  expect(rows[1].text()).toContain('准备方案报价')
  expect(rows[1].text()).toContain('进行中')
  expect(section.text()).not.toContain('已完成历史事项')

  // Jump back to original message emits jump-shard with exact anchor.
  await rows[1].get('[data-testid=session-detail-matter-jump]').trigger('click')
  expect(view.emitted('jump-shard')).toEqual([['message_1:Msg_peer:22', '待办事项来源']])

  // Check completion checkbox updates via mattersApi and removes completed item from list.
  await rows[0].get('[data-testid=session-detail-matter-complete]').trigger('change')
  await flushPromises()
  expect(mattersUpdate).toHaveBeenCalledWith('a', 'm-overdue', { revision: 1, status: 'done' })
  expect(section.findAll('[data-testid=session-detail-matter-row]')).toHaveLength(1)
  expect(section.text()).not.toContain('回传签字扫描件')

  // Update failure surfaces explicit error and preserves the remaining item.
  mattersUpdate.mockRejectedValueOnce({ data: { detail: '事项已变化，请重新打开后确认' } })
  const remainingCheckbox = section.get('[data-testid=session-detail-matter-complete]')
  remainingCheckbox.element.checked = true
  await remainingCheckbox.trigger('change')
  await flushPromises()
  expect(section.get('[data-testid=session-detail-matters-action-error]').text()).toContain('事项已变化')
  expect(remainingCheckbox.element.checked).toBe(false)
  expect(section.findAll('[data-testid=session-detail-matter-row]')).toHaveLength(1)
})

it('shows explicit load errors and rejects cross-session matter payloads instead of pretending empty', async () => {
  mattersList
    .mockRejectedValueOnce(new Error('本地事项库不可读'))
    .mockResolvedValueOnce([sessionMatter({ source: { ...sessionMatter().source, username: 'other-peer' } })])
    .mockResolvedValueOnce([sessionMatter()])

  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account),
  })
  await flushPromises()

  expect(view.get('[data-testid=session-detail-matters-error]').text()).toContain('本地事项库不可读')
  expect(view.find('[data-testid=session-detail-matters-empty]').exists()).toBe(false)

  await view.get('[data-testid=session-detail-matters-retry-btn]').trigger('click')
  await flushPromises()
  expect(view.get('[data-testid=session-detail-matters-error]').text()).toContain('不匹配')
  expect(view.findAll('[data-testid=session-detail-matter-row]')).toHaveLength(0)

  await view.get('[data-testid=session-detail-matters-retry-btn]').trigger('click')
  await flushPromises()
  expect(view.find('[data-testid=session-detail-matters-error]').exists()).toBe(false)
  expect(view.findAll('[data-testid=session-detail-matter-row]')).toHaveLength(1)
})

it('clears session matters immediately and drops late responses on session switch, account switch, privacyMode and lock (423 & desktop)', async () => {
  const firstPending = deferred()
  const peer2Pending = deferred()
  const accountBPending = deferred()
  mattersList
    .mockReturnValueOnce(firstPending.promise)
    .mockReturnValueOnce(peer2Pending.promise)
    .mockReturnValueOnce(accountBPending.promise)
    .mockResolvedValueOnce([sessionMatter({ id: 'm-fresh', title: '重新加载的私聊事项' })])
    .mockRejectedValueOnce(Object.assign(new Error('应用已锁定'), { status: 423 }))

  const api = {
    getChatSessionDetailFast: async ({ account, username }) => fast(account, { username, wxid: username }),
    getChatSessionDetailExtra: async ({ account, username }) => extra(account, { username }),
  }
  const view = openDrawer(api)
  const firstSignal = mattersList.mock.calls[0][1].signal

  // 1. Switch conversation: immediately aborts old request and ignores late resolution.
  await view.setProps({ username: 'peer2' })
  expect(firstSignal.aborted).toBe(true)
  firstPending.resolve([sessionMatter({ title: '旧会话泄密事项' })])
  await flushPromises()
  expect(view.text()).not.toContain('旧会话泄密事项')

  // 2. Switch account: aborts peer2 request and ignores late resolution.
  const peer2Signal = mattersList.mock.calls[1][1].signal
  await view.setProps({ account: 'b', username: 'peer' })
  expect(peer2Signal.aborted).toBe(true)
  peer2Pending.resolve([sessionMatter({ title: '跨会话迟到事项', source: { ...sessionMatter().source, username: 'peer2' } })])
  await flushPromises()
  expect(view.text()).not.toContain('跨会话迟到事项')

  // Resolve account b matters, then toggle privacyMode on -> immediately cleared.
  accountBPending.resolve([sessionMatter({ account: 'b', title: '账号B敏感事项' })])
  await flushPromises()
  expect(view.text()).toContain('账号B敏感事项')

  await view.setProps({ privacyMode: true })
  expect(view.text()).not.toContain('账号B敏感事项')
  expect(view.get('[data-testid=session-detail-matters-privacy]').text()).toContain('隐私模式')

  // Turn privacyMode off -> reloads; then HTTP 423 clears list immediately.
  await view.setProps({ account: 'a', privacyMode: false })
  await flushPromises()
  expect(view.text()).toContain('重新加载的私聊事项')

  await view.get('[data-testid=session-detail-matters-refresh-btn]').trigger('click')
  await flushPromises()
  expect(view.text()).not.toContain('重新加载的私聊事项')
  expect(view.get('[data-testid=session-detail-matters-locked]').text()).toContain('应用已锁定')

  // 3. Desktop lock callback immediately purges loaded matters and aborts in-flight read.
  const lockListeners = []
  const prevDesktop = window.wechatDesktop
  window.wechatDesktop = {
    onAppLockChanged: cb => {
      lockListeners.push(cb)
      return () => {
        const idx = lockListeners.indexOf(cb)
        if (idx >= 0) lockListeners.splice(idx, 1)
      }
    },
    onBackendChanging: () => () => {},
  }
  try {
    wrapper.unmount()
    const pendingLocked = deferred()
    mattersList.mockReset()
      .mockResolvedValueOnce([sessionMatter({ title: '锁屏前可见事项' })])
      .mockReturnValueOnce(pendingLocked.promise)
    const lockedView = openDrawer(api)
    await flushPromises()
    expect(lockedView.text()).toContain('锁屏前可见事项')

    await lockedView.get('[data-testid=session-detail-matters-refresh-btn]').trigger('click')
    const inFlightSignal = mattersList.mock.calls[1][1].signal
    for (const cb of [...lockListeners]) cb(true)
    await flushPromises()
    expect(inFlightSignal.aborted).toBe(true)
    pendingLocked.resolve([sessionMatter({ title: '锁屏后迟到事项' })])
    await flushPromises()
    expect(lockedView.text()).not.toContain('锁屏前可见事项')
    expect(lockedView.text()).not.toContain('锁屏后迟到事项')
    expect(lockedView.get('[data-testid=session-detail-matters-suspended]').exists()).toBe(true)
  } finally {
    window.wechatDesktop = prevDesktop
  }
})

it('refreshes session matters automatically when a matter is saved for the current conversation', async () => {
  mattersList
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([sessionMatter({ id: 'm-new', title: '收件箱一键保存的事项' })])

  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account),
  })
  await flushPromises()
  expect(view.get('[data-testid=session-detail-matters-empty]').exists()).toBe(true)

  // Unrelated conversation or account event does not trigger reload.
  window.dispatchEvent(new CustomEvent('xwechat:matters-changed', { detail: { account: 'a', username: 'other' } }))
  window.dispatchEvent(new CustomEvent('xwechat:matters-changed', { detail: { account: 'b', username: 'peer' } }))
  await flushPromises()
  expect(mattersList).toHaveBeenCalledTimes(1)

  // Matching account + username reloads and displays immediately.
  window.dispatchEvent(new CustomEvent('xwechat:matters-changed', { detail: { account: 'a', username: 'peer' } }))
  await flushPromises()
  expect(mattersList).toHaveBeenCalledTimes(2)
  expect(view.text()).toContain('收件箱一键保存的事项')
})

it('resolves favorite-backed matter jump anchor via original_chat only when matching the current session', async () => {
  mattersList.mockResolvedValueOnce([
    sessionMatter({
      id: 'm-fav-linked',
      title: '收藏带原消息锚点的事项',
      source: {
        source_kind: 'favorite',
        favorite_id: '1:9007199254740993111',
        username: 'peer',
        anchor: 'favorite:1:9007199254740993111',
        text: '重要合同条款',
        sender: '林舟',
        create_time: 1700000900,
        render_type: 'favorite',
        original_chat: { username: 'peer', anchor: 'message_0:Msg_peer:5', server_id: '9007199254740993501' },
      },
    }),
    sessionMatter({
      id: 'm-fav-unlinked',
      title: '收藏无原消息锚点的事项',
      source: {
        source_kind: 'favorite',
        favorite_id: '4:9007199254740993114',
        username: 'peer',
        anchor: 'favorite:4:9007199254740993114',
        text: '预算明细.xlsx',
        sender: '林舟',
        create_time: 1700000870,
        render_type: 'favorite',
      },
    }),
    sessionMatter({
      id: 'm-fav-other-chat',
      title: '收藏原消息属于其他会话的事项',
      source: {
        source_kind: 'favorite',
        favorite_id: '2:9007199254740993112',
        username: 'peer',
        anchor: 'favorite:2:9007199254740993112',
        text: '群聊发言',
        sender: '林舟',
        create_time: 1700000890,
        render_type: 'favorite',
        original_chat: { username: 'room@chatroom', anchor: 'message_0:Msg_room:12', server_id: '9007199254740993502' },
      },
    }),
  ])

  const view = openDrawer({
    getChatSessionDetailFast: async ({ account }) => fast(account),
    getChatSessionDetailExtra: async ({ account }) => extra(account),
  })
  await flushPromises()

  const buttons = view.findAll('[data-testid=session-detail-matter-jump]')
  expect(buttons).toHaveLength(3)

  // Linked favorite matter emits its verified original_chat.anchor, never synthetic favorite:...
  expect(buttons[0].attributes('disabled')).toBeUndefined()
  await buttons[0].trigger('click')
  expect(view.emitted('jump-shard')).toEqual([['message_0:Msg_peer:5', '待办事项来源']])

  // Unlinked and cross-session favorite matters stay disabled with explicit tooltip and emit nothing.
  expect(buttons[1].attributes('disabled')).toBeDefined()
  expect(buttons[1].attributes('title')).toContain('没有当前会话可定位的原消息锚点')
  expect(buttons[2].attributes('disabled')).toBeDefined()
  expect(buttons[2].attributes('title')).toContain('没有当前会话可定位的原消息锚点')
  await buttons[1].trigger('click')
  await buttons[2].trigger('click')
  expect(view.emitted('jump-shard')).toHaveLength(1)
})
