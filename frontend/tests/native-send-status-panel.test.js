import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import NativeSendStatusPanel from '../components/NativeSendStatusPanel.vue'
import { useApi } from '../composables/useApi'

const readyStatus = (overrides = {}) => {
  const { native: nativeOverrides, ...rest } = overrides
  return {
    running: true,
    pid: 4321,
    window_found: true,
    hwnd: 98765,
    locked: false,
    ...rest,
    native: {
      ready: true,
      wechat_version: '4.1.15.13',
      abi_status: 'supported',
      account_matched: true,
      quarantined: false,
      can_quote: true,
      can_mention_members: true,
      can_send_group: true,
      can_accept_friend: true,
      detail: '原生通道状态正常',
      ...(nativeOverrides || {}),
    },
  }
}

const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

let wrapper
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const mountPanel = ({ status = readyStatus(), probeResult = readyStatus(), account = 'wxid_demo' } = {}) => {
  const api = {
    getChatSendStatus: vi.fn().mockResolvedValue(status),
    probeNativeSend: vi.fn().mockResolvedValue(probeResult),
  }
  wrapper = mount(NativeSendStatusPanel, { props: { api, account } })
  return api
}

describe('原生发送通道状态面板', () => {
  it.each([
    ['未运行', { running: false }],
    ['系统锁定', { locked: true }],
    ['窗口缺失', { window_found: false }],
    ['账号未知', { native: { account_matched: null } }],
    ['账号不匹配', { native: { account_matched: false } }],
    ['通道未就绪', { native: { ready: false } }],
    ['未适配', { native: { abi_status: 'unsupported' } }],
    ['有错误码', { native: { error_code: 'WECHAT_NATIVE_UNAVAILABLE' } }],
  ])('%s 时即使能力标记为真也不能显示自检通过', async (_, fields) => {
    const result = readyStatus(fields)
    mountPanel({ status: result, probeResult: result })
    await flushPromises()
    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).toBe('未就绪')
    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('未就绪')
    for (const key of ['text', 'quote', 'mention', 'friend']) {
      expect(wrapper.get(`[data-testid="native-cap-${key}"]`).text()).toContain('不可用')
    }
  })

  it('拒绝缺失或非布尔能力标记，不把字符串当作好友通道通过', async () => {
    const api = mountPanel({ status: readyStatus({ native: { can_send_group: undefined } }) })
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('能力')
    api.probeNativeSend.mockResolvedValueOnce(readyStatus({ native: { can_accept_friend: 'false' } }))
    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('能力')
    expect(wrapper.find('[data-testid="native-send-status-card"]').exists()).toBe(false)
  })

  it('未选择账号时不发起通道自检，也不把无归属状态视作账号匹配', async () => {
    const api = mountPanel({ account: '' })
    await flushPromises()
    const button = wrapper.get('[data-testid="native-send-probe-btn"]')
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    expect(api.probeNativeSend).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).not.toBe('通道就绪')
    expect(wrapper.get('[data-testid="native-send-account-match"]').text()).not.toBe('已匹配')
  })

  it('文字就绪并不代表好友通过能力已核对，矛盾的描述也不算通过', async () => {
    mountPanel({
      status: readyStatus({ native: { account_matched: false } }),
      probeResult: readyStatus({ native: { can_accept_friend: false } }),
    })
    await flushPromises()
    expect(wrapper.text()).not.toContain('原生通道状态正常')
    expect(wrapper.get('[data-testid="native-send-detail"]').text()).toContain('账号不匹配')
    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="native-cap-friend"]').text()).toContain('不可用')
    expect(wrapper.get('[role="alert"]').text()).toContain('好友验证能力未确认')
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)
  })

  it('重新检查及刷新失败后不残留旧的通过提示和可用能力', async () => {
    const api = mountPanel()
    await flushPromises()
    const check = wrapper.get('[data-testid="native-send-probe-btn"]')
    await check.trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="native-send-notice"]').text()).toContain('未发送任何消息')
    api.getChatSendStatus.mockRejectedValueOnce(new Error('状态读取失败'))
    await wrapper.get('[data-testid="native-send-refresh-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)
    await check.trigger('click')
    await flushPromises()
    api.probeNativeSend.mockRejectedValueOnce(new Error('自检响应丢失'))
    await check.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('自检响应丢失')
    expect(wrapper.find('[data-testid="native-send-status-card"]').exists()).toBe(false)
    expect(wrapper.emitted('status-change').at(-1)[0].status).toBeNull()
  })

  it('挂载后读取原生状态并展示版本、ABI、账号匹配、隔离状态、四项能力与风险说明', async () => {
    const api = mountPanel()
    await flushPromises()

    expect(api.getChatSendStatus).toHaveBeenCalledExactlyOnceWith({ account: 'wxid_demo' })
    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).toBe('通道就绪')
    expect(wrapper.get('[data-testid="native-send-process"]').text()).toContain('PID 4321')
    expect(wrapper.get('[data-testid="native-send-version"]').text()).toBe('4.1.15.13')
    expect(wrapper.get('[data-testid="native-send-abi"]').text()).toBe('已适配')
    expect(wrapper.get('[data-testid="native-send-account-match"]').text()).toBe('已匹配')
    expect(wrapper.get('[data-testid="native-send-quarantined"]').text()).toBe('正常')

    expect(wrapper.get('[data-testid="native-cap-text"]').text()).toContain('文字：可用')
    expect(wrapper.get('[data-testid="native-cap-quote"]').text()).toContain('引用：可用')
    expect(wrapper.get('[data-testid="native-cap-mention"]').text()).toContain('群@：可用')
    expect(wrapper.get('[data-testid="native-cap-friend"]').text()).toContain('好友通过：可用')

    const risk = wrapper.get('[data-testid="native-send-risk-notice"]').text()
    expect(risk).toContain('Frida')
    expect(risk).toContain('原生注入发送暂不支持图片与文件，请直接在微信客户端发送')
    expect(risk).toContain('outcome_unknown')
    expect(risk).toContain('重启微信')

    expect(wrapper.get('[data-testid="native-send-probe-btn"]').text()).toBe('检测原生发送通道（不发消息）')
  })

  it('点击只读通道检测按钮展示加载状态，防止重复并发，成功后显示就绪提示', async () => {
    const pending = deferred()
    const api = mountPanel({
      status: readyStatus({
        native: { ready: false, abi_status: 'not_checked', account_matched: null, can_quote: false, can_mention_members: false, can_accept_friend: false, detail: '' },
      }),
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).toBe('未就绪')

    api.probeNativeSend.mockReturnValueOnce(pending.promise)
    const probeBtn = wrapper.get('[data-testid="native-send-probe-btn"]')
    await probeBtn.trigger('click')
    await probeBtn.trigger('click')

    expect(api.probeNativeSend).toHaveBeenCalledExactlyOnceWith({ account: 'wxid_demo' })
    expect(probeBtn.attributes('disabled')).toBeDefined()
    expect(probeBtn.attributes('aria-busy')).toBe('true')
    expect(probeBtn.text()).toContain('检测')

    pending.resolve(readyStatus())
    await flushPromises()

    expect(probeBtn.attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).toBe('通道就绪')
    expect(wrapper.get('[data-testid="native-send-notice"]').text()).toContain('未发送任何消息')
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('进程被隔离时显示隔离告警并禁用所有能力，自检不伪装成功', async () => {
    const quarantined = readyStatus({
      native: {
        ready: false,
        quarantined: true,
        abi_status: 'matched',
        account_matched: true,
        can_quote: true,
        can_mention_members: true,
        can_accept_friend: true,
        detail: '上一次会话卸载超时',
      },
    })
    const api = mountPanel({ status: quarantined, probeResult: quarantined })
    await flushPromises()

    expect(wrapper.get('[data-testid="native-send-summary-badge"]').text()).toBe('已隔离')
    expect(wrapper.get('[data-testid="native-send-quarantined"]').text()).toContain('已隔离')
    for (const key of ['text', 'quote', 'mention', 'friend']) {
      expect(wrapper.get(`[data-testid="native-cap-${key}"]`).text()).toContain('不可用')
    }

    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('已隔离')
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)
  })

  it('通道检测返回未就绪或后端报错时展示明确错误，绝不伪装通过', async () => {
    const api = mountPanel({
      probeResult: readyStatus({
        native: { ready: false, abi_status: 'unsupported', account_matched: false, detail: '当前微信版本未在适配列表中' },
      }),
    })
    await flushPromises()

    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="native-send-abi"]').text()).toBe('不支持当前版本')
    expect(wrapper.get('[data-testid="native-send-account-match"]').text()).toBe('未匹配')
    expect(wrapper.get('[role="alert"]').text()).toContain('当前微信版本未在适配列表中')
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)

    api.probeNativeSend.mockRejectedValueOnce({ code: 'WECHAT_NATIVE_UNAVAILABLE', message: 'Frida 运行时不可用' })
    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_UNAVAILABLE')
    expect(wrapper.get('[role="alert"]').text()).toContain('Frida 运行时不可用')
  })

  it('非法状态响应报错且不展示伪造默认值', async () => {
    mountPanel({ status: { running: true } })
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('native')
    expect(wrapper.find('[data-testid="native-send-status-card"]').exists()).toBe(false)
  })

  it('切换账号时重新加载并忽略旧账号的迟到响应', async () => {
    const oldReq = deferred()
    const newReq = deferred()
    const api = {
      getChatSendStatus: vi.fn()
        .mockReturnValueOnce(oldReq.promise)
        .mockReturnValueOnce(newReq.promise),
      probeNativeSend: vi.fn(),
    }
    wrapper = mount(NativeSendStatusPanel, { props: { api, account: 'account-a' } })
    expect(api.getChatSendStatus).toHaveBeenCalledWith({ account: 'account-a' })

    await wrapper.setProps({ account: 'account-b' })
    expect(api.getChatSendStatus).toHaveBeenCalledWith({ account: 'account-b' })

    newReq.resolve(readyStatus({ native: { wechat_version: '4.1.15.13', detail: '账号B状态' } }))
    await flushPromises()
    oldReq.resolve(readyStatus({ native: { wechat_version: '4.0.0.0', detail: '过期账号A状态' } }))
    await flushPromises()

    expect(wrapper.get('[data-testid="native-send-detail"]').text()).toBe('账号B状态')
    expect(wrapper.get('[data-testid="native-send-version"]').text()).toBe('4.1.15.13')
  })

  it('通道自检在途时切换账号会作废旧自检并拉取新账号状态', async () => {
    const oldProbe = deferred()
    const nextStatus = deferred()
    const api = {
      getChatSendStatus: vi.fn()
        .mockResolvedValueOnce(readyStatus({ native: { detail: '账号A初始状态' } }))
        .mockReturnValueOnce(nextStatus.promise),
      probeNativeSend: vi.fn().mockReturnValueOnce(oldProbe.promise),
    }
    wrapper = mount(NativeSendStatusPanel, { props: { api, account: 'account-a' } })
    await flushPromises()

    await wrapper.get('[data-testid="native-send-probe-btn"]').trigger('click')
    expect(api.probeNativeSend).toHaveBeenCalledExactlyOnceWith({ account: 'account-a' })
    expect(wrapper.get('[data-testid="native-send-probe-btn"]').attributes('aria-busy')).toBe('true')

    await wrapper.setProps({ account: 'account-b' })
    expect(api.getChatSendStatus).toHaveBeenCalledTimes(2)
    expect(api.getChatSendStatus).toHaveBeenLastCalledWith({ account: 'account-b' })
    expect(wrapper.find('[data-testid="native-send-status-card"]').exists()).toBe(false)

    oldProbe.resolve(readyStatus({ native: { detail: '过期账号A自检结果' } }))
    await flushPromises()
    expect(wrapper.find('[data-testid="native-send-status-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="native-send-notice"]').exists()).toBe(false)

    nextStatus.resolve(readyStatus({ native: { detail: '账号B最新状态' } }))
    await flushPromises()
    expect(wrapper.get('[data-testid="native-send-detail"]').text()).toBe('账号B最新状态')
    expect(wrapper.get('[data-testid="native-send-probe-btn"]').attributes('disabled')).toBeUndefined()
  })
})

