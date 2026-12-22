import { flushPromises, mount } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Contacts from '~/pages/contacts.vue'
import { appDialog } from '~/composables/useAppDialog'

vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/stores/chatAccounts', () => ({
  useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn(), accountInfoByName: { A: { selfUsername: 'owner' } } })
}))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode, init: vi.fn() }) }))

const request = vi.fn()
const profile = { id: 'local', revision: 3, model_id: 'test' }
const binding = { hwnd: 5, pid: 10, process_created_at: 120, native_account_id: 'owner' }
const item = { id: 'invite', revision: 2, nickname: '新同事', username: 'new_peer', introducer: 'referrer', accepted: false,
  state: 'confirm_draft', draft: '确认是这位同事吗？', detail: '需要核实身份', updated_at: 1712312123 }
const standby = { account: 'A', running: false, mode: 'off', introducers: [], profile: null, error: null, items: [], saved: null }
const running = { ...standby, running: true, mode: 'always', introducers: ['referrer'], items: [item] }
const chats = ['referrer', 'owner', 'group@chatroom', ...Array.from({ length: 8 }, (_, i) => 'person' + i)]
  .map(username => ({ username, name: '名称：' + username, isGroup: username.endsWith('@chatroom') }))

let wrapper, account, privacyMode, current
const button = text => wrapper.findAll('button').find(b => b.text() === text)
const click = async text => { await button(text).trigger('click'); await flushPromises() }
const panel = () => wrapper.get('section[aria-label="好友转介绍"]')
const select = async (selector, index) => {
  const input = panel().get(selector)
  input.element.selectedIndex = index
  await input.trigger('change')
  await flushPromises()
}
const add = async () => {
  await panel().get('[aria-label="指定介绍人"]').trigger('click')
  const options = [...document.querySelectorAll('[role=option]')]
  options[0].click()
  await nextTick()
  return options.map(o => o.textContent)
}
const writes = () => request.mock.calls.filter(([, opt]) => opt.method === 'POST')

beforeEach(async () => {
  account = ref('A')
  privacyMode = ref(false)
  current = standby
  const api = { listChatContacts: async () => ({ contacts: [], counts: {} }),
    listFriendVerifications: async () => ({ items: [], total: 0, hasMore: false }) }
  request.mockReset().mockImplementation(async (path, { body, query } = {}) => {
    if (path === '/referrals?account=' + account.value) return current
    if (path === '/conversations?account=A') return chats
    if (path === '/auto-reply/status?account=A') return { account: 'A', state: 'off', sessions: [] }
    if (path === '/permissions') return { ...query, targets: [{ profile_id: 'local', revision: 3, granted: true }] }
    if (path === '/settings') return { profiles: [{ ...profile, name: '本地模型', model: 'test' }] }
    if (path === '/auto-reply/windows?account=A') return { windows: [{ ...binding, hwnd: 6, native_account_id: '' },
      { ...binding, hwnd: 7, native_account_id: 'other' }, binding] }
    if (path === '/referrals/start') return { ...running, mode: body.mode, profile: body.profile }
    if (path === '/referrals/stop') return standby
    if (path === '/referrals/decision') return { ...running, items: [{ ...item, state: body.action === 'approve' ? 'waiting' : 'dismissed', revision: 3 }] }
    throw new Error('Unexpected route: ' + path)
  })
  for (const [name, value] of Object.entries({
    ref, reactive, computed, watch, nextTick, onMounted, onUnmounted,
    useState: () => ref(null), useHead: vi.fn(), useApi: () => api, useApiBase: () => '/api', useAiApi: () => ({ request }),
  })) vi.stubGlobal(name, value)
  wrapper = mount(Contacts, { global: { stubs: { RecordExportDialog: { props: ['dataset'], template: '<span />' }, ErrorNotice: true } } })
  await flushPromises()
  await click('好友验证')
})

afterEach(() => {
  wrapper.unmount()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  delete window.wechatDesktop
})

