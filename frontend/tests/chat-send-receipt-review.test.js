import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import SendReceiptCapsule from '../components/chat/SendReceiptCapsule.vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'
import MessageList from '../components/chat/MessageList.vue'
import ConversationPane from '../components/chat/ConversationPane.vue'
import { useChatMessages } from '../composables/chat/useChatMessages'
import { useApi } from '../composables/useApi'
import {
  mapBackendStatusToReceiptState,
  reconcileOptimisticWithSynced,
  SEND_RECEIPT_STATES
} from '../utils/sendReceipt'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))
vi.mock('~/lib/server-error-logging', () => ({ reportServerError: vi.fn() }))

describe('Phase A2 & A4 — 7 态回执胶囊、人工核销（零自动重发）、发后即时同步与 useApi 契约', () => {
  beforeEach(() => {
    vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
    localStorage.clear()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    localStorage.clear()
  })

  it('7 态回执状态映射完整且 SendReceiptCapsule 正确渲染中文标签、阶段与错误码', () => {
    expect(Object.values(SEND_RECEIPT_STATES).map((s) => s.label)).toEqual([
      '等待发送',
      '等待回执',
      '等待确认',
      '服务器已受理',
      '已在微信发出',
      '结果待核实',
      '发送被拒绝'
    ])

    expect(mapBackendStatusToReceiptState({ status: 'queued' })).toBe('waiting_send')
    expect(mapBackendStatusToReceiptState({ status: 'submitted' })).toBe('waiting_receipt')
    expect(mapBackendStatusToReceiptState({ confirmation: 'local_queued' })).toBe('waiting_confirm')
    expect(mapBackendStatusToReceiptState({ confirmation: 'server_accepted' })).toBe('server_accepted')
    expect(mapBackendStatusToReceiptState({ confirmation: 'local_outgoing_observed' })).toBe('local_outgoing_observed')
    expect(mapBackendStatusToReceiptState({ status: 'reviewed_sent' })).toBe('local_outgoing_observed')
    expect(mapBackendStatusToReceiptState({ status: 'outcome_unknown', needsReview: true })).toBe('needs_review')
    expect(mapBackendStatusToReceiptState({ status: 'outcome_unknown', resolution: 'observed_sent' })).toBe('needs_review')
    expect(mapBackendStatusToReceiptState({ status: 'rejected', confirmation: 'server_accepted' })).toBe('needs_review')
    expect(mapBackendStatusToReceiptState({ status: 'reviewed_sent', resolution: 'observed_sent', needsReview: true })).toBe('needs_review')
    expect(mapBackendStatusToReceiptState({ status: 'rejected', errorCode: 'WECHAT_NATIVE_SEND_REJECTED' })).toBe('rejected')
    expect(mapBackendStatusToReceiptState({ status: 'reviewed_not_sent', resolution: 'confirmed_not_sent' })).toBe('rejected')

    const wrapper = mount(SendReceiptCapsule, {
      props: {
        receipt: {
          receiptState: 'rejected',
          stage: 'receipt.rejected',
          operationId: 'op-rej-1',
          intentId: 'intent-rej-1',
          errorCode: 'WECHAT_NATIVE_SEND_REJECTED',
          errorMessage: '微信服务端拒绝了本次消息发送',
          content: '测试原文'
        }
      }
    })
    expect(wrapper.find('[data-testid="send-receipt-pill"]').text()).toContain('发送被拒绝')
    expect(wrapper.find('[data-testid="send-receipt-error-code"]').text()).toBe('WECHAT_NATIVE_SEND_REJECTED')
    expect(wrapper.find('[data-testid="send-receipt-detail"]').text()).toContain('receipt.rejected')
    expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('发后返回 local_queued / server_accepted / local_outgoing_observed 立即触发 snapshotRefresh.refreshOnce 并平滑去重乐观气泡', async () => {
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: 'wxid_peer', name: '张三', isGroup: false })
    const refreshOnce = vi.fn().mockResolvedValue(undefined)
    const api = {
      sendChatMessage: vi.fn().mockResolvedValue({
        success: true,
        session: 'wxid_peer',
        operation_id: 'op-ok-1',
        intent_id: 'client-intent',
        status: 'server_accepted',
        confirmation: 'server_accepted',
        server_message_id: '777888999',
        local_id: 108,
        content_length: 5,
        duration_ms: 80,
        timestamp: 1730000500
      }),
      listChatMessages: vi.fn().mockResolvedValue({
        snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
        total: 1,
        hasMore: false,
        messages: [
          {
            id: 'message_0:Msg_peer:108',
            localId: 108,
            serverIdStr: '777888999',
            type: 1,
            renderType: 'text',
            createTime: 1730000500,
            isSent: true,
            content: '发后即时同步测试'
          }
        ]
      }),
      listChatSendOperations: vi.fn().mockResolvedValue({ status: 'success', total: 0, needs_review_count: 0, operations: [] }),
      getVoiceTranscriptionStatus: vi.fn().mockResolvedValue({ available: false })
    }

    let msgState
    const Host = defineComponent({
      setup() {
        msgState = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount,
          selectedContact,
          privacyMode: ref(false),
          searchContext: ref({ active: false })
        })
        const combinedState = {
          ...msgState,
          selectedAccount,
          selectedContact,
          snapshotRefresh: { refreshOnce },
          insightLabels: null,
          privacyMode: false,
          onMessageScroll: () => {},
          openMediaContextMenu: () => {}
        }
        return () => h('div', [
          h(MessageList, { state: combinedState }),
          h(MessageInputWorkspace, { state: combinedState, api })
        ])
      }
    })

    const wrapper = mount(Host, {
      global: {
        directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} },
        stubs: { ErrorNotice: true }
      }
    })

    await wrapper.find('textarea').setValue('发后即时同步测试')
    await wrapper.find('.chat-input-btn-send').trigger('click')
    await flushPromises()

    expect(api.sendChatMessage).toHaveBeenCalledTimes(1)
    expect(refreshOnce).toHaveBeenCalledTimes(1)

    // Optimistic bubble rendered with 服务器已受理 capsule before DB sync completes
    expect(wrapper.findAll('.message-row')).toHaveLength(1)
    expect(wrapper.find('[data-testid="send-receipt-pill"]').text()).toContain('服务器已受理')

    // After snapshot sync reloads messages containing serverIdStr=777888999, optimistic bubble is deduped cleanly!
    await msgState.loadMessages({ username: 'wxid_peer', reset: true })
    await flushPromises()
    expect(wrapper.findAll('.message-row')).toHaveLength(1)
    expect(wrapper.find('[data-testid="send-receipt-pill"]').text()).toContain('已在微信发出')
    wrapper.unmount()
  })

  it.each(['observed_sent', 'confirmed_not_sent'])('核销 %s 只清除本次旧错误，不自动重发', async resolution => {
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: 'wxid_peer', name: '张三', isGroup: false })
    let manualResendFn = null
    const api = {
      sendChatMessage: vi.fn()
        .mockRejectedValueOnce({
          code: 'WECHAT_NATIVE_SEND_UNKNOWN',
          detail: {
            code: 'WECHAT_NATIVE_SEND_UNKNOWN',
            message: '消息已进入原生提交阶段但结果不确定，已禁止自动重发',
            needs_review: true,
            operation_id: 'op-unk-42'
          }
        })
        .mockResolvedValueOnce({
          success: true,
          session: 'wxid_peer',
          operation_id: 'op-manual-43',
          confirmation: 'local_outgoing_observed',
          status: 'local_outgoing_observed',
          server_message_id: '888999000',
          local_id: 200
        }),
      reviewChatSendOperation: vi.fn().mockImplementation(async (opId, body) => ({
        status: 'success',
        operation: {
          operation_id: opId,
          intent_id: api.sendChatMessage.mock.calls[0][0].intent_id,
          account: 'acc_1',
          username: 'wxid_peer',
          status: body.resolution === 'observed_sent' ? 'reviewed_sent' : 'reviewed_not_sent',
          needs_review: false,
          review_resolution: body.resolution
        }
      })),
      listChatMessages: vi.fn().mockResolvedValue({
        snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
        total: 0,
        hasMore: false,
        messages: []
      }),
      listChatSendOperations: vi.fn().mockResolvedValue({ status: 'success', total: 0, needs_review_count: 0, operations: [] }),
      getVoiceTranscriptionStatus: vi.fn().mockResolvedValue({ available: false })
    }

    let msgState
    const Host = defineComponent({
      setup() {
        msgState = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount,
          selectedContact,
          privacyMode: ref(false),
          searchContext: ref({ active: false })
        })
        const combinedState = {
          ...msgState,
          selectedAccount,
          selectedContact,
          registerManualResendHandler: (fn) => { manualResendFn = fn },
          manualResendOutgoing: (receipt) => manualResendFn?.(receipt),
          insightLabels: null,
          privacyMode: false,
          onMessageScroll: () => {},
          openMediaContextMenu: () => {}
        }
        return () => h('div', [
          h(MessageList, { state: combinedState }),
          h(MessageInputWorkspace, { state: combinedState, api })
        ])
      }
    })

    const wrapper = mount(Host, {
      global: {
        directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} },
        stubs: { ErrorNotice: true }
      }
    })

    await wrapper.find('textarea').setValue('关键确认消息')
    await wrapper.find('.chat-input-btn-send').trigger('click')
    await flushPromises()

    const firstIntentId = api.sendChatMessage.mock.calls[0][0].intent_id
    expect(firstIntentId).toMatch(/^[0-9a-f-]{36}$/i)
    expect(wrapper.find('[data-testid="send-receipt-pill"]').text()).toContain('结果待核实')
    expect(wrapper.find('[data-testid="send-receipt-review-actions"]').exists()).toBe(true)
    expect(wrapper.get('.chat-input-error-banner').text()).toContain('WECHAT_NATIVE_SEND_UNKNOWN')

    for (const conflict of [{ intent_id: 'other' }, { needs_review: true }]) {
      api.reviewChatSendOperation.mockResolvedValueOnce({
        status: 'success',
        operation: {
          operation_id: 'op-unk-42', intent_id: firstIntentId, account: 'acc_1', username: 'wxid_peer',
          status: 'reviewed_not_sent', review_resolution: 'confirmed_not_sent', needs_review: false, ...conflict
        }
      })
      await wrapper.find('[data-testid="review-confirmed-not-sent-btn"]').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('人工核销未返回当前发送操作的确认回执')
      expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(false)
      expect(wrapper.find('.chat-input-error-banner').exists()).toBe(true)
    }

    const button = resolution === 'observed_sent' ? 'banner-review-observed-sent-btn' : 'review-confirmed-not-sent-btn'
    await wrapper.get(`[data-testid="${button}"]`).trigger('click')
    await flushPromises()

    expect(api.reviewChatSendOperation).toHaveBeenCalledWith('op-unk-42', { resolution })
    expect(api.sendChatMessage).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="session-needs-review-banner"]').exists()).toBe(false)
    expect(wrapper.find('.chat-input-error-banner').exists()).toBe(false)
    if (resolution === 'observed_sent') {
      expect(wrapper.get('[data-testid="send-receipt-pill"]').text()).toContain('已在微信发出')
      expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(false)
      wrapper.unmount()
      return
    }
    expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(true)

    // Only explicit user click triggers manual resend with a BRAND-NEW UUID intent_id
    await wrapper.find('[data-testid="manual-resend-btn"]').trigger('click')
    await flushPromises()

    expect(api.sendChatMessage).toHaveBeenCalledTimes(2)
    const secondIntentId = api.sendChatMessage.mock.calls[1][0].intent_id
    expect(secondIntentId).toMatch(/^[0-9a-f-]{36}$/i)
    expect(secondIntentId).not.toBe(firstIntentId)
    expect(wrapper.find('[data-testid="send-receipt-pill"]').text()).toContain('已在微信发出')
    wrapper.unmount()
  })

  it('重载后从账本恢复的无正文 needs_review 经确认未发出后仍保留脱敏占位且可手动移除（隐藏重发）', async () => {
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: 'wxid_peer', name: '张三', isGroup: false })
    const api = {
      listChatSendOperations: vi.fn().mockResolvedValue({
        status: 'success',
        total: 1,
        needs_review_count: 1,
        operations: [
          {
            operation_id: 'op-restored-99',
            intent_id: 'intent-restored-99',
            account: 'acc_1',
            username: 'wxid_peer',
            status: 'outcome_unknown',
            needs_review: true,
            error_code: 'WECHAT_NATIVE_SEND_UNKNOWN',
            error_message: '上一轮结果未知',
            created_at: 1730000800
          }
        ]
      }),
      reviewChatSendOperation: vi.fn().mockResolvedValue({
        status: 'success',
        operation: {
          operation_id: 'op-restored-99',
          intent_id: 'intent-restored-99',
          account: 'acc_1',
          username: 'wxid_peer',
          status: 'reviewed_not_sent',
          needs_review: false,
          review_resolution: 'confirmed_not_sent'
        }
      }),
      listChatMessages: vi.fn().mockResolvedValue({
        snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
        total: 0,
        hasMore: false,
        messages: []
      }),
      getVoiceTranscriptionStatus: vi.fn().mockResolvedValue({ available: false })
    }

    let msgState
    const Host = defineComponent({
      setup() {
        msgState = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount,
          selectedContact,
          privacyMode: ref(false),
          searchContext: ref({ active: false })
        })
        const combinedState = {
          ...msgState,
          selectedAccount,
          selectedContact,
          manualResendOutgoing: vi.fn(),
          insightLabels: null,
          privacyMode: false,
          onMessageScroll: () => {},
          openMediaContextMenu: () => {}
        }
        return () => h(MessageList, { state: combinedState })
      }
    })

    const wrapper = mount(Host, {
      global: {
        directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} },
        stubs: { ErrorNotice: true }
      }
    })

    await msgState.loadSessionSendOperations('acc_1', 'wxid_peer')
    await flushPromises()

    expect(wrapper.findAll('.message-row')).toHaveLength(1)
    expect(wrapper.text()).toContain('待核实发送操作')

    await wrapper.find('[data-testid="review-confirmed-not-sent-btn"]').trigger('click')
    await flushPromises()

    // Non-empty redacted placeholder remains visible instead of collapsing to empty bubble
    expect(wrapper.text()).toContain('已核实未发出的发送操作')
    // Status notice and dismiss button stay visible while resend button is hidden (no plaintext)
    const actions = wrapper.find('[data-testid="send-receipt-manual-actions"]')
    expect(actions.exists()).toBe(true)
    expect(actions.text()).toContain('已核实未发出（未自动重发）')
    expect(wrapper.find('[data-testid="manual-resend-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="dismiss-receipt-btn"]').exists()).toBe(true)

    await wrapper.find('[data-testid="dismiss-receipt-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.message-row')).toHaveLength(0)
    wrapper.unmount()
  })

  it('reconcileOptimisticWithSynced 不静默丢弃无精确 serverId 匹配的 needs_review 记录', () => {
    const pending = [
      { key: 'optimistic:u1', intentId: 'u1', content: '同文本', createTime: 1000, receiptState: 'needs_review', serverMessageId: '' }
    ]
    const synced = [
      { id: 'm1', isSent: true, content: '同文本', createTime: 1001, serverIdStr: '555' }
    ]
    const result = reconcileOptimisticWithSynced(pending, synced)
    expect(result.remainingOptimistic).toHaveLength(1)
    expect(result.remainingOptimistic[0].intentId).toBe('u1')
  })

  it('ConversationPane 顶部展示可清除的按发送者筛选条，useChatMessages 透传 sender_username', async () => {
    const senderFilter = ref({ username: 'wxid_bob', displayName: '鲍勃', avatar: '' })
    const clearSenderFilter = vi.fn(() => { senderFilter.value = null })
    const listChatMessages = vi.fn().mockResolvedValue({
      snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
      total: 0,
      hasMore: false,
      messages: []
    })
    const selectedAccount = ref('acc_1')
    const selectedContact = ref({ username: '123@chatroom', name: '项目群', isGroup: true })

    let msgState
    const Host = defineComponent({
      setup() {
        msgState = useChatMessages({
          api: {
            listChatMessages,
            getVoiceTranscriptionStatus: vi.fn().mockResolvedValue({ available: false })
          },
          apiBase: '/api',
          selectedAccount,
          selectedContact,
          privacyMode: ref(false),
          searchContext: ref({ active: false }),
          senderFilter
        })
        const paneState = {
          ...msgState,
          selectedAccount,
          selectedContact,
          searchContext: ref({ active: false }),
          senderFilterUsername: ref('wxid_bob'),
          senderFilterDisplayName: ref('鲍勃'),
          clearSenderFilter,
          privacyMode: false,
          aiSidebarOpen: false,
          insightsPanelOpen: ref(false),
          isRefreshingMessages: ref(false),
          isJumpingToFirst: false,
          isExportCreating: false,
          voiceSidebarOpen: false,
          resourceSidebarOpen: false,
          messageSearchOpen: false,
          timeSidebarOpen: false,
          groupMembersSidebarOpen: false,
          groupAnnouncement: '',
          groupAnnouncementOpen: false,
          openGroupAnnouncement: vi.fn(),
          closeGroupAnnouncement: vi.fn(),
          toggleAiSidebar: vi.fn(),
          toggleInsightsPanel: vi.fn(),
          toggleGroupMembersSidebar: vi.fn(),
          jumpToConversationFirst: vi.fn(),
          refreshChatFromWechat: vi.fn(),
          openExportModal: vi.fn(),
          toggleVoiceSidebar: vi.fn(),
          toggleResourceSidebar: vi.fn(),
          toggleMessageSearch: vi.fn(),
          toggleTimeSidebar: vi.fn()
        }
        return () => h(ConversationPane, { state: paneState })
      }
    })

    const wrapper = mount(Host, {
      global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true } }
    })

    await msgState.loadMessages({ username: '123@chatroom', reset: true })
    expect(listChatMessages).toHaveBeenCalledWith(expect.objectContaining({
      account: 'acc_1',
      username: '123@chatroom',
      sender_username: 'wxid_bob'
    }))

    const banner = wrapper.find('[data-testid="sender-filter-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('鲍勃')
    await wrapper.find('[data-testid="clear-sender-filter-btn"]').trigger('click')
    expect(clearSenderFilter).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('useApi 正确对接 Phase A2/A3/A4 新接口并严格限制字段与重试策略', async () => {
    setActivePinia(createPinia())
    vi.stubGlobal('useApiBase', () => 'http://127.0.0.1:10392/api')
    const mockFetch = vi.fn().mockResolvedValue({
      status: 'success',
      snapshotGeneration: 'generation-0123456789abcdef0123456789abcdef',
      messages: [],
      operations: [],
      labels: []
    })
    vi.stubGlobal('$fetch', mockFetch)

    const api = useApi()

    await api.listChatSendOperations({ account: 'acc1', username: 'wxid_a', needs_review: true, limit: 20 })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/chat/send/operations?account=acc1&username=wxid_a&needs_review=true&limit=20',
      expect.objectContaining({ retry: 0 })
    )

    await api.reviewChatSendOperation('op-123', { resolution: 'observed_sent', note: '已在微信看到' })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/chat/send/operations/op-123/review',
      expect.objectContaining({ method: 'POST', retry: 0, body: { resolution: 'observed_sent', note: '已在微信看到' } })
    )
    await expect(api.reviewChatSendOperation('op-123', { resolution: 'invalid' })).rejects.toThrow()

    await api.listContactLabels({ account: 'acc1', source: 'auto' })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/general/contact-labels?account=acc1&source=auto',
      expect.objectContaining({ retry: 0 })
    )

    await api.acceptFriendVerification({
      account: 'acc1',
      request_id: 'req-1',
      fingerprint: 'a'.repeat(64),
      remark: '  同事小明  ',
      labels: ['1', ' 2 ', '1', ''],
      ticket: 'forbidden_ticket',
      encrypt_user_name: 'forbidden_encrypt'
    })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/general/friend-verifications/accept',
      expect.objectContaining({
        method: 'POST',
        retry: 0,
        body: {
          account: 'acc1',
          request_id: 'req-1',
          fingerprint: 'a'.repeat(64),
          remark: '同事小明',
          labels: ['1', '2']
        }
      })
    )

    await api.getChatGroupMembers({ account: 'acc1', username: 'g@chatroom', keyword: '张', include_stats: true, limit: 50, offset: 0 })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/chat/contacts/group_members?account=acc1&username=g%40chatroom&limit=50&offset=0&source=auto&keyword=%E5%BC%A0&include_stats=true',
      expect.any(Object)
    )

    await api.listChatMessages({ account: 'acc1', username: 'g@chatroom', sender_username: 'wxid_bob' })
    expect(mockFetch).toHaveBeenLastCalledWith(
      '/chat/messages?account=acc1&username=g%40chatroom&sender_username=wxid_bob',
      expect.any(Object)
    )
  })
})
