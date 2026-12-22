import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import MatterSaveDialog from '../components/chat/MatterSaveDialog.vue'
import MattersPage from '../pages/matters.vue'
import AiSummaryResult from '../components/chat/AiSummaryResult.vue'

const state = vi.hoisted(() => ({ account: null, privacy: null, api: null }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => state.account }))
vi.mock('~/stores/applicationAccounts', () => ({ useApplicationAccountsStore: () => state.account }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => state.privacy }))
vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/composables/useMattersApi', () => ({ useMattersApi: () => state.api }))
const source = { username: 'room', anchor: 'db:t:1', text: '周五交材料', sender: 'Alice', create_time: 100, render_type: 'text' }
const item = (extra = {}) => ({ id: 'm1', account: 'a', title: '交材料', source, status: 'todo', due_at: 300, reminder_enabled: true, revision: 1, reminder_revision: 1, notified_revision: null, history: [{ kind: 'created', at: 100, due_at: 300 }], ...extra })
let wrapper, navigation
const button = text => wrapper.findAll('button').find(el => el.text() === text)
beforeEach(() => {
  state.account = { selectedAccount: ref('a'), accounts:['a','b'], chatAccounts:['a','b'], revisions:ref({}), error: '', ensureLoaded: vi.fn(), setSelectedAccount: vi.fn(value => { state.account.selectedAccount.value = value }) }
  state.privacy = { privacyMode: ref(false) }
  state.api = { source: vi.fn(async () => source), list: vi.fn(async () => [item()]), get: vi.fn(), create: vi.fn(async body => item()), update: vi.fn(async (a, id, fields) => item(fields)), reschedule: vi.fn(async () => item({ due_at: 600, revision: 2 })) }
  navigation = ref(null)
  vi.stubGlobal('useHead', vi.fn())
  vi.stubGlobal('useState', () => navigation)
  vi.stubGlobal('navigateTo', vi.fn(async () => true))
})
afterEach(() => { wrapper?.unmount(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

it('binds reminder reads to a single encoded identifier and never retries them', async () => {
  const { useMattersApi } = await vi.importActual('../composables/useMattersApi.js')
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn().mockResolvedValue(item({ id: 'm/1' }))
  vi.stubGlobal('$fetch', fetch)
  const { signal } = new AbortController()
  await useMattersApi().get('a', 'm/1', { signal })
  expect(fetch).toHaveBeenCalledWith('/api/matters/m%2F1', { query: { account: 'a' }, signal, retry: 0 })
})

it.each([
  ['source', ['a', source], { ...source, username: 'other' }],
  ['source', ['a', source], { ...source, anchor: 'db:t:2' }],
  ['list', ['a'], [item(), item({ account: 'b' })]],
  ['get', ['a', 'm1'], item({ account: 'b' })],
  ['get', ['a', 'm1'], item({ id: 'other' })],
  ['update', ['a', 'm1', { revision: 1, status: 'done' }], item({ revision: 1 })],
  ['create', ['a', {}], item({ account: 'b' })],
  ['reschedule', ['a', 'm1', { revision: 1 }], item({ id: 'other', revision: 2 })]
])('rejects a mismatched %s response before updating the UI', async (method, args, result) => {
  const { useMattersApi } = await vi.importActual('../composables/useMattersApi.js')
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('$fetch', vi.fn().mockResolvedValue(result))
  await expect(useMattersApi()[method](...args)).rejects.toThrow('事项响应')
})

it('preserves an explicit list cancellation signal and permits a canonicalized source anchor', async () => {
  const { useMattersApi } = await vi.importActual('../composables/useMattersApi.js')
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn().mockResolvedValueOnce([]).mockResolvedValueOnce(source)
  vi.stubGlobal('$fetch', fetch)
  const { signal } = new AbortController()
  const api = useMattersApi()
  await api.list('a', { signal })
  expect(fetch).toHaveBeenCalledWith('/api/matters', { query: { account: 'a' }, signal, retry: 0 })
  await expect(api.source('a', { ...source, anchor: 'DB:T:1' })).resolves.toEqual(source)
})

it.each(['page', 'dialog'])('masks private matter %s failures and restores visibility when privacy mode is off', async surface => {
  const detail = '无法读取 C:/private/account-a/周五合同资料'
  state.privacy.privacyMode.value = true
  if (surface === 'page') {
    state.api.list.mockRejectedValue(new Error(detail))
    wrapper = mount(MattersPage)
  } else {
    state.api.source.mockRejectedValue(new Error(detail))
    wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  }
  await flushPromises()
  const alert = wrapper.get('[role=alert]')
  expect(alert.text()).toContain(detail)
  expect(alert.element.closest('.privacy-blur')).not.toBeNull()
  state.privacy.privacyMode.value = false; await flushPromises()
  expect(alert.element.closest('.privacy-blur')).toBeNull()
})

it('shows authoritative source and requires a deadline before reminder creation', async () => {
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source: { username: 'room', anchor: 'db:t:1' }, title: '交材料' } })
  await flushPromises()
  expect(wrapper.find('blockquote').text()).toBe('周五交材料')
  await wrapper.find('input[type=checkbox]').setValue(true)
  expect(button('保存事项').attributes('disabled')).toBeDefined()
  await wrapper.find('input[type=datetime-local]').setValue('2026-10-16T15:00')
  await wrapper.find('form').trigger('submit'); await flushPromises()
  expect(state.api.create).toHaveBeenCalledWith('a', { title: '交材料', source, due_at: new Date('2026-10-16T15:00').getTime() / 1000, reminder_enabled: true })
  expect(wrapper.emitted('saved')).toHaveLength(1)
})

