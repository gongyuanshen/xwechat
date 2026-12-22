import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref, nextTick } from 'vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'
import { useChatEditing } from '../composables/chat/useChatEditing'
import { ALL_WECHAT_EMOJIS, WECHAT_EMOJI_CATEGORIES, insertTextAtCursor } from '../utils/wechatEmojis'
import {
  applyMentionInsertion,
  buildNativeQuotePayload,
  canQuoteMessage,
  filterGroupMembersForMention,
  isForbiddenMentionMemberId,
  MENTION_DELIMITER,
  validateSendGuard
} from '../utils/nativeSendHelpers'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))

const makeTextMessage = (overrides = {}) => ({
  id: 'message_0:Msg_abc:42',
  localId: 42,
  serverId: 9007199254740999,
  serverIdStr: '9007199254740999',
  type: 1,
  renderType: 'text',
  createTime: 1730000100,
  isSent: false,
  isRevoked: false,
  senderUsername: 'wxid_alice',
  senderDisplayName: '爱丽丝',
  sender: '爱丽丝',
  content: '明天上午十点开会吗？',
  ...overrides
})

describe('Phase A1 & A5.1 — 私聊引用、群 @成员、会话草稿隔离与内置表情选择器', () => {
  let mockApi
  let aiView

  beforeEach(() => {
    aiView = ref({ selected: {}, drafts: {}, pinned: {} })
    vi.stubGlobal('useState', () => aiView)
    mockApi = {
      sendChatMessage: vi.fn().mockResolvedValue({
        success: true,
        session: 'wxid_alice',
        operation_id: 'op-1',
        intent_id: 'intent-1',
        status: 'server_accepted',
        confirmation: 'server_accepted',
        content_length: 4,
        duration_ms: 42,
        timestamp: Date.now() / 1000,
        server_message_id: '1000001',
        local_id: 99
      }),
      getChatGroupMembers: vi.fn().mockResolvedValue({
        status: 'success',
        members: [
          { username: 'wxid_self', displayName: '我自己', groupNickname: '我', pinyinKey: 'wo' },
          { username: 'notify@all', displayName: '所有人', pinyinKey: 'suoyouren' },
          { username: 'weixin', displayName: '微信团队', pinyinKey: 'weixintuandui' },
          { username: 'filehelper', displayName: '文件传输助手', pinyinKey: 'wenjian' },
          { username: 'gh_official', displayName: '某公众号', pinyinKey: 'gongzhonghao' },
          { username: 'wxid_bob', displayName: '鲍勃', groupNickname: '阿鲍', remark: '老鲍', nickname: 'Bob', pinyinKey: 'abao baobo' },
          { username: 'wxid_carol', displayName: '卡罗尔', nickname: 'Carol', pinyinKey: 'kaluoer carol' }
        ]
      }),
      listChatSendOperations: vi.fn().mockResolvedValue({ status: 'success', total: 0, needs_review_count: 0, operations: [] }),
      reviewChatSendOperation: vi.fn().mockResolvedValue({
        status: 'success',
        operation: { operation_id: 'op-unknown', status: 'reviewed_sent', needs_review: false, review_resolution: 'observed_sent' }
      })
    }
    localStorage.clear()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  describe('A1 — 私聊原生引用回复与严格护栏', () => {
    it('私聊可引用纯文本消息并展示可关闭预览条，发送携带 quote 与 UUID intent_id', async () => {
      const state = reactive({
        selectedAccount: 'wxid_self_a1b2',
        selectedContact: { username: 'wxid_alice', name: '爱丽丝', isGroup: false },
        pendingQuoteCommand: ref(null),
        refreshSelectedMessages: vi.fn()
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })

      state.pendingQuoteCommand = { seq: 1, message: makeTextMessage() }
      await nextTick()

      const preview = wrapper.find('[data-testid="quote-preview-bar"]')
      expect(preview.exists()).toBe(true)
      expect(preview.text()).toContain('爱丽丝')
      expect(preview.text()).toContain('明天上午十点开会吗？')

      await wrapper.find('textarea').setValue('可以，十点准时')
      await wrapper.find('.chat-input-btn-send').trigger('click')
      await flushPromises()

      expect(mockApi.sendChatMessage).toHaveBeenCalledTimes(1)
      const callArg = mockApi.sendChatMessage.mock.calls[0][0]
      expect(callArg.intent_id).toMatch(/^[0-9a-f-]{36}$/i)
      expect(callArg.content).toBe('可以，十点准时')
      expect(callArg.mentions).toBeUndefined()
      expect(callArg.quote).toEqual({
        message_key: 'message_0:Msg_abc:42',
        server_id: '9007199254740999',
        local_id: 42,
        create_time: 1730000100,
        local_type: 1,
        author_id: 'wxid_alice',
        display_name: '爱丽丝',
        text: '明天上午十点开会吗？',
        fingerprint: expect.stringMatching(/^[a-f0-9]{64}$/)
      })
      expect(wrapper.find('[data-testid="quote-preview-bar"]').exists()).toBe(false)

      // Dismissing quote preview clears quote without sending
      wrapper.vm.setQuoteMessage(makeTextMessage())
      await nextTick()
      expect(wrapper.find('[data-testid="quote-preview-bar"]').exists()).toBe(true)
      await wrapper.find('[data-testid="quote-preview-dismiss"]').trigger('click')
      expect(wrapper.find('[data-testid="quote-preview-bar"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('严禁群聊使用引用、严禁引用非文本/撤回消息、严禁引用与 @ 混用', async () => {
      const state = reactive({
        selectedAccount: 'wxid_self',
        selectedContact: { username: '12345@chatroom', name: '项目群', isGroup: true }
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })

      const ok = wrapper.vm.setQuoteMessage(makeTextMessage())
      await nextTick()
      expect(ok).toBe(false)
      expect(wrapper.vm.pendingQuote).toBe(null)
      expect(wrapper.find('.chat-input-error-banner').text()).toContain('WECHAT_NATIVE_INVALID_REQUEST')
      expect(wrapper.find('.chat-input-error-banner').text()).toContain('私聊')

      expect(canQuoteMessage(makeTextMessage({ renderType: 'image', type: 3 }), { isGroup: false })).toBe(false)
      expect(canQuoteMessage(makeTextMessage({ isRevoked: true }), { isGroup: false })).toBe(false)
      expect(canQuoteMessage(makeTextMessage({ _optimistic: true }), { isGroup: false })).toBe(false)
      expect(canQuoteMessage(makeTextMessage({ serverIdStr: '', serverId: 0 }), { isGroup: false })).toBe(false)

      const mixGuard = validateSendGuard({
        text: `@鲍勃${MENTION_DELIMITER}你好`,
        quote: buildNativeQuotePayload(makeTextMessage(), { account: 'wxid_self', contactUsername: 'wxid_alice' }),
        mentions: [{ member_id: 'wxid_bob', display_name: '鲍勃' }],
        isGroup: true
      })
      expect(mixGuard.ok).toBe(false)
      expect(mixGuard.code).toBe('WECHAT_NATIVE_INVALID_REQUEST')
      wrapper.unmount()
    })
  })

  describe('A1 — 群聊 @成员选择器、程序化 @Ta 与硬性封禁 notify@all', () => {
    it('群聊键入 @ 弹出成员列表，过滤自己/系统号/notify@all，支持拼音与备注搜索并插入 @显示名\\u2005', async () => {
      const state = reactive({
        selectedAccount: 'wxid_self_a1b2',
        selectedContact: { username: '12345@chatroom', name: '项目群', isGroup: true },
        pendingMentionCommand: ref(null)
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })

      const textarea = wrapper.find('textarea')
      await textarea.setValue('@abao')
      textarea.element.setSelectionRange(5, 5)
      await textarea.trigger('input')
      await flushPromises()

      expect(mockApi.getChatGroupMembers).toHaveBeenCalledWith(expect.objectContaining({
        account: 'wxid_self_a1b2',
        username: '12345@chatroom',
        include_stats: false
      }))
      const popover = wrapper.find('[data-testid="mention-picker-popover"]')
      expect(popover.exists()).toBe(true)
      expect(popover.text()).toContain('不支持 @所有人')
      const options = popover.findAll('.mention-picker-option')
      expect(options).toHaveLength(1)
      expect(options[0].attributes('data-member-id')).toBe('wxid_bob')
      const optionTexts = options.map((opt) => opt.text()).join(' ')
      const optionIds = options.map((opt) => opt.attributes('data-member-id'))
      expect(optionIds).not.toContain('notify@all')
      expect(optionTexts).not.toContain('所有人')
      expect(optionTexts).not.toContain('我自己')
      expect(optionTexts).not.toContain('微信团队')
      expect(optionTexts).not.toContain('文件传输助手')

      // Pressing Enter while mention popover is open selects member instead of sending
      await textarea.trigger('keydown.enter.exact')
      await flushPromises()
      expect(mockApi.sendChatMessage).not.toHaveBeenCalled()
      expect(wrapper.vm.draftText).toBe(`@鲍勃${MENTION_DELIMITER}`)
      expect(wrapper.vm.pendingMentions).toEqual([
        { member_id: 'wxid_bob', display_name: '鲍勃', avatar: '' }
      ])

      // Submitting without body text after @前缀 is blocked cleanly
      await wrapper.find('.chat-input-btn-send').trigger('click')
      await flushPromises()
      expect(mockApi.sendChatMessage).not.toHaveBeenCalled()
      expect(wrapper.find('.chat-input-error-banner').text()).toContain('请输入消息正文')

      // Adding body text and sending succeeds with structured mentions
      await textarea.setValue(`@鲍勃${MENTION_DELIMITER}请查收一下会议纪要`)
      await textarea.trigger('input')
      await wrapper.find('.chat-input-btn-send').trigger('click')
      await flushPromises()

      expect(mockApi.sendChatMessage).toHaveBeenCalledTimes(1)
      expect(mockApi.sendChatMessage.mock.calls[0][0]).toEqual(expect.objectContaining({
        account: 'wxid_self_a1b2',
        username: '12345@chatroom',
        content: `@鲍勃${MENTION_DELIMITER}请查收一下会议纪要`,
        mentions: [{ member_id: 'wxid_bob', display_name: '鲍勃' }]
      }))

      // Programmatic @Ta (from ChatOverlays / GroupMembersSidebar)
      state.pendingMentionCommand = { seq: 1, member: { memberId: 'wxid_carol', username: 'wxid_carol', displayName: '卡罗尔' } }
      await nextTick()
      expect(wrapper.vm.draftText).toBe(`@卡罗尔${MENTION_DELIMITER}`)
      expect(wrapper.vm.pendingMentions).toEqual([{ member_id: 'wxid_carol', display_name: '卡罗尔', avatar: '' }])
      wrapper.unmount()
    })

    it('硬性封禁 notify@all（含大小写变体）、自己、群号与系统号，任何入口都不得绕过', async () => {
      expect(isForbiddenMentionMemberId('notify@all')).toBe(true)
      expect(isForbiddenMentionMemberId('NOTIFY@ALL')).toBe(true)
      expect(isForbiddenMentionMemberId('12345@chatroom')).toBe(true)
      expect(isForbiddenMentionMemberId('wxid_me', { selfUsername: 'wxid_me' })).toBe(true)
      expect(isForbiddenMentionMemberId('wxid_me', { account: 'wxid_me_abcd' })).toBe(true)
      expect(isForbiddenMentionMemberId('filehelper')).toBe(true)

      const filtered = filterGroupMembersForMention(
        [
          { username: 'notify@all', displayName: '所有人' },
          { username: 'wxid_me', displayName: '我' },
          { username: 'wxid_bob', displayName: '鲍勃' }
        ],
        '',
        { account: 'wxid_me_1234' }
      )
      expect(filtered.map((m) => m.memberId)).toEqual(['wxid_bob'])

      expect(() => applyMentionInsertion({
        text: '',
        mentions: [],
        member: { memberId: 'notify@all', displayName: '所有人' },
        isGroup: true
      })).toThrow()

      const guard = validateSendGuard({
        text: `@所有人${MENTION_DELIMITER}通知`,
        mentions: [{ member_id: 'notify@all', display_name: '所有人' }],
        isGroup: true
      })
      expect(guard.ok).toBe(false)
      expect(guard.message).toContain('notify@all')
    })

    it('群成员接口返回非数组或跨会话失配响应时显式报错且不静默缓存空列表', async () => {
      mockApi.getChatGroupMembers
        .mockResolvedValueOnce({ status: 'success', account: 'wxid_self', username: '12345@chatroom', members: null })
        .mockResolvedValueOnce({ status: 'success', account: 'wxid_other', username: '12345@chatroom', members: [] })
        .mockResolvedValueOnce({
          status: 'success',
          account: 'wxid_self',
          username: '12345@chatroom',
          members: [{ username: 'wxid_bob', displayName: '鲍勃', pinyinKey: 'baobo' }]
        })

      const state = reactive({
        selectedAccount: 'wxid_self',
        selectedContact: { username: '12345@chatroom', name: '项目群', isGroup: true }
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })
      const textarea = wrapper.find('textarea')

      // 1) Invalid non-array members -> explicit error, NOT cached
      await textarea.setValue('@')
      await flushPromises()
      expect(mockApi.getChatGroupMembers).toHaveBeenCalledTimes(1)
      expect(wrapper.find('[data-testid="mention-picker-popover"]').text()).toContain('群成员列表响应格式无效')

      // 2) Mismatched account -> explicit error, NOT cached
      await textarea.setValue('@b')
      await flushPromises()
      expect(mockApi.getChatGroupMembers).toHaveBeenCalledTimes(2)
      expect(wrapper.find('[data-testid="mention-picker-popover"]').text()).toContain('群成员列表响应与当前会话不匹配')

      // 3) Valid response on next attempt succeeds and populates members
      await textarea.setValue('@bo')
      await flushPromises()
      expect(mockApi.getChatGroupMembers).toHaveBeenCalledTimes(3)
      const options = wrapper.findAll('.mention-picker-option')
      expect(options).toHaveLength(1)
      expect(options[0].attributes('data-member-id')).toBe('wxid_bob')
      wrapper.unmount()
    })
  })

  describe('A1 — 独立会话草稿隔离与瞬态错误清理（保留 needs_review）', () => {
    it('restores each owner’s draft when switching accounts remounts the same peer', async () => {
      const peer = { username: 'wxid_alice', name: 'Alice' }
      const selectedAccount = ref('owner_a')
      const selectedContact = ref(peer)
      const scope = { selectedAccount, selectedContact, api: mockApi }
      const state = { ...scope, ...useChatEditing(scope) }
      const open = () => mount(MessageInputWorkspace, { props: { state } })
      let editor = open()
      const switchTo = (owner) => {
        selectedAccount.value = owner
        // The page clears the contact during loading, so ConversationPane removes the editor.
        selectedContact.value = null
        editor.unmount()
        selectedContact.value = peer
        editor = open()
      }

      try {
        editor.vm.setQuoteMessage(makeTextMessage())
        await editor.get('textarea').setValue('first draft')
        switchTo('owner_b')
        expect(editor.get('textarea').element.value).toBe('')
        expect(editor.vm.pendingQuote).toBeNull()
        await editor.get('textarea').setValue('second draft')
        switchTo('owner_a')
        expect(editor.get('textarea').element.value).toBe('first draft')
        expect(editor.vm.pendingQuote?.server_id).toBe('9007199254740999')
        switchTo('owner_b')
        expect(editor.get('textarea').element.value).toBe('second draft')
        expect(editor.vm.pendingQuote).toBeNull()
        expect(mockApi.sendChatMessage).not.toHaveBeenCalled()
      } finally {
        editor.unmount()
      }
    })

    it('forgets removed accounts without discarding another owner’s drafts', () => {
      const { draftStore } = useChatEditing({ api: mockApi })
      draftStore.save('owner', 'peer', { text: 'removed' })
      draftStore.save('owner', 'group@chatroom', { text: 'removed group' })
      draftStore.save('owner_b', 'peer', { text: 'keep' })
      draftStore.retainAccounts(['owner_b'])
      expect(draftStore.size()).toBe(1)
      expect(draftStore.load('owner_b', 'peer').text).toBe('keep')
    })

    it('discards an outdated suggestion after switching away and back to the same peer', async () => {
      let finish
      mockApi.getAiSuggestedReply = () => new Promise(resolve => { finish = resolve })
      const state = reactive({ selectedAccount: 'owner_a', selectedContact: { username: 'wxid_alice', name: 'Alice' } })
      const editor = mount(MessageInputWorkspace, { props: { state, api: mockApi } })
      try {
        const request = editor.vm.handleAiSuggest()
        state.selectedAccount = 'owner_b'
        state.selectedAccount = 'owner_a'
        await editor.get('textarea').setValue('new draft')
        finish({ suggestion: 'outdated draft' })
        await request
        expect(editor.get('textarea').element.value).toBe('new draft')
        expect(editor.vm.isGeneratingAiReply).toBe(false)
      } finally {
        editor.unmount()
      }
    })

    it('按 account::username 隔离暂存 text/quote/mentions，切换会话清除瞬态错误但保留原会话 needs_review 提示', async () => {
      mockApi.sendChatMessage.mockRejectedValueOnce({
        code: 'WECHAT_NATIVE_SEND_UNKNOWN',
        detail: {
          code: 'WECHAT_NATIVE_SEND_UNKNOWN',
          message: '提交结果未知，请人工核对',
          needs_review: true,
          operation_id: 'op-unknown-a'
        }
      })

      const state = reactive({
        selectedAccount: 'acc_1',
        selectedContact: { username: 'wxid_alice', name: '爱丽丝', isGroup: false }
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })

      // Session A: quote + draft text + outcome_unknown -> needs_review banner + errorInfo
      wrapper.vm.setQuoteMessage(makeTextMessage())
      await wrapper.find('textarea').setValue('发给爱丽丝的重要草稿')
      await wrapper.find('textarea').trigger('input')
      await wrapper.find('.chat-input-btn-send').trigger('click')
      await flushPromises()

      expect(wrapper.find('[data-testid="session-needs-review-banner"]').exists()).toBe(true)
      expect(wrapper.find('.chat-input-error-banner').exists()).toBe(true)

      // Switch to Session B (group chat): Session A's draft & transient error MUST NOT leak to B
      state.selectedContact = { username: '999@chatroom', name: '产品群', isGroup: true }
      await nextTick()

      expect(wrapper.vm.draftText).toBe('')
      expect(wrapper.vm.pendingQuote).toBe(null)
      expect(wrapper.find('.chat-input-error-banner').exists()).toBe(false)
      expect(wrapper.find('[data-testid="session-needs-review-banner"]').exists()).toBe(false)

      // Draft in Session B with @mention
      wrapper.vm.selectMentionMember({ memberId: 'wxid_bob', displayName: '鲍勃' })
      await wrapper.find('textarea').setValue(`@鲍勃${MENTION_DELIMITER}群里草稿`)
      await wrapper.find('textarea').trigger('input')

      // Switch back to Session A: restores A's text + quote AND preserves A's needs_review notice (while transient error remains cleared)
      state.selectedContact = { username: 'wxid_alice', name: '爱丽丝', isGroup: false }
      await nextTick()

      expect(wrapper.vm.draftText).toBe('发给爱丽丝的重要草稿')
      expect(wrapper.vm.pendingQuote?.server_id).toBe('9007199254740999')
      expect(wrapper.vm.pendingMentions).toEqual([])
      expect(wrapper.find('.chat-input-error-banner').exists()).toBe(false)
      expect(wrapper.find('[data-testid="session-needs-review-banner"]').exists()).toBe(true)

      // Switch back to Session B: restores B's @mention + text
      state.selectedContact = { username: '999@chatroom', name: '产品群', isGroup: true }
      await nextTick()
      expect(wrapper.vm.draftText).toBe(`@鲍勃${MENTION_DELIMITER}群里草稿`)
      expect(wrapper.vm.pendingMentions).toEqual([{ member_id: 'wxid_bob', display_name: '鲍勃' }])
      wrapper.unmount()
    })
  })

  describe('A5.1 — 内置微信默认表情选择器（零外网请求）', () => {
    it('全部内置表情均为本地 /wxemoji 静态资源，且在光标位置准确插入表情码并保留 Enter/Shift+Enter 行为', async () => {
      expect(WECHAT_EMOJI_CATEGORIES.length).toBeGreaterThanOrEqual(4)
      expect(ALL_WECHAT_EMOJIS.length).toBeGreaterThan(50)
      for (const item of ALL_WECHAT_EMOJIS) {
        expect(item.src.startsWith('/wxemoji/')).toBe(true)
        expect(item.src).not.toMatch(/^https?:/i)
        expect(item.code).toMatch(/^\[.+\]$/)
      }

      expect(insertTextAtCursor('你好世界', '[微笑]', 2, 2)).toEqual({
        nextText: '你好[微笑]世界',
        nextCursor: 6
      })

      const state = reactive({
        selectedAccount: 'acc_1',
        selectedContact: { username: 'wxid_alice', name: '爱丽丝', isGroup: false }
      })
      const wrapper = mount(MessageInputWorkspace, { props: { state, api: mockApi } })

      const textarea = wrapper.find('textarea')
      await textarea.setValue('你好世界')
      textarea.element.setSelectionRange(2, 2)

      await wrapper.find('[data-testid="chat-input-btn-emoji"]').trigger('click')
      const picker = wrapper.find('[data-testid="wechat-emoji-picker"]')
      expect(picker.exists()).toBe(true)

      // Switch to gestures category tab and back to faces
      await wrapper.find('[data-testid="emoji-tab-gestures"]').trigger('click')
      expect(wrapper.find('[data-emoji-code="[666]"]').exists()).toBe(true)
      await wrapper.find('[data-testid="emoji-tab-faces"]').trigger('click')

      await wrapper.find('[data-emoji-code="[微笑]"]').trigger('click')
      await nextTick()

      expect(wrapper.vm.draftText).toBe('你好[微笑]世界')
      expect(wrapper.find('[data-testid="wechat-emoji-picker"]').exists()).toBe(false)

      // Shift+Enter does not send; Enter sends
      await textarea.trigger('keydown', { key: 'Enter', shiftKey: true })
      expect(mockApi.sendChatMessage).not.toHaveBeenCalled()
      await textarea.trigger('keydown.enter.exact')
      await flushPromises()
      expect(mockApi.sendChatMessage).toHaveBeenCalledTimes(1)
      expect(mockApi.sendChatMessage.mock.calls[0][0].content).toBe('你好[微笑]世界')
      wrapper.unmount()
    })
  })
})
