import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AutoReplySettings from '../components/AutoReplySettings.vue'
import AppDialogHost from '../components/AppDialogHost.vue'
import { appDialog, cancelAllAppDialogs } from '~/composables/useAppDialog'

const request = vi.fn()
const getChatGroupMembers = vi.fn()
vi.mock('~/composables/useApi', () => ({ useApi: () => ({ getChatGroupMembers }) }))
let wrapper, configs, statuses, items, chats
const config = account => ({ account, version: 0, profile_id: 'local', profile_revision: 1, model_id: 'fixed-model', system_prompt: '',
  sessions: [{ session_id: 'peer', target_name: '测试好友', enabled: true, group_trigger: 'mentions' }] })
const status = account => ({ account, state: 'off', run_id: '', error: null, sessions: [] })
const windows = [{ pid: 12, process_created_at: 100, hwnd: 34 }, { pid: 56, process_created_at: 200, hwnd: 78 }]
const SelectStub = { props: { modelValue: [String, Array], options: Array, label: String, disabled: Boolean, multiple: Boolean, summary: String }, emits: ['update:modelValue', 'change'],
  template: `<select :aria-label="label" :summary="summary" :disabled="disabled" :multiple="multiple" :value="modelValue" @change="$emit('update:modelValue',multiple ? [...$event.target.selectedOptions].map(o=>o.value) : $event.target.value)"><option v-if="!multiple" value="">请选择</option><option v-for="o in options" :key="o.value" :value="o.value">{{o.label}}</option></select>` }
const mountSettings = async (account = 'a') => {
  wrapper = mount(AutoReplySettings, { props: { account, api: { request } }, global: { stubs: { UiSelect: SelectStub, AgentModelPicker: true } } })
  await flushPromises()
  return wrapper
}
const button = text => wrapper.findAll('button').find(node => node.text() === text)
const writes = () => request.mock.calls.filter(([path, options]) => options?.method && !path.endsWith('/preview'))
const pendingReview = (id = 'fixture-review', account = 'a') => ({ id, account, session_id: 'peer', target_name: `核对 ${id}`,
  status: 'needs_review', draft: '合成草稿', messages: [], created_at: 100, submission_count: 1 })
const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
beforeEach(() => {
  configs = { a: config('a'), b: config('b') }
  statuses = { a: status('a'), b: status('b') }
  items = []
  chats = [{ username: 'peer', name: '测试好友' }, { username: 'group@chatroom', name: '测试群' }]
  request.mockReset().mockImplementation(async (path, options = {}) => {
    const url = new URL(path, 'http://test')
    const account = url.searchParams.get('account') || options.body?.account
    if (url.pathname === '/permissions') return { ...options.query, targets: [
      { profile_id: 'local', revision: 1, recipient: 'writer', granted: true },
      { profile_id: 'review', revision: 2, recipient: 'reader', granted: true }] }
    if (url.pathname === '/settings') return { profiles: [{ id: 'local', name: '本地服务', model: 'fixed-model', revision: 1 },
      { id: 'review', name: '审查', model: 'small', revision: 2 }] }
    if (url.pathname === '/conversations') return structuredClone(chats)
    if (url.pathname === '/knowledge/options') return { account, revision: 3, packs: [
      { id: 'pricing', title: '报价', enabled: true }, { id: 'support', title: '售后', enabled: false }] }
    if (url.pathname === '/agent/specialists') return ['preview', 'manual', 'review'].map(approval =>
      ({ id: 'p-' + approval, title: '协商', relationship: '同事', goal: '明确分工', boundaries: '不承诺日期', approval }))
    if (url.pathname === '/auto-reply/config/preview') return { proof: 'reviewed', impacts: [] }
    if (url.pathname === '/auto-reply/config') {
      if (options.method === 'PUT') configs[account] = { ...options.body, version: options.body.version + 1 }
      return structuredClone(configs[account])
    }
    if (url.pathname === '/auto-reply/status') return structuredClone(statuses[account])
    if (url.pathname === '/auto-reply/history') return { items: structuredClone(items), total: 21, page: Number(url.searchParams.get('page')), page_size: 20 }
    if (url.pathname === '/auto-reply/windows') return { windows }
    if (url.pathname === '/auto-reply/start') return (statuses[account] = { ...status(account), state: 'running' })
    if (url.pathname === '/auto-reply/stop') return (statuses[account] = status(account))
    if (url.pathname === '/auto-reply/review' || url.pathname === '/auto-reply/resume') return status(account)
    if (url.pathname === '/auto-reply/approval' || url.pathname === '/auto-reply/feedback') {
      const { attempt_id: id, decision, tag } = options.body
      return { ...status(account), receipt: { id, account, decision, feedback: tag ? [tag] : [] } }
    }
    throw new Error(`Unexpected ${path}`)
  })
})
afterEach(() => { cancelAllAppDialogs(); wrapper?.unmount(); vi.restoreAllMocks() })