it('requires choosing a matter and explicitly confirms a source-backed reschedule', async () => {
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  await flushPromises()
  await wrapper.find('select').setValue('reschedule')
  expect(button('确认更新期限').attributes('disabled')).toBeDefined()
  await wrapper.findAll('select')[1].setValue('m1')
  await wrapper.find('input[type=datetime-local]').setValue('2026-10-20T12:00')
  await wrapper.find('form').trigger('submit'); await flushPromises()
  expect(state.api.reschedule).toHaveBeenCalledWith('a', 'm1', { revision: 1, source, confirmed: true, due_at: new Date('2026-10-20T12:00').getTime() / 1000 })
})

it('does not expose stale source or emit an old-account save after switching account', async () => {
  let finish
  state.api.create.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  await flushPromises()
  await wrapper.find('form').trigger('submit')
  state.api.source.mockResolvedValue({ ...source, text: '账号B原文' })
  await wrapper.setProps({ account: 'b' }); await flushPromises()
  finish(item()); await flushPromises()
  expect(wrapper.find('blockquote').text()).toBe('账号B原文')
  expect(wrapper.emitted('saved')).toBeUndefined()
})

it('updates status with revision and stops UI reminder controls after completion', async () => {
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.find('.matter-row').trigger('click')
  await button('标记完成').trigger('click'); await flushPromises()
  expect(state.api.update).toHaveBeenCalledWith('a', 'm1', { revision: 1, status: 'done' })
  expect(wrapper.text()).toContain('此事项已完成，后续提醒已停止')
  expect(wrapper.find('input[type=checkbox]').attributes('disabled')).toBeDefined()
})

it('shows independent milestone queue state with no renderer scheduling bridge', async () => {
  const now = Math.floor(Date.now() / 1000)
  desktopSession()
  state.api.list.mockResolvedValue([item({ due_at: now + 300, advance_notified_revision: 1 })])
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  expect(wrapper.get('[data-testid="matter-reminder-before-15m"] em').text()).toBe('已入队')
  expect(wrapper.get('[data-testid="matter-reminder-on-time"] em').text()).toBe('待提醒')
  expect(wrapper.find('[data-testid="matter-reminder-browser-note"]').exists()).toBe(false)

  state.api.list.mockResolvedValue([item({ due_at: now - 1, notified_revision: 1 })])
  state.account.revisions.value = { a: 1 }
  await flushPromises()
  expect(wrapper.get('[data-testid="matter-reminder-before-15m"] em').text()).toBe('时段已过')
  expect(wrapper.get('[data-testid="matter-reminder-on-time"] em').text()).toBe('已入队')
})

