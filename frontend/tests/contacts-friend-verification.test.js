import { mount, flushPromises } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ContactsPage from '~/pages/contacts.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'

let account, api, wrapper, navigate, privacyMode

vi.mock('pinia', () => ({ storeToRefs: store => store }))
vi.mock('~/stores/chatAccounts', () => ({
  useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn(async () => {}) }),
}))
vi.mock('~/stores/privacy', () => ({
  usePrivacyStore: () => ({ privacyMode, init: vi.fn() }),
}))

const pendingItem = (overrides = {}) => ({
  userName: 'wxid_new_friend',
  timestamp: 1700000100,
  type: 37,
  scene: 3,
  isSender: false,
  isPending: true,
  verificationState: 'pending',
  requestId: 'friend-req-001',
  fingerprint: 'fp-sha256-001',
  ticket: 'RAW_TICKET_NEVER_FORWARD',
  encryptUserName: 'v3_secret_user',
  content: '你好，我是新同事',
  remark: '',
  timeText: '2026-12-11 09:00:00',
  contact: {
    username: 'wxid_new_friend',
    nickname: '小张昵称',
    displayName: '新同事小张',
    avatar: '',
    isGroup: false,
  },
  ...overrides,
})

const sampleLabels = () => [
  { id: '2', name: '核心客户', sortOrder: 2 },
  { id: '1', name: '同事', sortOrder: 1 },
  { id: '3', name: '项目合作', sortOrder: 3 },
]

const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

