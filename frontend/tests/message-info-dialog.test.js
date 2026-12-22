import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatOverlays from '~/components/chat/ChatOverlays.vue'
import MessageInfoDialog from '~/components/chat/MessageInfoDialog.vue'
import { createMessageNormalizer } from '~/lib/chat/message-normalizer'
import { buildMessageInspectorData } from '~/utils/messageInfo'
import { showErrorAlert } from '~/composables/useErrorNotice'
import { usePrivacyText } from '~/composables/usePrivacyText'
import { resetPrivacyWhitelistTestCache } from '~/utils/privacyWhitelist'

vi.mock('~/composables/useErrorNotice', () => ({ showErrorAlert: vi.fn() }))

let wrapper

const mountOverlays = ({
  message = null,
  kind = 'message',
  contact = { username: 'wxid_friend', isGroup: false },
  account = 'wxid_me',
  previewImageUrl = '',
  messageSearchOpen = false,
  messageSearchResults = [],
  privacyMode = false,
  getMessageSendReceipt = null,
} = {}) => {
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  const state = {
    selectedAccount: ref(account),
    selectedContact: ref(contact),
    privacyMode: ref(privacyMode),
    contextMenu: ref({ visible: !!message, message, kind, x: 12, y: 24, disabled: false }),
    closeContextMenu: vi.fn(() => {
      state.contextMenu.value = { ...state.contextMenu.value, visible: false }
    }),
    previewImageUrl: ref(previewImageUrl),
    canSwitchPreviewImage: ref(false),
    previewImageCounterText: ref(''),
    closeImagePreview: vi.fn(),
    previewVideoUrl: ref(''),
    chatHistoryModalVisible: ref(false),
    timeSidebarOpen: ref(false),
    messageSearchOpen: ref(messageSearchOpen),
    messageSearchResults: ref(messageSearchResults),
    messageSearchMode: ref('keyword'),
    messageSearchScope: ref('global'),
    messageSearchQuery: ref(''),
    messageSearchHasCriteria: ref(false),
    searchHistory: ref([]),
    messageTypeFilter: ref('all'),
    messageTypeFilterOptions: [{ value: 'all', label: '全部类型' }],
    isLoadingMessages: ref(false),
    searchContext: ref({ active: false }),
    toggleTimeSidebar: vi.fn(),
    messageSearchSelectedIndex: ref(-1),
    messageSearchHasMore: ref(false),
    messageSearchLoading: ref(false),
    messageSearchError: ref(''),
    messageSearchSenderDisabled: ref(false),
    messageSearchSenderDropdownOpen: ref(false),
    messageSearchSenderLabel: ref('不限发送者'),
    messageSearchSelectedSenderInitial: ref(''),
    filteredMessageSearchSenderOptions: ref([]),
    getMessageSearchHitAvatarUrl: () => '',
    getMessageSearchHitAvatarAlt: () => '',
    getMessageSearchHitAvatarInitial: () => 'A',
    formatMessageFullTime: () => '2026-01-01 00:00:00',
    highlightKeyword: (text) => text,
    exportModalOpen: ref(false),
    onCopyMessageTextClick: vi.fn(),
    onCopyMessageJsonClick: vi.fn(),
    onOpenFolderClick: vi.fn(),
    onLocateQuotedMessageClick: vi.fn(),
    ...(getMessageSendReceipt ? { getMessageSendReceipt } : {}),
  }

  wrapper = mount(ChatOverlays, {
    props: { state },
    global: {
      stubs: {
        ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
        SavedSearches: true,
        LibrarySaveDialog: true,
        MatterSaveDialog: true,
        ChatHistoryFloatingWindows: true,
        ChatExportDialog: true,
      },
    },
  })
  return { state }
}