it('reads just the selected matter within one scheduler tick of each eligible milestone', async () => {
  vi.useFakeTimers()
  const now = Math.floor(Date.now() / 1000)
  const current = item({ due_at: now + 10 })
  state.api.list.mockResolvedValueOnce([current])
  state.api.get.mockResolvedValueOnce({ ...current, advance_notified_revision: 1 })
    .mockResolvedValueOnce({ ...current, advance_notified_revision: 1, notified_revision: 1 })
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  const advance = () => wrapper.get('[data-testid="matter-reminder-before-15m"] em').text()
  const due = () => wrapper.get('[data-testid="matter-reminder-on-time"] em').text()
  expect(advance()).toBe('已到达')
  await vi.advanceTimersByTimeAsync(2_000)
  expect(advance()).toBe('已入队')
  expect(state.api.get).toHaveBeenCalledWith('a', 'm1', { signal: expect.any(AbortSignal) })
  expect(due()).toBe('待提醒')
  await vi.advanceTimersByTimeAsync(6_000)
  expect(state.api.get).toHaveBeenCalledTimes(1)
  await vi.advanceTimersByTimeAsync(2_000)
  expect(due()).toBe('已入队')
  await vi.advanceTimersByTimeAsync(120_000)
  expect(state.api.get).toHaveBeenCalledTimes(2)
  expect(state.api.list).toHaveBeenCalledTimes(1)
  expect(wrapper.get('h2').text()).toBe('交材料')
})

it('invalidates a quiet reminder read when a later action completes the matter', async () => {
  vi.useFakeTimers()
  const current = item({ due_at: Math.floor(Date.now() / 1000) + 90 })
  let resolve, signal
  state.api.list.mockResolvedValueOnce([current])
  state.api.get.mockImplementationOnce((_owner, _id, opts) => {
    signal = opts.signal
    return new Promise(done => { resolve = done })
  })
  state.api.update.mockResolvedValue({ ...current, status: 'done', revision: 2, reminder_revision: 2 })
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await vi.advanceTimersByTimeAsync(30_000)
  expect(state.api.get).toHaveBeenCalledTimes(1)
  expect(signal).toBeDefined()
  expect(wrapper.get('h2').text()).toBe('交材料')
  await button('标记完成').trigger('click')
  await flushPromises()
  expect(signal.aborted).toBe(true)
  resolve({ ...current, advance_notified_revision: 1 })
  await flushPromises()
  expect(wrapper.text()).toContain('此事项已完成，后续提醒已停止')
  expect(wrapper.find('[data-testid="matter-reminder-milestones"]').exists()).toBe(false)
})

