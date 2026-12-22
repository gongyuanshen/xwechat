import { mount, flushPromises } from '@vue/test-utils'
import { computed, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroupMembersSidebar from '~/components/chat/GroupMembersSidebar.vue'
import ErrorNotice from '~/components/ErrorNotice.vue'

let apiMock
let wrapper

vi.mock('~/composables/useApi', () => ({
  useApi: () => apiMock,
}))

vi.mock('~/composables/useAgentPanelResize', () => ({
  useAgentPanelResize: () => ({
    width: ref(300),
    minimum: ref(240),
    maximum: ref(520),
    resizing: ref(false),
    start: vi.fn(),
    finish: vi.fn(),
    keyboard: vi.fn(),
  }),
}))

const sampleMembersResponse = (overrides = {}) => ({
  status: 'success',
  account: 'wxid_self_a1b2',
  username: '10001@chatroom',
  snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
  totalCount: 5,
  filteredCount: 5,
  ownerCount: 1,
  adminCount: 1,
  statsWindowDays: 30,
  cached: false,
  hasMore: false,
  nextOffset: 5,
  members: [
    {
      username: 'wxid_owner',
      displayName: '群主老王',
      groupNickname: '群主老王',
      remark: '老板王总',
      nickname: '王大明',
      alias: 'boss_wang',
      avatar: '/avatar/owner.png',
      role: 'owner',
      isOwner: true,
      isAdmin: false,
      recentMessageCount30d: 42,
      pinyinKey: 'qunzhulaowang',
    },
    {
      username: 'wxid_admin',
      displayName: '运营小李',
      groupNickname: '运营小李',
      remark: '李四',
      nickname: 'Lee',
      alias: 'admin_li',
      avatar: '/avatar/admin.png',
      role: 'admin',
      isOwner: false,
      isAdmin: true,
      recentMessageCount30d: 15,
      pinyinKey: 'yunyingxiaoli',
    },
    {
      username: 'wxid_self',
      displayName: '我自己',
      groupNickname: '',
      remark: '',
      nickname: '我自己',
      alias: 'me_alias',
      avatar: '/avatar/me.png',
      role: 'member',
      isOwner: false,
      isAdmin: false,
      recentMessageCount30d: 8,
      pinyinKey: 'woziji',
    },
    {
      username: 'filehelper',
      displayName: '文件传输助手',
      groupNickname: '',
      remark: '',
      nickname: '文件传输助手',
      alias: '',
      avatar: '',
      role: 'member',
      isOwner: false,
      isAdmin: false,
      recentMessageCount30d: null,
      pinyinKey: 'wenjianchuanshuzhushou',
    },
    {
      username: 'notify@all',
      displayName: '所有人',
      groupNickname: '',
      remark: '',
      nickname: '所有人',
      alias: '',
      avatar: '',
      role: 'member',
      isOwner: false,
      isAdmin: false,
      recentMessageCount30d: null,
      pinyinKey: 'suoyouren',
    },
  ],
  ...overrides,
})

const firstPage = () => sampleMembersResponse({
  hasMore: true,
  nextOffset: 2,
  members: sampleMembersResponse().members.slice(0, 2),
})
const nextGeneration = 'generation-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'

const createChatState = (overrides = {}) => ({
  contactProfileCardOpen: ref(false),
  contactProfileCardMessageId: ref(''),
  closeContactProfileCard: vi.fn(),
  onMessageAvatarMouseEnter: vi.fn(),
  onMessageAvatarMouseLeave: vi.fn(),
  senderFilterUsername: ref(''),
  senderFilterDisplayName: ref(''),
  ...overrides,
})

const mountSidebar = async ({
  account = 'wxid_self_a1b2',
  username = '10001@chatroom',
  privacyMode = false,
  activeSenderFilter = '',
  state = createChatState(),
} = {}) => {
  wrapper = mount(GroupMembersSidebar, {
    props: {
      account,
      username,
      privacyMode,
      activeSenderFilter,
      state,
    },
    global: {
      components: { ErrorNotice },
      stubs: {
        ContactProfileCard: { template: '<div data-testid="profile-card-stub" />' },
      },
    },
    attachTo: document.body,
  })
  await flushPromises()
  return { wrapper, state }
}

const rowByUsername = (uname) => {
  const row = wrapper.find(`[data-member-username="${uname}"]`)
  expect(row.exists(), `未找到成员行 ${uname}`).toBe(true)
  return row
}

const sampleExportPreviewResponse = (overrides = {}) => ({
  status: 'success',
  account: 'wxid_self_a1b2',
  username: '10001@chatroom',
  groupName: '产品研发群',
  source: 'decrypted',
  privacyMode: false,
  redactedFields: [],
  snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
  snapshotTime: '2026-12-16T05:00:00Z',
  totalCount: 5,
  ownerCount: 1,
  adminCount: 1,
  statsWindowDays: 30,
  includeStats: true,
  previewId: 'a'.repeat(64),
  ...overrides,
})

const sampleExportResponse = (overrides = {}) => ({
  status: 'success',
  account: 'wxid_self_a1b2',
  username: '10001@chatroom',
  groupName: '产品研发群',
  source: 'decrypted',
  format: 'csv',
  privacyMode: false,
  redactedFields: [],
  snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
  snapshotTime: '2026-12-16T05:00:00Z',
  exportedAt: '2026-12-16T05:30:00Z',
  totalCount: 5,
  ownerCount: 1,
  adminCount: 1,
  statsWindowDays: 30,
  includeStats: true,
  previewId: 'a'.repeat(64),
  fileName: 'group_members_10001_20261216_053000_12345678.csv',
  mimeType: 'text/csv; charset=utf-8',
  byteLength: 16,
  integrityFormat: 'xwechat-sha256',
  sha256: 'b'.repeat(64),
  checksumsFileName: 'group_members_10001_20261216_053000_12345678.csv.checksums.json',
  checksums: '{"format":"xwechat-sha256","version":1,"exportId":"12345678","files":[]}',
  outputPath: '',
  integrityManifestPath: '',
  content: '\ufeffwxid,显示名称\r\n',
  contentBase64: Buffer.from('\ufeffwxid,显示名称\r\n', 'utf8').toString('base64'),
  ...overrides,
})

beforeEach(() => {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  delete window.wechatDesktop
  apiMock = {
    getChatGroupMembers: vi.fn(async () => sampleMembersResponse()),
    previewGroupMembersExport: vi.fn(async () => sampleExportPreviewResponse()),
    exportGroupMembers: vi.fn(async () => sampleExportResponse()),
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  delete window.wechatDesktop
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('GroupMembersSidebar 群成员侧栏（A4）', () => {
  it('展示成员总数、群主/管理员统计、身份徽章与近 30 天发言数', async () => {
    await mountSidebar()

    expect(apiMock.getChatGroupMembers).toHaveBeenCalledWith({
      account: 'wxid_self_a1b2',
      username: '10001@chatroom',
      limit: 200,
      offset: 0,
      include_stats: true,
      signal: expect.any(AbortSignal),
    })

    expect(wrapper.get('[data-testid="group-members-total"]').text()).toBe('共 5 人')
    expect(wrapper.get('[data-testid="group-members-owner-count"]').text()).toBe('群主 1')
    expect(wrapper.get('[data-testid="group-members-admin-count"]').text()).toBe('管理员 1')

    const ownerRow = rowByUsername('wxid_owner')
    expect(ownerRow.get('[data-testid="member-badge-owner"]').text()).toBe('群主')
    expect(ownerRow.get('[data-testid="member-stats-30d"]').text()).toBe('近30天 42 条')

    const adminRow = rowByUsername('wxid_admin')
    expect(adminRow.get('[data-testid="member-badge-admin"]').text()).toBe('管理员')
    expect(adminRow.get('[data-testid="member-stats-30d"]').text()).toBe('近30天 15 条')

    // 无统计数据的成员不渲染 30 天发言标签
    const systemRow = rowByUsername('filehelper')
    expect(systemRow.find('[data-testid="member-stats-30d"]').exists()).toBe(false)
  })

  it('支持按群昵称、备注、原昵称、wxid 与拼音实时过滤成员，并支持清空搜索', async () => {
    await mountSidebar()
    const input = wrapper.get('[data-testid="group-members-search-input"]')

    // 按备注过滤
    await input.setValue('老板王总')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_owner"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="group-members-match-count"]').text()).toBe('匹配 1 人')

    // 按原昵称过滤（大小写不敏感）
    await input.setValue('lee')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_admin"]').exists()).toBe(true)

    // 按 wxid 过滤
    await input.setValue('wxid_owner')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_owner"]').exists()).toBe(true)

    // 按群昵称过滤
    await input.setValue('运营小李')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_admin"]').exists()).toBe(true)

    // 无匹配提示
    await input.setValue('不存在的成员名称')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(0)
    expect(wrapper.get('[data-testid="group-members-empty"]').text()).toContain('未找到匹配的群成员')

    // 清空恢复全部成员，且全量已加载时不触发多余后端请求
    await wrapper.get('[data-testid="group-members-search-clear"]').trigger('click')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(5)
    expect(apiMock.getChatGroupMembers).toHaveBeenCalledTimes(1)
  })

  it('大群分页未加载完时，关键字搜索防抖请求后端并展示 filteredCount，清空后恢复未筛选列表', async () => {
    vi.useFakeTimers()
    apiMock.getChatGroupMembers
      .mockResolvedValueOnce(sampleMembersResponse({
        totalCount: 350,
        hasMore: true,
        nextOffset: 200,
        members: sampleMembersResponse().members.slice(0, 2),
      }))
      .mockResolvedValueOnce(sampleMembersResponse({
        totalCount: 350,
        filteredCount: 1,
        hasMore: false,
        nextOffset: 1,
        members: [
          {
            username: 'wxid_far_member',
            displayName: '后排赵六',
            groupNickname: '后排赵六',
            remark: '',
            nickname: '赵六',
            alias: '',
            avatar: '',
            role: 'member',
            isOwner: false,
            isAdmin: false,
            recentMessageCount30d: 3,
            pinyinKey: 'houpaizhaoliu',
          },
        ],
      }))

    await mountSidebar()
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(2)

    await wrapper.get('[data-testid="group-members-search-input"]').setValue('赵六')
    vi.advanceTimersByTime(200)
    await flushPromises()

    expect(apiMock.getChatGroupMembers).toHaveBeenLastCalledWith({
      account: 'wxid_self_a1b2',
      username: '10001@chatroom',
      limit: 200,
      offset: 0,
      include_stats: true,
      keyword: '赵六',
      signal: expect.any(AbortSignal),
    })
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_far_member"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="group-members-match-count"]').text()).toBe('匹配 1 人')

    await wrapper.get('[data-testid="group-members-search-clear"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(2)
    expect(wrapper.find('[data-member-username="wxid_owner"]').exists()).toBe(true)
  })

  it.each(['', '李'])('首次搜索未完成时改为“%s”立即中止请求，迟到的结果不能覆盖成员列表', async (next) => {
    vi.useFakeTimers()
    let resolveFirstSearch
    apiMock.getChatGroupMembers
      .mockResolvedValueOnce(firstPage())
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirstSearch = resolve }))
    await mountSidebar()
    const input = wrapper.get('[data-testid="group-members-search-input"]')
    await input.setValue('文件')
    vi.advanceTimersByTime(180)
    const { signal } = apiMock.getChatGroupMembers.mock.calls[1][0]
    await input.setValue(next)
    expect(signal.aborted).toBe(true)
    resolveFirstSearch(sampleMembersResponse({ members: [sampleMembersResponse().members[3]] }))
    await flushPromises()
    expect(wrapper.find('[data-member-username="filehelper"]').exists()).toBe(false)
    expect(wrapper.find('[data-member-username="wxid_admin"]').exists()).toBe(true)
    if (next) await input.setValue('')
    vi.advanceTimersByTime(200)
    expect(apiMock.getChatGroupMembers).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="group-members-loading"]').exists()).toBe(false)
  })

  it('首次远程搜索失败后清空关键词恢复原分页列表', async () => {
    vi.useFakeTimers()
    apiMock.getChatGroupMembers.mockResolvedValueOnce(firstPage()).mockRejectedValueOnce(new Error('查询失败'))
    await mountSidebar()
    await wrapper.get('[data-testid="group-members-search-input"]').setValue('文件')
    vi.advanceTimersByTime(180)
    await flushPromises()
    expect(wrapper.get('[data-testid="group-members-error"]').text()).toContain('查询失败')
    expect(wrapper.find('[data-testid="group-members-match-count"]').exists()).toBe(false)
    await wrapper.get('[data-testid="group-members-search-clear"]').trigger('click')
    expect(wrapper.find('[data-testid="group-members-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(2)
    expect(apiMock.getChatGroupMembers).toHaveBeenCalledTimes(2)
  })

  it('清空大群搜索后继续原快照的分页，不复用搜索偏移量', async () => {
    vi.useFakeTimers()
    const { members } = sampleMembersResponse()
    apiMock.getChatGroupMembers
      .mockResolvedValueOnce(firstPage())
      .mockResolvedValueOnce(sampleMembersResponse({ members: [members[3]], filteredCount: 1, nextOffset: 1 }))
      .mockResolvedValueOnce(sampleMembersResponse({ members: members.slice(2) }))
    await mountSidebar()
    await wrapper.get('[data-testid="group-members-search-input"]').setValue('文件')
    vi.advanceTimersByTime(180)
    await flushPromises()
    await wrapper.get('[data-testid="group-members-search-clear"]').trigger('click')
    await wrapper.get('.overflow-y-auto').trigger('scroll')
    await flushPromises()
    const params = apiMock.getChatGroupMembers.mock.calls[2][0]
    expect(params.offset).toBe(2)
    expect(params).not.toHaveProperty('keyword')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(5)
  })

  it('跨快照翻页时拒绝拼接和自动重试，用户重试从新快照第一页开始', async () => {
    const newPage = sampleMembersResponse({ snapshotGeneration: nextGeneration, members: [sampleMembersResponse().members[2]] })
    apiMock.getChatGroupMembers.mockResolvedValueOnce(firstPage()).mockResolvedValue(newPage)
    await mountSidebar()
    const scroll = wrapper.get('.overflow-y-auto')
    await scroll.trigger('scroll')
    await flushPromises()
    expect(apiMock.getChatGroupMembers.mock.calls[1][0].offset).toBe(2)
    expect(wrapper.get('[data-testid="group-members-error"]').text()).toContain('快照')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(0)
    await scroll.trigger('scroll')
    expect(apiMock.getChatGroupMembers).toHaveBeenCalledTimes(2)
    await wrapper.get('[data-testid="group-members-retry"]').trigger('click')
    await flushPromises()
    expect(apiMock.getChatGroupMembers.mock.calls[2][0].offset).toBe(0)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_self"]').exists()).toBe(true)
  })

  it('远程搜索切换到新快照后，清空搜索时重新请求而非恢复旧成员', async () => {
    vi.useFakeTimers()
    const updated = sampleMembersResponse({ snapshotGeneration: nextGeneration, members: sampleMembersResponse().members.slice(2) })
    apiMock.getChatGroupMembers
      .mockResolvedValueOnce(firstPage())
      .mockResolvedValueOnce({ ...updated, members: [updated.members[1]], filteredCount: 1 })
      .mockResolvedValueOnce(updated)
    await mountSidebar()
    await wrapper.get('[data-testid="group-members-search-input"]').setValue('文件')
    vi.advanceTimersByTime(180)
    await flushPromises()
    expect(wrapper.find('[data-member-username="filehelper"]').exists()).toBe(true)
    await wrapper.get('[data-testid="group-members-search-clear"]').trigger('click')
    await flushPromises()
    expect(apiMock.getChatGroupMembers).toHaveBeenCalledTimes(3)
    expect(apiMock.getChatGroupMembers.mock.calls[2][0]).not.toHaveProperty('keyword')
    expect(wrapper.find('[data-member-username="wxid_owner"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(3)
  })

  it('使用账号资料中的本人微信号禁用自我提及，而不是猜测导入目录名', async () => {
    const account = 'imported-directory'
    apiMock.getChatGroupMembers.mockResolvedValueOnce(sampleMembersResponse({ account }))
    await mountSidebar({ account, state: createChatState({
      chatAccounts: { accountInfoByName: { [account]: { selfUsername: 'wxid_self' } } },
    }) })
    expect(rowByUsername('wxid_self').get('[data-testid="member-action-mention"]').attributes('disabled')).toBeDefined()
  })

  it.each([{ snapshotGeneration: '' }, { account: undefined }, { username: undefined },
    { totalCount: -1 }, { ownerCount: null }, { nextOffset: null }, { hasMore: 'false' },
    { members: [{ username: '' }] }, { members: [{ username: 'peer', recentMessageCount30d: -1 }] },
  ])('拒绝缺失来源或无效的成员数据：%o', async overrides => {
    apiMock.getChatGroupMembers.mockResolvedValueOnce(sampleMembersResponse(overrides))
    await mountSidebar()
    expect(wrapper.find('[data-testid="group-members-error"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(0)
  })

  it('@Ta 按钮对普通/群主/管理员成员发出结构化 mention-member 事件，并严格禁用自己、系统号与 notify@all', async () => {
    await mountSidebar()

    // 群主可以 @Ta
    const ownerMentionBtn = rowByUsername('wxid_owner').get('[data-testid="member-action-mention"]')
    expect(ownerMentionBtn.attributes('disabled')).toBeUndefined()
    await ownerMentionBtn.trigger('click')
    expect(wrapper.emitted('mention-member')).toEqual([[{
      memberId: 'wxid_owner',
      username: 'wxid_owner',
      displayName: '群主老王',
      avatar: '/avatar/owner.png',
    }]])

    // 自己（匹配带 4 位十六进制后缀的 account）禁用 @Ta
    const selfRow = rowByUsername('wxid_self')
    expect(selfRow.get('[data-testid="member-badge-self"]').text()).toBe('我')
    const selfMentionBtn = selfRow.get('[data-testid="member-action-mention"]')
    expect(selfMentionBtn.attributes('disabled')).toBeDefined()
    expect(selfMentionBtn.attributes('title')).toContain('不能 @ 自己')

    // 系统号与 notify@all 禁用 @Ta
    expect(rowByUsername('filehelper').get('[data-testid="member-action-mention"]').attributes('disabled')).toBeDefined()
    const notifyAllBtn = rowByUsername('notify@all').get('[data-testid="member-action-mention"]')
    expect(notifyAllBtn.attributes('disabled')).toBeDefined()
    expect(notifyAllBtn.attributes('title')).toContain('禁止使用 @所有人')
    expect(wrapper.emitted('mention-member')).toHaveLength(1)
  })

  it('只看 Ta 的消息支持筛选、高亮当前成员、从顶栏清除与再次点击取消筛选', async () => {
    const state = createChatState()
    await mountSidebar({ state, activeSenderFilter: '' })

    await rowByUsername('wxid_admin').get('[data-testid="member-action-filter"]').trigger('click')
    expect(wrapper.emitted('filter-sender')).toEqual([[{
      username: 'wxid_admin',
      displayName: '运营小李',
      avatar: '/avatar/admin.png',
    }]])

    // 外部回传 activeSenderFilter 后高亮该成员并显示筛选提示条
    await wrapper.setProps({ activeSenderFilter: 'wxid_admin' })
    expect(rowByUsername('wxid_admin').attributes('data-filtered')).toBe('true')
    expect(rowByUsername('wxid_admin').classes()).toContain('is-filtered')
    expect(wrapper.get('[data-testid="group-members-active-filter"]').text()).toContain('运营小李')

    // 再次点击当前筛选成员按钮发出 null 取消筛选
    await rowByUsername('wxid_admin').get('[data-testid="member-action-filter"]').trigger('click')
    expect(wrapper.emitted('filter-sender')[1]).toEqual([null])

    // 点击筛选提示条中的取消筛选按钮同样发出 null
    await wrapper.get('[data-testid="group-members-clear-filter"]').trigger('click')
    expect(wrapper.emitted('filter-sender')[2]).toEqual([null])
  })

  it('未传 activeSenderFilter prop 时兼容从 state.senderFilterUsername 读取高亮状态', async () => {
    const state = createChatState({
      senderFilterUsername: ref('wxid_owner'),
      senderFilterDisplayName: ref('群主老王'),
    })
    await mountSidebar({ state })

    expect(rowByUsername('wxid_owner').attributes('data-filtered')).toBe('true')
    expect(wrapper.get('[data-testid="group-members-active-filter"]').text()).toContain('群主老王')
  })

  it('右键成员行打开上下文菜单，支持 @Ta、只看 Ta 的消息以及 Escape 关闭', async () => {
    const state = createChatState()
    await mountSidebar({ state })

    await rowByUsername('wxid_admin').trigger('contextmenu', { clientX: 200, clientY: 160 })
    expect(state.closeContactProfileCard).toHaveBeenCalled()

    const menu = document.body.querySelector('[data-testid="group-member-context-menu"]')
    expect(menu).not.toBeNull()
    menu.querySelector('[data-testid="group-member-menu-mention"]').click()
    await flushPromises()

    expect(wrapper.emitted('mention-member')).toEqual([[{
      memberId: 'wxid_admin',
      username: 'wxid_admin',
      displayName: '运营小李',
      avatar: '/avatar/admin.png',
    }]])
    expect(document.body.querySelector('[data-testid="group-member-context-menu"]')).toBeNull()

    // 右键自己时菜单内 @Ta 禁用，只看可用
    await rowByUsername('wxid_self').trigger('contextmenu', { clientX: 220, clientY: 180 })
    const selfMenu = document.body.querySelector('[data-testid="group-member-context-menu"]')
    expect(selfMenu.querySelector('[data-testid="group-member-menu-mention"]').disabled).toBe(true)
    selfMenu.querySelector('[data-testid="group-member-menu-filter"]').click()
    await flushPromises()
    expect(wrapper.emitted('filter-sender')).toEqual([[{
      username: 'wxid_self',
      displayName: '我自己',
      avatar: '/avatar/me.png',
    }]])

    // Escape 关闭菜单
    await rowByUsername('wxid_owner').trigger('contextmenu', { clientX: 180, clientY: 140 })
    expect(document.body.querySelector('[data-testid="group-member-context-menu"]')).not.toBeNull()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(document.body.querySelector('[data-testid="group-member-context-menu"]')).toBeNull()
  })

  it('接口报错或返回不匹配账号/群聊响应时明确报错并支持重试，绝不伪装为空列表', async () => {
    apiMock.getChatGroupMembers.mockRejectedValueOnce(new Error('contact.db 读取失败'))
    await mountSidebar()

    expect(wrapper.get('[data-testid="group-members-error"]').text()).toContain('contact.db 读取失败')
    expect(wrapper.find('[data-testid="group-members-empty"]').exists()).toBe(false)

    // 跨群错配响应同样报错
    apiMock.getChatGroupMembers.mockResolvedValueOnce(sampleMembersResponse({ username: '99999@chatroom' }))
    await wrapper.get('[data-testid="group-members-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="group-members-error"]').text()).toContain('不匹配')
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(0)

    // 正常重试恢复展示
    apiMock.getChatGroupMembers.mockResolvedValueOnce(sampleMembersResponse())
    await wrapper.get('[data-testid="group-members-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="group-members-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(5)
  })

  it('切换群聊或卸载组件时中止在途请求并丢弃晚到响应', async () => {
    let resolveFirst
    apiMock.getChatGroupMembers
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve }))
      .mockResolvedValueOnce(sampleMembersResponse({
        username: '20002@chatroom',
        totalCount: 1,
        ownerCount: 0,
        adminCount: 0,
        members: [{
          username: 'wxid_group2',
          displayName: '二群成员',
          groupNickname: '',
          remark: '',
          nickname: '二群成员',
          alias: '',
          avatar: '',
          role: 'member',
          isOwner: false,
          isAdmin: false,
          recentMessageCount30d: 2,
          pinyinKey: 'erqunchengyuan',
        }],
      }))

    await mountSidebar({ username: '10001@chatroom' })
    const firstSignal = apiMock.getChatGroupMembers.mock.calls[0][0].signal
    expect(firstSignal.aborted).toBe(false)

    await wrapper.setProps({ username: '20002@chatroom' })
    await flushPromises()
    expect(firstSignal.aborted).toBe(true)

    // 即使旧请求晚到，也绝不覆盖当前群聊列表
    resolveFirst(sampleMembersResponse({ username: '10001@chatroom' }))
    await flushPromises()
    expect(wrapper.findAll('[data-testid="group-member-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-member-username="wxid_group2"]').exists()).toBe(true)
    expect(wrapper.find('[data-member-username="wxid_owner"]').exists()).toBe(false)
  })
})

describe('GroupMembersSidebar 群成员名单导出（F1 / #25）', () => {
  it('点击顶部「导出成员名单」展示当前群名、快照时间与成员总数预览，并支持 CSV/JSON 导出下载与 SHA-256 展示', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock-group-members')
    const revokeObjectURL = vi.fn()
    const anchorClicks = []
    const originalCreateElement = document.createElement.bind(document)
    vi.spyOn(URL, 'createObjectURL').mockImplementation(createObjectURL)
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(revokeObjectURL)
    vi.spyOn(document, 'createElement').mockImplementation((tagName, options) => {
      const el = originalCreateElement(tagName, options)
      if (String(tagName).toLowerCase() === 'a') {
        vi.spyOn(el, 'click').mockImplementation(() => {
          anchorClicks.push({ download: el.download, href: el.href })
        })
      }
      return el
    })

    await mountSidebar()
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    expect(apiMock.previewGroupMembersExport).toHaveBeenCalledWith(
      {
        account: 'wxid_self_a1b2',
        username: '10001@chatroom',
        include_stats: true,
        privacy_mode: false,
      },
      expect.any(AbortSignal),
    )

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    expect(dialog).not.toBeNull()
    expect(dialog.querySelector('[data-testid="group-members-export-group-name"]').textContent.trim()).toBe('产品研发群')
    expect(dialog.querySelector('[data-testid="group-members-export-snapshot-time"]').textContent.trim()).toMatch(/2026-12-16/)
    expect(dialog.querySelector('[data-testid="group-members-export-total-count"]').textContent).toContain('共 5 人')
    expect(dialog.querySelector('[data-testid="group-members-export-total-count"]').textContent).toContain('群主 1')

    // 确认导出默认 CSV 格式
    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    expect(apiMock.exportGroupMembers).toHaveBeenCalledWith(
      {
        account: 'wxid_self_a1b2',
        username: '10001@chatroom',
        format: 'csv',
        include_stats: true,
        privacy_mode: false,
        preview_id: 'a'.repeat(64),
      },
      expect.any(AbortSignal),
    )
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-group-members')
    expect(anchorClicks[0].download).toBe('group_members_10001_20261216_053000_12345678.csv')
    const successText = dialog.querySelector('[data-testid="group-members-export-success"]').textContent
    expect(successText).toContain('b'.repeat(64))

    // 切换到 JSON 格式并再次导出
    apiMock.exportGroupMembers.mockResolvedValueOnce(sampleExportResponse({
      format: 'json',
      fileName: 'group_members_10001_20261216_053001_87654321.json',
      mimeType: 'application/json; charset=utf-8',
      sha256: 'c'.repeat(64),
      content: '{"members":[]}\n',
      contentBase64: Buffer.from('{"members":[]}\n', 'utf8').toString('base64'),
    }))
    dialog.querySelector('[data-testid="group-members-export-format-json"]').click()
    await flushPromises()
    expect(dialog.querySelector('[data-testid="group-members-export-success"]')).toBeNull()

    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    expect(apiMock.exportGroupMembers).toHaveBeenLastCalledWith(
      expect.objectContaining({ format: 'json', preview_id: 'a'.repeat(64) }),
      expect.any(AbortSignal),
    )
    expect(anchorClicks[1].download).toBe('group_members_10001_20261216_053001_87654321.json')
    expect(dialog.querySelector('[data-testid="group-members-export-success"]').textContent).toContain('c'.repeat(64))
  })

  it('桌面端选择保存目录后传递 output_dir 并展示落盘路径与校验清单路径', async () => {
    window.wechatDesktop = {
      chooseDirectory: vi.fn(async () => ({ canceled: false, filePaths: ['D:\\exports\\group'] })),
    }
    const createObjectURL = vi.spyOn(URL, 'createObjectURL')
    apiMock.exportGroupMembers.mockResolvedValueOnce(sampleExportResponse({
      format: 'json',
      fileName: 'group_members_10001.json',
      outputPath: 'D:\\exports\\group\\group_members_10001.json',
      integrityManifestPath: 'D:\\exports\\group\\group_members_10001.json.checksums.json',
      sha256: 'd'.repeat(64),
    }))

    await mountSidebar()
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    dialog.querySelector('[data-testid="group-members-export-format-json"]').click()
    await flushPromises()
    dialog.querySelector('[data-testid="group-members-export-choose-dir"]').click()
    await flushPromises()
    expect(dialog.querySelector('[data-testid="group-members-export-dir-value"]').textContent).toContain('D:\\exports\\group')

    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    expect(apiMock.exportGroupMembers).toHaveBeenCalledWith(
      expect.objectContaining({
        format: 'json',
        output_dir: 'D:\\exports\\group',
      }),
      expect.any(AbortSignal),
    )
    expect(createObjectURL).not.toHaveBeenCalled()
    const successEl = dialog.querySelector('[data-testid="group-members-export-success"]')
    expect(successEl.textContent).toContain('D:\\exports\\group\\group_members_10001.json')
    expect(successEl.textContent).toContain('.checksums.json')
  })

  it('隐私模式下展示脱敏提示并透传 privacy_mode；导出在途切换隐私模式会中止旧请求并刷新预览', async () => {
    let resolveInFlight
    apiMock.previewGroupMembersExport
      .mockResolvedValueOnce(sampleExportPreviewResponse())
      .mockResolvedValueOnce(sampleExportPreviewResponse({
        account: 'hidden',
        username: '',
        groupName: '已脱敏群聊',
        privacyMode: true,
        redactedFields: ['wxid', 'groupNickname', 'remark', 'nickname', 'alias'],
        previewId: 'e'.repeat(64),
      }))
    apiMock.exportGroupMembers.mockImplementationOnce(() => new Promise((resolve) => { resolveInFlight = resolve }))
    const createObjectURL = vi.spyOn(URL, 'createObjectURL')

    await mountSidebar({ privacyMode: false })
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()
    const exportSignal = apiMock.exportGroupMembers.mock.calls[0][1]
    expect(exportSignal.aborted).toBe(false)

    // 导出未完成时切换为隐私模式：立即中止未脱敏在途导出并重新获取脱敏预览
    await wrapper.setProps({ privacyMode: true })
    await flushPromises()
    expect(exportSignal.aborted).toBe(true)

    resolveInFlight(sampleExportResponse())
    await flushPromises()
    expect(createObjectURL).not.toHaveBeenCalled()
    expect(dialog.querySelector('[data-testid="group-members-export-privacy-notice"]')).not.toBeNull()
    expect(dialog.querySelector('[data-testid="group-members-export-group-name"]').textContent.trim()).toBe('已脱敏群聊')
  })

  it('预览或导出报错时在弹窗内明确展示错误，绝不伪装成功', async () => {
    apiMock.previewGroupMembersExport
      .mockRejectedValueOnce(new Error('当前账号下未找到该群聊'))
      .mockResolvedValueOnce(sampleExportPreviewResponse())
    apiMock.exportGroupMembers.mockRejectedValueOnce(new Error('群成员快照或导出配置已变化，请重新预览后再导出。'))

    await mountSidebar()
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    expect(dialog.querySelector('[data-testid="group-members-export-error"]').textContent).toContain('当前账号下未找到该群聊')
    expect(dialog.querySelector('[data-testid="group-members-export-confirm"]').disabled).toBe(true)

    // 重试预览成功后发起导出并展示 409 冲突错误
    dialog.querySelector('[data-testid="group-members-export-preview-retry"]').click()
    await flushPromises()
    expect(dialog.querySelector('[data-testid="group-members-export-error"]')).toBeNull()

    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()
    expect(dialog.querySelector('[data-testid="group-members-export-error"]').textContent).toContain('快照')
    expect(dialog.querySelector('[data-testid="group-members-export-success"]')).toBeNull()
  })

  it('切换群聊或切换账号时立即取消在途导出并关闭预览状态，迟到响应不会触发下载', async () => {
    let resolveExport
    apiMock.exportGroupMembers.mockImplementationOnce(() => new Promise((resolve) => { resolveExport = resolve }))
    const createObjectURL = vi.spyOn(URL, 'createObjectURL')

    await mountSidebar({ username: '10001@chatroom' })
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    const signal = apiMock.exportGroupMembers.mock.calls[0][1]
    expect(signal.aborted).toBe(false)

    // 切群立即中止请求并关闭预览弹窗
    await wrapper.setProps({ username: '20002@chatroom' })
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(document.body.querySelector('[data-testid="group-members-export-dialog"]')).toBeNull()

    // 切号同样立即中止在途导出并关闭预览状态
    apiMock.previewGroupMembersExport.mockResolvedValueOnce(sampleExportPreviewResponse({
      account: 'wxid_self_a1b2',
      username: '20002@chatroom',
    }))
    let resolveSecondExport
    apiMock.exportGroupMembers.mockImplementationOnce(() => new Promise((resolve) => { resolveSecondExport = resolve }))
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()
    document.body.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()
    const secondSignal = apiMock.exportGroupMembers.mock.calls[1][1]
    expect(secondSignal.aborted).toBe(false)

    await wrapper.setProps({ account: 'wxid_other_c3d4' })
    await flushPromises()
    expect(secondSignal.aborted).toBe(true)
    expect(document.body.querySelector('[data-testid="group-members-export-dialog"]')).toBeNull()
    resolveSecondExport(sampleExportResponse({ account: 'wxid_self_a1b2', username: '20002@chatroom' }))
    await flushPromises()
    expect(createObjectURL).not.toHaveBeenCalled()
  })

  it('锁屏事件或 HTTP 423 时立即取消在途导出并关闭预览弹窗', async () => {
    let lockListener = null
    window.wechatDesktop = {
      onAppLockChanged: vi.fn((cb) => {
        lockListener = cb
        cb(false)
        return vi.fn()
      }),
      onBackendChanging: vi.fn((cb) => {
        cb(false)
        return vi.fn()
      }),
    }

    let resolveExport
    apiMock.exportGroupMembers.mockImplementationOnce(() => new Promise((resolve) => { resolveExport = resolve }))
    const createObjectURL = vi.spyOn(URL, 'createObjectURL')

    await mountSidebar()
    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()

    const dialog = document.body.querySelector('[data-testid="group-members-export-dialog"]')
    dialog.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    const signal = apiMock.exportGroupMembers.mock.calls[0][1]
    expect(signal.aborted).toBe(false)

    // 桌面锁屏事件触发：中止在途导出、关闭预览窗并禁用导出入口
    lockListener(true)
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(document.body.querySelector('[data-testid="group-members-export-dialog"]')).toBeNull()
    expect(wrapper.get('[data-testid="group-members-export-btn"]').attributes('disabled')).toBeDefined()

    resolveExport(sampleExportResponse())
    await flushPromises()
    expect(createObjectURL).not.toHaveBeenCalled()

    // 解锁后若后端返回 HTTP 423，同样清空关闭预览窗并在侧栏显式提示
    lockListener(false)
    await flushPromises()
    apiMock.previewGroupMembersExport.mockResolvedValueOnce(sampleExportPreviewResponse())
    const lockedErr = Object.assign(new Error('应用已锁定，请先在桌面端解锁'), { status: 423, code: 'APP_LOCK_LOCKED' })
    apiMock.exportGroupMembers.mockRejectedValueOnce(lockedErr)

    await wrapper.get('[data-testid="group-members-export-btn"]').trigger('click')
    await flushPromises()
    document.body.querySelector('[data-testid="group-members-export-confirm"]').click()
    await flushPromises()

    expect(document.body.querySelector('[data-testid="group-members-export-dialog"]')).toBeNull()
    expect(wrapper.get('[data-testid="group-members-error"]').text()).toContain('锁定')
  })
})
