import { mount, flushPromises } from '@vue/test-utils'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ContactsPage from '~/pages/contacts.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'

let account, api, fetchMock, wrapper, navigate, privacyMode

vi.mock('pinia', () => ({ storeToRefs: (store) => store }))
vi.mock('~/stores/chatAccounts', () => ({
  useChatAccountsStore: () => ({ selectedAccount: account, ensureLoaded: vi.fn(async () => {}) }),
}))
vi.mock('~/stores/privacy', () => ({
  usePrivacyStore: () => ({ privacyMode, init: vi.fn() }),
}))

const GEN_PREV = 'generation-' + '1'.repeat(32)
const GEN_CURR = 'generation-' + '2'.repeat(32)

const sampleChangesResponse = (overrides = {}) => ({
  status: 'ok',
  account: account.value,
  canonicalAccount: account.value,
  message: '',
  currentSnapshot: {
    id: GEN_CURR,
    account: account.value,
    observedAt: '2026-12-15T10:00:00.000+00:00',
    publishedAt: '2026-12-15T10:00:01+00:00',
    revision: 2,
    sequence: 2,
    guarantee: 'stable_observation',
    active: true,
  },
  previousSnapshot: {
    id: GEN_PREV,
    account: account.value,
    observedAt: '2026-12-14T10:00:00.000+00:00',
    publishedAt: null,
    revision: null,
    sequence: 1,
    guarantee: 'stable_observation',
    active: false,
  },
  availableSnapshots: [
    {
      id: GEN_CURR,
      account: account.value,
      observedAt: '2026-12-15T10:00:00.000+00:00',
      revision: 2,
      sequence: 2,
      guarantee: 'stable_observation',
      active: true,
    },
    {
      id: GEN_PREV,
      account: account.value,
      observedAt: '2026-12-14T10:00:00.000+00:00',
      revision: null,
      sequence: 1,
      guarantee: 'stable_observation',
      active: false,
    },
  ],
  counts: {
    total: 4,
    added: 1,
    absent: 1,
    changed: 2,
    changedFields: 3,
    nicknameChanged: 2,
    remarkChanged: 1,
    previousContactCount: 5,
    currentContactCount: 5,
  },
  filteredCounts: {
    total: 4,
    added: 1,
    absent: 1,
    changed: 2,
  },
  category: 'all',
  keyword: '',
  filteredTotal: 4,
  limit: 20,
  offset: 0,
  hasMore: false,
  nextOffset: 4,
  items: [
    {
      username: 'wxid_wang',
      category: 'changed',
      contactType: 'friend',
      officialAccountKind: '',
      displayName: '王明',
      previousDisplayName: '老王',
      alias: 'wang_alias',
      previousNickname: '小王',
      currentNickname: '王明',
      previousRemark: '老王',
      currentRemark: '',
      inCurrentSnapshot: true,
      changes: [
        { field: 'nickname', label: '昵称', oldValue: '小王', newValue: '王明', cleared: false },
        { field: 'remark', label: '备注', oldValue: '老王', newValue: '', cleared: true },
      ],
    },
    {
      username: 'wxid_same_1',
      category: 'changed',
      contactType: 'friend',
      officialAccountKind: '',
      displayName: '张伟',
      previousDisplayName: '张伟',
      alias: '',
      previousNickname: '旧张伟',
      currentNickname: '张伟',
      previousRemark: '客户',
      currentRemark: '客户',
      inCurrentSnapshot: true,
      changes: [
        { field: 'nickname', label: '昵称', oldValue: '旧张伟', newValue: '张伟', cleared: false },
      ],
    },
    {
      username: 'wxid_same_2',
      category: 'added',
      contactType: 'friend',
      officialAccountKind: '',
      displayName: '张伟',
      previousDisplayName: '',
      alias: '',
      previousNickname: '',
      currentNickname: '张伟',
      previousRemark: '',
      currentRemark: '新客户',
      inCurrentSnapshot: true,
      changes: [],
    },
    {
      username: 'wxid_absent_1',
      category: 'absent',
      contactType: 'friend',
      officialAccountKind: '',
      displayName: '陈旧联系人',
      previousDisplayName: '陈旧联系人',
      alias: '',
      previousNickname: '陈旧联系人',
      currentNickname: '',
      previousRemark: '旧备注',
      currentRemark: '',
      inCurrentSnapshot: false,
      changes: [],
    },
  ],
  notice: '仅比较两次已发布本地快照的通讯录记录，不推断删除、拉黑或准确修改时间，不比较头像链接。',
  ...overrides,
})