it('cancels a pending read on a same-tick account round trip', async () => {
  vi.useFakeTimers()
  let finish
  state.api.get.mockImplementationOnce(() => new Promise(done => { finish = done }))
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await vi.advanceTimersByTimeAsync(2_000)
  const signal = state.api.get.mock.calls[0][2].signal
  state.account.selectedAccount.value = 'b'
  state.account.selectedAccount.value = 'a'
  expect(signal.aborted).toBe(true)
  finish(item({ title: '已失效的旧请求' }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('已失效的旧请求')
})

it('keeps a failed milestone read visible and does not poll past it', async () => {
  vi.useFakeTimers()
  state.api.get.mockRejectedValue(new Error('读取事项失败'))
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await vi.advanceTimersByTimeAsync(60_000)
  expect(state.api.get).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role="alert"]').text()).toContain('读取事项失败')
  expect(wrapper.get('h2').text()).toBe('交材料')
})

it('does not follow a deferred notification into another account with the same matter ID', async () => {
  navigation = ref({ account: 'b', matter_id: 'm1' })
  state.api.list.mockResolvedValueOnce([]).mockRejectedValueOnce(new Error('读取 B 失败'))
    .mockResolvedValueOnce([item()])
  wrapper = mount(MattersPage)
  await flushPromises()
  expect(wrapper.text()).toContain('读取 B 失败')
  state.account.selectedAccount.value = 'a'
  await flushPromises()
  expect(wrapper.find('h2').exists()).toBe(false)
})

function desktopSession() {
  const listeners = {}
  const subscribe = key => callback => {
    listeners[key] = callback
    return () => { delete listeners[key] }
  }
  vi.stubGlobal('wechatDesktop', {
    __brand: 'xwechat', platform: 'win32',
    onBackendChanging: subscribe('switching'), onAppLockChanged: subscribe('locked')
  })
  return listeners
}

it('revokes a pending milestone read until both a lock and a backend switch have ended', async () => {
  vi.useFakeTimers()
  const desktop = desktopSession()
  let finish
  state.api.get.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await vi.advanceTimersByTimeAsync(2000)
  const { signal } = state.api.get.mock.calls[0][2]
  desktop.locked(true)
  desktop.switching(true)
  desktop.locked(false)
  expect(signal.aborted).toBe(true)
  finish(item({ title: '旧环境' }))
  await vi.advanceTimersByTimeAsync(4000)
  expect(wrapper.find('.matter-row').exists()).toBe(false)
  expect(button('刷新').element.disabled).toBe(true)
  expect(state.api.list).toHaveBeenCalledTimes(1)
  expect(state.api.get).toHaveBeenCalledTimes(1)
  state.api.list.mockResolvedValue([item({ title: '新环境' })])
  desktop.switching(false)
  await flushPromises()
  expect(wrapper.get('.matter-row').text()).toContain('新环境')
  expect(state.api.list).toHaveBeenCalledTimes(2)
  wrapper.unmount()
  wrapper = null
  expect(desktop).toEqual({})
})

it('requires an explicit refresh to clear an interrupted status change without resubmitting', async () => {
  const desktop = desktopSession()
  let finish
  state.api.update.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  state.account.ensureLoaded.mockResolvedValue(true)
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await button('标记完成').trigger('click')
  desktop.locked(true)
  desktop.locked(false)
  finish(item({ status: 'done', title: '旧回执', revision: 2 }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧回执')
  expect(wrapper.get('[role="alert"]').text()).toContain('结果未确认')
  state.api.list.mockRejectedValueOnce(new Error('刷新被拒绝'))
  await button('刷新').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('刷新被拒绝')
  expect(wrapper.text()).toContain('结果未确认')
  await button('刷新').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(state.api.update).toHaveBeenCalledTimes(1)
})

it('does not accept or repeat an uncertain save after returning to the same account on another backend', async () => {
  const desktop = desktopSession()
  let finish
  state.api.create.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  await flushPromises()
  await wrapper.get('form').trigger('submit')
  desktop.switching(true)
  desktop.switching(false)
  finish(item())
  await flushPromises()
  expect(wrapper.emitted('saved')).toBeUndefined()
  expect(wrapper.get('[role="alert"]').text()).toContain('保存结果未确认')
  expect(wrapper.find('blockquote').exists()).toBe(false)
  await wrapper.get('form').trigger('submit')
  expect(state.api.create).toHaveBeenCalledTimes(1)
  expect(state.api.source).toHaveBeenCalledTimes(1)
  await button('重新加载').trigger('click')
  await flushPromises()
  expect(state.api.source).toHaveBeenCalledTimes(2)
  expect(state.api.create).toHaveBeenCalledTimes(1)
})

it('shows a new matter created from the reschedule dialog without needing a manual reload', async () => {
  state.api.create.mockResolvedValue(item({ id: 'new', title: '新增事项', due_at: null, reminder_enabled: false }))
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.get('.matter-row').trigger('click')
  await button('依据此原文确认期限').trigger('click')
  await flushPromises()
  await wrapper.get('.matter-dialog select').setValue('create')
  await wrapper.get('.matter-dialog input:not([type])').setValue('新增事项')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.findAll('.matter-row')).toHaveLength(2)
  expect(wrapper.get('h2').text()).toBe('新增事项')
})

it('does not submit an incomplete or already in-flight dialog twice', async () => {
  let finish
  state.api.create.mockImplementation(() => new Promise(done => { finish = done }))
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  await flushPromises()
  await wrapper.get('input[type=checkbox]').setValue(true)
  await wrapper.get('form').trigger('submit')
  expect(state.api.create).not.toHaveBeenCalled()
  await wrapper.get('input[type=checkbox]').setValue(false)
  await wrapper.get('form').trigger('submit')
  await wrapper.get('form').trigger('submit')
  expect(state.api.create).toHaveBeenCalledTimes(1)
  finish(item())
  await flushPromises()
  expect(wrapper.emitted('saved')).toHaveLength(1)
})

it('isolates page requests across account switches and focuses matter notifications', async () => {
  let finish
  state.api.list.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  wrapper = mount(MattersPage)
  navigation.value = { account: 'b', matter_id: 'm2' }
  state.api.list.mockResolvedValue([item({ id: 'm2', account: 'b', title: 'B事项' })])
  await flushPromises()
  finish([item({ title: 'A秘密' })]); await flushPromises()
  expect(state.account.setSelectedAccount).toHaveBeenCalledWith('b')
  expect(wrapper.find('h2').text()).toBe('B事项')
  expect(wrapper.text()).not.toContain('A秘密')
})

it('keeps source failures visible and disables saving', async () => {
  state.api.source.mockRejectedValue({ data: { detail: '原消息已变化' } })
  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
  await flushPromises()
  expect(wrapper.find('[role=alert]').text()).toContain('原消息已变化')
  expect(button('保存事项').attributes('disabled')).toBeDefined()
})

it('navigates original messages as source targets and clears rejected navigation', async () => {
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.find('.matter-row').trigger('click')
  await button('打开原消息').trigger('click'); await flushPromises()
  expect(navigation.value).toEqual({ kind: 'source', account: 'a', username: 'room', anchor: 'db:t:1' })
  navigateTo.mockResolvedValue(false)
  await button('打开原消息').trigger('click'); await flushPromises()
  expect(navigation.value).toBeNull()
  expect(wrapper.find('[role=alert]').text()).toContain('未能打开原消息')
})

it('connects an extracted todo to its actual summary source', async () => {
  wrapper = mount(AiSummaryResult, { props: { account: 'a', sources: [{ ...source, source: 's1' }],
    summary: { overview: '讨论提交材料', todos: [{ text: '交材料', sources: ['s1'] }] } },
    global: { stubs: { MatterSaveDialog: { name: 'MatterSaveDialog', props: ['account', 'source', 'title'], template: '<div />' } } } })
  await button('保存事项').trigger('click')
  expect(wrapper.findComponent({ name: 'MatterSaveDialog' }).props()).toMatchObject({ account: 'a', source, title: '交材料' })
})

it('reads restored-only matters, refreshes them and requires real chat data for original source actions', async () => {
  state.account.selectedAccount.value='zip-only'; state.account.accounts=['zip-only']; state.account.chatAccounts=[];
  wrapper=mount(MattersPage); await flushPromises();
  expect(state.api.list).toHaveBeenCalledWith('zip-only');
  expect(wrapper.get('select[aria-label="应用资料账号"]').element.value).toBe('zip-only');
  await wrapper.find('.matter-row').trigger('click'); await button('打开原消息').trigger('click');
  expect(navigateTo).not.toHaveBeenCalled(); expect(wrapper.get('[role="alert"]').text()).toContain('导入对应账号的聊天数据');
  expect(button('依据此原文确认期限').element.disabled).toBe(true);
  state.api.list.mockResolvedValue([item(),item({id:'restored',title:'新恢复事项'})]);
  state.account.revisions.value={'zip-only':1}; await flushPromises(); expect(wrapper.text()).toContain('新恢复事项');
});

it('merges reminders and scheduled jobs by local date, shows partial reads and routes back to the original job', async () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2030, 0, 31, 8))
  const ts = day => new Date(2030, 0, day, 9).getTime() / 1000
  state.api.list.mockResolvedValue([item({ due_at: ts(31) })])
  const job = { account: 'a', username: 'friend', job_id: 'm1', status: 'pending', planned_at: ts(31) }
  const scheduledCalendar = vi.fn(async (account, year, month) => ({
    account, year, month, jobs: new Date(job.planned_at * 1000).getMonth() + 1 === month ? [job] : [],
  }))
  vi.stubGlobal('useApi', () => ({ scheduledCalendar }))
  wrapper = mount(MattersPage)
  await flushPromises()
  await button('月历').trigger('click')
  await flushPromises()
  const entries = () => wrapper.findAll('button.entry')
  expect(entries().map(entry => entry.text()).join()).toMatch(/09:00.*事项提醒.*交材料.*09:00.*定时消息.*friend/)
  job.planned_at = ts(32)
  const shift = async label => {
    await wrapper.get(`[aria-label="${label}"]`).trigger('click')
    await flushPromises()
  }
  await shift('下个月')
  expect(entries()).toHaveLength(1)
  expect(entries()[0].text()).toContain('定时消息')
  await shift('上个月')
  await wrapper.get('[data-day="2030-01-31"]').trigger('click')
  expect(entries()).toHaveLength(1)
  expect(entries()[0].text()).toContain('事项提醒')
  scheduledCalendar.mockRejectedValueOnce(new Error('queue locked'))
  await button('刷新').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('定时消息读取失败')
  expect(wrapper.text()).not.toContain('当天没有安排')
  expect(entries()[0].text()).toContain('交材料')
  state.api.list.mockRejectedValueOnce(new Error('reminder locked'))
  await shift('下个月')
  expect(wrapper.text()).toContain('事项提醒读取失败')
  expect(entries()).toHaveLength(1)
  await entries()[0].trigger('click')
  expect(navigation.value).toEqual({ account: 'a', username: 'friend', scheduled_job_id: 'm1' })
  expect(navigateTo).toHaveBeenCalledWith('/chat')
  expect(state.api.create).not.toHaveBeenCalled()
})

