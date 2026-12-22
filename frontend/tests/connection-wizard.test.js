import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConnectionPage from '../pages/connection.vue'
import { useErrorReference } from '../composables/useErrorReference'
import { connectionSteps, keyConnectionEvidence, readConnectionEvidence, runningDirectories, sendConnectionEvidence } from '../utils/connectionWizard'
import { sha256Hex } from '../utils/nativeSendHelpers'
import { isExplicitSendRejection } from '../utils/sendReceipt'

const deps = vi.hoisted(() => ({ store: null, api: null }))
vi.mock('~/composables/useApi', () => ({ useApi: () => deps.api }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => deps.store }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => deps.privacy }))

const generation = 'generation-0123456789abcdef0123456789abcdef'
const info = (account, overrides = {}) => ({ status: 'success', account, hasDecryptedDbs: true, dbKeyPresent: false, ...overrides })
const archive = (account, overrides = {}) => ({
  account, refresh_available: false, unavailable_reason: '导入的历史记录，不连接本机微信', enabled: false,
  running: false, error: null, generation: null, revision: 0, last_success_at: null, ...overrides,
})
const live = account => archive(account, { refresh_available: true, unavailable_reason: '' })
const keyProof = (account, status = 'verified', verified_roles = ['message', 'session']) => ({ account, status, verified_roles })
const readySend = { running: true, locked: false, window_found: true, native: { ready: true, quarantined: false, account_matched: true, abi_status: 'supported' } }
let wrapper, push
const find = name => wrapper.get(`[data-testid="connection-${name}"]`)
const step = index => wrapper.get(`[data-testid="stepper-step-${index}"]`)
const select = async name => { await wrapper.get('#connection-account').setValue(name); await flushPromises() }

beforeEach(() => {
  sessionStorage.clear()
  localStorage.clear()
  deps.privacy = reactive({ privacyMode: true })
  push = vi.fn(async () => undefined)
  vi.stubGlobal('useHead', vi.fn())
  vi.stubGlobal('useRouter', () => ({ push }))
  deps.store = reactive({ accounts: ['fixture-a', 'fixture-b'], selectedAccount: 'fixture-a', loading: false, loaded: true, error: '',
    ensureLoaded: vi.fn(async () => {}), setSelectedAccount: vi.fn() })
  deps.api = {
    discoverWechat: vi.fn(async () => ({ running: true, directories: ['C:\\data\\a', 'D:\\data\\b'] })),
    getChatAccountInfo: vi.fn(async ({ account }) => info(account)),
    getSnapshotRefreshStatus: vi.fn(async ({ account }) => archive(account)),
    checkSavedDatabaseKey: vi.fn(async ({ account }) => keyProof(account)),
    getChatSendStatus: vi.fn(async () => readySend),
    sendChatMessage: vi.fn(),
    listChatSendOperations: vi.fn(),
    reviewChatSendOperation: vi.fn(),
    startSnapshotRefresh: vi.fn(() => { throw new Error('must not start snapshot') }),
    probeNativeSend: vi.fn(() => { throw new Error('must not run native probe') }),
  }
})

afterEach(() => { wrapper?.unmount(); wrapper = null; vi.unstubAllGlobals() })

const load = () => {
  wrapper = mount(ConnectionPage, { global: { stubs: { NuxtLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } } } })
}

const button = text => wrapper.findAll('button').find(b => b.text() === text)
const click = async text => { await button(text).trigger('click'); await flushPromises() }
const confirmedReceipt = data => ({ success: true, account: data.account, session: data.username,
  intent_id: data.intent_id, operation_id: 'op', content_length: data.content.length,
  status: 'server_accepted', confirmation: 'server_accepted' })
const ledger = (data, overrides = {}) => ({ status: 'success', total: 1, operations: [{
  account: data.account, username: data.username, intent_id: data.intent_id, operation_id: 'op',
  status: 'local_outgoing_observed', confirmation: 'local_outgoing_observed', attempted: true, needs_review: false,
  ...overrides,
}] })
const emptyLedger = () => ({ status: 'success', total: 0, needs_review_count: 0, operations: [] })
const connectionStorageKey = account => 'xwechat.connection.native.filehelper.' + sha256Hex(account)

