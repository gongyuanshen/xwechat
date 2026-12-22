import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConversationPane from '../components/chat/ConversationPane.vue'
import { useGroupPins } from '../composables/chat/useGroupPins'
import { createEmptySearchContext, useChatSearch } from '../composables/chat/useChatSearch'
import { useApi } from '../composables/useApi'

const account = 'account', username = 'room@chatroom'
const generation = 'generation-' + 'a'.repeat(32)
const serverId = '9007199254740993', anchor = 'far-original'
const group = { username, name: '测试群', isGroup: true }
const item = { serverIdStr: serverId, anchorId: anchor, status: 'available', preview: '[群公告] 14:20', reason: '' }
const identity = { account, username, snapshotGeneration: generation }
const list = { ...identity, status: 'success', items: [item], reason: '' }
const latest = { id: 'same-text', content: '相同的文字' }
const around = { ...identity, anchorServerId: serverId, anchorId: anchor, anchorIndex: 1,
  messages: [{ id: 'previous' }, { ...latest, id: anchor }] }
const strip = '[data-testid="group-pins"]', toggle = '[aria-label="置顶消息"]'
const row = '[data-testid="open-group-pin"]', refresh = '[aria-label="刷新置顶消息"]'
const deferred = () => {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

let wrapper, originalClient
beforeEach(() => {
  originalClient = process.client
  process.client = true
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.stubGlobal('useApiBase', () => '/api')
})
afterEach(() => {
  wrapper?.unmount()
  process.client = originalClient
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const setup = async (initial = list, currentGeneration = generation) => {
  const fetch = vi.fn().mockResolvedValueOnce(initial)
  vi.stubGlobal('$fetch', fetch)
  const active = ref(true), revision = ref(1), snapshot = ref({ generation: currentGeneration, revision: 1 })
  const args = {
    api: useApi(), selectedAccount: ref(account), selectedContact: ref(group), contacts: ref([group]),
    privacyMode: ref(false), searchContext: ref(createEmptySearchContext()), allMessages: ref({ [username]: [latest] }),
    messagesMeta: ref({}), messages: ref([]), messageContainerRef: ref(null), hasMoreMessages: ref(false),
    isLoadingMessages: ref(false), isJumpingToFirst: ref(false), normalizeMessage: message => message, updateJumpToBottomState: vi.fn(),
    scrollToMessageId: vi.fn(async () => true), flashMessage: vi.fn(), highlightMessageId: ref(''),
    selectContact: vi.fn(), loadMoreMessages: vi.fn(), openGroupAnnouncement: vi.fn(),
    groupAnnouncement: latest.content, groupAnnouncementOpen: false, groupMembersSidebarOpen: false,
    isRefreshingMessages: ref(false), aiSidebarOpen: false, voiceSidebarOpen: false, resourceSidebarOpen: false,
    messageSearchOpen: false, showJumpToBottom: false, closeGroupAnnouncement: vi.fn(),
    refreshChatFromWechat: vi.fn(), toggleAiSidebar: vi.fn(), toggleGroupMembersSidebar: vi.fn(),
    toggleVoiceSidebar: vi.fn(), toggleResourceSidebar: vi.fn(), toggleMessageSearch: vi.fn()
  }
  wrapper = mount(defineComponent({
    setup() {
      const { locateByAnchorId } = useChatSearch(args)
      const groupPins = useGroupPins({ api: args.api, account: args.selectedAccount, contact: args.selectedContact,
        active, revision, snapshot, locateByAnchorId })
      const state = { ...args, groupPins }
      return () => h(ConversationPane, { state })
    }
  }), { global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true } } })
  await flushPromises()
  return { ...args, fetch, active, revision, snapshot }
}

const jump = async () => {
  await wrapper.get(toggle).trigger('click')
  await wrapper.get(row).trigger('click')
  await flushPromises()
}

describe('当前群置顶', () => {
  it('与群公告分开；仅按超大 ID 及唯一锚点定位同文原件，不逐页查找', async () => {
    const state = await setup()
    expect(state.fetch).toHaveBeenCalledWith('/chat/group-pins', expect.objectContaining({ query: { account, username } }))
    expect(wrapper.get(strip).text()).toContain('置顶消息 · 1')
    expect(wrapper.get(strip).text()).toContain(item.preview)
    await wrapper.get('[title="查看群公告"]').trigger('click')
    expect(state.openGroupAnnouncement).toHaveBeenCalledOnce()
    state.fetch.mockResolvedValueOnce(around)
    await jump()
    expect(state.fetch).toHaveBeenCalledTimes(2)
    const [url, options] = state.fetch.mock.calls[1]
    expect(url.split('?')[0]).toBe('/chat/messages/around')
    expect(Object.fromEntries(new URLSearchParams(url.split('?')[1]))).toMatchObject({
      account, username, anchor_id: anchor, pin_server_id: serverId, pin_generation: generation
    })
    expect(options.retry).toBe(0)
    expect(state.searchContext.value).toMatchObject({ active: true, kind: 'pin', anchorId: anchor, anchorIndex: 1 })
    expect(state.allMessages.value[username]).toEqual(around.messages)
    expect(state.flashMessage).toHaveBeenCalledWith(anchor)
    expect(state.scrollToMessageId).toHaveBeenCalledWith(anchor)
    expect(state.loadMoreMessages).not.toHaveBeenCalled()
    expect(state.selectContact).not.toHaveBeenCalled()
  })

  it('原文缺失、匹配不唯一和隐私模式均不暴露原文；单聊无入口', async () => {
    const missing = { status: 'missing', serverIdStr: '2', anchorId: null, reason: '记录已删除' }
    const ambiguous = { status: 'ambiguous', serverIdStr: '3', anchorId: null, reason: '存在多条记录' }
    const state = await setup({ ...list, items: [item, missing, ambiguous] })
    state.privacyMode.value = true
    await wrapper.get(toggle).trigger('click')
    expect(wrapper.get(strip).html()).not.toContain(item.preview)
    expect(wrapper.get(strip).text()).toContain('已隐藏预览')
    const rows = wrapper.findAll(row)
    expect(rows).toHaveLength(3)
    expect(rows[0].attributes('data-server-id')).toBe(serverId)
    expect(rows[1].text()).toContain('原文缺失')
    expect(rows[2].text()).toContain('匹配不唯一')
    for (const button of rows.slice(1)) expect(button.element.disabled).toBe(true)
    state.selectedContact.value = { username: 'friend', name: '好友', isGroup: false }
    await flushPromises()
    expect(wrapper.find(strip).exists()).toBe(false)
    expect(state.fetch).toHaveBeenCalledOnce()
  })

  it('加载窗口时禁止跳转，解除后可定位；刷新原位替换的旧快照后移除置顶', async () => {
    const state = await setup({ ...list, snapshotGeneration: 'legacy' }, 'legacy')
    state.isLoadingMessages.value = true
    await wrapper.get(toggle).trigger('click')
    expect(wrapper.get(row).element.disabled).toBe(true)
    state.isLoadingMessages.value = false
    await flushPromises()
    expect(wrapper.get(row).element.disabled).toBe(false)
    state.fetch.mockResolvedValueOnce({ ...list, snapshotGeneration: 'legacy', items: [] })
    await wrapper.get(refresh).trigger('click')
    await flushPromises()
    expect(wrapper.find(row).exists()).toBe(false)
    expect(wrapper.get(strip).text()).toContain('暂无置顶消息')
    expect(wrapper.find('[title="查看群公告"]').exists()).toBe(true)
  })

  it('不支持、读取失败和空列表分别展示，手动刷新可重试', async () => {
    const state = await setup({ ...list, status: 'unsupported', items: [], reason: '版本不支持' })
    expect(wrapper.get(strip).text()).toContain('版本不支持')
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    state.fetch.mockRejectedValueOnce(new Error('读取出错')).mockResolvedValueOnce({ ...list, items: [] })
    await wrapper.get(refresh).trigger('click')
    await flushPromises()
    expect(logged).toHaveBeenCalledOnce()
    expect(wrapper.get('[role=alert]').text()).toContain('读取出错')
    await wrapper.get(refresh).trigger('click')
    await flushPromises()
    expect(wrapper.get(strip).text()).toContain('暂无置顶消息')
    expect(wrapper.find(toggle).exists()).toBe(false)
  })

  it.each([{ username: 'other@chatroom' }, { account: 'other' }, { snapshotGeneration: 'legacy' },
    { items: [{ ...item, serverIdStr: 123 }] }, { items: null }])('拒绝错位或无效的置顶列表 %o', async mismatch => {
    await setup({ ...list, ...mismatch })
    expect(wrapper.get('[role=alert]').text()).toContain('读取置顶消息失败')
    expect(wrapper.find(toggle).exists()).toBe(false)
  })

  it('切群再切回，迟到的同群旧列表不能覆盖取消置顶后的结果', async () => {
    const task = deferred(), state = await setup(task.promise)
    const signal = state.fetch.mock.calls[0][1].signal
    state.fetch.mockResolvedValueOnce({ ...list, items: [] })
    state.selectedContact.value = { ...group, username: 'other@chatroom' }
    state.selectedContact.value = group
    expect(signal.aborted).toBe(true)
    task.resolve(list)
    await flushPromises()
    expect(wrapper.get(strip).text()).toContain('暂无置顶消息')
    expect(state.fetch).toHaveBeenCalledTimes(2)
  })

  it.each(['account', 'group', 'generation', 'revision', 'lock', 'refresh'])('跳转期间使旧请求失效：%s', async action => {
    const task = deferred(), state = await setup()
    state.fetch.mockReturnValueOnce(task.promise).mockResolvedValueOnce({ ...list, items: [] })
    await jump()
    const signal = state.fetch.mock.calls[1][1].signal
    if (action === 'account') { state.selectedAccount.value = 'other'; state.selectedAccount.value = account }
    if (action === 'group') { state.selectedContact.value = null; state.selectedContact.value = group }
    if (action === 'generation') { state.snapshot.value.generation = 'legacy'; state.snapshot.value.generation = generation }
    if (action === 'revision') state.revision.value++
    if (action === 'lock') state.active.value = false
    if (action === 'refresh') await wrapper.get(refresh).trigger('click')
    expect(signal.aborted).toBe(true)
    task.resolve(around)
    await flushPromises()
    expect(state.flashMessage).not.toHaveBeenCalled()
    expect(state.searchContext.value.active).toBe(false)
    expect(state.allMessages.value[username]).toEqual([latest])
    if (action === 'lock') expect(wrapper.find(strip).exists()).toBe(false)
    else expect(wrapper.get(strip).text()).toContain('暂无置顶消息')
  })

  it('服务器复核时已取消置顶，不切换窗口并显示原因', async () => {
    const state = await setup()
    vi.spyOn(console, 'error').mockImplementation(() => {})
    state.fetch.mockImplementationOnce((url, options) => options.onResponseError({
      response: { status: 409, _data: { detail: '该消息已取消置顶' } }
    }))
    await jump()
    expect(wrapper.get('[role=alert]').text()).toContain('该消息已取消置顶')
    expect(state.searchContext.value.active).toBe(false)
    expect(state.allMessages.value[username]).toEqual([latest])
    expect(state.flashMessage).not.toHaveBeenCalled()
  })

  it.each([{ username: 'other@chatroom' }, { account: 'other' }, { snapshotGeneration: 'legacy' },
    { anchorServerId: '9007199254740992' }, { anchorId: 'same-text' }, { anchorIndex: 0 }])(
    '拒绝错位的定位结果 %o', async mismatch => {
      const state = await setup()
      state.fetch.mockResolvedValueOnce({ ...around, ...mismatch })
      await jump()
      expect(wrapper.get('[role=alert]').text()).toContain('置顶消息或原文已变化')
      expect(state.searchContext.value.active).toBe(false)
      expect(state.allMessages.value[username]).toEqual([latest])
      expect(state.flashMessage).not.toHaveBeenCalled()
    })
})