it('drops the previous account calendar even if pending reads arrive after switching back', async () => {
  const pending = []
  vi.stubGlobal('useApi', () => ({ scheduledCalendar: (account, year, month, signal) =>
    new Promise(resolve => pending.push({ signal, complete: jobs => resolve({ account, year, month, jobs }) })) }))
  wrapper = mount(MattersPage)
  await flushPromises()
  await button('月历').trigger('click')
  for (const account of ['b', 'a']) {
    state.account.selectedAccount.value = account
    await flushPromises()
  }
  expect(pending.map(x => x.signal.aborted)).toEqual([true, true, false])
  pending[2].complete([])
  pending[0].complete([{ account: 'a', username: 'stale', job_id: 'old', status: 'pending', planned_at: Date.now()/1000 }])
  await flushPromises()
  expect(wrapper.text()).not.toContain('stale')
})

it('pauses reminder milestone polling while hidden and refreshes immediately when visible again', async () => {
  vi.useFakeTimers()
  let visibilityState = 'visible'
  const descriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibilityState })
  const setVisibility = next => {
    visibilityState = next
    document.dispatchEvent(new Event('visibilitychange'))
  }
  try {
    const now = Math.floor(Date.now() / 1000)
    const current = item({ due_at: now + 10 })
    state.api.list.mockResolvedValueOnce([current])
    state.api.get.mockResolvedValueOnce({ ...current, advance_notified_revision: 1 })
      .mockResolvedValueOnce({ ...current, advance_notified_revision: 1, notified_revision: 1 })
    wrapper = mount(MattersPage)
    await flushPromises()
    await wrapper.get('.matter-row').trigger('click')

    setVisibility('hidden')
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()
    expect(state.api.get).toHaveBeenCalledTimes(0)

    setVisibility('visible')
    await flushPromises()
    expect(state.api.get).toHaveBeenCalledTimes(1)

    wrapper.unmount()
    wrapper = null
    setVisibility('hidden')
    setVisibility('visible')
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()
    expect(state.api.get).toHaveBeenCalledTimes(1)
  } finally {
    if (descriptor) Object.defineProperty(document, 'visibilityState', descriptor)
    else delete document.visibilityState
  }
})