describe('连接向导实发回执', () => {
  beforeEach(() => { deps.privacy.privacyMode = false })
  it('打开、常规自检与取消均不发消息，确认连点只发一次，重新打开只查原请求', async () => {
    deps.api.probeNativeSend.mockResolvedValueOnce(readySend)
    load(); await select('fixture-a')
    expect(find('listener').text()).toContain('无实时来源')
    await click('自检（不发送）')
    expect(find('probe-result').text()).toContain('状态报告为可用')
    expect(find('send-badge').text()).toBe('状态报告为可用')
    expect(step(3).attributes('data-step-status')).toBe('done')
    expect(find('receipt').text()).toBe('未测试')
    await click('测试发送')
    const preview = wrapper.get('.send-test .preview').text()
    expect(preview).toContain('fixture-a')
    expect(preview).toContain('文件传输助手（filehelper）')
    expect(preview).toContain('这是 xwechat 连接测试，仅用于核对发送回执。')
    await click('取消')
    expect(deps.api.sendChatMessage).not.toHaveBeenCalled()
    expect(localStorage.length).toBe(0)
    await click('测试发送')
    let finish
    deps.api.sendChatMessage.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const confirm = button('确认发送一次')
    await Promise.all([confirm.trigger('click'), confirm.trigger('click')])
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(data).toMatchObject({ account: 'fixture-a', username: 'filehelper', content: '这是 xwechat 连接测试，仅用于核对发送回执。' })
    expect(localStorage.getItem(localStorage.key(0))).toBe(data.intent_id)
    expect(button('测试发送')).toBeUndefined()
    finish(confirmedReceipt(data)); await flushPromises()
    expect(find('receipt').text()).toBe('服务器已受理')
    await select('fixture-b')
    expect(find('receipt').text()).toBe('未测试')
    expect(wrapper.text()).not.toContain(data.intent_id)
    wrapper.unmount()
    deps.api.listChatSendOperations.mockResolvedValueOnce(ledger(data))
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('已在微信发出')
    expect(deps.api.listChatSendOperations).toHaveBeenCalledExactlyOnceWith({ account: 'fixture-a', username: 'filehelper',
      intent_id: data.intent_id, limit: 1, signal: expect.any(AbortSignal) })
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it.each([{ account: 'fixture-b' }, { username: 'other' }, { intent_id: 'other' }, { confirmation: null },
    { status: 'outcome_unknown', needs_review: true }])('原回执未知或冲突只允许核对 %j', async change => {
    deps.api.sendChatMessage.mockRejectedValueOnce(Object.assign(new Error('secret location C:/private'), {
      code: 'WECHAT_NATIVE_SEND_UNKNOWN', stage: 'receipt.timeout', needs_review: true }))
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('等待原生回执')
    expect(wrapper.text()).not.toContain('secret')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    deps.api.listChatSendOperations.mockResolvedValue(ledger(data, change))
    await click('核对原回执')
    wrapper.unmount(); load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain(data.content)
    expect(button('测试发送')).toBeUndefined()
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it('切号后不接收旧响应，隐私模式和锁定期间不显示正文，损坏的请求编号不能触发发送', async () => {
    let finish, lock
    vi.stubGlobal('wechatDesktop', { onAppLockChanged: fn => { lock = fn; return vi.fn() }, onBackendChanging: () => vi.fn() })
    deps.api.sendChatMessage.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    await select('fixture-b')
    expect(data.signal.aborted).toBe(true)
    finish(confirmedReceipt(data)); await flushPromises()
    expect(find('receipt').text()).toBe('未测试')
    localStorage.setItem(localStorage.key(0), 'bad-key')
    await select('fixture-a')
    expect(find('receipt').text()).toContain('无法核对')
    expect(button('测试发送')).toBeUndefined()
    await select('fixture-b'); await click('测试发送')
    lock(true); await flushPromises()
    expect(wrapper.text()).not.toContain(data.content)
    lock(false); await flushPromises()
    expect(button('确认发送一次')).toBeUndefined()
    deps.privacy.privacyMode = true; await flushPromises()
    expect(button('测试发送')).toBeUndefined()
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['HTTP 400 参数拒绝', Object.assign(new Error('invalid'), { status: 400, code: 'WECHAT_NATIVE_INVALID_REQUEST' })],
    ['HTTP 422 预落库校验失败', Object.assign(new Error('unprocessable'), { status: 422 })],
    ['HTTP 423 应用锁拒绝', Object.assign(new Error('locked'), { status: 423, code: 'APP_LOCK_LOCKED' })],
    ['结构化非尝试拒绝', Object.assign(new Error('unavailable'), {
      status: 503, code: 'WECHAT_NATIVE_UNAVAILABLE', data: { submission_attempted: false }
    })],
  ])('预落库拒绝确认服务端未落库后自动清理 localStorage 且刷新不死锁：%s', async (_name, rejection) => {
    deps.api.sendChatMessage.mockRejectedValueOnce(rejection)
    deps.api.listChatSendOperations.mockResolvedValueOnce(emptyLedger())
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(deps.api.listChatSendOperations).toHaveBeenCalledExactlyOnceWith({
      account: 'fixture-a', username: 'filehelper', intent_id: data.intent_id, limit: 1, signal: expect.any(AbortSignal)
    })
    expect(localStorage.length).toBe(0)
    expect(find('receipt').text()).toBe('发送被拒绝')
    expect(button('测试发送')).toBeDefined()
    wrapper.unmount()
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('未测试')
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.listChatSendOperations).toHaveBeenCalledTimes(1)
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it('发送前网络断开后在服务端无台账时提示并需二次确认清除本机卡住记录，全程零重发', async () => {
    deps.api.sendChatMessage.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(find('receipt').text()).toBe('结果待核实')
    expect(button('测试发送')).toBeUndefined()
    expect(deps.api.listChatSendOperations).not.toHaveBeenCalled()

    deps.api.listChatSendOperations.mockResolvedValueOnce(emptyLedger())
    await click('核对原回执')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('服务端未找到发送台账，请先在微信文件传输助手核实是否实际发出')
    expect(button('测试发送')).toBeUndefined()

    // 第一步点击只进入二次确认，不直接清除记录也不发送消息
    await click('我已确认未发出，清除本机卡住记录')
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(button('测试发送')).toBeUndefined()
    await click('取消')
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(button('我已确认未发出，清除本机卡住记录')).toBeDefined()

    // 二次确认后清除本机卡住记录并解锁「测试发送」，整个恢复过程 0 次发送
    await click('我已确认未发出，清除本机卡住记录')
    await click('确认清除本机卡住记录')
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBeNull()
    expect(find('receipt').text()).toBe('未测试')
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it('应用锁 423 期间无法查账本时保留记录，解锁刷新后无台账可通过二次确认恢复且零重发', async () => {
    const lockedError = Object.assign(new Error('应用已锁定'), { status: 423, code: 'APP_LOCK_LOCKED' })
    deps.api.sendChatMessage.mockRejectedValueOnce(lockedError)
    deps.api.listChatSendOperations.mockRejectedValueOnce(lockedError)
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('APP_LOCK_LOCKED')
    expect(button('测试发送')).toBeUndefined()

    // 解锁后刷新页面，服务端无台账（total === 0）
    wrapper.unmount()
    deps.api.listChatSendOperations.mockResolvedValueOnce(emptyLedger())
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('服务端未找到发送台账，请先在微信文件传输助手核实是否实际发出')
    await click('我已确认未发出，清除本机卡住记录')
    await click('确认清除本机卡住记录')
    expect(localStorage.length).toBe(0)
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })

  it('清空数据目录后重载返回 total === 0 不会永久锁死，二次确认恢复后可重新测试发送（恢复全程零发送）', async () => {
    const staleId = 'connection-native-12345678-1234-4123-8123-123456789abc'
    localStorage.setItem(connectionStorageKey('fixture-a'), staleId)
    deps.api.listChatSendOperations.mockResolvedValueOnce(emptyLedger())
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('服务端未找到发送台账，请先在微信文件传输助手核实是否实际发出')
    expect(button('测试发送')).toBeUndefined()
    expect(deps.api.sendChatMessage).not.toHaveBeenCalled()

    await click('我已确认未发出，清除本机卡住记录')
    await click('确认清除本机卡住记录')
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBeNull()
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.sendChatMessage).not.toHaveBeenCalled()

    // 恢复后再次测试发送使用全新 intent_id 正常发送
    deps.api.sendChatMessage.mockImplementationOnce(async payload => confirmedReceipt(payload))
    await click('测试发送'); await click('确认发送一次')
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
    expect(deps.api.sendChatMessage.mock.calls[0][0].intent_id).not.toBe(staleId)
    expect(find('receipt').text()).toBe('服务器已受理')
  })

  it.each([
    ['observed_sent', '我已在微信看到发出', 'reviewed_sent', '人工核对已发出'],
    ['confirmed_not_sent', '确认未发出', 'reviewed_not_sent', '人工核对未发出'],
  ])('存在待核对台账（total === 1）时支持跳转原生发送通道设置并直接人工核销：%s', async (resolution, actionLabel, expectedStatus, expectedLabel) => {
    const openDialog = vi.fn()
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog }))
    const pendingId = 'connection-native-abcdef12-3456-4789-9abc-def012345678'
    localStorage.setItem(connectionStorageKey('fixture-a'), pendingId)
    deps.api.listChatSendOperations.mockResolvedValueOnce({
      status: 'success',
      total: 1,
      needs_review_count: 1,
      operations: [{
        account: 'fixture-a',
        username: 'filehelper',
        intent_id: pendingId,
        operation_id: 'op-pending-42',
        status: 'outcome_unknown',
        confirmation: null,
        attempted: true,
        needs_review: true,
        error_code: 'WECHAT_NATIVE_SEND_UNKNOWN',
      }],
    })
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('op-pending-42')
    expect(wrapper.find('[data-testid="connection-stuck-recovery"]').exists()).toBe(false)
    expect(button('测试发送')).toBeUndefined()

    await click('前往设置 → AI 服务 → 原生发送通道')
    expect(openDialog).toHaveBeenCalledExactlyOnceWith('auto-reply')

    // 伪造或冲突的核销响应不能解锁测试发送
    deps.api.reviewChatSendOperation.mockResolvedValueOnce({
      status: 'success',
      operation: {
        account: 'fixture-b',
        username: 'filehelper',
        intent_id: pendingId,
        operation_id: 'op-pending-42',
        status: expectedStatus,
        review_resolution: resolution,
        needs_review: false,
      },
    })
    await click(actionLabel)
    expect(find('receipt').text()).toBe('结果待核实')
    expect(button('测试发送')).toBeUndefined()

    // 有效核销回执后解锁「测试发送」，全程零发送
    deps.api.reviewChatSendOperation.mockResolvedValueOnce({
      status: 'success',
      operation: {
        account: 'fixture-a',
        username: 'filehelper',
        intent_id: pendingId,
        operation_id: 'op-pending-42',
        status: expectedStatus,
        review_resolution: resolution,
        needs_review: false,
      },
    })
    await click(actionLabel)
    expect(deps.api.reviewChatSendOperation).toHaveBeenLastCalledWith('op-pending-42', { resolution })
    expect(find('receipt').text()).toBe(expectedLabel)
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.sendChatMessage).not.toHaveBeenCalled()
  })

  it('423 实际在提交中途发生并已写待核对台账时，不自动清理 localStorage 且呈现核销入口', async () => {
    deps.api.sendChatMessage.mockRejectedValueOnce(Object.assign(new Error('locked mid-flight'), {
      status: 423, code: 'APP_LOCK_LOCKED'
    }))
    deps.api.listChatSendOperations.mockImplementationOnce(async ({ intent_id }) => ({
      status: 'success',
      total: 1,
      needs_review_count: 1,
      operations: [{
        account: 'fixture-a',
        username: 'filehelper',
        intent_id,
        operation_id: 'op-midflight-423',
        status: 'outcome_unknown',
        confirmation: null,
        attempted: true,
        needs_review: true,
        error_code: 'WECHAT_NATIVE_SEND_UNKNOWN',
      }],
    }))
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(find('receipt').text()).toBe('结果待核实')
    expect(wrapper.text()).toContain('op-midflight-423')
    expect(button('我已在微信看到发出')).toBeDefined()
    expect(button('测试发送')).toBeUndefined()
  })

  it('4xx 拒绝但服务端已落库为 not_attempted 时保留台账关联且刷新不死锁', async () => {
    deps.api.sendChatMessage.mockRejectedValueOnce(Object.assign(new Error('account mismatch'), {
      status: 409, code: 'WECHAT_NATIVE_ACCOUNT_CHANGED'
    }))
    deps.api.listChatSendOperations.mockImplementation(async ({ intent_id }) => ({
      status: 'success',
      total: 1,
      needs_review_count: 0,
      operations: [{
        account: 'fixture-a',
        username: 'filehelper',
        intent_id,
        operation_id: 'op-not-attempted-1',
        status: 'not_attempted',
        confirmation: null,
        attempted: false,
        needs_review: false,
        error_code: 'WECHAT_NATIVE_ACCOUNT_CHANGED',
      }],
    }))
    load(); await select('fixture-a')
    await click('测试发送'); await click('确认发送一次')
    const [data] = deps.api.sendChatMessage.mock.calls[0]
    expect(localStorage.getItem(connectionStorageKey('fixture-a'))).toBe(data.intent_id)
    expect(find('receipt').text()).toBe('发送被拒绝')
    expect(wrapper.text()).toContain('WECHAT_NATIVE_ACCOUNT_CHANGED')
    expect(button('测试发送')).toBeDefined()

    wrapper.unmount()
    load(); await select('fixture-a')
    expect(find('receipt').text()).toBe('发送被拒绝')
    expect(button('测试发送')).toBeDefined()
    expect(deps.api.sendChatMessage).toHaveBeenCalledTimes(1)
  })
})

it('classifies explicit send rejections fail-closed for unknown/network/attempted errors', () => {
  expect(isExplicitSendRejection({ status: 400, code: 'WECHAT_NATIVE_INVALID_REQUEST' })).toBe(true)
  expect(isExplicitSendRejection({ status: 403 })).toBe(true)
  expect(isExplicitSendRejection({ status: 422 })).toBe(true)
  expect(isExplicitSendRejection({ status: 423, code: 'APP_LOCK_LOCKED' })).toBe(true)
  expect(isExplicitSendRejection({ status: 409, code: 'WECHAT_NATIVE_SEND_REJECTED', submission_attempted: true })).toBe(true)
  expect(isExplicitSendRejection({ status: 503, data: { submission_attempted: false } })).toBe(true)
  expect(isExplicitSendRejection({ status: 500, data: { ledger_persisted: false } })).toBe(true)
  expect(isExplicitSendRejection({ data: { status: 'not_attempted' } })).toBe(true)
  expect(isExplicitSendRejection(new TypeError('Failed to fetch'))).toBe(false)
  expect(isExplicitSendRejection({ status: 408 })).toBe(false)
  expect(isExplicitSendRejection({ status: 499 })).toBe(false)
  expect(isExplicitSendRejection({ status: 500 })).toBe(false)
  expect(isExplicitSendRejection({ status: 503 })).toBe(false)
  expect(isExplicitSendRejection({ status: 409, data: { needs_review: true } })).toBe(false)
  expect(isExplicitSendRejection({ status: 409, code: 'WECHAT_NATIVE_SEND_UNKNOWN' })).toBe(false)
  expect(isExplicitSendRejection({ status: 409, code: 'WECHAT_FRIEND_OUTCOME_UNKNOWN' })).toBe(false)
  expect(isExplicitSendRejection({ status: 409, data: { submission_attempted: true } })).toBe(false)
  expect(isExplicitSendRejection({ status: 503, data: { submission_attempted: false, needs_review: true } })).toBe(false)
})

describe('connection wizard', () => {
  it('ends a stalled directory check and allows an explicit retry without losing cancellation', async () => {
    const deadline = new AbortController()
    const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValueOnce(deadline.signal)
    deps.api.discoverWechat.mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
      signal.addEventListener('abort', () => reject(new Error('fetch failed', { cause: signal.reason })))
    }))
    try {
      load()
      await find('discover').trigger('click')
      expect(find('discover').element.disabled).toBe(true)
      expect(timeout).toHaveBeenCalledWith(15_000)
      deadline.abort(new DOMException('timeout', 'TimeoutError'))
      await flushPromises()
      expect(wrapper.text()).toMatch(/检测.*超时.*后端/)
      expect(find('discover').element.disabled).toBe(false)
      expect(deps.api.discoverWechat).toHaveBeenCalledTimes(1)
      await find('discover').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('发现 2 个候选目录')
    } finally {
      timeout.mockRestore()
    }
  })

  it('times out a pending snapshot read and requires a fresh read to enter chat', async () => {
    const deadline = new AbortController()
    const timeout = vi.spyOn(AbortSignal, 'timeout').mockReturnValueOnce(deadline.signal)
    deps.api.getSnapshotRefreshStatus.mockImplementationOnce(({ signal }) => new Promise((_, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason))
    }))
    try {
      load(); await select('fixture-a')
      expect(find('read-badge').text()).toBe('检查中')
      deadline.abort(new DOMException('timeout', 'TimeoutError'))
      await flushPromises()
      expect(find('read').text()).toMatch(/检测.*超时.*后端/)
      expect(find('open-chat').element.disabled).toBe(true)
      expect(deps.api.getSnapshotRefreshStatus).toHaveBeenCalledTimes(1)
      await find('check-read').trigger('click'); await flushPromises()
      expect(find('read-badge').text()).toBe('本地可读')
    } finally {
      timeout.mockRestore()
    }
  })

  it('does not require an existing account or repeat the scan after finding directories on first use', async () => {
    deps.store.accounts = []
    load(); await flushPromises()
    await find('discover').trigger('click'); await flushPromises()
    expect(step(0).text()).toContain('选择目录或已有账号')
    expect(find('no-accounts').text()).not.toContain('请检测')
    expect(find('use-directory').isVisible()).toBe(true)
  })

  it('offers live directories only on request and hands off just the confirmed directory', async () => {
    load(); await flushPromises()
    expect(deps.api.discoverWechat).not.toHaveBeenCalled()
    await find('discover').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('发现 2 个候选目录')
    expect(wrapper.get('li .privacy-blur').text()).toBe('C:\\data\\a\\db_storage')
    expect(push).not.toHaveBeenCalled()
    await wrapper.findAll('[data-testid="connection-use-directory"]')[1].trigger('click'); await flushPromises()
    expect(push).toHaveBeenCalledExactlyOnceWith('/decrypt')
    expect(JSON.parse(sessionStorage.getItem('selectedAccount'))).toEqual({ data_dir: 'D:\\data\\b' })
    expect(deps.store.setSelectedAccount).not.toHaveBeenCalled()
    expect(deps.api.checkSavedDatabaseKey).not.toHaveBeenCalled()
    expect(deps.api.probeNativeSend).not.toHaveBeenCalled()
  })

  it('distinguishes no process, no directory and errors; removes a failed handoff', async () => {
    deps.api.discoverWechat.mockResolvedValueOnce({ running: false, directories: [] })
      .mockResolvedValueOnce({ running: true, directories: [] }).mockRejectedValueOnce(new Error('无权检测'))
    load()
    for (const label of ['未发现微信', '未确认资料目录', '无权检测']) {
      await find('discover').trigger('click'); await flushPromises()
      expect(wrapper.text()).toContain(label)
      expect(step(0).attributes('data-step-status')).toBe(label === '无权检测' ? 'error' : 'warning')
      expect(wrapper.find('li').exists()).toBe(false)
    }
    push.mockRejectedValueOnce(new Error('导航失败'))
    await find('discover').trigger('click'); await flushPromises()
    await find('use-directory').trigger('click'); await flushPromises()
    expect(sessionStorage.getItem('selectedAccount')).toBeNull()
    expect(wrapper.text()).toContain('导航失败')
  })

  it('does not mistake a directory lookup for a bound account or reset evidence on failure', async () => {
    load()
    await select('fixture-a')
    deps.api.discoverWechat.mockRejectedValueOnce(Object.assign(new Error('权限不一致'), { code: 'WECHAT_DISCOVERY_DENIED' }))
    await find('discover').trigger('click'); await flushPromises()
    expect(step(0).text()).toContain('无实时来源')
    expect(find('read-badge').text()).toBe('本地可读')
    expect(find('send-badge').text()).toContain('未检查')
    expect(wrapper.text()).toContain('权限不一致')
  })

  it('checks an account just once when refreshing a previously failed account list', async () => {
    load(); await select('fixture-a')
    deps.store.accounts = []
    deps.store.error = '列表暂不可用'
    await flushPromises()
    deps.store.ensureLoaded.mockImplementationOnce(async () => {
      deps.store.error = ''
      deps.store.accounts = ['fixture-a']
    })
    deps.api.getChatAccountInfo.mockClear()
    await wrapper.findAll('button').find(btn => btn.text() === '刷新账号列表').trigger('click')
    await flushPromises()
    expect(deps.api.getChatAccountInfo).toHaveBeenCalledTimes(1)
    expect(find('read-badge').text()).toBe('本地可读')
  })

  it('routes a reported failure to the exact offline guide even when identity is unknown', async () => {
    const guide = useErrorReference()
    deps.api.getChatSendStatus.mockResolvedValueOnce({ ...readySend, native: {
      ...readySend.native, ready: false, account_matched: null, abi_status: 'unsupported',
      error_code: 'WECHAT_NATIVE_ABI_UNSUPPORTED', detail: 'PRIVATE status detail',
    } })
    load(); await select('fixture-a')
    await find('check-send').trigger('click'); await flushPromises()
    expect(find('send-badge').text()).toContain('版本')
    expect(find('send').text()).not.toContain('PRIVATE')
    await find('send').get('[data-testid="error-notice-guide-btn"]').trigger('click')
    expect(guide.request.value).toEqual({ query: 'WECHAT_NATIVE_ABI_UNSUPPORTED' })
    guide.closeErrorReference()
    expect(deps.api.getChatSendStatus).toHaveBeenCalledTimes(1)
    expect(deps.api.probeNativeSend).not.toHaveBeenCalled()
    await select('fixture-b')
    expect(find('send').find('[data-testid="error-notice-guide-btn"]').exists()).toBe(false)
  })

  it('does not retain directory results across a change of account', async () => {
    let done
    deps.api.discoverWechat.mockImplementationOnce(() => new Promise(resolve => { done = resolve }))
    load(); await find('discover').trigger('click')
    await select('fixture-a')
    expect(deps.api.discoverWechat.mock.calls[0][0].signal.aborted).toBe(true)
    done({ running: true, directories: ['D:\\PRIVATE'] }); await flushPromises()
    expect(wrapper.text()).not.toContain('PRIVATE')
    expect(find('discover').element.disabled).toBe(false)
  })

  it('requires a confirmed account, permits browsing imported records, and never treats import as live syncing or send readiness', async () => {
    load(); await flushPromises()
    expect(wrapper.get('#connection-account').element.value).toBe('')
    expect(deps.api.getChatAccountInfo).not.toHaveBeenCalled()
    expect(deps.api.getChatSendStatus).not.toHaveBeenCalled()
    await select('fixture-a')
    expect(find('read-badge').text()).toBe('本地可读')
    expect(find('send-badge').text()).toBe('未检查，与读取独立')
    expect(step(0).attributes('data-step-status')).toBe('warning')
    expect(step(2).attributes('data-step-status')).toBe('warning')
    expect(find('read').text()).toContain('导入的历史记录，不连接本机微信')
    expect(find('check-key').element.disabled).toBe(true)
    expect(deps.api.checkSavedDatabaseKey).not.toHaveBeenCalled()
    expect(wrapper.get('#connection-account').classes()).toContain('privacy-blur')
    await find('open-chat').trigger('click'); await flushPromises()
    expect(deps.store.setSelectedAccount).toHaveBeenCalledExactlyOnceWith('fixture-a')
    expect(push).toHaveBeenCalledExactlyOnceWith('/chat')
    expect(deps.api.startSnapshotRefresh).not.toHaveBeenCalled()
    expect(deps.api.probeNativeSend).not.toHaveBeenCalled()
  })

  it('shows the saved-key and published-state boundaries independently of a report-only send status', async () => {
    deps.api.getChatAccountInfo.mockResolvedValue(info('fixture-b', { dbKeyPresent: true }))
    deps.api.getSnapshotRefreshStatus.mockResolvedValue(archive('fixture-b', {
      refresh_available: true, unavailable_reason: '', generation, revision: 4, last_success_at: '2026-12-10T22:00:00Z',
    }))
    load(); await select('fixture-b')
    expect(step(0).attributes('data-step-status')).toBe('done')
    expect(step(1).attributes('data-step-status')).toBe('warning')
    expect(find('read').text()).toContain('已保存，未重新校验')
    expect(step(2).attributes('data-step-status')).toBe('done')
    expect(find('read').text()).toContain('持续同步：未开启')
    expect(deps.api.getChatSendStatus).not.toHaveBeenCalled()
    await find('check-send').trigger('click'); await flushPromises()
    expect(deps.api.getChatSendStatus).toHaveBeenCalledExactlyOnceWith({ account: 'fixture-b', signal: expect.any(AbortSignal) })
    expect(find('send-badge').text()).toBe('状态报告为可用')
    expect(deps.api.probeNativeSend).not.toHaveBeenCalled()
  })

  it('checks a bound saved key only on request and does not change reading or sending readiness', async () => {
    deps.api.getChatAccountInfo.mockImplementation(async ({ account }) => info(account, { dbKeyPresent: account === 'fixture-b' }))
    deps.api.getSnapshotRefreshStatus.mockImplementation(async ({ account }) => live(account))
    load(); await select('fixture-a')
    expect(find('check-key').element.disabled).toBe(true)
    await select('fixture-b')
    expect(find('check-key').element.disabled).toBe(false)
    expect(deps.api.checkSavedDatabaseKey).not.toHaveBeenCalled()
    expect(find('key-result').text()).toBe('已保存，未重新校验')

    await find('check-key').trigger('click'); await flushPromises()
    expect(deps.api.checkSavedDatabaseKey).toHaveBeenCalledExactlyOnceWith({ account: 'fixture-b', signal: expect.any(AbortSignal) })
    expect(find('key-result').text()).toBe('消息库与会话库首页已校验')
    expect(step(1).attributes('data-step-status')).toBe('done')
    expect(find('read-badge').text()).toBe('本地可读')
    expect(find('send-badge').text()).toBe('未检查，与读取独立')
    expect(deps.api.startSnapshotRefresh).not.toHaveBeenCalled()

    await find('check-read').trigger('click'); await flushPromises()
    expect(find('key-result').text()).toBe('已保存，未重新校验')
    expect(deps.api.checkSavedDatabaseKey).toHaveBeenCalledTimes(1)
  })

  it('ignores key responses superseded by account changes or rechecking read status', async () => {
    const finish = []
    deps.api.getChatAccountInfo.mockImplementation(async ({ account }) => info(account, { dbKeyPresent: true }))
    deps.api.getSnapshotRefreshStatus.mockImplementation(async ({ account }) => live(account))
    deps.api.checkSavedDatabaseKey.mockImplementation(() => new Promise(resolve => finish.push(resolve)))
    load(); await select('fixture-a')
    await find('check-key').trigger('click')
    await select('fixture-b')
    expect(deps.api.checkSavedDatabaseKey.mock.calls[0][0].signal.aborted).toBe(true)
    finish[0](keyProof('fixture-a')); await flushPromises()
    expect(find('key-result').text()).toBe('已保存，未重新校验')

    await find('check-key').trigger('click')
    await find('check-read').trigger('click')
    expect(deps.api.checkSavedDatabaseKey.mock.calls[1][0].signal.aborted).toBe(true)
    finish[1](keyProof('fixture-b')); await flushPromises()
    expect(find('key-result').text()).toBe('已保存，未重新校验')

    await find('check-key').trigger('click')
    wrapper.unmount(); wrapper = null
    expect(deps.api.checkSavedDatabaseKey.mock.calls[2][0].signal.aborted).toBe(true)
    finish[2](keyProof('fixture-b')); await flushPromises()
  })

  it('reports mismatch independently and rejects a forged success', async () => {
    deps.api.getChatAccountInfo.mockResolvedValue(info('fixture-a', { dbKeyPresent: true }))
    deps.api.getSnapshotRefreshStatus.mockResolvedValue(live('fixture-a'))
    deps.api.checkSavedDatabaseKey.mockResolvedValueOnce(keyProof('fixture-a', 'mismatch', ['session']))
      .mockResolvedValueOnce({ ...keyProof('fixture-b'), secret: 'PRIVATE' })
    load(); await select('fixture-a')
    await find('check-key').trigger('click'); await flushPromises()
    expect(find('key-result').text()).toContain('不匹配')
    expect(find('read').text()).toContain('核对账号')
    expect(step(1).attributes('data-step-status')).toBe('error')
    expect(find('open-chat').element.disabled).toBe(false)
    await find('check-key').trigger('click'); await flushPromises()
    expect(find('key-result').text()).toBe('密钥校验失败')
    expect(find('read').text()).toContain('密钥校验响应缺少有效的账号、状态或库角色')
    expect(find('read').text()).not.toContain('PRIVATE')
    expect(find('read-badge').text()).toBe('本地可读')
    expect(find('send-badge').text()).toBe('未检查，与读取独立')
  })

  it('rejects stale read and send responses even if the old requests resolve after switching', async () => {
    let finishRead, finishSend
    deps.api.getSnapshotRefreshStatus.mockImplementation(({ account }) => account === 'fixture-a'
      ? new Promise(resolve => { finishRead = resolve }) : Promise.resolve(archive(account)))
    deps.api.getChatAccountInfo.mockImplementation(async ({ account }) => info(account, { hasDecryptedDbs: account === 'fixture-a' }))
    deps.api.getChatSendStatus.mockImplementation(() => new Promise(resolve => { finishSend = resolve }))
    load(); await select('fixture-a')
    await find('check-send').trigger('click')
    await select('fixture-b')
    expect(deps.api.getSnapshotRefreshStatus.mock.calls[0][0].signal.aborted).toBe(true)
    expect(deps.api.getChatSendStatus.mock.calls[0][0].signal.aborted).toBe(true)
    finishRead(archive('fixture-a')); finishSend(readySend); await flushPromises()
    expect(find('read-badge').text()).toBe('本地不可读')
    expect(find('send-badge').text()).toBe('未检查，与读取独立')
    expect(find('open-chat').element.disabled).toBe(true)
    expect(deps.store.setSelectedAccount).not.toHaveBeenCalled()
  })

  it('reports a mismatched account and allows retry without exposing the private response object', async () => {
    deps.api.getSnapshotRefreshStatus.mockResolvedValueOnce(archive('another-account', { source_path: 'private directory' }))
    load(); await select('fixture-a')
    expect(find('read-badge').text()).toBe('检查失败')
    expect(find('read').text()).toContain('读取通道响应缺少有效的账号或快照状态')
    expect(find('read').text()).not.toContain('private directory')
    expect(find('open-chat').element.disabled).toBe(true)
    await find('check-read').trigger('click'); await flushPromises()
    expect(find('read-badge').text()).toBe('本地可读')
  })
})

