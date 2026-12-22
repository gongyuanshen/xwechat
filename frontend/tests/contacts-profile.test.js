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

const alice = {
  username: 'wxid_alice', displayName: '列表中的 Alice', nickname: 'Alice', remark: '', alias: '',
  type: 'friend', gender: 0, signature: '', avatar: '/alice.jpg', avatarLink: '',
  country: '', province: '', city: '', region: '', source: '', sourceScene: null,
  addTime: null, addTimeText: '', commonChatroomCount: null, pinyinKey: 'alice', pinyinInitial: 'A',
}
const bob = { ...alice, username: 'wxid_bob', displayName: '列表中的 Bob', avatar: '/bob.jpg', pinyinKey: 'bob', pinyinInitial: 'B' }
const profile = (username = 'wxid_alice', changes = {}) => ({
  status: 'success', account: 'account-a', source: 'decrypted', found: true,
  contact: {
    ...alice, username, displayName: '资料中的 Alice', nickname: '真实昵称', remark: '项目联系人', alias: 'alice_public',
    gender: 2, signature: '数据库中的真实签名', region: '中国 浙江 杭州', country: '中国', province: '浙江', city: '杭州',
    source: '通过搜索微信号添加', sourceScene: 3, addTime: 1700000000, addTimeText: '2023-11-14',
    commonChatroomCount: 0, commonChatrooms: [], friendVerifications: [], ...changes,
  },
})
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
    listChatContacts: vi.fn(async () => ({ status: 'success', account: account.value, source: 'decrypted',
      contacts: [alice, bob], counts: { friends: 2, total: 2 } })),
    listFriendVerifications: vi.fn(async () => ({ status: 'success', items: [{ userName: 'wxid_alice',
      timestamp: 1700000000, type: 1, scene: 3, isSender: false, content: '请通过我的好友申请',
      remark: '', timeText: '2023-11-14', contact: alice }], total: 1, hasMore: false })),
    getChatContactProfile: vi.fn(async () => profile()),
  }
  for (const [name, value] of Object.entries({ ref, reactive, computed, watch, nextTick, onMounted, onUnmounted,
    useState: () => ref(null), useHead: vi.fn(), useApi: () => api, useApiBase: () => '/api', navigateTo: navigate,
    useSettingsDialog: () => ({ openDialog: vi.fn() }),
  })) vi.stubGlobal(name, value)
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete window.wechatDesktop
  delete process.client
})