it('filters list requests by source username, rejects mismatched sessions and forwards source signal', async () => {
  const { useMattersApi } = await vi.importActual('../composables/useMattersApi.js')
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn()
    .mockResolvedValueOnce([item()])
    .mockResolvedValueOnce([item({ source: { ...source, username: 'other-room' } })])
    .mockResolvedValueOnce(source)
  vi.stubGlobal('$fetch', fetch)
  const { signal } = new AbortController()
  const api = useMattersApi()

  const filtered = await api.list('a', { signal, username: 'room' })
  expect(filtered).toHaveLength(1)
  expect(fetch).toHaveBeenNthCalledWith(1, '/api/matters', { query: { account: 'a', username: 'room' }, signal, retry: 0 })

  await expect(api.list('a', { username: 'room' })).rejects.toThrow('事项响应与当前会话不一致')
  await expect(api.list('a', { username: '   ' })).rejects.toThrow('会话标识无效')

  await expect(api.source('a', { username: 'room', anchor: 'db:t:1' }, { signal })).resolves.toEqual(source)
  expect(fetch).toHaveBeenLastCalledWith('/api/matters/source', {
    method: 'POST',
    body: { username: 'room', anchor: 'db:t:1' },
    signal,
    query: { account: 'a' },
    retry: 0,
  })
})