it('rejects inconsistent or unsafe directory evidence without echoing it', () => {
  for (const directories of [['relative'], ['C:\\..\\secret'], ['\\\\host\\user'], ['D:\\a', 'd:\\A'], ['C:\\'], [1]]) {
    expect(() => runningDirectories({ running: true, directories })).toThrow('微信目录检测响应无效')
  }
  expect(() => runningDirectories({ running: false, directories: ['D:\\user'] })).toThrow()
  expect(() => runningDirectories({ running: true, directories: [], key: 'PRIVATE' })).toThrow()
})

it('accepts only known, internally consistent key evidence', () => {
  expect(keyConnectionEvidence('a', keyProof('a', 'verified', ['session', 'message'])).status).toBe('done')
  for (const status of ['missing_role', 'unsupported']) {
    expect(keyConnectionEvidence('a', keyProof('a', status, ['message'])).status).toBe('warning')
  }
  for (const invalid of [
    { account: 'a', status: 'verified' },
    keyProof('a', 'verified', ['message']),
    keyProof('a', 'verified', ['message', 'message']),
    keyProof('a', 'verified', ['message', 'private-file.db']),
    keyProof('a', 'mismatch'),
    keyProof('a', 'toString', []),
    { ...keyProof('a'), key: 'PRIVATE' },
  ]) {
    expect(() => keyConnectionEvidence('a', invalid)).toThrow('密钥校验响应缺少有效的账号、状态或库角色')
  }
})