beforeEach(() => {
  process.client = true
  account = ref('account-a')
  privacyMode = ref(false)
  navigate = vi.fn()
  api = {
    listChatContacts: vi.fn(async () => ({
      status: 'success',
      account: account.value,
      source: 'decrypted',
      contacts: [],
      counts: { friends: 0, total: 0 },
    })),
    listFriendVerifications: vi.fn(async () => ({
      status: 'success',
      account: account.value,
      items: [
        pendingItem(),
        pendingItem({
          userName: 'wxid_outgoing',
          isSender: true,
          isPending: false,
          requestId: null,
          fingerprint: null,
          content: '我发起的请求',
          contact: { username: 'wxid_outgoing', displayName: '我加的人', avatar: '', isGroup: false },
        }),
        pendingItem({
          userName: 'wxid_done',
          isPending: false,
          verificationState: 'accepted',
          requestId: null,
          fingerprint: null,
          content: '已添加的好友',
          contact: { username: 'wxid_done', displayName: '旧好友', avatar: '', isGroup: false },
        }),
      ],
      total: 3,
      hasMore: false,
    })),
    listContactLabels: vi.fn(async () => ({
      status: 'success',
      account: account.value,
      total: 3,
      labels: sampleLabels(),
      dataSource: 'decrypted',
    })),
    getChatContactProfile: vi.fn(),
    acceptFriendVerification: vi.fn(async () => ({
      operation_id: 'op-1',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'confirmed_contact',
    })),
  }
  for (const [name, value] of Object.entries({
    ref, reactive, computed, watch, nextTick, onMounted, onUnmounted,
    useState: () => ref(null), useHead: vi.fn(), useApi: () => api, useApiBase: () => '/api', navigateTo: navigate,
    useSettingsDialog: () => ({ openDialog: vi.fn() }),
  })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete process.client
})

const openVerificationView = async () => {
  wrapper = mount(ContactsPage, {
    global: {
      components: { ErrorNotice },
      stubs: {
        RecordExportDialog: {
          name: 'RecordExportDialog',
          props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'],
          template: '<div />',
        },
      },
    },
  })
  await flushPromises()
  const tab = wrapper.findAll('button').find(btn => btn.text() === '好友验证')
  await tab.trigger('click')
  await flushPromises()
}

describe('联系人页好友验证通过流程', () => {
  it('仅在待通过的对方好友申请上显示通过验证按钮，且支持轻表单二次确认与取消，不触发跳转会话', async () => {
    await openVerificationView()

    const acceptBtns = wrapper.findAll('[data-testid="friend-accept-btn"]')
    expect(acceptBtns).toHaveLength(1)
    expect(acceptBtns[0].text()).toBe('通过验证')
    expect(wrapper.find('[data-testid="friend-accept-badge-pending"]').text()).toBe('待通过')

    await acceptBtns[0].trigger('click')
    await flushPromises()
    expect(navigate).not.toHaveBeenCalled()
    expect(api.acceptFriendVerification).not.toHaveBeenCalled()
    expect(wrapper.get('[data-testid="friend-accept-confirm"]').text()).toContain('新同事小张')

    const remarkInput = wrapper.get('[data-testid="friend-accept-remark-input"]')
    expect(remarkInput.attributes('placeholder')).toContain('小张昵称')
    expect(api.listContactLabels).toHaveBeenCalledWith({
      account: 'account-a',
      source: 'auto',
      signal: expect.any(AbortSignal),
    })

    // 标签按 sortOrder 排序显示
    const labelChips = wrapper.findAll('[data-testid^="friend-accept-label-chip-"]').map(el => el.text())
    expect(labelChips).toEqual(['同事', '核心客户', '项目合作'])

    await remarkInput.setValue('临时填写的备注')
    await wrapper.get('[data-testid="friend-accept-cancel-btn"]').trigger('click')
    expect(navigate).not.toHaveBeenCalled()
    expect(api.acceptFriendVerification).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="friend-accept-confirm"]').exists()).toBe(false)

    // 再次打开确认表单时清空之前未提交的草稿
    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="friend-accept-remark-input"]').element.value).toBe('')
  })

  it('确认通过后展示加载态，空白备注和未选标签时仅提交 account/request_id/fingerprint 绝不透传 ticket，并处理 confirmed_contact 状态', async () => {
    const pending = deferred()
    api.acceptFriendVerification.mockReturnValueOnce(pending.promise)
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-remark-input"]').setValue('   ')
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')

    expect(api.acceptFriendVerification).toHaveBeenCalledExactlyOnceWith({
      account: 'account-a',
      request_id: 'friend-req-001',
      fingerprint: 'fp-sha256-001',
    })
    const sentPayload = api.acceptFriendVerification.mock.calls[0][0]
    expect(sentPayload).not.toHaveProperty('ticket')
    expect(sentPayload).not.toHaveProperty('encryptUserName')
    expect(sentPayload).not.toHaveProperty('encrypt_user_name')
    expect(sentPayload).not.toHaveProperty('remark')
    expect(sentPayload).not.toHaveProperty('labels')

    const btn = wrapper.get('[data-testid="friend-accept-btn"]')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('aria-busy')).toBe('true')
    expect(btn.text()).toBe('通过中…')

    pending.resolve({
      operation_id: 'op-confirmed',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'confirmed_contact',
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="friend-accept-badge-confirmed"]').text()).toBe('已通过')
    expect(wrapper.get('[data-testid="friend-accept-confirmed"]').text()).toContain('确认为好友')
    expect(wrapper.find('[data-testid="friend-accept-btn"]').exists()).toBe(false)
    expect(api.listChatContacts).toHaveBeenCalledTimes(2)
  })

  it('填写备注并勾选多个标签后，trim 并提交 remark 与 labels 且不透传 ticket', async () => {
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="friend-accept-remark-input"]').setValue('  研发部-小张  ')
    await wrapper.get('[data-testid="friend-accept-label-checkbox-1"]').setValue(true)
    await wrapper.get('[data-testid="friend-accept-label-checkbox-3"]').setValue(true)
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')
    await flushPromises()

    expect(api.acceptFriendVerification).toHaveBeenCalledExactlyOnceWith({
      account: 'account-a',
      request_id: 'friend-req-001',
      fingerprint: 'fp-sha256-001',
      remark: '研发部-小张',
      labels: ['1', '3'],
    })
    const sentPayload = api.acceptFriendVerification.mock.calls[0][0]
    expect(sentPayload).not.toHaveProperty('ticket')
    expect(sentPayload).not.toHaveProperty('encryptUserName')
    expect(sentPayload).not.toHaveProperty('encrypt_user_name')
    expect(wrapper.get('[data-testid="friend-accept-badge-confirmed"]').text()).toBe('已通过')
  })

  it.each([
    ['超长备注（超过 128 字符）', 'a'.repeat(129), '不能超过 128 个字符'],
    ['包含控制字符', '非法\x07备注', '控制字符'],
    ['超过 128 个表情字符', '😀'.repeat(129), '不能超过 128 个字符'],
  ])('前端表单校验拦截 %s 且不调用后端通过接口', async (_label, invalidRemark, expectedMessage) => {
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="friend-accept-remark-input"]').setValue(invalidRemark)
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')

    const alert = wrapper.get('[data-testid="friend-accept-validation-error"]')
    expect(alert.attributes('role')).toBe('alert')
    expect(alert.text()).toContain(expectedMessage)
    expect(api.acceptFriendVerification).not.toHaveBeenCalled()

    // 修正输入后自动清除校验错误提示
    await wrapper.get('[data-testid="friend-accept-remark-input"]').setValue('合法备注')
    expect(wrapper.find('[data-testid="friend-accept-validation-error"]').exists()).toBe(false)
  })

  it('标签加载失败时明确展示错误与重试按钮，绝不伪装为空列表，且仍允许仅带备注通过', async () => {
    api.listContactLabels.mockRejectedValueOnce(new Error('contact.db 已损坏或无法读取'))
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    const errBox = wrapper.get('[data-testid="friend-accept-labels-error"]')
    expect(errBox.attributes('role')).toBe('alert')
    expect(errBox.text()).toContain('contact.db 已损坏或无法读取')
    expect(wrapper.find('[data-testid="friend-accept-labels-empty"]').exists()).toBe(false)

    // 点击重试成功加载标签
    api.listContactLabels.mockResolvedValueOnce({
      status: 'success',
      account: 'account-a',
      total: 1,
      labels: [{ id: '9', name: '重要联系人', sortOrder: 1 }],
      dataSource: 'decrypted',
    })
    await wrapper.get('[data-testid="friend-accept-labels-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="friend-accept-labels-error"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="friend-accept-label-chip-9"]').text()).toContain('重要联系人')
  })

  it('标签接口返回损坏结构或跨账号响应时展示错误，绝不静默视为空', async () => {
    api.listContactLabels.mockResolvedValueOnce({
      status: 'success',
      account: 'account-other',
      total: 1,
      labels: [{ id: '1', name: '其他账号标签', sortOrder: 1 }],
    })
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    const errBox = wrapper.get('[data-testid="friend-accept-labels-error"]')
    expect(errBox.text()).toContain('不匹配')
    expect(wrapper.find('[data-testid="friend-accept-labels-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('其他账号标签')
  })

  it('标签加载成功且为空数组时显示明确空状态，不显示错误', async () => {
    api.listContactLabels.mockResolvedValueOnce({
      status: 'success',
      account: 'account-a',
      total: 0,
      labels: [],
      dataSource: 'decrypted',
    })
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="friend-accept-labels-error"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="friend-accept-labels-empty"]').text()).toContain('暂无已有标签')
  })

  it('最多允许勾选 20 个好友标签，达到上限后禁用其余未勾选标签', async () => {
    const twentyOneLabels = Array.from({ length: 21 }, (_, idx) => ({
      id: String(idx + 1),
      name: `标签${idx + 1}`,
      sortOrder: idx + 1,
    }))
    api.listContactLabels.mockResolvedValueOnce({
      status: 'success',
      account: 'account-a',
      total: 21,
      labels: twentyOneLabels,
      dataSource: 'decrypted',
    })
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()

    for (let i = 1; i <= 20; i += 1) {
      await wrapper.get(`[data-testid="friend-accept-label-checkbox-${i}"]`).setValue(true)
    }
    const label21 = wrapper.get('[data-testid="friend-accept-label-checkbox-21"]')
    expect(label21.attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="friend-accept-confirm"]').text()).toContain('已选 20/20')
  })

  it('处理 server_accepted 状态并隐藏重复通过按钮', async () => {
    api.acceptFriendVerification.mockResolvedValueOnce({
      operation_id: 'op-accepted',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'server_accepted',
    })
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="friend-accept-badge-accepted"]').text()).toBe('服务端已受理')
    expect(wrapper.get('[data-testid="friend-accept-server-accepted"]').text()).toContain('服务端已受理')
    expect(wrapper.find('[data-testid="friend-accept-btn"]').exists()).toBe(false)
  })

  it.each([
    ...[
      { request_id: 'different' }, { username: 'different' }, { operation_id: ' ' },
      { needs_review: true }, { error_code: 'failed' }, { account: 'different' },
      { state: 'not_attempted', needs_review: true }
    ].map(fields => [JSON.stringify(fields), () => api.acceptFriendVerification.mockResolvedValueOnce({
      state: 'confirmed_contact', request_id: 'friend-req-001', username: 'wxid_new_friend',
      operation_id: 'op-1', ...fields
    })]),
    ...[new TypeError('connection closed'), { status: 500 }, { statusCode: 408 },
      { status: 409, data: { needs_review: true } }
    ].map(error => [String(error.message || error.statusCode || error.status),
      () => api.acceptFriendVerification.mockRejectedValueOnce(error)]),
    ['HTTP 200 outcome_unknown', () => api.acceptFriendVerification.mockResolvedValueOnce({
      operation_id: 'op-unk',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'outcome_unknown',
      error_code: 'WECHAT_FRIEND_OUTCOME_UNKNOWN',
      detail: '等待回执超时',
    })],
    ['HTTP 504 WECHAT_FRIEND_OUTCOME_UNKNOWN', () => api.acceptFriendVerification.mockRejectedValueOnce({
      status: 504,
      code: 'WECHAT_FRIEND_OUTCOME_UNKNOWN',
      message: '已调用原生通过接口但结果未知',
    })],
  ])('遇到 %s 时进入待核对状态并禁用重发按钮，绝不自动重试', async (_label, setupMock) => {
    setupMock()
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.get('[data-testid="friend-accept-badge-needs-review"]').text()).toBe('待核对')
    const notice = wrapper.get('[data-testid="friend-accept-needs-review"]').text()
    expect(notice).toContain('WECHAT_FRIEND_OUTCOME_UNKNOWN')
    expect(notice).toContain('不会自动重试')
    expect(wrapper.find('[data-testid="friend-accept-btn"]').exists()).toBe(false)
    expect(api.acceptFriendVerification).toHaveBeenCalledTimes(1)
  })

  it('遇到前置错误或 not_attempted 时展示完整错误码与原因', async () => {
    api.acceptFriendVerification.mockRejectedValueOnce({
      status: 409,
      code: 'WECHAT_FRIEND_REQUEST_CHANGED',
      message: '好友验证记录已变化或已处理',
    })
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')
    await flushPromises()

    const alert = wrapper.get('[data-testid="friend-accept-error"]')
    expect(alert.attributes('role')).toBe('alert')
    expect(alert.text()).toContain('WECHAT_FRIEND_REQUEST_CHANGED')
    expect(alert.text()).toContain('好友验证记录已变化或已处理')
    expect(wrapper.find('[data-testid="friend-accept-btn"]').exists()).toBe(true)
  })

  it('切换账号立即取消在途标签请求、重置待确认表单与通过状态并忽略旧账号的迟到结果', async () => {
    const pendingAccept = deferred()
    const pendingLabels = deferred()
    api.acceptFriendVerification.mockReturnValueOnce(pendingAccept.promise)
    api.listContactLabels.mockReturnValueOnce(pendingLabels.promise)
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    const labelSignal = api.listContactLabels.mock.calls[0][0].signal
    expect(labelSignal.aborted).toBe(false)
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')

    api.listFriendVerifications.mockResolvedValueOnce({
      status: 'success',
      account: 'account-b',
      items: [pendingItem({ userName: 'wxid_b_friend', requestId: 'friend-req-001', fingerprint: 'fp-b' })],
      total: 1,
      hasMore: false,
    })
    account.value = 'account-b'
    await flushPromises()
    expect(labelSignal.aborted).toBe(true)

    pendingLabels.resolve({
      status: 'success',
      account: 'account-a',
      total: 1,
      labels: [{ id: 'stale', name: '旧账号私密标签', sortOrder: 1 }],
    })
    pendingAccept.resolve({
      operation_id: 'op-stale',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'confirmed_contact',
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="friend-accept-confirmed"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="friend-accept-btn"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('旧账号私密标签')
  })

  it('旧账号在途请求晚到结束时不会清除新账号同 requestId 的加载态', async () => {
    const oldAccept = deferred()
    const newAccept = deferred()
    api.acceptFriendVerification
      .mockReturnValueOnce(oldAccept.promise)
      .mockReturnValueOnce(newAccept.promise)
    await openVerificationView()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')

    api.listFriendVerifications.mockResolvedValueOnce({
      status: 'success',
      account: 'account-b',
      items: [pendingItem({ userName: 'wxid_b_friend', requestId: 'friend-req-001', fingerprint: 'fp-b' })],
      total: 1,
      hasMore: false,
    })
    account.value = 'account-b'
    await flushPromises()

    await wrapper.get('[data-testid="friend-accept-btn"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-testid="friend-accept-confirm-btn"]').trigger('click')
    expect(wrapper.get('[data-testid="friend-accept-btn"]').attributes('aria-busy')).toBe('true')
    expect(wrapper.get('[data-testid="friend-accept-btn"]').attributes('disabled')).toBeDefined()

    oldAccept.resolve({
      operation_id: 'op-old',
      request_id: 'friend-req-001',
      username: 'wxid_new_friend',
      state: 'confirmed_contact',
    })
    await flushPromises()

    const btn = wrapper.get('[data-testid="friend-accept-btn"]')
    expect(btn.attributes('aria-busy')).toBe('true')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.text()).toBe('通过中…')

    newAccept.resolve({
      operation_id: 'op-new',
      request_id: 'friend-req-001',
      username: 'wxid_b_friend',
      state: 'server_accepted',
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="friend-accept-server-accepted"]').exists()).toBe(true)
  })
})