it('shows masked context note, aborts in-flight loads on unmount, clears on 423 and emits change event on save', async () => {
  const changed = []
  const onChanged = event => changed.push(event.detail)
  window.addEventListener('xwechat:matters-changed', onChanged)
  try {
    state.privacy.privacyMode.value = true
    wrapper = mount(MatterSaveDialog, {
      props: { account: 'a', source, title: '跟进合同', contextNote: '来源：自动回复收件箱（待审批）· Alice' },
    })
    await flushPromises()
    const note = wrapper.get('[data-testid="matter-save-context"]')
    expect(note.text()).toContain('自动回复收件箱')
    expect(note.element.closest('.privacy-blur')).not.toBeNull()

    state.privacy.privacyMode.value = false
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(changed).toEqual([{ account: 'a', username: 'room', id: 'm1' }])
    wrapper.unmount()

    let sourceSignal
    state.api.source.mockImplementationOnce((_acc, _src, opts) => {
      sourceSignal = opts?.signal
      return new Promise(() => {})
    })
    wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
    expect(sourceSignal?.aborted).toBe(false)
    wrapper.unmount()
    expect(sourceSignal?.aborted).toBe(true)

    state.api.source.mockResolvedValueOnce(source)
    state.api.create.mockRejectedValueOnce(Object.assign(new Error('应用已锁定'), { status: 423 }))
    wrapper = mount(MatterSaveDialog, { props: { account: 'a', source } })
    await flushPromises()
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('blockquote').exists()).toBe(false)
    expect(wrapper.get('[role=alert]').text()).toContain('应用已锁定')
    expect(wrapper.get('button[type="submit"]').text()).not.toContain('正在保存')
    expect(wrapper.emitted('locked')).toHaveLength(1)
  } finally {
    window.removeEventListener('xwechat:matters-changed', onChanged)
  }
})

it('renders favorite and biz headers and provenance in MatterSaveDialog and MattersPage without fake chat jumps', async () => {
  const favSource = {
    source_kind: 'favorite',
    favorite_id: '5:9007199254740993115',
    local_id: 5,
    server_id: '9007199254740993115',
    type_label: '笔记',
    username: 'a',
    anchor: 'favorite:5:9007199254740993115',
    sender: '我',
    create_time: 1700000860,
    render_type: 'favorite',
    text: '核对安全红线与性能基线',
  }
  const bizSource = {
    source_kind: 'biz',
    username: 'gh_demo',
    anchor: 'biz:biz_message_0:Msg_gh_demo:42:0',
    biz_name: '效率周刊',
    local_id: 42,
    article_index: 0,
    sender: '效率周刊',
    create_time: 1700000700,
    render_type: 'biz_article',
    text: '本地知识库实践指南',
    url: 'https://mp.weixin.qq.com/s/demo',
  }
  state.api.source.mockResolvedValueOnce(favSource).mockResolvedValueOnce(bizSource)

  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source: { username: 'a', anchor: favSource.anchor } } })
  await flushPromises()
  expect(wrapper.get('#matter-save-title').text()).toBe('从微信收藏保存事项')
  expect(wrapper.get('[data-testid="matter-save-provenance"]').text()).toContain('5:9007199254740993115')
  wrapper.unmount()

  wrapper = mount(MatterSaveDialog, { props: { account: 'a', source: { username: 'gh_demo', anchor: bizSource.anchor } } })
  await flushPromises()
  expect(wrapper.get('#matter-save-title').text()).toBe('从公众号/服务号保存事项')
  expect(wrapper.get('[data-testid="matter-save-provenance"]').text()).toContain('效率周刊')
  wrapper.unmount()

  state.api.list.mockResolvedValueOnce([
    item({ id: 'm-fav', title: '收藏待办', source: favSource }),
    item({ id: 'm-biz', title: '公众号待办', source: bizSource }),
  ])
  wrapper = mount(MattersPage)
  await flushPromises()
  await wrapper.findAll('.matter-row')[0].trigger('click')
  expect(wrapper.text()).toContain('原收藏')
  expect(wrapper.get('[data-testid="matter-source-provenance"]').text()).toContain('5:9007199254740993115')
  expect(wrapper.findAll('button').some(b => b.text() === '查看原收藏')).toBe(true)
  expect(wrapper.findAll('button').some(b => b.text() === '打开原消息')).toBe(false)

  await wrapper.findAll('.matter-row')[1].trigger('click')
  expect(wrapper.text()).toContain('原公众号内容')
  expect(wrapper.get('[data-testid="matter-source-provenance"]').text()).toContain('效率周刊')
  expect(wrapper.findAll('button').some(b => b.text() === '打开原消息')).toBe(false)
})