describe('useApi 原生发送与好友验证接口', () => {
  it.each([
    { session: 'other' }, { operation_id: ' ' }, { intent_id: 'different' },
    { status: undefined }, { confirmation: undefined }, { account: 'other' }
  ])('拒绝与发送请求不符的回执 %j，且不使用该操作 ID', async (fields) => {
    setActivePinia(createPinia())
    vi.stubGlobal('useApiBase', () => 'http://127.0.0.1:10392/api')
    const fetch = vi.fn().mockResolvedValue({
      success: true, session: 'peer', operation_id: 'op1', intent_id: 'i1',
      status: 'server_accepted', confirmation: 'server_accepted', ...fields
    })
    vi.stubGlobal('$fetch', fetch)
    const result = useApi().sendChatMessage({ account: 'a', username: 'peer', intent_id: 'i1', content: 'test' })
    await expect(result).rejects.toMatchObject({ code: 'WECHAT_SEND_UNCONFIRMED', needs_review: true })
    await expect(result).rejects.not.toHaveProperty('operation_id')
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('已移除旧发送模式接口并正确调用原生发送、状态查询、通道探测与好友通过接口', async () => {
    setActivePinia(createPinia())
    vi.stubGlobal('useApiBase', () => 'http://127.0.0.1:10392/api')
    const mockFetch = vi.fn().mockResolvedValue({ ok: true })
    vi.stubGlobal('$fetch', mockFetch)

    const client = useApi()
    expect(client.getChatSendMode).toBeUndefined()
    expect(client.setChatSendMode).toBeUndefined()
    expect(typeof client.probeNativeSend).toBe('function')
    expect(typeof client.probeFriendAccept).toBe('function')
    expect(typeof client.acceptFriendVerification).toBe('function')

    const sampleQuote = {
      message_key: 'msg-key-1',
      server_id: '12345',
      local_id: 42,
      create_time: 1700000000,
      local_type: 1,
      author_id: 'wxid_xm',
      display_name: '小明',
      text: '原消息正文',
      fingerprint: 'a'.repeat(64),
    }
    mockFetch.mockResolvedValueOnce({
      success: true, session: 'room@chatroom', operation_id: 'op1', intent_id: 'intent-1',
      status: 'server_accepted', confirmation: 'server_accepted'
    })
    await client.sendChatMessage({
      account: 'wx_acc',
      username: 'room@chatroom',
      display_name: '测试群',
      content: '@小明\u2005你好',
      intent_id: 'intent-1',
      quote: sampleQuote,
      mentions: [{ member_id: 'wxid_xm', display_name: '小明' }],
    })
    expect(mockFetch).toHaveBeenLastCalledWith('/chat/send', expect.objectContaining({
      baseURL: 'http://127.0.0.1:10392/api',
      method: 'POST',
      retry: 0,
      body: {
        account: 'wx_acc',
        username: 'room@chatroom',
        display_name: '测试群',
        content: '@小明\u2005你好',
        intent_id: 'intent-1',
        quote: sampleQuote,
        mentions: [{ member_id: 'wxid_xm', display_name: '小明' }],
      },
    }))

    await client.getChatSendStatus({ account: 'wx_acc' })
    expect(mockFetch).toHaveBeenLastCalledWith('/chat/send/status?account=wx_acc', expect.objectContaining({
      retry: 0,
    }))

    await client.getChatSendStatus()
    expect(mockFetch).toHaveBeenLastCalledWith('/chat/send/status', expect.objectContaining({
      retry: 0,
    }))

    await client.probeNativeSend({ account: 'wx_acc' })
    expect(mockFetch).toHaveBeenLastCalledWith('/chat/send/native/probe', expect.objectContaining({
      method: 'POST',
      retry: 0,
      body: { account: 'wx_acc' },
    }))

    await client.probeFriendAccept({ account: 'wx_acc' })
    expect(mockFetch).toHaveBeenLastCalledWith('/general/friend-verifications/probe', expect.objectContaining({
      method: 'POST',
      retry: 0,
      body: { account: 'wx_acc' },
    }))

    await client.acceptFriendVerification({
      account: 'wx_acc',
      request_id: 'friend-abc',
      fingerprint: 'fp-123',
      operation_id: 'op-9',
      ticket: 'SECRET_TICKET_MUST_NOT_SEND',
      encrypt_user_name: 'v3_secret',
    })
    const acceptCall = mockFetch.mock.calls.at(-1)
    expect(acceptCall[0]).toBe('/general/friend-verifications/accept')
    expect(acceptCall[1]).toEqual(expect.objectContaining({
      method: 'POST',
      retry: 0,
      body: {
        account: 'wx_acc',
        request_id: 'friend-abc',
        fingerprint: 'fp-123',
        operation_id: 'op-9',
      },
    }))
    expect(acceptCall[1].body).not.toHaveProperty('ticket')
    expect(acceptCall[1].body).not.toHaveProperty('encrypt_user_name')
  })
})