describe('自动回复设置交互', () => {
  it('shows the missing range, confirms the affected peer and never treats checking as approval', async () => {
    statuses.a = { ...status('a'), state: 'running', sessions: [{ session_id: 'peer', status: 'paused',
      catchup: { pending: true, start: 123, end: 234, confirmed: ['s:47', 's:11'] } },
      { session_id: 'group@chatroom', status: 'running', catchup: { pending: false, count: 0, confirmed: ['s:22'] } }] }
    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValue(true)
    await mountSettings()
    expect(wrapper.text()).toContain('上次确认 s:47、s:11')
    expect(wrapper.text()).not.toContain('已补读 0 条')
    expect(wrapper.text()).toContain('待核对区间')
    await button('重新核对并恢复会话').trigger('click')
    await flushPromises()
    expect(writes()).toEqual([])
    await button('重新核对并恢复会话').trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('测试好友'))
    expect(writes()).toEqual([['/auto-reply/resume', { method: 'POST', retry: 0, body: { account: 'a', session_id: 'peer', confirmed: true } }]])
  })

  it('offers reevaluation only with server proof and locks the button while the linked request is pending', async () => {
    statuses.a.state = 'running'
    items = [pendingReview(), { ...pendingReview('before'), status: 'interrupted', submission_count: 0, can_reevaluate: true }]
    const requestResult = deferred(), original = request.getMockImplementation()
    request.mockImplementation((path, options) => path === '/auto-reply/reevaluate' ? requestResult.promise : original(path, options))
    await mountSettings()
    expect(wrapper.findAll('button').filter(b => b.text() === '重新评估')).toHaveLength(1)
    await button('重新评估').trigger('click')
    expect(button('重新评估').element.disabled).toBe(true)
    await button('重新评估').trigger('click')
    items[1] = { ...items[1], can_reevaluate: false, reevaluation_id: 'after' }
    requestResult.resolve({ ...statuses.a, receipt: { account: 'a', id: 'before', reevaluation_id: 'after' } })
    await flushPromises()
    expect(wrapper.text()).toContain('新记录 after')
    expect(button('重新评估')).toBeUndefined()
    expect(writes()).toEqual([['/auto-reply/reevaluate', { method: 'POST', retry: 0,
      body: { account: 'a', session_id: 'peer', attempt_id: 'before' } }]])
  })

  const choose = values => wrapper.find('[aria-label="自动回复范围"]').setValue(values)
  const apply = async () => { await button('保存并应用').trigger('click'); await flushPromises() }
  const confirmWindow = async () => {
    await button('检测原生绑定').trigger('click'); await flushPromises()
    await wrapper.find('[aria-label="微信原生进程绑定"]').setValue('78')
    await wrapper.find('[data-testid="confirm-start"]').setValue(true)
  }

  it('按会话保存摘要开关并展示实际分段', async () => {
    statuses.a.state = 'running'
    items = [{ ...pendingReview(), status: 'completed', summary_segments: [
      { first: 's:1', last: 's:6', count: 6, reused: true },
      { first: 's:7', last: 's:12', count: 6, reused: false, used: false },
    ] }]
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    const toggle = wrapper.get('[aria-label="复用长对话摘要"]')
    expect(toggle.element.checked).toBe(false)
    await toggle.setValue(true)
    await apply()
    expect(configs.a.sessions[0].reuse_summary).toBe(true)
    expect(wrapper.text()).toContain('新建 1 段，复用 1 段')
    expect(wrapper.text()).toContain('s:1 至 s:6')
    expect(wrapper.text()).toContain('未使用')
  })

  it('按发言账号区分同名群成员，跨快照名单失效', async () => {
    statuses.a.state = 'running'
    await mountSettings()
    await choose(['peer', 'group@chatroom'])
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    const page = (id, offset, snapshotGeneration) => ({ status: 'success', account: 'a', username: 'group@chatroom',
      members: [{ username: id, displayName: '同名' }], filteredCount: 2, nextOffset: offset + 1, hasMore: !offset, snapshotGeneration })
    getChatGroupMembers.mockResolvedValueOnce(page('alice', 0, 'v1')).mockResolvedValueOnce(page('bob', 1, 'v2'))
    await wrapper.get('[aria-label="测试群群聊触发"]').setValue('members')
    await flushPromises()
    expect(wrapper.text()).toContain('快照已变化')
    expect(button('保存并应用').element.disabled).toBe(true)
    getChatGroupMembers.mockResolvedValueOnce(page('alice', 0, 'v2')).mockResolvedValueOnce(page('bob', 1, 'v2'))
    await button('刷新名单').trigger('click')
    await flushPromises()
    await wrapper.get('[aria-label="指定发言成员"]').setValue(['alice'])
    expect(wrapper.text()).toContain('同名（alice）')
    await apply()
    expect(configs.a.sessions[1].group_members).toEqual(['alice'])
    await wrapper.get('[aria-label="测试群群聊触发"]').setValue('mentions')
    await apply()
    expect(configs.a.sessions[1]).not.toHaveProperty('group_members')
  })

  it('已退群的指定成员可逐个移除并保留其余有效成员，移除前禁用保存并提示原因', async () => {
    statuses.a.state = 'running'
    configs.a.sessions.push({
      session_id: 'group@chatroom', target_name: '测试群', enabled: true,
      group_trigger: 'members', group_members: ['alice', 'bob', 'carol'],
    })
    const roster = () => ({
      status: 'success', account: 'a', username: 'group@chatroom',
      members: [{ username: 'bob', displayName: '乙' }, { username: 'carol', displayName: '丙' }],
      filteredCount: 2, nextOffset: 2, hasMore: false, snapshotGeneration: 'v1',
    })
    getChatGroupMembers.mockImplementation(async () => roster())
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    await flushPromises()
    expect(wrapper.find('[aria-label="移除已退群成员 alice"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('以下成员不在当前名单')
    expect(wrapper.text()).toContain('乙（bob）、丙（carol）')
    expect(wrapper.text()).toContain('存在已不在当前群名单的指定成员，请先移除后再保存。')
    expect(button('保存并应用').element.disabled).toBe(true)
    // 即使编辑其他字段或切走当前会话，仍禁止在退群成员未移除前提交保存。
    await wrapper.get('textarea').setValue('补充指令')
    expect(button('保存并应用').element.disabled).toBe(true)
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    expect(button('保存并应用').element.disabled).toBe(true)
    expect(writes()).toEqual([])
    // 切回该群后单点移除甲，乙、丙保持选中且可正常保存。
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    await flushPromises()
    await wrapper.get('[aria-label="移除已退群成员 alice"]').trigger('click')
    expect(wrapper.find('[aria-label="移除已退群成员 alice"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('以下成员不在当前名单')
    expect(wrapper.text()).toContain('乙（bob）、丙（carol）')
    expect(button('保存并应用').element.disabled).toBe(false)
    await apply()
    expect(configs.a.sessions[1].group_members).toEqual(['bob', 'carol'])
    expect(wrapper.find('[aria-label="移除已退群成员 alice"]').exists()).toBe(false)
    expect(button('保存并应用').element.disabled).toBe(true)
  })

  it('多名已退群成员需逐个移除才允许保存，且停用该群不受失效名单阻塞', async () => {
    statuses.a.state = 'running'
    configs.a.sessions.push({
      session_id: 'group@chatroom', target_name: '测试群', enabled: true,
      group_trigger: 'members', group_members: ['alice', 'dave', 'bob', 'carol'],
    })
    getChatGroupMembers.mockResolvedValue({
      status: 'success', account: 'a', username: 'group@chatroom',
      members: [{ username: 'bob', displayName: '乙' }, { username: 'carol', displayName: '丙' }],
      filteredCount: 2, nextOffset: 2, hasMore: false, snapshotGeneration: 'v1',
    })
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    await flushPromises()
    expect(wrapper.find('[aria-label="移除已退群成员 alice"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="移除已退群成员 dave"]').exists()).toBe(true)
    expect(button('保存并应用').element.disabled).toBe(true)
    // 移除其中一名已退群成员后，因仍有另一名未移除，保存保持禁用。
    await wrapper.get('[aria-label="移除已退群成员 alice"]').trigger('click')
    expect(wrapper.find('[aria-label="移除已退群成员 alice"]').exists()).toBe(false)
    expect(wrapper.find('[aria-label="移除已退群成员 dave"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('乙（bob）、丙（carol）')
    expect(button('保存并应用').element.disabled).toBe(true)
    // 移除第二名已退群成员后，其余有效成员保留且恢复可保存。
    await wrapper.get('[aria-label="移除已退群成员 dave"]').trigger('click')
    expect(wrapper.find('[aria-label="移除已退群成员 dave"]').exists()).toBe(false)
    expect(button('保存并应用').element.disabled).toBe(false)
    // 重新加载未移除场景并验证停用该群不受失效名单阻塞。
    await wrapper.setProps({ account: 'b' })
    await flushPromises()
    configs.a.sessions[1].group_members = ['alice', 'dave', 'bob', 'carol']
    await wrapper.setProps({ account: 'a' })
    await flushPromises()
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    await flushPromises()
    await wrapper.get('[aria-label="移除已退群成员 alice"]').trigger('click')
    expect(button('保存并应用').element.disabled).toBe(true)
    await choose(['peer'])
    expect(button('保存并应用').element.disabled).toBe(false)
    await apply()
    expect(configs.a.sessions[1]).toMatchObject({
      enabled: false, group_trigger: 'members', group_members: ['alice', 'dave', 'bob', 'carol'],
    })
  })

  it('按联系人收窄跟进时段，显示下次时间并拒绝错误范围', async () => {
    statuses.a.state = 'running'
    statuses.a.sessions = [{ session_id: 'peer', status: 'running', next_followup: 1791014400 }]
    configs.a.sessions[0].assist = { reviewer: { id: 'review', revision: 2, model_id: 'small' },
      sources: { sessions: [], images: 'off', moments: false, vision: null }, use_memory: false, follow_up: true }
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    expect(wrapper.text()).toContain('下次最早可联系')
    const [wait, start, end] = wrapper.findAll('.ar-follow input')
    expect([wait, start, end].map(i => i.element.value)).toEqual(['6', '09:00', '22:00'])
    await wait.setValue('5')
    expect(button('保存并应用').element.disabled).toBe(true)
    await wait.setValue('8')
    await start.setValue('10:00')
    await end.setValue('10:00')
    expect(wrapper.text()).toContain('开始时间必须早于结束时间')
    expect(button('保存并应用').element.disabled).toBe(true)
    await end.setValue('18:00')
    await apply()
    expect(configs.a.sessions[0].assist.follow_window).toEqual({ wait_hours: 8, start: '10:00', end: '18:00' })
    await wrapper.get('.ar-follow input').setValue('')
    await wrapper.get('[aria-label="主动跟进"]').setValue(false)
    expect(wrapper.text()).toContain('已撤销未填完整的跟进时段')
    await apply()
    expect(configs.a.sessions[0].assist).toMatchObject({
      follow_up: false, follow_window: { wait_hours: 8, start: '10:00', end: '18:00' }
    })
  })

  it('默认跟进时段手动从 6 改为 8 再改回 6 时恢复未修改状态并保持操作可用', async () => {
    statuses.a = {
      ...status('a'),
      state: 'running',
      sessions: [{ session_id: 'peer', status: 'paused', next_followup: 1791014400 }],
    }
    configs.a.sessions[0].assist = {
      reviewer: { id: 'review', revision: 2, model_id: 'small' },
      sources: { sessions: [], images: 'off', moments: false, vision: null },
      use_memory: false,
      follow_up: true,
    }
    items = [
      {
        ...pendingReview('approval'),
        assisted: true,
        submission_count: 0,
        draft_digest: 'd'.repeat(64),
        messages: [{ text: '方便吗？' }],
        draft_review: { issues: ['fact'] },
        status: 'awaiting_approval',
      },
      {
        ...pendingReview('reeval'),
        status: 'interrupted',
        submission_count: 0,
        can_reevaluate: true,
      },
    ]
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    await wrapper.get('[data-testid="confirm-resume-peer"]').setValue(true)

    const [wait, start, end] = wrapper.findAll('.ar-follow input')
    expect([wait, start, end].map(i => i.element.value)).toEqual(['6', '09:00', '22:00'])
    expect(wrapper.text()).toContain('下次最早可联系')
    expect(button('恢复默认时段')).toBeUndefined()
    expect(button('批准并发送').element.disabled).toBe(false)
    expect(button('重新评估').element.disabled).toBe(false)
    expect(button('恢复会话').element.disabled).toBe(false)
    expect(button('保存并应用').element.disabled).toBe(true)

    // 6 -> 8 进入脏态，隐藏下次可联系并禁用审批、重新评估与恢复会话按钮。
    await wait.setValue('8')
    expect(wrapper.text()).not.toContain('下次最早可联系')
    expect(wrapper.text()).toContain('有未应用的修改')
    expect(button('恢复默认时段')).toBeDefined()
    expect(button('批准并发送').element.disabled).toBe(true)
    expect(button('重新评估').element.disabled).toBe(true)
    expect(button('恢复会话').element.disabled).toBe(true)
    expect(button('保存并应用').element.disabled).toBe(false)

    // 8 -> 6 手动改回默认值（不点「恢复默认时段」），立即恢复 dirty === false。
    await wait.setValue('6')
    expect(wrapper.text()).toContain('下次最早可联系')
    expect(wrapper.text()).not.toContain('有未应用的修改')
    expect(button('恢复默认时段')).toBeUndefined()
    expect(button('批准并发送').element.disabled).toBe(false)
    expect(button('重新评估').element.disabled).toBe(false)
    expect(button('恢复会话').element.disabled).toBe(false)
    expect(button('保存并应用').element.disabled).toBe(true)

    // 开始/结束时间手动改回默认范围同样消除脏态。
    await start.setValue('10:00')
    await end.setValue('20:00')
    expect(button('批准并发送').element.disabled).toBe(true)
    await start.setValue('09:00')
    await end.setValue('22:00')
    expect(wrapper.text()).toContain('下次最早可联系')
    expect(button('批准并发送').element.disabled).toBe(false)
    expect(button('重新评估').element.disabled).toBe(false)
    expect(button('恢复会话').element.disabled).toBe(false)
    expect(button('保存并应用').element.disabled).toBe(true)

    // 已保存非默认时段后，手动改回 6 / 09:00 / 22:00 保存时按后端一致规范剥离 follow_window。
    await wait.setValue('8')
    await apply()
    expect(configs.a.sessions[0].assist.follow_window).toEqual({ wait_hours: 8, start: '09:00', end: '22:00' })
    await wait.setValue('6')
    await apply()
    expect(configs.a.sessions[0].assist).not.toHaveProperty('follow_window')
    expect(button('保存并应用').element.disabled).toBe(true)
  })

  it('saves only chosen pack and immutable specialist IDs on the edited session', async () => {
    statuses.a.state = 'running'
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    await wrapper.get('[data-testid=assist-toggle]').setValue(true)
    const reviewer = wrapper.get('.ar-assist select')
    reviewer.element.selectedIndex = 2
    await reviewer.trigger('change')
    expect(request.mock.calls.some(([path]) => path.startsWith('/knowledge'))).toBe(false)
    const guidance = wrapper.getComponent({ name: 'ReplyGuidance' })
    await guidance.get('button').trigger('click')
    await flushPromises()
    expect(guidance.text()).not.toContain('售后')
    expect(guidance.get('option[value="p-preview"]').element.disabled).toBe(true)
    await guidance.get('select').setValue('p-manual')
    await guidance.get('input[value="pricing"]').setValue(true)
    expect(guidance.text()).toContain('明确分工')
    await apply()
    expect(configs.a.sessions[0].assist.guidance).toEqual({ specialist_id: 'p-manual', pack_ids: ['pricing'] })
    expect(configs.a.sessions[0].assist.reviewer.id).toBe('review')
  })

  it('requires separate reviewer selection and persists explicit private assistance with follow-up off', async () => {
    statuses.a.state = 'running'
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    await wrapper.get('[data-testid=assist-toggle]').setValue(true)
    expect(button('保存并应用').element.disabled).toBe(true)
    const reviewer = wrapper.get('.ar-assist select')
    reviewer.element.selectedIndex = 1
    await reviewer.trigger('change')
    expect(button('保存并应用').element.disabled).toBe(true)
    reviewer.element.selectedIndex = 2
    await reviewer.trigger('change')
    await apply()
    expect(configs.a.sessions[0].assist).toEqual({
      reviewer: { id: 'review', revision: 2, model_id: 'small' }, use_memory: false, follow_up: false,
      sources: { sessions: [], images: 'off', moments: false, vision: null }
    })
    await choose(['peer', 'group@chatroom'])
    await wrapper.get('[aria-label="调整会话"]').setValue('group@chatroom')
    expect(wrapper.find('[data-testid=assist-toggle]').exists()).toBe(false)
  })

  it('can stop even after starting an incomplete editor and keeps the last saved assisted settings', async () => {
    statuses.a.state = 'running'
    const assist = { reviewer: { id: 'review', revision: 1 }, follow_up: false, use_memory: false,
      sources: { sessions: [], images: 'off', vision: null, moments: false } }
    configs.a.sessions[0].assist = assist
    await mountSettings()
    await wrapper.get('[aria-label="调整会话"]').setValue('peer')
    expect(wrapper.text()).toContain('审查服务已变更')
    await wrapper.get('[data-testid=assist-toggle]').setValue(false)
    await wrapper.get('[data-testid=assist-toggle]').setValue(true)
    await choose([])
    expect(wrapper.find('[data-testid=assist-toggle]').exists()).toBe(false)
    expect(wrapper.text()).toContain('已撤销移出范围')
    await apply()
    expect(statuses.a.state).toBe('off')
    expect(configs.a.sessions[0]).toMatchObject({ enabled: false, assist })
  })

  it('keeps manual draft approval distinct from uncertain submission review and checks the draft digest', async () => {
    items = [{ ...pendingReview('approval'), assisted: true, submission_count: 0, draft_digest: 'd'.repeat(64),
      messages: [{ text: '能签字吗？' }], draft_review: { issues: ['commitment'] }, status: 'awaiting_approval' }]
    await mountSettings()
    expect(wrapper.text()).toContain('交易或承诺')
    expect(wrapper.get('.ar-triggers').text()).toContain('对方：能签字吗？')
    expect(button('已核对发出')).toBeUndefined()
    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValue(true)
    await button('批准并发送').trigger('click')
    await flushPromises()
    expect(writes()).toHaveLength(0)
    await button('批准并发送').trigger('click'); await flushPromises()
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('合成草稿'))
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('（peer）'))
    expect(writes()).toEqual([['/auto-reply/approval', { method: 'POST', retry: 0, body: {
      account: 'a', attempt_id: 'approval', session_id: 'peer', draft_digest: 'd'.repeat(64), decision: 'approve'
    } }]])
    expect(wrapper.text()).toContain('请以实际发送回执为准')
  })

  it('审批依据点击详情与停用失败保留三栏与滚动位置，停用在途禁用批准与驳回按钮', async () => {
    const digest = 'd'.repeat(64)
    const sourceRow = { kind: 'memory', id: '1', label: '饮食偏好', state: 'used', available: true }
    const reportPayload = {
      account: 'a', id: 'approval', draft_digest: digest, detail: null,
      rows: [sourceRow, { kind: 'memory', id: '2', label: '称呼习惯', state: 'unused', available: true }],
    }
    items = [{ ...pendingReview('approval'), assisted: true, submission_count: 0, draft_digest: digest,
      messages: [{ text: '晚上吃什么？' }], draft_review: { issues: ['fact'] }, status: 'awaiting_approval' }]
    const detailDeferred = deferred(), disableFailDeferred = deferred(), disableOkDeferred = deferred()
    let sourceCalls = 0
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => {
      if (path === '/auto-reply/draft-sources') {
        sourceCalls++
        if (sourceCalls === 1) return Promise.resolve(reportPayload)
        if (sourceCalls === 2) return detailDeferred.promise
        if (sourceCalls === 3) return Promise.resolve({ ...reportPayload, detail: { ...sourceRow, text: '不吃香菜' } })
        if (sourceCalls === 4) return disableFailDeferred.promise
        if (sourceCalls === 5) return disableOkDeferred.promise
      }
      return original(path, options)
    })
    vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)
    await mountSettings()

    await button('查看依据').trigger('click')
    await flushPromises()
    const columnsEl = wrapper.get('.source-columns').element
    const firstColumnEl = wrapper.get('.source-columns section').element
    firstColumnEl.scrollTop = 96

    // 点击依据行读取详情期间及失败后，三栏 DOM 与滚动位置均保留，不卸载清空。
    await wrapper.findAll('.source-columns button')[0].trigger('click')
    expect(wrapper.get('.source-columns').element).toBe(columnsEl)
    expect(wrapper.get('.source-columns section').element).toBe(firstColumnEl)
    expect(firstColumnEl.scrollTop).toBe(96)
    expect(wrapper.text()).toContain('正在读取原资料')
    expect(button('批准并发送').element.disabled).toBe(false)
    expect(button('驳回草稿').element.disabled).toBe(false)

    detailDeferred.reject(new Error('原资料读取超时'))
    await flushPromises()
    expect(wrapper.text()).toContain('原资料读取超时')
    expect(wrapper.get('.source-columns').element).toBe(columnsEl)
    expect(firstColumnEl.scrollTop).toBe(96)

    // 再次点击成功展示原资料，三栏仍不重建。
    await wrapper.findAll('.source-columns button')[0].trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('不吃香菜')
    expect(wrapper.get('.source-columns').element).toBe(columnsEl)
    expect(firstColumnEl.scrollTop).toBe(96)

    // 停用记忆在途时禁用「批准并发送 / 驳回草稿」，且保留三栏与滚动位置；停用失败后仍保留三栏。
    await button('停用这条记忆').trigger('click')
    expect(wrapper.get('.source-columns').element).toBe(columnsEl)
    expect(firstColumnEl.scrollTop).toBe(96)
    expect(wrapper.text()).toContain('正在停用这条记忆')
    expect(button('批准并发送').element.disabled).toBe(true)
    expect(button('驳回草稿').element.disabled).toBe(true)
    await button('批准并发送').trigger('click')
    await button('驳回草稿').trigger('click')
    expect(writes().some(([path]) => path === '/auto-reply/approval')).toBe(false)

    disableFailDeferred.reject(new Error('停用响应超时'))
    await flushPromises()
    expect(wrapper.text()).toContain('停用响应超时')
    expect(wrapper.get('.source-columns').element).toBe(columnsEl)
    expect(firstColumnEl.scrollTop).toBe(96)
    expect(button('批准并发送').element.disabled).toBe(true)
    expect(button('驳回草稿').element.disabled).toBe(true)

    // 刷新解除 mutationIssue 后再次停用成功：在途禁用审批按钮，完成后收起并刷新。
    await button('刷新状态').trigger('click')
    await flushPromises()
    expect(button('批准并发送').element.disabled).toBe(false)
    expect(button('驳回草稿').element.disabled).toBe(false)
    await button('停用这条记忆').trigger('click')
    expect(button('批准并发送').element.disabled).toBe(true)
    expect(button('驳回草稿').element.disabled).toBe(true)
    disableOkDeferred.resolve({ account: 'a', id: 'approval', draft_digest: digest, disabled: '1' })
    await flushPromises()
    expect(wrapper.text()).toContain('记忆已停用，原稿已取消')
  })

  it('核销单条待核对回执后不重复渲染空态，点击查看其他记录重置粘滞筛选', async () => {
    items = [
      pendingReview('rev-1'),
      { ...pendingReview('other-1'), session_id: 'group@chatroom', target_name: '其他群记录', status: 'completed', submission_count: 0 },
    ]
    const original = request.getMockImplementation()
    request.mockImplementation(async (path, options = {}) => {
      const url = new URL(path, 'http://test')
      if (url.pathname === '/auto-reply/history') {
        const sid = url.searchParams.get('session_id')
        const st = url.searchParams.get('status')
        const rid = url.searchParams.get('review_id')
        const filtered = items.filter(row => (!sid || row.session_id === sid)
          && (!st || row.status === st)
          && (!rid || row.id === rid))
        return { items: structuredClone(filtered), total: filtered.length, page: 1, page_size: 5 }
      }
      if (url.pathname === '/auto-reply/review') {
        items[0] = { ...items[0], status: 'completed', review: { conclusion: options.body.conclusion } }
        return status('a')
      }
      return original(path, options)
    })
    await mountSettings()
    await wrapper.setProps({
      notification: { account: 'a', inbox: true, reply_stage: 'needs_review', reply_id: 'rev-1', session_id: 'peer' },
    })
    await flushPromises()
    expect(wrapper.get('[aria-label="记录会话筛选"]').element.value).toBe('peer')
    expect(wrapper.get('[aria-label="记录状态筛选"]').element.value).toBe('needs_review')
    expect(wrapper.text()).toContain('只显示本次选中的记录')
    expect(wrapper.findAll('.ar-records > li')).toHaveLength(1)

    await button('已核对发出').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('该回执已核对或已失效。')
    expect(wrapper.text()).not.toContain('当前筛选下暂无回复记录。')

    await button('查看其他记录').trigger('click')
    await flushPromises()
    expect(wrapper.get('[aria-label="记录会话筛选"]').element.value).toBe('')
    expect(wrapper.get('[aria-label="记录状态筛选"]').element.value).toBe('')
    const lastHistoryUrl = new URL(request.mock.calls.filter(([p]) => p.startsWith('/auto-reply/history?')).at(-1)[0], 'http://test')
    expect(lastHistoryUrl.searchParams.get('review_id')).toBeNull()
    expect(lastHistoryUrl.searchParams.get('session_id')).toBeNull()
    expect(lastHistoryUrl.searchParams.get('status')).toBeNull()
    expect(wrapper.findAll('.ar-records > li')).toHaveLength(2)
    expect(wrapper.text()).toContain('其他群记录')
  })

  it('posts a single feedback tag only for a completed assisted attempt', async () => {
    items = [{ ...pendingReview('reply'), status: 'completed', assisted: true, feedback: ['不像我'] }]
    await mountSettings()
    expect(button('不像我').element.disabled).toBe(true)
    await button('太正式').trigger('click'); await flushPromises()
    expect(writes()[0]).toEqual(['/auto-reply/feedback', { method: 'POST', retry: 0, body: {
      account: 'a', attempt_id: 'reply', session_id: 'peer', tag: '太正式'
    } }])
  })

  it('撤销只改当前回复，写入失败时保留标签', async () => {
    items = ['one', 'two'].map(id => ({ ...pendingReview(id), status: 'completed', assisted: true, feedback: ['太正式'] }))
    await mountSettings()
    const undo = () => wrapper.find('[aria-label="撤销「核对 one」这条回复的「太正式」反馈"]')
    const pending = deferred()
    request.mockReturnValueOnce(pending.promise)
    await undo().trigger('click')
    expect(undo().element.disabled).toBe(true)
    expect(writes()[0][1].body).toEqual({ account: 'a', attempt_id: 'one', session_id: 'peer', tag: '太正式', undo: true })
    items[0].feedback = []
    pending.resolve({ ...status('a'), receipt: { id: 'one', account: 'a', feedback: [] } })
    await flushPromises()
    expect(undo().exists()).toBe(false)
    request.mockRejectedValueOnce(new Error('写入失败'))
    await button('撤销').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('写入失败')
    expect(button('撤销').attributes('aria-label')).toContain('核对 two')
  })

  it('范围是多选下拉，不展开全部会话卡片，也不再显示总开关', async () => {
    for (let i = 0; i < 47; i++) configs.a.sessions.push({ session_id: `group${i}@chatroom`, target_name: `群${i}`, enabled: true, group_trigger: 'mentions' })
    await mountSettings()
    expect(wrapper.find('[aria-label="自动回复范围"]').attributes('multiple')).toBeDefined()
    expect(wrapper.findAll('.ar-session')).toHaveLength(0)
    expect(wrapper.find('[aria-label="自动回复总开关"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('总开关')
    expect(wrapper.find('[aria-label="自动回复范围"]').attributes('summary')).toBe('已选 47 个群聊、1 个私聊')
  })

  it('多选群聊和个人只编辑范围，保存保留已有定位名称和触发方式', async () => {
    configs.a.sessions.push({ session_id: 'group@chatroom', target_name: '人工确认的完整群名', enabled: false, group_trigger: 'all' })
    chats.push({ username: 'new@chatroom', name: '另一个群' }, { username: 'newpeer', name: '另一位好友' })
    statuses.a = { ...status('a'), state: 'running' }
    await mountSettings()
    await choose(['peer', 'group@chatroom', 'new@chatroom', 'newpeer'])
    expect(request.mock.calls.some(([, options]) => options?.method)).toBe(false)
    await apply()
    expect(configs.a.sessions).toEqual([
      { session_id: 'peer', target_name: '测试好友', enabled: true, group_trigger: 'mentions' },
      { session_id: 'group@chatroom', target_name: '人工确认的完整群名', enabled: true, group_trigger: 'all' },
      { session_id: 'new@chatroom', target_name: '另一个群', enabled: true, group_trigger: 'mentions' },
      { session_id: 'newpeer', target_name: '另一位好友', enabled: true, group_trigger: 'mentions' },
    ])
    expect(request.mock.calls.some(([path]) => ['/auto-reply/start', '/auto-reply/stop'].includes(path))).toBe(false)
  })

  it('停用时选择并确认窗口后，保存配置再启动一次，不发送只读元数据', async () => {
    configs.a.cursors = { peer: 'private' }
    await mountSettings()
    await choose(['peer', 'group@chatroom'])
    await wrapper.find('textarea').setValue('简短回复')
    expect(button('保存并应用').attributes('disabled')).toBeDefined()
    await confirmWindow()
    await apply()
    const mutations = writes()
    expect(mutations.map(([path]) => path)).toEqual(['/auto-reply/config', '/auto-reply/start'])
    expect(mutations[0][1].body.cursors).toBeUndefined()
    expect(mutations[0][1].body.system_prompt).toBe('简短回复')
    expect(mutations[1][1]).toEqual({ method: 'POST', body: { account: 'a', binding: windows[1], confirmed: true }, retry: 0 })
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('运行中')
  })

  it('已保存的范围重启后不会自行启动，确认后无需修改配置即可应用', async () => {
    await mountSettings()
    expect(request.mock.calls.some(([, options]) => options?.method)).toBe(false)
    await confirmWindow(); await apply()
    expect(request.mock.calls.filter(([, options]) => options?.method).map(([path]) => path)).toEqual(['/auto-reply/start'])
  })

  it('转介绍单独选择联系人，取消不写入，应用先复核本人确认、权限和好友关系', async () => {
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => path === '/referrals/reception' ? options.body : original(path, options))
    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValue(true)
    statuses.a.state = 'running'
    await mountSettings()
    await wrapper.setProps({ notification: { account: 'a', reply_stage: 'reception', session_id: 'new_peer', reply_id: 'ref', revision: 4 } })
    await button('选择此联系人').trigger('click')
    await apply()
    expect(writes()).toEqual([])
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('peer、new_peer'))
    await apply()
    expect(writes().map(([path]) => path)).toEqual(['/referrals/reception', '/auto-reply/config'])
    expect(writes()[0][1].body).toEqual({ account: 'a', id: 'ref', revision: 4, username: 'new_peer', confirmed: true })
    expect(request.mock.calls.some(([path]) => path === '/permissions')).toBe(true)
    expect(configs.a.sessions.map(s => s.session_id)).toEqual(['peer', 'new_peer'])
    await wrapper.setProps({ account: 'b' })
    await flushPromises()
    expect(wrapper.text()).not.toContain('new_peer')
  })

  it.each(['starting', 'running', 'paused', 'needs_review'])('清空并应用在 %s 状态下只停止当前账号，保留原群参数', async state => {
    configs.a.sessions.push({ session_id: 'group@chatroom', target_name: '完整群名', enabled: true, group_trigger: 'all' })
    statuses.a = { ...status('a'), state, active_account: 'a' }
    await mountSettings(); await choose([])
    expect(request.mock.calls.some(([, options]) => options?.method)).toBe(false)
    await apply()
    expect(configs.a.sessions.every(session => !session.enabled)).toBe(true)
    expect(configs.a.sessions[1].group_trigger).toBe('all')
    expect(request.mock.calls.filter(([path]) => path === '/auto-reply/stop')).toEqual([
      ['/auto-reply/stop', { method: 'POST', body: { account: 'a' }, retry: 0 }],
    ])
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/start')).toBe(false)
  })

  it('其他账号运行时清空本账号范围不会停止其他账号', async () => {
    statuses.a = { ...status('a'), active_account: 'b' }
    await mountSettings(); await choose([]); await apply()
    expect(configs.a.sessions[0].enabled).toBe(false)
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/stop')).toBe(false)
  })

  it('清空范围时先停止再保存，保存失败明确展示已停止，不重试，且空展示名不再触发旧 UIA 阻塞校验', async () => {
    statuses.a = { ...status('a'), state: 'running', active_account: 'a' }
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => options?.method === 'PUT' ? Promise.reject(new Error('保存配置失败')) : original(path, options))
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    await wrapper.find('[aria-label="peer展示名称"]').setValue('')
    expect(wrapper.text()).not.toContain('完整定位名称')
    await choose([])
    expect(button('保存并应用').attributes('disabled')).toBeUndefined()
    await apply()
    expect(request.mock.calls.filter(([, options]) => options?.method).map(([path]) => path)).toEqual(['/auto-reply/stop', '/auto-reply/config'])
    expect(wrapper.find('[role="alert"]').text()).toContain('回复已停止')
    expect(wrapper.find('[role="alert"]').text()).toContain('保存配置失败')
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('未运行')
  })

  it('停止失败不继续提交配置，也不把清空显示为已生效', async () => {
    statuses.a = { ...status('a'), state: 'running', active_account: 'a' }
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => path === '/auto-reply/stop' ? Promise.reject(new Error('停止失败')) : original(path, options))
    await mountSettings(); await choose([]); await apply()
    expect(request.mock.calls.some(([, options]) => options?.method === 'PUT')).toBe(false)
    expect(wrapper.find('[role="alert"]').text()).toContain('停止失败')
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('运行中')
    expect(wrapper.find('[aria-label="自动回复范围"]').attributes('summary')).toBe('已选 0 个群聊、1 个私聊')
  })

  it('暂停恢复仍须窗口和账号确认，应用不会自行解除逐会话暂停', async () => {
    statuses.a = { ...status('a'), state: 'paused', sessions: [{ session_id: 'peer', status: 'running' }] }
    await mountSettings()
    expect(button('保存并应用').attributes('disabled')).toBeDefined()
    await confirmWindow(); await apply()
    expect(request.mock.calls.filter(([path]) => path === '/auto-reply/start')).toHaveLength(1)
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/resume')).toBe(false)
  })

  it('以后新增的群和个人不会自动加入，重新加载后需再次选择', async () => {
    statuses.a = { ...status('a'), state: 'running' }
    await mountSettings(); await choose(['peer', 'group@chatroom']); await apply()
    chats.push({ username: 'later@chatroom', name: '后来加入的群' })
    await button('重新加载').trigger('click'); await flushPromises()
    expect(wrapper.find('[aria-label="自动回复范围"]').attributes('summary')).toBe('已选 1 个群聊、1 个私聊')
    expect(configs.a.sessions.some(session => session.session_id === 'later@chatroom')).toBe(false)
    await choose(['peer', 'group@chatroom', 'later@chatroom']); await apply()
    expect(configs.a.sessions.at(-1)).toEqual({ session_id: 'later@chatroom', target_name: '后来加入的群', enabled: true, group_trigger: 'mentions' })
  })

  it('单独调整只呈现选定的一项，取消但未保存仍显示当前运行状态', async () => {
    configs.a.sessions.push({ session_id: 'group@chatroom', target_name: '完整群名', enabled: true, group_trigger: 'all' })
    statuses.a = { ...status('a'), state: 'running', sessions: [{ session_id: 'group@chatroom', status: 'running' }] }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('group@chatroom')
    expect(wrapper.findAll('.ar-session')).toHaveLength(1)
    expect(wrapper.find('[aria-label="group@chatroom展示名称"]').element.value).toBe('完整群名')
    await choose(['peer'])
    expect(wrapper.find('.ar-session .ar-state').text()).toBe('运行中·待保存取消')
    expect(configs.a.sessions[1].enabled).toBe(true)
  })

  it('配置已写入但建立基线失败时重新读取真实配置和状态，不报应用成功', async () => {
    statuses.a = { ...status('a'), state: 'running' }
    const original = request.getMockImplementation()
    request.mockImplementation(async (path, options) => {
      const result = await original(path, options)
      if (options?.method === 'PUT') { statuses.a = { ...status('a'), state: 'paused' }; throw new Error('来源读取失败') }
      return result
    })
    await mountSettings(); await choose(['peer', 'group@chatroom']); await apply()
    expect(wrapper.find('[role="alert"]').text()).toContain('来源读取失败')
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('暂停')
    expect(wrapper.find('[aria-label="自动回复范围"]').attributes('summary')).toBe('已选 1 个群聊、1 个私聊')
    expect(wrapper.text()).not.toContain('设置已应用')
    expect(request.mock.calls.filter(([, options]) => options?.method === 'PUT')).toHaveLength(1)
  })

  it('保存期间切换账号后，旧回调不能启动旧账号或覆盖新账号', async () => {
    await mountSettings(); await confirmWindow()
    let finish
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => options?.method === 'PUT' ? new Promise(resolve => { finish = resolve }) : original(path, options))
    await wrapper.find('textarea').setValue('账号 a 的指令')
    await button('保存并应用').trigger('click'); await flushPromises()
    expect(finish).toBeTypeOf('function')
    await wrapper.setProps({ account: 'b' }); await flushPromises()
    finish({ ...configs.a, system_prompt: '账号 a 的指令', version: 1 }); await flushPromises()
    expect(wrapper.find('textarea').element.value).toBe('')
    expect(wrapper.text()).not.toContain('设置已应用')
    expect(wrapper.find('[data-testid="auto-reply-account"]').text()).toContain('b')
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/start')).toBe(false)
  })

  it('只显示已确认的分段数量，不把中断当成整批受理，人工核对结论优先于旧回执', async () => {
    const base = { account: 'a', session_id: 'peer', target_name: '测试好友', status: 'completed',
      messages: [], submission_count: 1, submission_phase: 'server_accepted', created_at: 100 }
    items = [
      { ...base, id: 'partial', interrupted: true, segments: [{ confirmation: 'server_accepted' }],
        evidence: { status: 'server_accepted', sent_count: 1, total_segments: 3, interrupted: true } },
      { ...base, id: 'reviewed', status: 'cancelled', review: { conclusion: 'not_sent' } },
      { ...base, id: 'conflict', evidence: { status: 'outcome_unknown' } }
    ]
    await mountSettings()
    expect(wrapper.findAll('.ar-record-heading > span').map(node => node.text())).toEqual([
      '已中断，已确认 1/3 段', '人工核对未发出', '回执不一致，请核对'
    ])
  })

  it('待核实记录区分原生回执语义，人工确认未发出不会重发或自动恢复，并支持分页且无旧 UIA 文案残留', async () => {
    items = [{ id: 'attempt-1', account: 'a', session_id: 'peer', target_name: '测试好友', status: 'needs_review',
      draft: '只允许一次', messages: [{ content: '触发内容' }], submission_count: 1, submission_phase: 'intent_persisted', evidence: null,
      segments: [{ confirmation: 'server_accepted', server_message_id: 'private-server-id' },
        { confirmation: 'local_outgoing_observed', local_id: 'private-local-id' }, { confirmation: 'local_queued' }],
      error: { code: 'WECHAT_NATIVE_SEND_UNKNOWN', detail: '原生提交后结果未明' }, created_at: 100 },
    { id: 'attempt-2', account: 'a', session_id: 'peer', target_name: '测试好友', status: 'completed',
      messages: [], submission_count: 1, submission_phase: 'server_accepted', evidence: { status: 'server_accepted' }, created_at: 99 },
    { id: 'attempt-3', account: 'a', session_id: 'peer', target_name: '测试好友', status: 'completed',
      messages: [], submission_count: 1, submission_phase: 'local_outgoing_observed', evidence: { status: 'local_outgoing_observed' }, created_at: 98 },
    { id: 'attempt-4', account: 'a', session_id: 'peer', target_name: '测试好友', status: 'pending',
      messages: [], submission_count: 0, evidence: null, created_at: 97 }]
    await mountSettings()
    expect(wrapper.text()).toContain('结果待核实（needs_review）')
    expect(wrapper.text()).toContain('服务端已受理')
    expect(wrapper.text()).toContain('本地已观测发出')
    expect(wrapper.text()).toContain('原生提交后结果未明')
    expect(wrapper.text()).not.toContain('发送成功')
    expect(wrapper.text()).not.toContain('客户端已显示')
    expect(wrapper.text()).not.toContain('client_displayed')
    expect(wrapper.text()).not.toContain('微信完整定位名称')
    expect(wrapper.text()).not.toContain('发送时会切换到所选微信窗口')
    const [partial, , , unsubmitted] = wrapper.findAll('.ar-records > li')
    expect(partial.get('[data-testid="auto-reply-batch-evidence"]').text()).toBe('无批次级回执，见下方分段回执。')
    expect(partial.get('[data-testid="auto-reply-segment-evidence"]').findAll('div').map(node => node.text())).toEqual([
      '第 1 段：服务端已受理', '第 2 段：本地已观测发出', '第 3 段：本地已入队',
    ])
    expect(partial.text()).toContain('分段回执不能证明整批已发出')
    expect(partial.html()).not.toMatch(/private-server-id|private-local-id/)
    expect(unsubmitted.text()).toContain('尚无明确回执证据')
    const phases = wrapper.findAll('.ar-records details').map(details => details.findAll('dd')[1].text())
    expect(phases).toEqual([
      '提交意图已保存 · 1 次提交',
      '服务端已受理 · 1 次提交',
      '本地已观测发出 · 1 次提交',
      '未记录提交阶段 · 0 次提交',
    ])
    await button('已核对未发出').trigger('click')
    await flushPromises()
    expect(request.mock.calls.find(([path]) => path === '/auto-reply/review')[1].body).toEqual({ account: 'a', attempt_id: 'attempt-1', conclusion: 'not_sent' })
    expect(request.mock.calls.some(([path]) => ['/auto-reply/start', '/auto-reply/resume'].includes(path))).toBe(false)
    await button('下一页').trigger('click')
    await flushPromises()
    expect(request.mock.calls.some(([path]) => path.includes('/history?') && path.includes('page=2'))).toBe(true)
  })

  it('读取历史中或失败时只保留旧证据，不接受旧记录的核对操作', async () => {
    items = [pendingReview()]
    await mountSettings()
    const original = request.getMockImplementation(), delayed = deferred()
    request.mockImplementation((path, options) => path.startsWith('/auto-reply/history?') ? delayed.promise : original(path, options))
    await button('刷新状态').trigger('click'); await flushPromises()
    const clickReview = () => button('已核对发出').element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(button('已核对发出').element.disabled).toBe(true)
    clickReview()
    delayed.reject(new Error('无法读取当前历史'))
    await flushPromises()
    expect(wrapper.text()).toContain('合成草稿')
    expect(wrapper.get('[role="alert"]').text()).toContain('无法读取当前历史')
    expect(button('已核对发出').element.disabled).toBe(true)
    clickReview()
    expect(writes()).toEqual([])
    request.mockImplementation(original)
    await button('刷新状态').trigger('click'); await flushPromises()
    expect(button('已核对发出').element.disabled).toBe(false)
    expect(writes()).toEqual([])
  })

  it.each([['missing', undefined], ['wrong account', { ...status('b'), state: 'running' }]])('rejects a %s review receipt without refreshing it away or writing again', async (_label, receipt) => {
    items = [pendingReview()]
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      await mountSettings()
      request.mockImplementationOnce(async () => receipt)
      const before = request.mock.calls.length
      await button('已核对未发出').trigger('click'); await flushPromises()
      expect(wrapper.get('[role="alert"]').text()).toContain('无法确认操作结果')
      expect(wrapper.get('[role="alert"]').text()).toContain('状态响应与当前账号不符或格式无效')
      expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('未运行')
      expect(button('已核对未发出').element.disabled).toBe(true)
      await vi.advanceTimersByTimeAsync(10000); await flushPromises()
      expect(request.mock.calls.slice(before)).toEqual([['/auto-reply/review', {
        method: 'POST', retry: 0, body: { account: 'a', attempt_id: 'fixture-review', conclusion: 'not_sent' },
      }]])
    } finally { vi.useRealTimers() }
  })

  it('写入后丢失响应只手动读回，直到状态和记录都核实才解锁其余核对', async () => {
    items = [pendingReview('first'), pendingReview('second')]
    const stateRead = deferred(), original = request.getMockImplementation()
    await mountSettings()
    request.mockImplementation(async (path, options) => {
      if (path === '/auto-reply/review') {
        items[0] = { ...items[0], status: 'completed', review: { conclusion: 'sent' } }
        statuses.a = { ...status('a'), state: 'paused' }
        throw new Error('连接在取得回执前断开')
      }
      if (path.startsWith('/auto-reply/status?')) return stateRead.promise
      return original(path, options)
    })
    await button('已核对发出').trigger('click'); await flushPromises()
    expect(button('已核对发出').element.disabled).toBe(true)
    expect(button('一键删除').element.disabled).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('不会自动重试')
    await button('刷新状态').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('人工核对已发出')
    expect(button('已核对发出').element.disabled).toBe(true)
    stateRead.resolve(statuses.a); await flushPromises()
    expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('暂停')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(button('已核对发出').element.disabled).toBe(false)
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/review'])
  })

  it.each([false, true])('核对回执到达后拒绝此前迟到的状态读取（读取失败=%s）', async fail => {
    items = [pendingReview()]
    await mountSettings()
    const delayed = deferred(), original = request.getMockImplementation()
    request.mockImplementation((path, options) => {
      if (path.startsWith('/auto-reply/status?')) return delayed.promise
      if (path === '/auto-reply/review') return { ...status('a'), state: 'paused' }
      return original(path, options)
    })
    await button('刷新状态').trigger('click'); await flushPromises()
    await button('无法确定').trigger('click'); await flushPromises()
    expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('暂停')
    if (fail) delayed.reject(new Error('已经作废的状态错误'))
    else delayed.resolve({ ...status('a'), state: 'running' })
    await flushPromises()
    expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('暂停')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/review'])
  })

  it('切换账号后旧核对回执不污染新账号，也不追加旧账号读取', async () => {
    items = [pendingReview('old')]
    await mountSettings()
    const delayed = deferred()
    request.mockImplementationOnce(() => delayed.promise)
    await button('已核对发出').trigger('click'); await flushPromises()
    items = [pendingReview('current', 'b')]
    await wrapper.setProps({ account: 'b' }); await flushPromises()
    const calls = request.mock.calls.length
    delayed.resolve({ ...status('a'), state: 'paused' }); await flushPromises()
    expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('未运行')
    expect(wrapper.text()).toContain('核对 current')
    expect(wrapper.text()).not.toContain('核对 old')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(request.mock.calls).toHaveLength(calls)
  })

  it('展示原生账号绑定状态且允许空展示名称使用会话 ID 兜底保存', async () => {
    const richWindows = [
      { pid: 12, process_created_at: 100, hwnd: 34, native_account_id: 'wxid_demo', wechat_version: '4.1.15.13' }
    ]
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => {
      const url = new URL(path, 'http://test')
      if (url.pathname === '/auto-reply/windows') return Promise.resolve({ windows: richWindows })
      return original(path, options)
    })
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    await wrapper.find('[aria-label="peer展示名称"]').setValue('')
    await button('检测原生绑定').trigger('click'); await flushPromises()
    await wrapper.find('[aria-label="微信原生进程绑定"]').setValue('34')
    expect(wrapper.find('[data-testid="auto-reply-binding-status"]').text()).toContain('wxid_demo')
    expect(wrapper.find('[data-testid="auto-reply-binding-status"]').text()).toContain('4.1.15.13')
    await wrapper.find('[data-testid="confirm-start"]').setValue(true)
    expect(button('保存并应用').attributes('disabled')).toBeUndefined()
  })

  it('会话恢复必须重新确认，且只恢复选中的会话', async () => {
    statuses.a = { ...status('a'), state: 'running', sessions: [{ session_id: 'peer', status: 'paused', error: { code: 'DRAFT', detail: '已有草稿' } }] }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    expect(button('恢复会话').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="confirm-resume-peer"]').setValue(true)
    await button('恢复会话').trigger('click')
    await flushPromises()
    expect(request.mock.calls.find(([path]) => path === '/auto-reply/resume')[1].body).toEqual({ account: 'a', session_id: 'peer', confirmed: true })
  })

  it('停用时也能解除已核对会话的暂停，但不会自动开启', async () => {
    statuses.a = { ...status('a'), sessions: [{ session_id: 'peer', status: 'paused', error: { code: 'DRAFT', detail: '已有草稿' } }] }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    await wrapper.find('[data-testid="confirm-resume-peer"]').setValue(true)
    expect(button('恢复会话').attributes('disabled')).toBeUndefined()
    await button('恢复会话').trigger('click'); await flushPromises()
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/resume')).toBe(true)
    expect(request.mock.calls.some(([path]) => path === '/auto-reply/start')).toBe(false)
  })

  it('恢复回执未知时撤销客户端确认，读取成功也不自动恢复', async () => {
    statuses.a = { ...status('a'), sessions: [{ session_id: 'peer', status: 'paused', error: null }] }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    await wrapper.find('[data-testid="confirm-resume-peer"]').setValue(true)
    request.mockRejectedValueOnce(new Error('恢复响应未收到'))
    await button('恢复会话').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('恢复响应未收到')
    expect(wrapper.get('[data-testid="confirm-resume-peer"]').element.checked).toBe(false)
    expect(wrapper.get('[data-testid="confirm-resume-peer"]').element.disabled).toBe(true)
    expect(button('恢复会话').element.disabled).toBe(true)
    await button('刷新状态').trigger('click'); await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(button('恢复会话').element.disabled).toBe(true)
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/resume'])
  })

  it('核对结果不明时仍可明确停止当前账号，不启动或恢复回复', async () => {
    items = [pendingReview()]
    statuses.a = { ...status('a'), state: 'running', active_account: 'a' }
    await mountSettings()
    request.mockRejectedValueOnce(new Error('未收到核对响应'))
    await button('已核对发出').trigger('click'); await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('未收到核对响应')
    await choose([]); await apply()
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/review', '/auto-reply/stop', '/auto-reply/config'])
    expect(wrapper.get('[data-testid="auto-reply-state"]').text()).toContain('未运行')
  })

  it('读取失败明确报错，不能显示为默认关闭或空名单', async () => {
    request.mockRejectedValue(new Error('配置读取失败'))
    await mountSettings()
    expect(wrapper.find('[role="alert"]').text()).toContain('配置读取失败')
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('未加载')
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  it.each(['config', 'history'])('shows the verified state without waiting for %s', async slow => {
    let release
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => path.startsWith(`/auto-reply/${slow}?`)
      ? new Promise(resolve => { release = () => resolve(original(path, options)) })
      : original(path, options))
    await mountSettings()
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('未运行')
    expect(wrapper.find('textarea').exists()).toBe(slow === 'history')
    expect(request.mock.calls.some(([path]) => path.startsWith('/auto-reply/history?'))).toBe(true)
    if (slow === 'history') expect(wrapper.text()).toContain('正在读取记录')
    release(); await flushPromises()
    expect(wrapper.find('textarea').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('正在读取记录')
  })

  it('keeps polling status after a history read fails and retries history only on request', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      const original = request.getMockImplementation()
      request.mockImplementation((path, options) => path.startsWith('/auto-reply/history?')
        ? Promise.reject(new Error('history unavailable')) : original(path, options))
      await mountSettings()
      statuses.a.state = 'running'
      await vi.advanceTimersByTimeAsync(5000); await flushPromises()
      expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('运行中')
      expect(wrapper.find('[role="alert"]').text()).toContain('history unavailable')
      expect(request.mock.calls.filter(([path]) => path.startsWith('/auto-reply/history?'))).toHaveLength(1)
      request.mockImplementation(original)
      await button('刷新状态').trigger('click'); await flushPromises()
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    } finally { vi.useRealTimers() }
  })

  it('旧账号记录查询迟到不污染新账号，记录加载状态同时重置', async () => {
    await mountSettings()
    let finish
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => path.includes('/history?account=a&page=2') ? new Promise(resolve => { finish = resolve }) : original(path, options))
    await button('下一页').trigger('click')
    await wrapper.setProps({ account: 'b' }); await flushPromises()
    expect(button('下一页').attributes('disabled')).toBeUndefined()
    finish({ items: [{ id: 'old', account: 'a', target_name: '旧账号私密内容', status: 'pending' }], total: 21, page: 2, page_size: 20 })
    await flushPromises()
    expect(wrapper.text()).not.toContain('旧账号私密内容')
  })

  it('后端返回其他账号历史时明确报错，不展示跨账号记录', async () => {
    items = [{ id: 'wrong', account: 'b', target_name: '其他账号记录', status: 'pending' }]
    await mountSettings()
    expect(wrapper.find('[role="alert"]').text()).toContain('账号')
    expect(wrapper.text()).not.toContain('其他账号记录')
  })

  it('消息未接上卡片展示暂停原因，支持显式放弃旧断点并引导完成原生绑定后再开启', async () => {
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化，无法沿用旧消息起点' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:8843769877766813341'] },
      }],
    }
    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValue(true)
    await mountSettings()

    // 仅存在暂停会话（无待核实记录）时准确提示暂停状态，且在卡片内展示具体暂停原因。
    expect(wrapper.text()).toContain('有 1 个会话已暂停')
    expect(wrapper.text()).not.toContain('结果待核实（needs_review），请在')
    expect(wrapper.text()).toContain('AUTO_REPLY_SOURCE_GAP：会话来源已变化，无法沿用旧消息起点')
    expect(wrapper.text()).toContain('最新位置未知')
    expect(wrapper.text()).toContain('当前所选会话均处于暂停状态')
    expect(button('保存并应用').element.disabled).toBe(true)

    // 取消二次确认不发写请求；确认后携带 reset_baseline: true 解除断点暂停。
    await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
    await flushPromises()
    expect(writes()).toEqual([])

    await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
    await flushPromises()
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('放弃上次确认断点'))
    expect(writes()).toEqual([['/auto-reply/resume', {
      method: 'POST',
      retry: 0,
      body: { account: 'a', session_id: 'peer', confirmed: true, reset_baseline: true },
    }]])

    // 恢复成功后不自动开启，明确提示下一步绑定原生进程并应用；绑定后可正常启动。
    expect(wrapper.text()).toContain('会话暂停已解除；当前自动回复仍未运行')
    expect(wrapper.text()).toContain('请检测并选择微信原生进程绑定。')
    await confirmWindow()
    await apply()
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/resume', '/auto-reply/start'])
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('运行中')
  })

  it('待核实会话或已移出范围的暂停会话禁用断点恢复按钮，重新选入范围时仅保存配置不误触发启动', async () => {
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'needs_review',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] },
      }],
    }
    await mountSettings()
    expect(wrapper.text()).toContain('消息未接上 · 此会话待核实')
    expect(wrapper.text()).toContain('当前所选会话存在结果待核实（needs_review）记录')
    expect(button('重新核对并恢复会话').element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(true)
    await button('重新核对并恢复会话').trigger('click')
    await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
    await flushPromises()
    expect(writes()).toEqual([])
    wrapper.unmount()

    // 已移出范围的暂停会话不可直接恢复；重新选入范围后点击「保存并应用」只保存配置而不尝试启动。
    configs.a.sessions[0].enabled = false
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] },
      }],
    }
    await mountSettings()
    expect(wrapper.text()).toContain('当前会话不在已保存的回复范围内')
    expect(button('重新核对并恢复会话').element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(true)

    await choose(['peer'])
    expect(button('保存并应用').element.disabled).toBe(false)
    await apply()
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/config'])
    expect(configs.a.sessions[0].enabled).toBe(true)
    expect(wrapper.text()).toContain('配置已保存；当前所选会话仍处于暂停或待核实状态')
    expect(button('重新核对并恢复会话').element.disabled).toBe(false)
    expect(wrapper.get('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(false)
  })

  it('未运行时准确标记已暂停会话，多会话含正常会话时允许绑定并启动，且不误报有 0 个待核实会话', async () => {
    configs.a.sessions.push({ session_id: 'group@chatroom', target_name: '测试群', enabled: true, group_trigger: 'mentions' })
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [
        { session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' }, catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] } },
        { session_id: 'group@chatroom', status: 'off', error: null },
      ],
    }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    expect(wrapper.get('.ar-session-top .ar-state').text()).toBe('暂停')
    expect(wrapper.text()).toContain('有 1 个会话已暂停，请在下方回复记录或“单独调整会话”中处理。')
    expect(wrapper.text()).not.toContain('处理后再开启自动回复')
    expect(wrapper.text()).toContain('请检测并选择微信原生进程绑定。')

    // 另一正常会话仍可直接完成原生绑定并启动，同时不绕过暂停会话。
    await confirmWindow()
    await apply()
    expect(writes().map(([path]) => path)).toEqual(['/auto-reply/start'])
    expect(wrapper.find('[data-testid="auto-reply-state"]').text()).toContain('运行中')
    wrapper.unmount()

    // 停用但仍保留暂停记录的会话显示「未参与·暂停」，且 needs_review 总状态无子项时不显示「有 0 个」。
    configs.a.sessions[0].enabled = false
    statuses.a = { ...status('a'), state: 'needs_review', sessions: [{ session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '断档' } }] }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    expect(wrapper.get('.ar-session-top .ar-state').text()).toBe('未参与·暂停')
    statuses.a = { ...status('a'), state: 'needs_review', sessions: [] }
    await button('刷新状态').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('存在结果待核实（needs_review）状态')
    expect(wrapper.text()).not.toContain('有 0 个')
  })

  it('确认弹窗等待期间若会话转为待核实或失去断点状态，或取消勾选确认，则中止发送 reset_baseline 请求', async () => {
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] },
      }],
    }
    let gate = deferred()
    vi.spyOn(appDialog, 'confirm').mockImplementation(() => gate.promise)
    await mountSettings()

    // 场景 1：卡片「放弃旧断点」弹窗等待期间，刷新返回该会话已转为非连续性暂停（catchup=null）。
    await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
    statuses.a.sessions[0] = { session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_REVIEW_RESUME_REQUIRED', detail: '旧批次已核对' }, catchup: null }
    await button('刷新状态').trigger('click'); await flushPromises()
    gate.resolve(true); await flushPromises()
    expect(writes()).toEqual([])

    // 场景 2：卡片弹窗等待期间，会话被刷新为 needs_review。
    statuses.a.sessions[0] = { session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' }, catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] } }
    await button('刷新状态').trigger('click'); await flushPromises()
    gate = deferred()
    await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
    statuses.a.sessions[0] = { session_id: 'peer', status: 'needs_review', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' }, catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] } }
    await button('刷新状态').trigger('click'); await flushPromises()
    gate.resolve(true); await flushPromises()
    expect(writes()).toEqual([])

    // 场景 3：单独调整会话中等待弹窗期间取消勾选确认，同样禁止发出 reset_baseline 请求。
    statuses.a.sessions[0] = { session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' }, catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] } }
    await button('刷新状态').trigger('click'); await flushPromises()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    await wrapper.get('[data-testid="confirm-resume-peer"]').setValue(true)
    gate = deferred()
    await wrapper.get('[data-testid="session-reset-baseline"]').trigger('click')
    await wrapper.get('[data-testid="confirm-resume-peer"]').setValue(false)
    gate.resolve(true); await flushPromises()
    expect(writes()).toEqual([])
  })

  it('模型暂停时不展示必败的恢复会话按钮而是引导前往模型服务，真实 AppDialogHost 确认流正常取消与提交', async () => {
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{ session_id: 'peer', status: 'paused', error: { code: 'paused', detail: '请在 AI 服务中确认恢复新任务。' }, catchup: null }],
    }
    await mountSettings()
    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    expect(button('恢复会话')).toBeUndefined()
    await button('前往模型服务').trigger('click')
    expect(wrapper.emitted('configure')).toHaveLength(1)
    wrapper.unmount()

    // 挂载真实 AppDialogHost（不 mock appDialog.confirm）验证放弃旧断点的危险确认弹窗完整交互。
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] },
      }],
    }
    const host = mount(AppDialogHost, { attachTo: document.body })
    try {
      await mountSettings()
      await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
      await flushPromises()
      const dialog = document.body.querySelector('[data-testid="app-dialog-host"]')
      expect(dialog).not.toBeNull()
      expect(dialog.textContent).toContain('放弃上次确认断点')
      expect(dialog.querySelector('[data-testid="app-dialog-confirm-btn"]').className).toContain('bg-[#d92d20]')
      dialog.querySelector('[data-testid="app-dialog-cancel-btn"]').click()
      await flushPromises()
      expect(writes()).toEqual([])

      await wrapper.get('[data-testid="catchup-reset-baseline"]').trigger('click')
      await flushPromises()
      document.body.querySelector('[data-testid="app-dialog-confirm-btn"]').click()
      await flushPromises()
      expect(writes()).toEqual([['/auto-reply/resume', {
        method: 'POST',
        retry: 0,
        body: { account: 'a', session_id: 'peer', confirmed: true, reset_baseline: true },
      }]])
    } finally {
      host.unmount()
      document.body.innerHTML = ''
    }
  })

  it('应用确认弹窗期间若所选会话全部变为暂停，确认后仅保存配置而不凭旧状态误调 start', async () => {
    const original = request.getMockImplementation()
    request.mockImplementation((path, options) => path === '/referrals/reception' ? options.body : original(path, options))
    const gate = deferred()
    vi.spyOn(appDialog, 'confirm').mockImplementation(() => gate.promise)
    statuses.a = { ...status('a'), state: 'off', sessions: [{ session_id: 'peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '断档' } }] }
    await mountSettings()
    await wrapper.setProps({ notification: { account: 'a', reply_stage: 'reception', session_id: 'new_peer', reply_id: 'ref', revision: 4 } })
    await button('选择此联系人').trigger('click')
    await confirmWindow()
    await button('保存并应用').trigger('click')
    // 等待确认弹窗期间，new_peer 也被标记为 paused -> 所有已选会话均被阻塞。
    statuses.a.sessions.push({ session_id: 'new_peer', status: 'paused', error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '断档' } })
    await button('刷新状态').trigger('click'); await flushPromises()
    gate.resolve(true); await flushPromises()
    expect(writes().map(([path]) => path)).toEqual(['/referrals/reception', '/auto-reply/config'])
    expect(wrapper.text()).toContain('配置已保存；当前所选会话仍处于暂停或待核实状态')
  })

  it('旧断点缺失（reset_only）时隐藏必败的普通恢复按钮并引导放弃旧断点，启动中同样禁用恢复按钮', async () => {
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: null, end: null, confirmed: null, reset_only: true },
      }],
    }
    vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)
    await mountSettings()
    expect(wrapper.text()).toContain('旧断点或来源观察记录已缺失')
    expect(button('重新核对并恢复会话')).toBeUndefined()
    expect(wrapper.get('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(false)

    await wrapper.find('[aria-label="调整会话"]').setValue('peer')
    expect(button('恢复会话')).toBeUndefined()
    expect(wrapper.get('[data-testid="session-reset-baseline"]').exists()).toBe(true)

    // 启动中状态禁用所有恢复与放弃断点按钮。
    statuses.a = {
      ...status('a'),
      state: 'starting',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'], reset_only: false },
      }],
    }
    await button('刷新状态').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('正在启动，请等待启动完成后再恢复会话')
    expect(button('重新核对并恢复会话').element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(true)
    await wrapper.get('[data-testid="confirm-resume-peer"]').setValue(true)
    expect(button('恢复会话').element.disabled).toBe(true)
    expect(wrapper.get('[data-testid="session-reset-baseline"]').element.disabled).toBe(true)

    // 普通恢复确认弹窗等待期间若后端刷新转为 reset_only，确认后中止提交 reset_baseline=false。
    statuses.a = {
      ...status('a'),
      state: 'off',
      sessions: [{
        session_id: 'peer',
        status: 'paused',
        error: { code: 'AUTO_REPLY_SOURCE_GAP', detail: '会话来源已变化' },
        catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'], reset_only: false },
      }],
    }
    await button('刷新状态').trigger('click'); await flushPromises()
    const gate = deferred()
    vi.spyOn(appDialog, 'confirm').mockImplementationOnce(() => gate.promise)
    await button('重新核对并恢复会话').trigger('click')
    statuses.a.sessions[0].catchup.reset_only = true
    await button('刷新状态').trigger('click'); await flushPromises()
    gate.resolve(true); await flushPromises()
    expect(writes()).toEqual([])
  })
})