it('keeps working and error states separate from previously published data', () => {
  const result = readConnectionEvidence('a', info('a', { hasDecryptedDbs: false }), archive('a', { running: true }))
  expect(connectionSteps({ read: { result }, send: {} })[2]).toMatchObject({ status: 'active', subtitle: '同步中，未确认可读' })
  const failed = { ...result, readable: true, published: true, refreshFailure: { message: 'disk full', code: 'snapshot_refresh_failed' } }
  expect(connectionSteps({ read: { result: failed }, send: {} })[2]).toMatchObject({ status: 'error', subtitle: '现有资料可读，同步失败' })
  expect(() => readConnectionEvidence('a', info('a'), archive('a', { generation }))).toThrow(/有效/)
  expect(() => readConnectionEvidence('a', info('a'), archive('a', { revision: 1 }))).toThrow(/有效/)
  expect(() => readConnectionEvidence('a', info('a'), archive('a', { error: { message: 'bad', code: { private: 1 } } }))).toThrow(/有效/)
})

it('never marks send ready for a locked window, unknown account match, or quarantined channel', () => {
  expect(sendConnectionEvidence({ ...readySend, locked: true }).status).toBe('warning')
  expect(sendConnectionEvidence({ ...readySend, native: { ...readySend.native, abi_status: 'unverified' } }).status).not.toBe('done')
  expect(sendConnectionEvidence({ ...readySend, native: { ...readySend.native, error_code: 'WECHAT_NATIVE_UNAVAILABLE' } }).status).not.toBe('done')
  expect(sendConnectionEvidence({ ...readySend, native: { ...readySend.native, account_matched: null } }).status).toBe('warning')
  expect(sendConnectionEvidence({ ...readySend, native: { ...readySend.native, quarantined: true } }).status).toBe('error')
  expect(() => sendConnectionEvidence({ ...readySend, native: { ready: 'yes' } })).toThrow(/状态字段/)
  expect(() => sendConnectionEvidence({ ...readySend, native: { ...readySend.native, error_code: false } })).toThrow(/状态字段/)
})