const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}

const wangContact = {
  username: 'wxid_wang',
  displayName: '王明',
  nickname: '王明',
  remark: '',
  alias: 'wang_alias',
  type: 'friend',
  gender: 0,
  signature: '',
  avatar: '',
  avatarLink: '',
  country: '',
  province: '',
  city: '',
  region: '',
  source: '',
  sourceScene: null,
  addTime: null,
  addTimeText: '',
  commonChatroomCount: null,
  pinyinKey: 'wangming',
  pinyinInitial: 'W',
}

beforeEach(() => {
  process.client = true
  account = ref('account-a')
  privacyMode = ref(false)
  navigate = vi.fn()
  fetchMock = vi.fn(async () => sampleChangesResponse())
  api = {
    listChatContacts: vi.fn(async () => ({
      status: 'success',
      account: account.value,
      source: 'decrypted',
      contacts: [wangContact],
      counts: { friends: 1, total: 1 },
    })),
    listFriendVerifications: vi.fn(async () => ({
      status: 'success',
      items: [],
      total: 0,
      hasMore: false,
    })),
    getChatContactProfile: vi.fn(async ({ username }) => ({
      status: 'success',
      account: account.value,
      source: 'decrypted',
      found: true,
      contact: {
        ...wangContact,
        username,
        displayName: '资料页王明',
        signature: '来自资料页的签名',
      },
    })),
  }
  for (const [name, value] of Object.entries({
    ref,
    reactive,
    computed,
    watch,
    nextTick,
    onMounted,
    onUnmounted,
    $fetch: fetchMock,
    useState: () => ref(null),
    useHead: vi.fn(),
    useApi: () => api,
    useApiBase: () => '/api',
    navigateTo: navigate,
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
  delete window.wechatDesktop
  delete process.client
})

const mountPage = async () => {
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
}

const navButton = (label) => wrapper.findAll('nav.contacts-view-switcher button').find((b) => b.text() === label)
const changesRoot = () => wrapper.find('[data-testid="contact-snapshot-changes"]')

describe('通讯录快照变更视图（Item 15）', () => {
  it('按需进入“变更”页签后加载双快照元数据、合并单人多字段变更并保留同名不同人', async () => {
    await mountPage()
    // 未切到“变更”页签时不提前请求
    expect(fetchMock).not.toHaveBeenCalled()

    await navButton('变更').trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledWith(
      '/chat/contacts/changes',
      expect.objectContaining({
        baseURL: '/api',
        retry: 0,
        signal: expect.any(AbortSignal),
        query: {
          account: 'account-a',
          category: 'all',
          limit: 20,
          offset: 0,
        },
      }),
    )

    // 展示两份快照版本与时间
    expect(changesRoot().find('[data-testid="changes-previous-snapshot"]').text()).toContain(GEN_PREV)
    expect(changesRoot().find('[data-testid="changes-current-snapshot"]').text()).toContain(GEN_CURR)
    expect(changesRoot().find('[data-testid="changes-current-snapshot"]').text()).toContain('第 2 版')

    // 4 个独立联系人行，同名不同人不合并
    const rows = changesRoot().findAll('[data-testid="change-row"]')
    expect(rows).toHaveLength(4)
    expect(rows.map((r) => r.attributes('data-username'))).toEqual([
      'wxid_wang',
      'wxid_same_1',
      'wxid_same_2',
      'wxid_absent_1',
    ])

    // 王明：改昵称 + 清空备注 合并为 1 行 2 处差异，保留清空前的旧值
    const wangRow = rows[0]
    const fieldItems = wangRow.findAll('[data-testid="change-field-item"]')
    expect(fieldItems).toHaveLength(2)
    expect(fieldItems[0].find('[data-testid="diff-old-value"]').text()).toBe('小王')
    expect(fieldItems[0].find('[data-testid="diff-new-value"]').text()).toBe('王明')
    expect(fieldItems[1].find('[data-testid="diff-old-value"]').text()).toBe('老王')
    expect(fieldItems[1].find('[data-testid="diff-new-value"]').text()).toBe('（已清空）')

    // 本次未出现不展示查看资料按钮，也不推断删除/拉黑
    expect(rows[3].find('[data-testid="change-open-profile"]').exists()).toBe(false)
    expect(rows[3].text()).toContain('不代表已被删除或拉黑')

    // 授权且在当前快照中的联系人可直接打开资料页
    await wangRow.find('[data-testid="change-open-profile"]').trigger('click')
    await flushPromises()
    expect(api.getChatContactProfile).toHaveBeenCalledWith(
      expect.objectContaining({ account: 'account-a', username: 'wxid_wang' }),
    )
    expect(wrapper.find('[data-testid="contact-profile"]').text()).toContain('来自资料页的签名')
  })

  it('支持分类筛选、旧值与新值搜索及分页切换', async () => {
    fetchMock
      .mockResolvedValueOnce(sampleChangesResponse({ filteredTotal: 25, hasMore: true, nextOffset: 20 }))
      .mockResolvedValueOnce(sampleChangesResponse({ category: 'absent', filteredTotal: 1, items: [sampleChangesResponse().items[3]] }))
      .mockResolvedValueOnce(sampleChangesResponse({ keyword: '老王', filteredTotal: 1, items: [sampleChangesResponse().items[0]] }))
      .mockResolvedValueOnce(sampleChangesResponse({ filteredTotal: 25, offset: 0, hasMore: true, nextOffset: 20 }))
      .mockResolvedValueOnce(sampleChangesResponse({ filteredTotal: 25, offset: 20, hasMore: false, nextOffset: 25 }))
      .mockResolvedValueOnce(sampleChangesResponse({ filteredTotal: 25, offset: 0, hasMore: true, nextOffset: 20 }))

    await mountPage()
    await navButton('变更').trigger('click')
    await flushPromises()

    expect(changesRoot().find('[data-testid="changes-pagination-info"]').text()).toContain('第 1 / 2 页')

    // 切换分类
    await changesRoot().find('[data-testid="changes-tab-absent"]').trigger('click')
    await flushPromises()
    expect(fetchMock.mock.calls[1][1].query).toMatchObject({ category: 'absent', offset: 0 })

    // 搜索旧备注
    await changesRoot().find('[data-testid="changes-search-input"]').setValue('老王')
    await changesRoot().find('form.contact-changes-search').trigger('submit')
    await flushPromises()
    expect(fetchMock.mock.calls[2][1].query).toMatchObject({ keyword: '老王', offset: 0 })
    expect(changesRoot().findAll('[data-testid="change-row"]')).toHaveLength(1)

    // 清空搜索并翻到第 2 页再翻回第 1 页
    await changesRoot().find('[data-testid="changes-search-clear"]').trigger('click')
    await flushPromises()
    await changesRoot().find('[data-testid="changes-next-page"]').trigger('click')
    await flushPromises()
    expect(fetchMock.mock.calls[4][1].query).toMatchObject({ offset: 20, limit: 20 })
    expect(changesRoot().find('[data-testid="changes-pagination-info"]').text()).toContain('第 2 / 2 页')

    await changesRoot().find('[data-testid="changes-prev-page"]').trigger('click')
    await flushPromises()
    expect(fetchMock.mock.calls[5][1].query).toMatchObject({ offset: 0, limit: 20 })
  })

  it.each([
    ['no_baseline', 'changes-state-no-baseline', '无基线快照'],
    ['expired_history', 'changes-state-expired-history', '历史快照已过期'],
    ['no_changes', 'changes-state-no-changes', '无变化'],
  ])('清晰区分状态 %s', async (status, testId, expectedText) => {
    fetchMock.mockResolvedValueOnce(
      sampleChangesResponse({
        status,
        items: [],
        previousSnapshot: status === 'no_changes' ? sampleChangesResponse().previousSnapshot : null,
        counts: {
          total: 0,
          added: 0,
          absent: 0,
          changed: 0,
          changedFields: 0,
          nicknameChanged: 0,
          remarkChanged: 0,
          previousContactCount: status === 'no_changes' ? 5 : null,
          currentContactCount: status === 'no_changes' ? 5 : null,
        },
        filteredTotal: 0,
      }),
    )

    await mountPage()
    await navButton('变更').trigger('click')
    await flushPromises()

    expect(changesRoot().find(`[data-testid="${testId}"]`).exists()).toBe(true)
    expect(changesRoot().find(`[data-testid="${testId}"]`).text()).toContain(expectedText)
    expect(changesRoot().find('[data-testid="changes-list"]').exists()).toBe(false)
  })

  it('读取失败显示明确错误并清除旧结果，点击重新对比可恢复', async () => {
    const err = Object.assign(new Error('HTTP 500'), {
      data: { detail: { code: 'read_failed', message: '快照 contact.db 校验失败，已停止对比' } },
    })
    fetchMock.mockRejectedValueOnce(err).mockResolvedValueOnce(sampleChangesResponse())

    await mountPage()
    await navButton('变更').trigger('click')
    await flushPromises()

    expect(changesRoot().find('[data-testid="changes-state-error"]').text()).toContain('快照 contact.db 校验失败')
    expect(changesRoot().find('[data-testid="changes-list"]').exists()).toBe(false)

    await changesRoot().find('[data-testid="changes-retry-btn"]').trigger('click')
    await flushPromises()
    expect(changesRoot().find('[data-testid="changes-state-error"]').exists()).toBe(false)
    expect(changesRoot().findAll('[data-testid="change-row"]')).toHaveLength(4)
  })

  it('隐私模式遮蔽所有旧值、新值和联系人身份，关闭后恢复', async () => {
    await mountPage()
    await navButton('变更').trigger('click')
    await flushPromises()

    expect(changesRoot().text()).toContain('小王')
    expect(changesRoot().text()).toContain('王明')
    expect(changesRoot().text()).toContain('老王')

    privacyMode.value = true
    await nextTick()

    expect(changesRoot().text()).not.toContain('小王')
    expect(changesRoot().text()).not.toContain('王明')
    expect(changesRoot().text()).not.toContain('老王')
    expect(changesRoot().text()).not.toContain('wxid_wang')
    for (const el of changesRoot().findAll('[data-testid="diff-old-value"], [data-testid="diff-new-value"]')) {
      expect(el.classes()).toContain('privacy-blur')
    }

    privacyMode.value = false
    await nextTick()
    expect(changesRoot().text()).toContain('小王')
    expect(changesRoot().text()).toContain('王明')
    expect(changesRoot().text()).toContain('老王')
  })

  it('切号和锁屏立即中止在途请求、清空旧结果，并拒收迟到或不匹配的响应', async () => {
    let triggerLock
    window.wechatDesktop = {
      onAppLockChanged: vi.fn((fn) => {
        triggerLock = fn
        return vi.fn()
      }),
      onBackendChanging: vi.fn(() => vi.fn()),
    }

    const reqA = deferred()
    const reqB = deferred()
    fetchMock.mockReturnValueOnce(reqA.promise).mockReturnValueOnce(reqB.promise)

    await mountPage()
    await navButton('变更').trigger('click')
    await nextTick()

    const signalA = fetchMock.mock.calls[0][1].signal
    expect(signalA.aborted).toBe(false)

    // 切号 -> 中止 A 请求并切到 B
    account.value = 'account-b'
    await nextTick()
    expect(signalA.aborted).toBe(true)

    // A 的迟到响应必须被丢弃
    reqA.resolve(sampleChangesResponse({ account: 'account-a' }))
    await flushPromises()
    expect(changesRoot().text()).not.toContain('wxid_wang')

    // B 正常返回
    reqB.resolve(
      sampleChangesResponse({
        account: 'account-b',
        items: [
          {
            ...sampleChangesResponse().items[0],
            username: 'wxid_b_only',
            displayName: 'B号好友',
          },
        ],
        filteredTotal: 1,
      }),
    )
    await flushPromises()
    expect(changesRoot().text()).toContain('wxid_b_only')

    // 锁屏 -> 清空结果并暂停展示
    triggerLock(true)
    await nextTick()
    expect(changesRoot().find('[data-testid="changes-state-suspended"]').exists()).toBe(true)
    expect(changesRoot().text()).not.toContain('wxid_b_only')

    // 解锁后若响应账号不匹配，明确报错并拒绝展示
    fetchMock.mockResolvedValueOnce(sampleChangesResponse({ account: 'account-foreign' }))
    triggerLock(false)
    await flushPromises()
    expect(changesRoot().find('[data-testid="changes-state-error"]').text()).toContain('不匹配')
    expect(changesRoot().find('[data-testid="changes-list"]').exists()).toBe(false)
  })
})