const open = async () => {
  wrapper = mount(ContactsPage, { global: {
    components: { ErrorNotice }, stubs: {
      RecordExportDialog: { name: 'RecordExportDialog', props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'], template: '<div />' },
    },
  } })
  await flushPromises()
}
const row = username => {
  const item = wrapper.findAll('button.contact-list-item').find(item => item.text().includes(username))
  expect(item, `联系人 ${username} 应有可选择的原生按钮`).toBeDefined()
  return item
}
const button = text => wrapper.findAll('button').find(item => item.text() === text)
const detail = () => wrapper.find('[data-testid="contact-profile"]')

describe('联系人页真实资料交互', () => {
  it('空联系人列表可以挂载，不自动发起资料读取', async () => {
    api.listChatContacts.mockResolvedValue({ status: 'success', contacts: [], counts: { total: 0 } })
    await open()
    expect(wrapper.text()).toContain('暂无联系人')
    expect(api.getChatContactProfile).not.toHaveBeenCalled()
  })
  it('挂载真实页面并通过头像和整行选择，展示 API 资料及聊天入口', async () => {
    const pending = deferred()
    api.getChatContactProfile.mockReturnValueOnce(pending.promise)
    await open()
    expect(wrapper.text()).toContain('列表中的 Alice')
    expect(row('wxid_alice')).toBeDefined()
    expect(row('wxid_alice').attributes('aria-pressed')).toBe('false')
    await row('wxid_alice').find('img').trigger('click')
    expect(row('wxid_alice').attributes('aria-pressed')).toBe('true')
    expect(detail().text()).toContain('加载')
    expect(detail().text()).not.toContain('数据库中的真实签名')
    const request = api.getChatContactProfile.mock.calls[0][0]
    expect(request).toEqual({ account: 'account-a', username: 'wxid_alice', source: 'auto', signal: expect.any(AbortSignal) })
    pending.resolve(profile())
    await flushPromises()
    for (const value of ['资料中的 Alice', '真实昵称', '项目联系人', 'alice_public', '数据库中的真实签名', '中国 浙江 杭州', '通过搜索微信号添加', '2023-11-14']) {
      expect(detail().text()).toContain(value)
    }
    await button('查看聊天记录').trigger('click')
    expect(navigate).toHaveBeenCalledWith('/chat/wxid_alice')
    api.getChatContactProfile.mockResolvedValueOnce(profile('wxid_bob', { displayName: '资料中的 Bob' }))
    await row('wxid_bob').trigger('click')
    await flushPromises()
    expect(detail().text()).toContain('资料中的 Bob')
    expect(row('wxid_alice').attributes('aria-pressed')).toBe('false')
  })

  it('后一次点击获胜，即使前一次请求忽略取消并晚到', async () => {
    const old = deferred(), current = deferred()
    api.getChatContactProfile.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise)
    await open()
    await row('wxid_alice').trigger('click')
    const oldSignal = api.getChatContactProfile.mock.calls[0][0].signal
    await row('wxid_bob').trigger('click')
    expect(oldSignal.aborted).toBe(true)
    current.resolve(profile('wxid_bob', { displayName: '当前 Bob 资料' }))
    await flushPromises()
    old.resolve(profile('wxid_alice', { displayName: '过期 Alice 资料' }))
    await flushPromises()
    expect(detail().text()).toContain('当前 Bob 资料')
    expect(detail().text()).not.toContain('过期 Alice 资料')
    expect(row('wxid_bob').attributes('aria-pressed')).toBe('true')
  })

  it('切换账号立即清除选择并忽略旧账号的晚到资料', async () => {
    const old = deferred(), nextList = deferred()
    api.getChatContactProfile.mockReturnValueOnce(old.promise)
    await open()
    await row('wxid_alice').trigger('click')
    const oldSignal = api.getChatContactProfile.mock.calls[0][0].signal
    api.listChatContacts.mockReturnValueOnce(nextList.promise)
    account.value = 'account-b'
    await nextTick()
    expect(oldSignal.aborted).toBe(true)
    expect(wrapper.find('button.contact-list-item[aria-pressed="true"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="contact-profile"]').text()).not.toContain('wxid_alice')
    old.resolve(profile('wxid_alice', { displayName: '旧账号私密资料' }))
    await flushPromises()
    expect(wrapper.text()).not.toContain('旧账号私密资料')
    nextList.resolve({ status: 'success', contacts: [], counts: { total: 0 } })
    await flushPromises()
  })

  it('资料读取失败持续显示错误，只有用户重新加载才发起重试', async () => {
    api.getChatContactProfile.mockRejectedValueOnce(new Error('联系人数据库读取失败'))
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    expect(detail().find('[role="alert"]').text()).toContain('联系人数据库读取失败')
    expect(detail().text()).not.toContain('数据库中的真实签名')
    await button('好友验证').trigger('click')
    await button('好友资料').trigger('click')
    await flushPromises()
    expect(detail().text()).toContain('联系人数据库读取失败')
    expect(api.getChatContactProfile).toHaveBeenCalledTimes(1)
    await button('重新加载').trigger('click')
    await flushPromises()
    expect(api.getChatContactProfile).toHaveBeenCalledTimes(2)
    expect(detail().text()).toContain('数据库中的真实签名')
    expect(detail().text()).not.toContain('联系人数据库读取失败')
  })

  it('found:false 明确显示本地未找到，响应中的占位资料不伪装为成功', async () => {
    api.getChatContactProfile.mockResolvedValue({ ...profile(), found: false,
      contact: { ...profile().contact, signature: '不应显示的占位签名' } })
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    expect(detail().text()).toContain('本地未找到')
    expect(detail().text()).not.toContain('不应显示的占位签名')
    expect(detail().text()).not.toContain('alice_public')
  })

  it.each([
    [{ ...alice, type: 'former_friend' }, { type: 'friend' }, '曾经的好友'],
    [{ ...alice, type: 'official', officialAccountKind: 'service' }, { type: 'official', officialAccountKind: '' }, '服务号'],
  ])('资料接口不覆盖列表提供的联系人分类 %#', async (listContact, changes, label) => {
    api.listChatContacts.mockResolvedValue({ status: 'success', contacts: [listContact], counts: { total: 1 } })
    api.getChatContactProfile.mockResolvedValue(profile('wxid_alice', changes))
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    expect(detail().text()).toContain(label)
    expect(row('wxid_alice').text()).toContain(label)
  })

  it('切换右侧视图仍可读取好友验证、设置导出，并保留联系人和导出格式选择', async () => {
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    await button('导出联系人').trigger('click')
    const formats = wrapper.findAll('input[type="radio"]').map(input => input.attributes('value'))
    expect(formats).toEqual(['html', 'json', 'txt', 'excel', 'vcf'])
    await wrapper.find('input[type="radio"][value="excel"]').setValue()
    expect(button('选择目录')).toBeDefined()
    expect(button('开始导出').attributes('disabled')).toBeDefined()
    await button('好友验证').trigger('click')
    expect(wrapper.text()).toContain('请通过我的好友申请')
    expect(wrapper.find('button[aria-label="导出好友验证"]').exists()).toBe(true)
    await button('好友资料').trigger('click')
    expect(detail().text()).toContain('数据库中的真实签名')
    expect(row('wxid_alice').attributes('aria-pressed')).toBe('true')
    expect(api.getChatContactProfile).toHaveBeenCalledTimes(1)
    await button('导出联系人').trigger('click')
    expect(wrapper.find('input[type="radio"][value="excel"]').element.checked).toBe(true)
  })

  it.each(['account', 'username'])('拒绝响应中不匹配的 %s，不显示另一身份的资料', async mismatch => {
    const response = profile('wxid_alice', { displayName: '错误身份资料', signature: '不属于当前联系人的签名' })
    if (mismatch === 'account') response.account = 'account-other'
    else response.contact.username = 'wxid_other'
    api.getChatContactProfile.mockResolvedValueOnce(response)
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    expect(detail().find('[role="alert"]').text()).toContain('不匹配')
    expect(detail().text()).not.toContain('错误身份资料')
    expect(detail().text()).not.toContain('不属于当前联系人的签名')
    expect(detail().find('dl').exists()).toBe(false)
  })

  it('离开页面取消正在读取的资料，晚到的结果不导航或重新请求', async () => {
    const pending = deferred()
    api.getChatContactProfile.mockReturnValueOnce(pending.promise)
    await open()
    await row('wxid_alice').trigger('click')
    const signal = api.getChatContactProfile.mock.calls[0][0].signal
    expect(signal.aborted).toBe(false)
    wrapper.unmount()
    wrapper = null
    expect(signal.aborted).toBe(true)
    pending.resolve(profile())
    await flushPromises()
    expect(api.getChatContactProfile).toHaveBeenCalledTimes(1)
    expect(navigate).not.toHaveBeenCalled()
  })

  it('分类筛选移除当前联系人时清除资料，不能保留已移出列表的选择', async () => {
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    expect(detail().text()).toContain('数据库中的真实签名')
    api.listChatContacts.mockResolvedValueOnce({ status: 'success', contacts: [], counts: { total: 0 } })
    const friends = wrapper.findAll('label.contact-type-filter-card').find(label => label.text().startsWith('好友'))
    await friends.find('input[type="checkbox"]').setValue(false)
    await flushPromises()
    expect(api.listChatContacts.mock.lastCall[0].include_friends).toBe(false)
    expect(wrapper.text()).toContain('暂无联系人')
    expect(wrapper.find('button.contact-list-item[aria-pressed="true"]').exists()).toBe(false)
    expect(detail().text()).not.toContain('数据库中的真实签名')
    expect(detail().text()).not.toContain('wxid_alice')
    expect(detail().find('dl').exists()).toBe(false)
  })

  it('隐私模式切换同时遮蔽新资料头像、身份和详情字段', async () => {
    await open()
    await row('wxid_alice').trigger('click')
    await flushPromises()
    for (const selector of ['.contact-profile-avatar', '.contact-profile-identity', 'dl']) {
      expect(detail().find(selector).classes()).not.toContain('privacy-blur')
    }
    privacyMode.value = true
    await nextTick()
    for (const selector of ['.contact-profile-avatar', '.contact-profile-identity', 'dl']) {
      expect(detail().find(selector).classes()).toContain('privacy-blur')
    }
    privacyMode.value = false
    await nextTick()
    expect(detail().find('dl').classes()).not.toContain('privacy-blur')
  })

  it('名片逐人勾选、确认后才允许导出，取消及切换账号后不沿用旧名单', async () => {
    let lock
    window.wechatDesktop = {
      onAppLockChanged: vi.fn(fn => { lock = fn; return vi.fn() }),
      onBackendChanging: vi.fn(() => vi.fn()),
      chooseDirectory: vi.fn().mockResolvedValueOnce({ canceled: true })
        .mockResolvedValue({ canceled: false, filePaths: ['G:\\vcf'] }),
    }
    api.contactVcards = vi.fn(async ({ account }) => ({
      account, previewId: account + '-scope', cards: ['id1', 'id2', 'skip'].map(username => ({
        name: '同名', remark: username === 'id2' ? '甲，乙' : '', username, phone: '',
      })),
    }))
    api.exportChatContacts = vi.fn(async () => ({ account: account.value, status: 'success', count: 2, outputPath: 'contacts.vcf' }))
    await open()
    await button('导出联系人').trigger('click')
    await wrapper.find('input[value="vcf"]').setValue()
    await flushPromises()
    await button('选择目录').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('导出成功')
    await button('选择目录').trigger('click')
    await flushPromises()
    const pick = async () => {
      for (const id of ['id2', 'id1']) await wrapper.find(`input[value="${id}"]`).setValue(true)
      expect(button('开始导出').attributes('disabled')).toBeDefined()
      await button('预览已选').trigger('click')
      expect(button('开始导出').attributes('disabled')).toBeUndefined()
    }
    await pick()
    await button('开始导出').trigger('click')
    await flushPromises()
    expect(api.exportChatContacts).toHaveBeenCalledWith(expect.objectContaining({
      format: 'vcf', account: 'account-a', preview_id: 'account-a-scope', selected_usernames: ['id1', 'id2'],
    }))
    expect(wrapper.text()).toContain('导出成功')
    lock(true)
    await nextTick()
    expect(button('开始导出').attributes('disabled')).toBeDefined()
    expect(wrapper.text()).not.toContain('导出成功')
    lock(false)
    await flushPromises()
    await pick()
    account.value = 'account-b'
    await flushPromises()
    expect(button('开始导出').attributes('disabled')).toBeDefined()
    expect(api.exportChatContacts).toHaveBeenCalledTimes(1)
  })

  it('桌面导出沿用所选目录、格式和分类，验证导出交给当前账号及搜索条件', async () => {
    window.wechatDesktop = {
      chooseDirectory: vi.fn(async () => ({ canceled: false, filePaths: ['G:\\controlled-export'] })),
    }
    api.exportChatContacts = vi.fn(async () => ({ status: 'success', count: 2, outputPath: 'G:\\controlled-export\\contacts.txt' }))
    await open()
    await wrapper.find('input[placeholder="搜索联系人"]').setValue('Alice')
    const groups = wrapper.findAll('label.contact-type-filter-card').find(label => label.text().startsWith('群聊'))
    await groups.find('input[type="checkbox"]').setValue(true)
    await button('导出联系人').trigger('click')
    await wrapper.find('input[type="radio"][value="txt"]').setValue()
    await button('选择目录').trigger('click')
    await flushPromises()
    expect(window.wechatDesktop.chooseDirectory).toHaveBeenCalledWith({ title: '选择导出目录' })
    expect(button('开始导出').attributes('disabled')).toBeUndefined()
    await button('开始导出').trigger('click')
    await flushPromises()
    expect(api.exportChatContacts).toHaveBeenCalledWith({
      account: 'account-a', source: 'auto', output_dir: 'G:\\controlled-export', format: 'txt',
      include_avatar_link: true, keyword: 'Alice', contact_types: {
        friends: true, groups: true, enterprise_friends: false, enterprise_groups: false,
        officials: false, official_subscriptions: false, official_services: false, former_friends: false, blocked: false,
      },
    })
    expect(wrapper.text()).toContain('导出成功')
    account.value = 'account-b'
    await flushPromises()
    await button('好友验证').trigger('click')
    await wrapper.find('input[placeholder="搜索验证内容、用户名、备注"]').setValue('受控验证查询')
    await wrapper.find('button[aria-label="导出好友验证"]').trigger('click')
    const dialog = wrapper.findComponent({ name: 'RecordExportDialog' })
    expect(dialog.props()).toMatchObject({ open: true, dataset: 'friend-verifications', account: 'account-b', query: '受控验证查询' })
  })

  it('挂载 ContactLabelFilterBar 后可按微信标签筛选联系人、处理空标签并跳转按标签导出私聊', async () => {
    api.listContactLabels = vi.fn(async () => ({
      status: 'success',
      account: account.value,
      labels: [
        { id: '10', name: 'VIP客户', sortOrder: 1 },
        { id: '11', name: '空标签', sortOrder: 2 },
      ],
    }))
    api.listContactLabelMembers = vi.fn(async ({ labelId }) => {
      if (labelId === '11') {
        return {
          status: 'success',
          account: account.value,
          label: { id: '11', name: '空标签' },
          membershipStatus: 'empty_label',
          totalMembers: 0,
          eligibleTotal: 0,
          excludedTotal: 0,
          members: [],
          hasMore: false,
          labelPreviewVersion: 'v-empty',
          snapshotGeneration: 'generation-' + '1'.repeat(32),
        }
      }
      return {
        status: 'success',
        account: account.value,
        label: { id: '10', name: 'VIP客户' },
        membershipStatus: 'ok',
        totalMembers: 1,
        eligibleTotal: 1,
        excludedTotal: 0,
        members: [{ username: 'wxid_alice', displayName: 'Alice', eligible: true }],
        hasMore: false,
        labelPreviewVersion: 'v-vip',
        snapshotGeneration: 'generation-' + '1'.repeat(32),
      }
    })

    await open()
    expect(wrapper.findAll('button.contact-list-item')).toHaveLength(2)

    await wrapper.find('[data-testid="contacts-label-filter-toggle"]').trigger('click')
    await flushPromises()
    expect(api.listContactLabels).toHaveBeenCalledTimes(1)

    const select = wrapper.find('select[aria-label="按微信标签筛选联系人"]')
    await select.setValue('10')
    await flushPromises()

    expect(wrapper.findAll('button.contact-list-item')).toHaveLength(1)
    expect(row('wxid_alice')).toBeDefined()

    const exportBtn = wrapper.findAll('button').find((b) => b.text().includes('按标签导出私聊'))
    expect(exportBtn).toBeDefined()
    await exportBtn.trigger('click')
    expect(navigate).toHaveBeenCalledWith({
      path: '/chat',
      query: { account: 'account-a', exportLabel: '10' },
    })

    // 空标签显示 0 位匹配联系人
    await select.setValue('11')
    await flushPromises()
    expect(wrapper.findAll('button.contact-list-item')).toHaveLength(0)
    expect(wrapper.text()).toContain('该标签下暂无匹配联系人')
  })

  it('VCF 预览拆行展示多号码，显式标出非法号码片段并禁止勾选导出', async () => {
    window.wechatDesktop = {
      onAppLockChanged: vi.fn(() => vi.fn()),
      onBackendChanging: vi.fn(() => vi.fn()),
      chooseDirectory: vi.fn(async () => ({ canceled: false, filePaths: ['G:\\vcf-multi'] })),
    }
    api.contactVcards = vi.fn(async ({ account }) => ({
      account,
      previewId: 'multi-scope',
      cards: [
        {
          username: 'wxid_multi',
          name: '多号好友',
          remark: '商务',
          phone: '13800138000, 13900139000',
          phones: ['13800138000', '13900139000'],
          invalidPhones: [],
          phoneValid: true,
          phoneError: '',
        },
        {
          username: 'wxid_raw_multi',
          name: '顿号分号好友',
          remark: '',
          phone: '13700137000、13600136000;13700137000',
        },
        {
          username: 'wxid_invalid',
          name: '非法号码好友',
          remark: '',
          phone: '13800138000, bad-phone',
          phones: ['13800138000'],
          invalidPhones: ['bad-phone'],
          phoneValid: false,
          phoneError: '电话字段包含无效号码片段：bad-phone',
        },
        {
          username: 'wxid_raw_invalid',
          name: '未预处理非法好友',
          remark: '',
          phone: '13800138000; wxid_not_phone',
        },
      ],
    }))
    api.exportChatContacts = vi.fn(async () => ({
      account: account.value,
      status: 'success',
      count: 2,
      outputPath: 'G:\\vcf-multi\\contacts.vcf',
    }))

    await open()
    await button('导出联系人').trigger('click')
    await wrapper.find('input[value="vcf"]').setValue()
    await flushPromises()

    const cardSection = wrapper.find('section[aria-label="个人好友名片"]')
    expect(cardSection.text()).toContain('13800138000')
    expect(cardSection.text()).toContain('13900139000')
    expect(cardSection.text()).toContain('13700137000')
    expect(cardSection.text()).toContain('13600136000')

    // Invalid fragments are explicitly surfaced in preview with role="alert" and disabled checkboxes.
    const alerts = cardSection.findAll('[role="alert"]').map(node => node.text())
    expect(alerts).toContain('电话字段包含无效号码片段：bad-phone')
    expect(alerts).toContain('电话字段包含无效号码片段：wxid_not_phone')
    expect(cardSection.find('input[value="wxid_invalid"]').attributes('disabled')).toBeDefined()
    expect(cardSection.find('input[value="wxid_raw_invalid"]').attributes('disabled')).toBeDefined()
    expect(cardSection.find('input[value="wxid_multi"]').attributes('disabled')).toBeUndefined()
    expect(cardSection.find('input[value="wxid_raw_multi"]').attributes('disabled')).toBeUndefined()

    // Valid multi-phone contacts can still be selected, confirmed, and exported.
    await button('选择目录').trigger('click')
    await flushPromises()
    await cardSection.find('input[value="wxid_multi"]').setValue(true)
    await cardSection.find('input[value="wxid_raw_multi"]').setValue(true)
    await button('预览已选').trigger('click')
    await button('开始导出').trigger('click')
    await flushPromises()

    expect(api.exportChatContacts).toHaveBeenCalledWith(expect.objectContaining({
      format: 'vcf',
      account: 'account-a',
      preview_id: 'multi-scope',
      selected_usernames: ['wxid_multi', 'wxid_raw_multi'],
    }))
    expect(wrapper.text()).toContain('导出成功')
  })

  it('VCF 支持跨词多选合并导出、全选当前列表与未预览引导，切号后清空已选', async () => {
    window.wechatDesktop = {
      onAppLockChanged: vi.fn(() => vi.fn()),
      onBackendChanging: vi.fn(() => vi.fn()),
      chooseDirectory: vi.fn(async () => ({ canceled: false, filePaths: ['G:\\vcf-cross'] })),
    }
    api.contactVcards = vi.fn(async ({ account }) => ({
      account,
      previewId: `${account}-all-friends`,
      cards: [
        { username: 'wxid_zhang1', name: '张三', remark: '张客户', phone: '13800138000', phones: ['13800138000'], invalidPhones: [], phoneValid: true, phoneError: '' },
        { username: 'wxid_zhang2', name: '张敏', remark: '', phone: '13800138001', phones: ['13800138001'], invalidPhones: [], phoneValid: true, phoneError: '' },
        { username: 'wxid_zhang_bad', name: '张错号', remark: '', phone: 'bad-phone', phones: [], invalidPhones: ['bad-phone'], phoneValid: false, phoneError: '电话字段包含无效号码片段：bad-phone' },
        { username: 'wxid_li1', name: '李四', remark: '李合作', phone: '13900139000', phones: ['13900139000'], invalidPhones: [], phoneValid: true, phoneError: '' },
      ],
    }))
    api.exportChatContacts = vi.fn(async ({ selected_usernames }) => ({
      account: account.value,
      status: 'success',
      count: selected_usernames.length,
      outputPath: 'G:\\vcf-cross\\contacts.vcf',
    }))

    await open()
    await button('导出联系人').trigger('click')
    await wrapper.find('input[value="vcf"]').setValue()
    await flushPromises()
    await button('选择目录').trigger('click')
    await flushPromises()

    // Full account friend roster loaded once with keyword: ''.
    expect(api.contactVcards).toHaveBeenCalledTimes(1)
    expect(api.contactVcards).toHaveBeenCalledWith({ account: 'account-a', keyword: '' }, expect.any(AbortSignal))

    const searchInput = wrapper.find('input[placeholder="搜索联系人"]')
    const cardSection = () => wrapper.find('section[aria-label="个人好友名片"]')

    // 1. Search "张" -> "全选当前列表" selects only valid 张 friends (skips invalid-phone card).
    await searchInput.setValue('张')
    await flushPromises()
    expect(cardSection().text()).toContain('张三')
    expect(cardSection().text()).not.toContain('李四')
    await button('全选当前列表').trigger('click')
    expect(cardSection().text()).toContain('已选 2 人')
    expect(cardSection().find('input[value="wxid_zhang1"]').element.checked).toBe(true)
    expect(cardSection().find('input[value="wxid_zhang2"]').element.checked).toBe(true)
    expect(cardSection().find('input[value="wxid_zhang_bad"]').element.checked).toBe(false)

    // Uncheck 张敏 so only 1 张 friend remains, and verify inline preview guidance before clicking 预览已选.
    await cardSection().find('input[value="wxid_zhang2"]').setValue(false)
    expect(cardSection().text()).toContain('尚未确认预览')
    expect(cardSection().text()).toContain('请点击「预览已选」')
    expect(wrapper.find('.app-export-summary').text()).toContain('名单 0 人')
    expect(wrapper.find('.app-export-summary').text()).toContain('已勾选 1 人')
    expect(button('开始导出').attributes('disabled')).toBeDefined()

    // 2. Switch search keyword to "李" -> previous "张" selection is preserved; select 李四 via 全选当前列表.
    await searchInput.setValue('李')
    await flushPromises()
    expect(api.contactVcards).toHaveBeenCalledTimes(1)
    expect(cardSection().text()).toContain('李四')
    expect(cardSection().text()).not.toContain('张三')
    expect(cardSection().text()).toContain('已选 1 人')
    expect(cardSection().text()).toContain('含当前筛选外已选 1 人')

    await button('全选当前列表').trigger('click')
    expect(cardSection().text()).toContain('已选 2 人')
    // Toggling 取消全选当前列表 removes only 李四 while preserving 张三.
    await button('取消全选当前列表').trigger('click')
    expect(cardSection().text()).toContain('已选 1 人')
    await cardSection().find('input[value="wxid_li1"]').setValue(true)
    expect(cardSection().text()).toContain('已选 2 人')

    // 3. Click 预览已选 -> merges 张三 + 李四 into 2 confirmed cards -> export passes keyword: '' matching previewId.
    await button('预览已选').trigger('click')
    expect(cardSection().text()).toContain('张三')
    expect(cardSection().text()).toContain('李四')
    expect(wrapper.find('.app-export-summary').text()).toContain('名单 2 人')
    expect(button('开始导出').attributes('disabled')).toBeUndefined()

    await button('开始导出').trigger('click')
    await flushPromises()
    expect(api.exportChatContacts).toHaveBeenCalledWith(expect.objectContaining({
      format: 'vcf',
      account: 'account-a',
      preview_id: 'account-a-all-friends',
      selected_usernames: ['wxid_zhang1', 'wxid_li1'],
      keyword: '',
    }))
    expect(wrapper.text()).toContain('导出成功')

    // 4. Switching account clears cross-keyword selections and reloads for the new account.
    account.value = 'account-b'
    await flushPromises()
    expect(cardSection().text()).toContain('已选 0 人')
    expect(button('开始导出').attributes('disabled')).toBeDefined()
  })
})