beforeEach(() => {
  vi.stubGlobal('process', { ...process, client: true })
  vi.stubGlobal('useApiBase', () => '/api')
  localStorage.clear()
  resetPrivacyWhitelistTestCache()
  vi.clearAllMocks()
  delete window.wechatDesktop
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  delete window.wechatDesktop
  localStorage.clear()
  resetPrivacyWhitelistTestCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('A5.3 MessageInfoDialog inspector', () => {
  const normalize = createMessageNormalizer({
    apiBase: '/api', getSelectedAccount: () => 'wxid_me', getSelectedContact: () => ({ username: 'room@chatroom' }),
  })
  const media = normalize({
    id: 'message_0:Msg_fixture:7', type: 3, renderType: 'image', imageMd5: 'ab'.repeat(16),
    serverIdStr: '9007199254740993', localId: 7, createTime: 1700000000,
  })
  const source = { username: 'room@chatroom', anchor: media.id }
  const evidence = { ...source, account: 'wxid_me', serverIdStr: media.serverIdStr, createTime: media.createTime, renderType: 'image',
    localMediaPath: 'D:\\WeChat\\msg\\attach\\demo.dat' }

  it('resolves the path on demand for the exact normalized message and excludes it from raw JSON', async () => {
    const request = vi.fn().mockResolvedValue(evidence)
    vi.stubGlobal('$fetch', request)
    mountOverlays({ message: media, contact: { username: source.username, isGroup: true } })
    expect(request).not.toHaveBeenCalled()
    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    await flushPromises()
    expect(request).toHaveBeenCalledWith('/api/attachments/local-path', {
      method: 'POST', query: { account: 'wxid_me' }, body: source, signal: expect.any(AbortSignal), retry: 0,
    })
    expect(wrapper.get('[data-testid="msg-info-local-path"]').text()).toBe(evidence.localMediaPath)
    expect(wrapper.get('[data-testid="msg-info-sender-wxid"]').text()).toBe('—')
    await wrapper.get('[data-testid="msg-info-json-toggle"]').trigger('click')
    expect(wrapper.get('[data-testid="msg-info-raw-json"]').text()).not.toContain('demo.dat')
  })

  it('cancels on conversation switch and ignores a late path even when the anchor is reused', async () => {
    let finish
    const request = vi.fn().mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ ...evidence, username: 'other', localMediaPath: null })
    vi.stubGlobal('$fetch', request)
    const { state } = mountOverlays({ message: media, contact: { username: source.username, isGroup: true } })
    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    state.selectedContact.value = { username: 'other' }
    await flushPromises()
    expect(request.mock.calls[0][1].signal.aborted).toBe(true)
    expect(wrapper.find('[data-testid="message-info-dialog"]').exists()).toBe(false)
    state.contextMenu.value.visible = true
    await flushPromises()
    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    finish(evidence)
    await flushPromises()
    expect(wrapper.get('[data-testid="msg-info-local-path"]').text()).toContain('未找到')
    expect(wrapper.text()).not.toContain('demo.dat')
  })

  it('matches a history message without a server id and cancels the request on close', async () => {
    const request = vi.fn().mockResolvedValueOnce({ ...evidence, serverIdStr: '' }).mockReturnValueOnce(new Promise(() => {}))
    vi.stubGlobal('$fetch', request)
    wrapper = mount(MessageInfoDialog, { props: {
      open: true, account: 'wxid_me', conversationUsername: source.username,
      message: normalize({ ...media, serverIdStr: '', serverId: 0 }),
    } })
    await flushPromises()
    expect(wrapper.get('[data-testid="msg-info-local-path"]').text()).toBe(evidence.localMediaPath)
    await wrapper.setProps({ message: media })
    expect(wrapper.text()).not.toContain('demo.dat')
    await wrapper.setProps({ open: false })
    expect(request.mock.calls[1][1].signal.aborted).toBe(true)
  })

  it.each([
    [{ ...evidence, serverIdStr: '777' }, '不匹配'],
    [{ ...evidence, createTime: media.createTime + 1 }, '不匹配'],
    [{ ...evidence, account: 'other' }, '不匹配'],
    [{ ...evidence, localMediaPath: undefined }, '无效'],
    [new Error('读取失败'), '读取失败'],
  ])('reports invalid identity, bad responses and errors rather than a missing file', async (result, detail) => {
    vi.stubGlobal('$fetch', result instanceof Error ? vi.fn().mockRejectedValue(result) : vi.fn().mockResolvedValue(result))
    mountOverlays({ message: media, contact: { username: source.username, isGroup: true } })
    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="msg-info-local-path"]').text()).toContain(detail)
    expect(wrapper.text()).not.toContain('demo.dat')
  })

  it('decodes packed application types without mistaking the quoted type or media URL for metadata', () => {
    for (const [type, renderType, subType] of [[25769803825, 'file', 6], [244813135921, 'quote', 57]]) {
      const data = buildMessageInspectorData(normalize({ type, renderType, quoteType: '3' }))
      expect(data.typeSummary).toContain('应用消息 / 富文本 (49)')
      expect(data.subType).toBe(subType + ' (subType)')
    }
    expect(buildMessageInspectorData(normalize({ type: 49, renderType: 'quote', quoteType: '3' })).subType).toBe('—')
    expect(buildMessageInspectorData(normalize({ type: 49, renderType: 'file', subType: 74 })).subType).toBe('74 (subType)')
    expect(normalize({ type: 47, renderType: 'emoji', emojiMd5: 'cd'.repeat(16),
      emojiRemoteUrl: 'https://cdn.example/sticker.gif' })._emojiDownloaded).toBe(false)
  })

  it('displays structured metadata, receipt state, voice/emoji info, and collapsible JSON', async () => {
    const writeText = vi.fn(async () => {})
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(writeText)

    const msg = {
      id: 'message_0:Msg_abc:42',
      type: 34,
      subType: '1',
      renderType: 'voice',
      localId: 42,
      serverId: 9007199254740993n,
      serverIdStr: '9007199254740993',
      senderUsername: 'wxid_sender',
      senderDisplayName: '李四',
      createTime: 1700000000,
      isSent: false,
      voiceDuration: '5200',
      voiceTranscript: '明天见',
      voiceTranscriptModel: 'wechat-native',
      voiceTranscriptStatus: 'success',
      emojiMd5: 'deadbeef00112233445566778899aabb',
      emojiRemoteUrl: 'https://cdn.example/sticker.gif',
      _emojiDownloaded: true,
      sendReceipt: {
        confirmation: 'server_accepted',
        operation_id: 'op-123',
        intent_id: 'intent-456',
      },
    }

    wrapper = mount(MessageInfoDialog, {
      props: {
        open: true,
        message: msg,
        account: 'wxid_me',
        conversationUsername: 'wxid_sender',
      },
      global: {
        stubs: { ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' } },
      },
    })

    expect(wrapper.get('[data-testid="msg-info-type"]').text()).toContain('语音 (34)')
    expect(wrapper.get('[data-testid="msg-info-subtype"]').text()).toContain('1 (subType)')
    expect(wrapper.get('[data-testid="msg-info-local-id"]').text()).toBe('42')
    expect(wrapper.get('[data-testid="msg-info-server-id"]').text()).toBe('9007199254740993')
    expect(wrapper.get('[data-testid="msg-info-sender-wxid"]').text()).toBe('wxid_sender')
    expect(wrapper.get('[data-testid="msg-info-timestamp"]').text()).toContain('1700000000')
    expect(wrapper.get('[data-testid="msg-info-receipt"]').text()).toContain('服务器已受理')
    expect(wrapper.get('[data-testid="msg-info-receipt"]').text()).toContain('op-123')
    expect(wrapper.get('[data-testid="msg-info-voice-duration"]').text()).toContain('5 秒 (5200 ms)')
    expect(wrapper.get('[data-testid="msg-info-emoji-md5"]').text()).toBe('deadbeef00112233445566778899aabb')

    // Raw JSON is collapsed by default
    expect(wrapper.find('[data-testid="msg-info-raw-json"]').exists()).toBe(false)
    await wrapper.get('[data-testid="msg-info-json-toggle"]').trigger('click')
    expect(wrapper.get('[data-testid="msg-info-raw-json"]').text()).toContain('"serverIdStr": "9007199254740993"')

    // Copy JSON works and handles BigInt
    await wrapper.get('[data-testid="msg-info-copy-json"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledOnce()
    expect(writeText.mock.calls[0][0]).toContain('"serverId": "9007199254740993"')
  })

  it('opens from ChatOverlays context menu and closes immediately when account switches', async () => {
    const { state } = mountOverlays({
      message: {
        id: 'message_0:Msg_x:7',
        type: 1,
        renderType: 'text',
        localId: 7,
        serverIdStr: '10001',
        senderUsername: 'wxid_friend',
        createTime: 1700000100,
        content: '你好',
      },
    })

    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    expect(state.closeContextMenu).toHaveBeenCalledOnce()
    expect(wrapper.find('[data-testid="message-info-dialog"]').exists()).toBe(true)

    state.selectedAccount.value = 'wxid_other_account'
    await flushPromises()
    expect(wrapper.find('[data-testid="message-info-dialog"]').exists()).toBe(false)
  })

  it('maps all 7-state sendReceipt keys, errorMessage, and reconciled receipts from state.getMessageSendReceipt', async () => {
    const { extractSendReceiptInfo } = await import('~/utils/messageInfo')
    expect(extractSendReceiptInfo({ sendReceipt: { receiptState: 'waiting_send' } }).label).toBe('等待发送')
    expect(extractSendReceiptInfo({ sendReceipt: { receiptState: 'waiting_receipt' } }).label).toBe('等待回执')
    expect(extractSendReceiptInfo({ sendReceipt: { receiptState: 'waiting_confirm' } }).label).toBe('等待确认')
    expect(extractSendReceiptInfo({ sendReceipt: { confirmation: 'local_queued' } }).label).toBe('等待确认')
    expect(extractSendReceiptInfo({ sendReceipt: { status: 'not_attempted' } }).label).toBe('发送被拒绝')
    expect(extractSendReceiptInfo({
      sendReceipt: {
        receiptState: 'rejected',
        errorCode: 'WECHAT_NATIVE_NOT_READY',
        errorMessage: '微信原生通道未就绪',
      },
    })).toMatchObject({
      label: '发送被拒绝',
      errorCode: 'WECHAT_NATIVE_NOT_READY',
      errorMessage: '微信原生通道未就绪',
    })

    const syncedMsg = {
      id: 'message_0:Msg_x:99',
      type: 1,
      renderType: 'text',
      localId: 99,
      serverIdStr: '20002',
      senderUsername: 'wxid_me',
      isSent: true,
      createTime: 1700000500,
      content: '已同步的发出消息',
    }
    const getMessageSendReceipt = vi.fn((msg) => (
      msg.id === syncedMsg.id
        ? {
            receiptState: 'local_outgoing_observed',
            operationId: 'op-reconciled-1',
            intentId: 'intent-reconciled-1',
            errorMessage: '已核对出站',
          }
        : null
    ))

    mountOverlays({
      message: syncedMsg,
      getMessageSendReceipt,
    })

    await wrapper.get('[data-testid="ctx-message-info"]').trigger('click')
    expect(getMessageSendReceipt).toHaveBeenCalledWith(syncedMsg)
    const receiptSection = wrapper.get('[data-testid="msg-info-receipt"]')
    expect(receiptSection.text()).toContain('已在微信发出')
    expect(receiptSection.text()).toContain('op-reconciled-1')
    expect(receiptSection.text()).toContain('intent-reconciled-1')
    expect(receiptSection.text()).toContain('已核对出站')
  })
})

describe('A1 ChatOverlays quote-message and mention-member hooks', () => {
  it('shows 引用回复 ONLY for private non-system non-revoked plain text with valid serverId/localId', async () => {
    const validPrivateText = {
      id: 'message_0:Msg_p:10',
      type: 1,
      renderType: 'text',
      localId: 10,
      serverIdStr: '987654321',
      createTime: 1700000200,
      content: '可以引用这条',
      isSent: false,
      isRevoked: false,
    }
    const { state } = mountOverlays({
      message: validPrivateText,
      contact: { username: 'wxid_friend', isGroup: false },
    })

    const quoteBtn = wrapper.get('[data-testid="ctx-quote-message"]')
    expect(quoteBtn.text()).toBe('引用回复')
    expect(wrapper.find('[data-testid="ctx-mention-member"]').exists()).toBe(false)

    await quoteBtn.trigger('click')
    expect(state.closeContextMenu).toHaveBeenCalledOnce()
    expect(wrapper.emitted('quote-message')).toEqual([[validPrivateText]])

    // Rejected cases: group chat, non-text (image), revoked, system, optimistic, missing localId/serverId
    const disallowedCases = [
      { msg: { ...validPrivateText, isGroup: true }, contact: { username: 'room@chatroom', isGroup: true } },
      { msg: { ...validPrivateText, type: 3, renderType: 'image' }, contact: { username: 'wxid_friend', isGroup: false } },
      { msg: { ...validPrivateText, isRevoked: true }, contact: { username: 'wxid_friend', isGroup: false } },
      { msg: { ...validPrivateText, type: 10000, renderType: 'system' }, contact: { username: 'wxid_friend', isGroup: false } },
      { msg: { ...validPrivateText, _optimistic: true }, contact: { username: 'wxid_friend', isGroup: false } },
      { msg: { ...validPrivateText, serverIdStr: '', serverId: 0 }, contact: { username: 'wxid_friend', isGroup: false } },
      { msg: { ...validPrivateText, localId: 0 }, contact: { username: 'wxid_friend', isGroup: false } },
    ]

    for (const item of disallowedCases) {
      wrapper.unmount()
      mountOverlays({ message: item.msg, contact: item.contact })
      expect(wrapper.find('[data-testid="ctx-quote-message"]').exists()).toBe(false)
    }
  })

  it('shows @Ta ONLY in group chats for non-self non-system senders and emits structured mention payload', async () => {
    const groupMsg = {
      id: 'message_0:Msg_g:20',
      type: 1,
      renderType: 'text',
      localId: 20,
      serverIdStr: '55555',
      createTime: 1700000300,
      content: '大家好',
      isGroup: true,
      isSent: false,
      senderUsername: 'wxid_member_a',
      senderDisplayName: '小王',
      avatar: 'https://example.com/a.jpg',
    }
    const { state } = mountOverlays({
      message: groupMsg,
      contact: { username: '12345@chatroom', isGroup: true },
      account: 'wxid_me',
    })

    const mentionBtn = wrapper.get('[data-testid="ctx-mention-member"]')
    expect(mentionBtn.text()).toBe('@Ta')
    await mentionBtn.trigger('click')

    expect(state.closeContextMenu).toHaveBeenCalledOnce()
    expect(wrapper.emitted('mention-member')).toEqual([[{
      memberId: 'wxid_member_a',
      username: 'wxid_member_a',
      displayName: '小王',
      avatar: 'https://example.com/a.jpg',
      message: groupMsg,
    }]])

    // Excluded senders: self, account match, notify@all, filehelper, weixin, system message, private chat
    const excludedCases = [
      { msg: { ...groupMsg, isSent: true }, contact: { username: '12345@chatroom', isGroup: true } },
      { msg: { ...groupMsg, senderUsername: 'wxid_me' }, contact: { username: '12345@chatroom', isGroup: true } },
      { msg: { ...groupMsg, senderUsername: 'notify@all' }, contact: { username: '12345@chatroom', isGroup: true } },
      { msg: { ...groupMsg, senderUsername: 'weixin' }, contact: { username: '12345@chatroom', isGroup: true } },
      { msg: { ...groupMsg, renderType: 'system', type: 10000 }, contact: { username: '12345@chatroom', isGroup: true } },
      { msg: { ...groupMsg, isGroup: false }, contact: { username: 'wxid_member_a', isGroup: false } },
    ]
    for (const item of excludedCases) {
      wrapper.unmount()
      mountOverlays({ message: item.msg, contact: item.contact, account: 'wxid_me' })
      expect(wrapper.find('[data-testid="ctx-mention-member"]').exists()).toBe(false)
    }
  })
})

describe('A5.4 ChatOverlays copy image / save media & A5.2 search blur whitelist', () => {
  it('invokes Electron IPC from context menu and lightbox and surfaces explicit errors on failure', async () => {
    const copyImageToClipboard = vi.fn(async () => ({ ok: true, width: 100, height: 100, bytes: 512 }))
    const saveMediaAs = vi.fn(async () => ({ ok: true, canceled: false, path: 'D:\\saved\\img.png', bytes: 512 }))
    window.wechatDesktop = { __brand: 'xwechat', copyImageToClipboard, saveMediaAs }

    const imgMsg = {
      id: 'message_0:Msg_img:30',
      type: 3,
      renderType: 'image',
      imageUrl: '/api/chat/media/image?account=wxid_me&md5=abc123',
      serverIdStr: '8888',
    }
    mountOverlays({
      message: imgMsg,
      kind: 'image',
      previewImageUrl: '/api/chat/media/image?account=wxid_me&md5=abc123',
    })

    // Context menu actions
    await wrapper.get('[data-testid="ctx-copy-image"]').trigger('click')
    await flushPromises()
    expect(copyImageToClipboard).toHaveBeenCalledWith({
      sourceUrl: '/api/chat/media/image?account=wxid_me&md5=abc123',
    })

    // Lightbox save action
    await wrapper.get('[data-testid="lightbox-save-image"]').trigger('click')
    await flushPromises()
    expect(saveMediaAs).toHaveBeenCalledWith({
      sourceUrl: '/api/chat/media/image?account=wxid_me&md5=abc123',
      kind: 'image',
      defaultFileName: 'wechat_image.png',
    })
    expect(wrapper.get('[data-testid="lightbox-media-notice"]').text()).toContain('D:\\saved\\img.png')

    // Failure surfaces explicit error alert rather than silently succeeding
    copyImageToClipboard.mockRejectedValueOnce(new Error('剪贴板忙'))
    await wrapper.get('[data-testid="lightbox-copy-image"]').trigger('click')
    await flushPromises()
    expect(showErrorAlert).toHaveBeenCalledWith('复制图片失败：剪贴板忙')
  })

  it('offers save-as for files using /api/attachments/content and hides media actions for plain text', async () => {
    const saveMediaAs = vi.fn(async () => ({ ok: false, canceled: true }))
    window.wechatDesktop = { __brand: 'xwechat', saveMediaAs }

    mountOverlays({
      message: {
        id: 'message_0:Msg_file:9',
        type: 49,
        renderType: 'file',
        title: '季度报告.pdf',
        fileMd5: 'md5file',
      },
      kind: 'file',
      account: 'acc1',
      contact: { username: 'wxid_colleague', isGroup: false },
    })

    expect(wrapper.find('[data-testid="ctx-copy-image"]').exists()).toBe(false)
    await wrapper.get('[data-testid="ctx-save-media"]').trigger('click')
    await flushPromises()
    expect(saveMediaAs).toHaveBeenCalledWith({
      sourceUrl: '/api/attachments/content?account=acc1&username=wxid_colleague&anchor=message_0%3AMsg_file%3A9&download=true',
      kind: 'file',
      defaultFileName: '季度报告.pdf',
    })
    expect(showErrorAlert).not.toHaveBeenCalled()

    wrapper.unmount()
    mountOverlays({
      message: { id: 'message_0:Msg_t:1', type: 1, renderType: 'text', content: '纯文本' },
      kind: 'message',
    })
    expect(wrapper.find('[data-testid="ctx-copy-image"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ctx-save-media"]').exists()).toBe(false)
  })

  it('exempts whitelisted contacts from blur in ChatOverlays search summaries', () => {
    usePrivacyText().addWhitelistContact({ username: 'wxid_clear', displayName: '白名单人' }, 'acc1')
    mountOverlays({
      account: 'acc1',
      privacyMode: true,
      messageSearchOpen: true,
      messageSearchResults: [
        { id: 'h1', username: 'wxid_clear', conversationName: '白名单人', content: '清晰摘要', createTime: 1700000000 },
        { id: 'h2', username: 'wxid_secret', conversationName: '模糊对象', content: '保密摘要', createTime: 1700000001 },
      ],
    })

    const cards = wrapper.findAll('.sidebar-result-card')
    expect(cards).toHaveLength(2)
    expect(cards[0].findAll('.privacy-blur')).toHaveLength(0)
    expect(cards[1].findAll('.privacy-blur').length).toBeGreaterThan(0)
  })

  it('reports explicit errors in browser fallback when clipboard image API is unavailable or save fetch fails', async () => {
    // No window.wechatDesktop, no ClipboardItem
    vi.stubGlobal('ClipboardItem', undefined)
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: false,
      status: 404,
      headers: { get: () => 'application/json' },
      async json() { return { detail: '资源不存在' } },
    })))

    mountOverlays({
      previewImageUrl: '/api/chat/media/image?account=acc1&md5=missing',
    })

    await wrapper.get('[data-testid="lightbox-copy-image"]').trigger('click')
    await flushPromises()
    expect(showErrorAlert).toHaveBeenCalledWith(expect.stringContaining('不支持复制图片到剪贴板'))

    showErrorAlert.mockClear()
    await wrapper.get('[data-testid="lightbox-save-image"]').trigger('click')
    await flushPromises()
    expect(showErrorAlert).toHaveBeenCalledWith(expect.stringContaining('HTTP 404'))
    expect(showErrorAlert).toHaveBeenCalledWith(expect.stringContaining('资源不存在'))
  })
})