describe('好友转介绍', () => {
  it('拒绝版本匹配但介绍人不一致的保存回执', async () => {
    await click('转介绍')
    await select('select', 1)
    await add()
    request.mockResolvedValueOnce({ ...standby, saved: { account: 'A', revision: 1,
      policy: { mode: 'always', introducers: ['different'], profile: null } } })
    await click('保存规则')
    expect(panel().text()).toContain('保存结果与本次规则不一致')
    expect(panel().text()).not.toContain('已保存第 1 版')
    expect(writes()).toHaveLength(1)
  })

  it('保存后重新打开只恢复账号规则，试判不检测微信、不授权、不启动', async () => {
    const policy = { mode: 'always', introducers: ['referrer'], profile: null }
    await click('转介绍')
    await select('select', 1)
    await add()
    current = { ...standby, saved: { account: 'A', revision: 1, policy } }
    request.mockResolvedValueOnce(current)
    await click('保存规则')
    await click('转介绍')
    await click('转介绍')
    expect(panel().get('select').element.value).toBe('always')
    expect(panel().text()).toContain('已保存第 1 版')
    expect(button('启用转介绍').element.disabled).toBe(true)
    const [id, name, note] = panel().findAll('details input')
    await id.setValue('wxid_b')
    await name.setValue('小张')
    await note.setValue('我是小张')
    await panel().get('details textarea').setValue('我让小张加你')
    request.mockResolvedValueOnce({ account: 'A', verdict: 'verify', reasons: ['昵称不足以确认'], next_step: '核对完整微信号' })
    await click('试判')
    expect(panel().text()).toContain('需核实昵称不足以确认')
    await name.setValue('另一人')
    expect(panel().text()).not.toContain('昵称不足以确认')
    expect(writes().map(([path, { body }]) => [path, body])).toEqual([
      ['/referrals/save', { account: 'A', revision: 0, policy }],
      ['/referrals/trial', { account: 'A', policy, sample: { username: 'wxid_b', nickname: '小张',
        verification: '我是小张', conversations: { referrer: ['我让小张加你'] } } }]
    ])
    expect(request.mock.calls.map(([path]) => path).join()).not.toMatch(/windows|permissions|start/)
  })

  it('默认手动，显式选取私聊、已识别的原生账号与独立判断服务，变更后重新确认', async () => {
    expect(request).not.toHaveBeenCalled()
    await click('转介绍')
    expect(request).toHaveBeenCalledTimes(1)
    expect(panel().get('select').element.value).toBe('off')
    await select('select', 2)
    const names = await add()
    expect(names).toHaveLength(9)
    expect(names.join()).not.toMatch(/owner|group/)
    await click('检测微信进程')
    const windows = '[aria-label="微信进程绑定"]'
    expect(panel().get(windows).element.options.length).toBe(2)
    await select(windows, 1)
    const check = panel().get('input[type="checkbox"]')
    expect(check.element.disabled).toBe(true)
    await select('label.grid select', 1)
    await check.setValue(true)
    await add()
    expect(check.element.checked).toBe(false)
    await panel().get('[aria-label="移除介绍人 person0"]').trigger('click')
    expect(button('启用转介绍').element.disabled).toBe(true)
    await check.setValue(true)
    await click('启用转介绍')
    expect(writes()).toEqual([['/referrals/start', expect.objectContaining({ retry: 0, body: {
      account: 'A', mode: 'agent', introducers: ['referrer'], binding, confirmed: true, profile
    } })]])
    await click('停止自动处理')
    expect(writes()[1][1].body).toEqual({ account: 'A' })
    expect(panel().get('select').element.value).toBe('off')
  })

  it('按规则处理不请求模型，最多 8 位介绍人，未识别账号不允许启用', async () => {
    await click('转介绍')
    await select('select', 1)
    for (let i = 0; i < 8; i++) await add()
    expect(panel().get('[aria-label="指定介绍人"]').element.disabled).toBe(true)
    expect(request.mock.calls.map(([p]) => p)).not.toContain('/settings')
    request.mockResolvedValueOnce({ windows: [{ ...binding, native_account_id: '' }] })
    await click('检测微信进程')
    expect(panel().text()).toContain('未检测到与本账号一致的微信进程')
    expect(panel().text()).toContain('设置 → AI 服务 → 自动回复 → 原生发送通道')
    expect(button('启用转介绍').element.disabled).toBe(true)
    expect(writes()).toEqual([])
  })

  it.each([['confirm_draft', 'referrer'], ['icebreaker_draft', 'new_peer']])('逐条核对 %s 接收人、正文，只提交决策与记录版本', async (state, recipient) => {
    current = { ...running, items: [{ ...item, state, accepted: state === 'icebreaker_draft' }] }
    await click('转介绍')
    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    expect(panel().text()).toContain('接收人：' + recipient)
    await click('批准并发送')
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('发给「' + recipient + '」？\n\n' + item.draft))
    expect(writes()).toHaveLength(0)
    await click('批准并发送')
    expect(writes()).toEqual([['/referrals/decision', expect.objectContaining({ retry: 0, body: {
      account: 'A', id: item.id, revision: 2, action: 'approve'
    } })]])
    expect(button('批准并发送')).toBeUndefined()
  })

  it('未启用或介绍人不在名单中禁止批准；待核对记录只能核销', async () => {
    current = { ...standby, items: [item] }
    await click('转介绍')
    expect(button('批准并发送').element.disabled).toBe(true)
    current = { ...running, introducers: ['different'] }
    await click('刷新状态')
    expect(button('批准并发送').element.disabled).toBe(true)
    current = { ...running, items: [{ ...item, state: 'needs_review' }] }
    await click('刷新状态')
    expect(button('批准并发送')).toBeUndefined()
    vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await click('已人工核对')
    expect(writes()).toEqual([])
    await click('已人工核对')
    expect(writes()[0][1].body.action).toBe('dismiss')
  })

  it('单独编辑和跳过问候，未知结果重开显示正文与核对入口，接待仍关闭', async () => {
    const hello = { ...item, accepted: true, state: 'icebreaker_draft' }
    current = { ...running, items: [hello] }
    await click('转介绍')
    expect(panel().text()).toContain('好友申请已受理首次问候待批准自动接待关闭')
    await click('编辑问候')
    await panel().get('li textarea').setValue('这是修改后的问候')
    expect(button('批准并发送')).toBeUndefined()
    const edited = { ...hello, revision: 3, draft: '这是修改后的问候' }
    request.mockResolvedValueOnce({ ...running, items: [edited] })
    await click('保存问候')
    vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)
    request.mockResolvedValueOnce({ ...running, items: [{ ...edited, revision: 4, state: 'skipped', draft: '' }] })
    await click('跳过问候')
    expect(panel().text()).toContain('首次问候已跳过自动接待关闭')
    current = { ...standby, items: [{ ...edited, revision: 5, state: 'needs_review' }] }
    await click('转介绍')
    await click('转介绍')
    expect(panel().text()).toContain(edited.draft)
    expect(button('核对原问候回执')).toBeDefined()
    expect(button('批准并发送')).toBeUndefined()
    await click('设置自动接待')
    expect(writes().map(([, { body }]) => body.action)).toEqual(['edit', 'skip'])
    expect(writes()[0][1].body.greeting).toBe(edited.draft)
  })

  it('核对后轮询；拒绝旧回执，不自动重试，不重新提交', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    current = running
    await click('转介绍')
    await vi.advanceTimersByTimeAsync(5000)
    expect(request).toHaveBeenCalledTimes(2)
    vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)
    request.mockResolvedValueOnce(running)
    await click('批准并发送')
    expect(panel().text()).toContain('操作结果未确认')
    expect(button('批准并发送').element.disabled).toBe(true)
    await vi.advanceTimersByTimeAsync(20000)
    expect(request).toHaveBeenCalledTimes(3)
    expect(writes()).toHaveLength(1)
    current = { ...running, items: [{ ...item, state: 'waiting', revision: 3 }] }
    await click('刷新状态')
    expect(panel().text()).toContain('等介绍人确认')
    expect(button('批准并发送')).toBeUndefined()
  })

  it('发送确认后忽略连点；请求异常后仅刷新状态，不再提交', async () => {
    current = running
    await click('转介绍')
    let fail
    request.mockReturnValueOnce(new Promise((_, reject) => { fail = reject }))
    vi.spyOn(appDialog, 'confirm').mockResolvedValue(true)
    const approve = button('批准并发送')
    await Promise.all([approve.trigger('click'), approve.trigger('click')])
    await flushPromises()
    expect(writes()).toHaveLength(1)
    fail(new Error('超时'))
    await flushPromises()
    expect(panel().text()).toContain('操作结果未确认：超时')
    expect(button('批准并发送').element.disabled).toBe(true)
    current = { ...running, items: [{ ...item, state: 'needs_review', revision: 3 }] }
    await click('刷新状态')
    expect(button('批准并发送')).toBeUndefined()
    expect(writes()).toHaveLength(1)
  })

  it('隐私模式、切换账号与锁定立即清空草稿，中止未完成的请求', async () => {
    current = running
    await click('转介绍')
    expect(wrapper.text()).toContain(item.draft)
    privacyMode.value = true
    await nextTick()
    expect(button('转介绍')).toBeUndefined()
    expect(wrapper.text()).not.toContain(item.draft)
    privacyMode.value = false
    await nextTick()
    let finish
    request.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await click('转介绍')
    const signal = request.mock.calls.at(-1)[1].signal
    account.value = 'B'
    await nextTick()
    expect(signal.aborted).toBe(true)
    const lockListeners = []
    const lock = value => { for (const cb of [...lockListeners]) cb(value) }
    window.wechatDesktop = {
      onAppLockChanged: cb => {
        lockListeners.push(cb)
        return () => {
          const idx = lockListeners.indexOf(cb)
          if (idx >= 0) lockListeners.splice(idx, 1)
        }
      },
      onBackendChanging: () => vi.fn(),
    }
    current = { ...standby, account: 'B' }
    await click('转介绍')
    finish(running)
    await flushPromises()
    expect(panel().text()).not.toContain(item.draft)
    lock(true)
    await nextTick()
    expect(wrapper.find('.referrals').exists()).toBe(false)
  })

  it.each([{ ...running, account: 'B' }, { ...running, items: [{ ...item, state: 'ok' }] },
    { ...running, items: [{ ...item, state: 'icebreaker_draft', username: 'group@chatroom' }] },
    { ...running, items: [{ ...item, state: 'confirm_draft', can_confirm_accepted: true }] }])('不渲染跨账号或损坏响应', async invalid => {
    current = invalid
    await click('转介绍')
    expect(panel().get('[role=alert]').text()).toContain('状态未更新')
    expect(wrapper.text()).not.toContain(item.draft)
    expect(writes()).toHaveLength(0)
  })

  it('试判页显示联系人名称而非裸 wxid，并支持 0 条介绍对话的陌生人试判', async () => {
    const policy = { mode: 'always', introducers: ['referrer'], profile: null }
    await click('转介绍')
    request.mockResolvedValueOnce([{ username: 'referrer', name: '老王', isGroup: false }])
    await select('select', 1)
    await add()
    const details = panel().get('details')
    expect(details.text()).toContain('介绍人 老王 的对话')
    expect(details.text()).not.toContain('referrer')
    const [id] = details.findAll('input')
    await id.setValue('wxid_stranger')
    expect(button('试判').element.disabled).toBe(false)
    request.mockResolvedValueOnce({
      account: 'A',
      verdict: 'manual',
      reasons: ['按申请前 7 天内的私聊样例核对，仅使用介绍人发来的消息。', 'referrer 未提供有效的唯一推荐，可能有不同微信号或更正。', '没有与申请人一致的有效推荐。'],
      next_step: '请核对原始申请和完整微信号。',
    })
    await click('试判')
    expect(writes()).toEqual([['/referrals/trial', expect.objectContaining({
      body: { account: 'A', policy, sample: { username: 'wxid_stranger', nickname: '', verification: '', conversations: {} } },
    })]])
    expect(details.text()).toContain('老王 未提供有效的唯一推荐')
    expect(details.text()).not.toContain('referrer')
  })

  it('区分人工确认发出的问候与未发送/已核销，并支持不确定通过好友后人工确认解锁自动接待', async () => {
    const reviewedSent = { ...item, id: 'r1', revision: 3, accepted: true, state: 'reviewed_sent', draft: '', detail: '原问候回执显示人工已核对发出，不会重试' }
    const dismissedNotSent = { ...item, id: 'r2', revision: 3, username: 'peer2', accepted: true, state: 'dismissed', draft: '', detail: '原问候回执显示人工已核对未发出，不会重试' }
    const uncertainAccept = { ...item, id: 'r3', revision: 2, username: 'peer3', accepted: false, can_confirm_accepted: true, state: 'needs_review', draft: '', detail: '上次操作结果不明确' }
    const uncertainAsk = { ...item, id: 'r4', revision: 2, username: 'peer4', accepted: false, can_confirm_accepted: false, state: 'needs_review', draft: '确认是吗？', detail: '上次操作结果不明确' }
    current = { ...standby, items: [reviewedSent, dismissedNotSent, uncertainAccept, uncertainAsk] }
    await click('转介绍')
    const rows = panel().findAll('ul > li')
    expect(rows[0].text()).toContain('已人工确认发出')
    expect(rows[0].text()).toContain('首次问候人工确认已发出')
    expect(rows[1].text()).toContain('首次问候未发送/已核销')
    expect(rows[2].text()).not.toContain('设置自动接待')
    expect(rows[2].text()).toContain('已确认好友已通过')
    expect(rows[3].text()).not.toContain('已确认好友已通过')

    const confirm = vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await click('已确认好友已通过')
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(writes()).toHaveLength(0)

    request.mockResolvedValueOnce({
      ...standby,
      items: [
        reviewedSent,
        dismissedNotSent,
        { ...uncertainAccept, revision: 3, accepted: true, can_confirm_accepted: false, state: 'skipped', detail: '已人工确认好友申请已通过，未发送首次问候，可设置自动接待' },
        uncertainAsk,
      ],
    })
    await click('已确认好友已通过')
    expect(writes()).toEqual([['/referrals/decision', expect.objectContaining({
      body: { account: 'A', id: 'r3', revision: 2, action: 'confirm_accepted' },
    })]])
    const updatedRow = panel().findAll('ul > li')[2]
    expect(updatedRow.text()).toContain('好友申请已受理')
    expect(updatedRow.text()).toContain('自动接待关闭')
    expect(updatedRow.text()).toContain('设置自动接待')
  })

  it('仅对需核实或转人工的好友申请提供一键存为事项，绑定介绍人原会话消息并可保存', async () => {
    const manualNoIntro = { ...item, id: 'm1', revision: 2, username: 'stranger_peer', nickname: '陌生申请', introducer: '', accepted: false, state: 'manual', draft: '', detail: '多位介绍人冲突' }
    const completed = { ...item, id: 'c1', revision: 3, username: 'done_peer', nickname: '已完成', introducer: 'referrer', accepted: true, state: 'completed', draft: '', detail: '已发出首次问候' }
    current = { ...running, items: [item, manualNoIntro, completed] }

    const listChatMessages = vi.fn(async ({ username }) => {
      if (username === 'referrer') {
        return { account: 'A', username: 'referrer', snapshotGeneration: 'legacy', messages: [{ id: 'message_0:Msg_ref:77', content: '我让新同事加你' }] }
      }
      return { account: 'A', username, snapshotGeneration: 'legacy', messages: [] }
    })
    const mattersFetch = vi.fn(async (url, opts = {}) => {
      if (url === '/api/matters/source') {
        return { username: opts.body.username, anchor: opts.body.anchor, text: '我让新同事加你', sender: 'referrer', create_time: 1712312000, render_type: 'text' }
      }
      if (url === '/api/matters' && (!opts.method || opts.method === 'GET')) return []
      if (url === '/api/matters' && opts.method === 'POST') {
        return {
          id: 'matter-ref-1',
          account: opts.query.account,
          title: opts.body.title,
          source: opts.body.source,
          status: 'todo',
          due_at: opts.body.due_at,
          reminder_enabled: opts.body.reminder_enabled,
          revision: 1,
          reminder_revision: 1,
          notified_revision: null,
          history: [{ kind: 'created', at: 100, due_at: opts.body.due_at }],
        }
      }
      throw new Error('Unexpected fetch: ' + url)
    })
    vi.stubGlobal('useApi', () => ({
      listChatContacts: async () => ({ contacts: [], counts: {} }),
      listFriendVerifications: async () => ({ items: [], total: 0, hasMore: false }),
      listChatMessages,
    }))
    vi.stubGlobal('$fetch', mattersFetch)

    const changed = []
    const onChanged = event => changed.push(event.detail)
    window.addEventListener('xwechat:matters-changed', onChanged)
    try {
      await click('转介绍')
      const rows = panel().findAll('ul > li')
      // confirm_draft and manual show save-matter button; completed does not.
      expect(rows[0].find('[data-testid="referral-save-matter-btn"]').exists()).toBe(true)
      expect(rows[1].find('[data-testid="referral-save-matter-btn"]').exists()).toBe(true)
      expect(rows[2].find('[data-testid="referral-save-matter-btn"]').exists()).toBe(false)

      // Save confirm_draft binds introducer chat ('referrer') and saves successfully.
      await rows[0].get('[data-testid="referral-save-matter-btn"]').trigger('click')
      await flushPromises()
      expect(listChatMessages).toHaveBeenCalledWith({
        account: 'A', username: 'referrer', limit: 5, order: 'desc', signal: expect.any(AbortSignal),
      })
      expect(panel().get('[data-testid="matter-save-context"]').text()).toContain('核实草稿')
      expect(panel().get('form.matter-dialog blockquote').text()).toBe('我让新同事加你')
      await panel().get('form.matter-dialog').trigger('submit')
      await flushPromises()

      const created = mattersFetch.mock.calls.find(([url, opts]) => url === '/api/matters' && opts?.method === 'POST')
      expect(created[1].body.source).toMatchObject({ username: 'referrer', anchor: 'message_0:Msg_ref:77' })
      expect(created[1].body.title).toContain('新同事')
      expect(panel().find('form.matter-dialog').exists()).toBe(false)
      expect(panel().get('[data-testid="referral-matter-notice"]').text()).toContain('已保存事项')
      expect(changed).toEqual([{ account: 'A', username: 'referrer', id: 'matter-ref-1' }])

      // Manual item with no messages in either introducer or applicant shows explicit error.
      await rows[1].get('[data-testid="referral-save-matter-btn"]').trigger('click')
      await flushPromises()
      expect(panel().get('[data-testid="referral-matter-error"]').text()).toContain('暂无可绑定的聊天原消息')
      expect(panel().find('form.matter-dialog').exists()).toBe(false)
    } finally {
      window.removeEventListener('xwechat:matters-changed', onChanged)
    }
  })

  it('转介绍存事项在切号、锁屏或开启隐私模式时立即中止查询并关闭对话框', async () => {
    current = running
    let resolveLookup
    const listChatMessages = vi.fn()
      .mockImplementationOnce(() => new Promise(resolve => { resolveLookup = resolve }))
      .mockResolvedValue({ account: 'A', username: 'referrer', snapshotGeneration: 'legacy', messages: [{ id: 'message_0:Msg_ref:88' }] })
    vi.stubGlobal('useApi', () => ({
      listChatContacts: async () => ({ contacts: [], counts: {} }),
      listFriendVerifications: async () => ({ items: [], total: 0, hasMore: false }),
      listChatMessages,
    }))
    vi.stubGlobal('$fetch', vi.fn(async (url, opts = {}) => {
      if (url === '/api/matters/source') {
        return { username: opts.body.username, anchor: opts.body.anchor, text: '原消息', sender: 'referrer', create_time: 100, render_type: 'text' }
      }
      return []
    }))

    const lockListeners = []
    const lock = value => { for (const cb of [...lockListeners]) cb(value) }
    window.wechatDesktop = {
      onAppLockChanged: cb => {
        lockListeners.push(cb)
        return () => {
          const idx = lockListeners.indexOf(cb)
          if (idx >= 0) lockListeners.splice(idx, 1)
        }
      },
      onBackendChanging: () => vi.fn(),
    }

    await click('转介绍')
    await panel().get('[data-testid="referral-save-matter-btn"]').trigger('click')
    const lookupSignal = listChatMessages.mock.calls[0][0].signal
    account.value = 'B'
    await nextTick()
    expect(lookupSignal.aborted).toBe(true)
    resolveLookup({ account: 'A', username: 'referrer', snapshotGeneration: 'legacy', messages: [{ id: 'message_0:Msg_ref:88' }] })
    await flushPromises()
    expect(wrapper.find('form.matter-dialog').exists()).toBe(false)

    // Reopen on A, open MatterSaveDialog, then lock -> panel and dialog close immediately.
    account.value = 'A'
    await flushPromises()
    await click('转介绍')
    await panel().get('[data-testid="referral-save-matter-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('form.matter-dialog').exists()).toBe(true)
    lock(true)
    await nextTick()
    expect(wrapper.find('form.matter-dialog').exists()).toBe(false)
    expect(wrapper.find('.referrals').exists()).toBe(false)

    // Unlock, reopen MatterSaveDialog, then enable privacyMode -> closes immediately.
    lock(false)
    await nextTick()
    await click('转介绍')
    await panel().get('[data-testid="referral-save-matter-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('form.matter-dialog').exists()).toBe(true)
    privacyMode.value = true
    await nextTick()
    expect(wrapper.find('form.matter-dialog').exists()).toBe(false)
    expect(wrapper.find('.referrals').exists()).toBe(false)
  })
})
