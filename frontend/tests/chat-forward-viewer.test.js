import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatHistoryFloatingWindows from '~/components/chat/ChatHistoryFloatingWindows.vue'
import ChatOverlays from '~/components/chat/ChatOverlays.vue'
import ForwardViewerPage from '~/pages/forward-viewer.vue'
import { showErrorAlert } from '~/composables/useErrorNotice'
import {
  PROVENANCE_DECLARATION,
  buildChatHistoryExport,
  collectChatHistorySenders,
  filterChatHistoryRecords,
  serializeForwardViewerPayload
} from '~/lib/chat/chat-history-tools'

vi.mock('~/composables/useErrorNotice', () => ({ showErrorAlert: vi.fn() }))

const mounted = []
const originalClient = process.client

const makeNestedRecordXml = (items) => {
  const nodes = items.map((item, idx) => (
    `<dataitem datatype="1" dataid="nested-${idx}">`
    + `<sourcename>${item.sender}</sourcename>`
    + `<sourcetime>${item.time}</sourcetime>`
    + `<datadesc>${item.content}</datadesc>`
    + `<fromnewmsgid>999999999999${idx}</fromnewmsgid>`
    + `<srcMsgLocalid>888${idx}</srcMsgLocalid>`
    + `</dataitem>`
  )).join('')
  return `<recorditem><isChatRoom>1</isChatRoom><datalist count="${items.length}">${nodes}</datalist></recorditem>`
}

/**
 * Builds 60 total sub-messages:
 * - 54 direct top-level messages (indices 0..53)
 * - 1 nested chatHistory container (index 54) containing 5 nested XML sub-messages (total = 55 + 5 = 60 nodes)
 * Matches for keyword "报价单":
 * - Direct #3 (张三, 3 % 3 === 0)
 * - Direct #28 (李四, 28 % 3 === 1)
 * - Nested #3 inside index 54 (法务小王)
 */
const buildSixtySubMessagesFixture = () => {
  const records = []
  for (let i = 0; i < 54; i += 1) {
    const sender = i % 3 === 0 ? '张三' : (i % 3 === 1 ? '李四' : '王五')
    let content = `常规讨论内容第 ${i + 1} 条`
    if (i === 3) content = '请核对 Q3 最终报价单 与付款条款'
    if (i === 28) content = '更新后的报价单已发送给财务同事'
    records.push({
      id: `rec-${i}`,
      renderType: 'text',
      senderDisplayName: sender,
      sourcename: sender,
      fullTime: `2026-04-01 10:${String(i).padStart(2, '0')}:00`,
      sourcetime: `2026-04-01 10:${String(i).padStart(2, '0')}:00`,
      content,
      fromnewmsgid: `9007199254740993${i}`,
      srcMsgLocalid: String(1000 + i),
      anchor: `message_0:Msg_fake:${i}`,
      serverId: `9007199254740993${i}`
    })
  }

  const nestedItems = [
    { sender: '法务小王', time: '2026-04-01 11:01:00', content: '嵌套消息一：请确认交付里程碑' },
    { sender: '张三', time: '2026-04-01 11:02:00', content: '嵌套消息二：已经同步项目排期' },
    { sender: '法务小王', time: '2026-04-01 11:03:00', content: '嵌套消息三：附件报价单条款已审核通过' },
    { sender: '李四', time: '2026-04-01 11:04:00', content: '嵌套消息四：收到，明天签字' },
    { sender: '王五', time: '2026-04-01 11:05:00', content: '嵌套消息五：同步抄送归档' }
  ]

  records.push({
    id: 'rec-nested-container',
    renderType: 'chatHistory',
    senderDisplayName: '张三',
    sourcename: '张三',
    fullTime: '2026-04-01 11:10:00',
    sourcetime: '2026-04-01 11:10:00',
    title: '项目复盘嵌套聊天记录',
    content: '法务小王: 嵌套消息一：请确认交付里程碑\n张三: 嵌套消息二：已经同步项目排期',
    recordItem: makeNestedRecordXml(nestedItems),
    fromnewmsgid: '9007199254740999999'
  })

  return records
}

const makeBaseHistoryState = (overrides = {}) => ({
  selectedAccount: ref('acc_main'),
  selectedContact: ref({ username: 'room_1@chatroom', isGroup: true }),
  privacyMode: ref(false),
  floatingWindows: ref([]),
  chatHistoryModalVisible: ref(false),
  chatHistoryModalTitle: ref('项目沟通群的聊天记录'),
  chatHistoryModalRecords: ref([]),
  chatHistoryModalInfo: ref({ isChatRoom: true }),
  chatHistoryModalStack: ref([]),
  timeSidebarOpen: false,
  messageSearchOpen: false,
  exportModalOpen: false,
  previewImageUrl: ref(''),
  previewVideoUrl: ref(''),
  contextMenu: ref({ visible: false, x: 0, y: 0, message: null }),
  focusFloatingWindow: vi.fn(),
  startFloatingWindowDrag: vi.fn(),
  closeFloatingWindow: vi.fn(),
  closeChatHistoryModal: vi.fn(),
  goBackChatHistoryModal: vi.fn(),
  openNestedChatHistory: vi.fn(),
  openChatHistoryLinkWindow: vi.fn(),
  openChatHistoryQuote: vi.fn(),
  openMediaContextMenu: vi.fn(),
  openImagePreview: vi.fn(),
  openVideoPreview: vi.fn(),
  getChatHistoryPreviewLines: (rec) => String(rec?.content || '').split('\n').filter(Boolean),
  getChatHistoryLinkFromText: (rec) => String(rec?.from || ''),
  getChatHistoryLinkFromAvatarText: () => '链',
  onChatHistoryLinkPreviewError: vi.fn(),
  onChatHistoryFromAvatarLoad: vi.fn(),
  onChatHistoryFromAvatarError: vi.fn(),
  onChatHistoryVideoThumbError: vi.fn(),
  onChatHistoryQuoteThumbError: vi.fn(),
  formatChatHistoryVideoDuration: (v) => String(v || ''),
  parseTextWithEmoji: (text) => [{ type: 'text', content: String(text || '') }],
  ...overrides
})

beforeEach(() => {
  process.client = true
  vi.clearAllMocks()
  delete window.wechatDesktop
  localStorage.clear()
})

afterEach(() => {
  while (mounted.length) {
    mounted.pop()?.unmount()
  }
  delete window.wechatDesktop
  localStorage.clear()
  process.client = originalClient
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('merged-forward local search, provenance-safe export, and desktop popout', () => {
  it('filters 60 sub-messages including nested forwards locally with 0 backend requests, accurate counts, and highlighting', async () => {
    const fetchSpy = vi.fn(() => { throw new Error('must not call network') })
    vi.stubGlobal('fetch', fetchSpy)
    vi.stubGlobal('$fetch', fetchSpy)

    const records = buildSixtySubMessagesFixture()
    const scrollSpy = vi.fn()
    Element.prototype.scrollIntoView = scrollSpy

    const state = makeBaseHistoryState({
      floatingWindows: ref([{
        id: 'fw-1',
        kind: 'chatHistory',
        title: '项目沟通群的聊天记录',
        info: { isChatRoom: true },
        records,
        x: 20,
        y: 20,
        width: 560,
        height: 600,
        zIndex: 80,
        loading: false
      }])
    })

    const wrapper = mount(ChatHistoryFloatingWindows, { props: { state } })
    mounted.push(wrapper)

    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('共 60 条子消息（含嵌套 5 条）')
    // Web mode (no desktop bridge): popout button must be hidden.
    expect(wrapper.find('[data-testid="forward-open-popout"]').exists()).toBe(false)

    // Search keyword appearing in both direct and nested messages.
    const searchInput = wrapper.get('[data-testid="forward-search-input"]')
    await searchInput.setValue('报价单')
    await nextTick()

    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 1 / 3 条匹配（共 60 条）')
    const marks = wrapper.findAll('mark.chat-history-highlight')
    expect(marks.length).toBeGreaterThanOrEqual(3)
    expect(marks.every((m) => m.text() === '报价单')).toBe(true)
    // Nested match inside the chatHistory card is rendered and highlighted inline.
    expect(wrapper.text()).toContain('嵌套消息三：附件报价单条款已审核通过')
    expect(wrapper.findAll('[data-forward-match-index]')).toHaveLength(3)

    // Navigate next / prev across matched sub-messages.
    await wrapper.get('[data-testid="forward-match-next"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 2 / 3 条匹配（共 60 条）')
    await wrapper.get('[data-testid="forward-match-next"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 3 / 3 条匹配（共 60 条）')
    expect(scrollSpy).toHaveBeenCalled()

    // Combine with sender filter for a sender who only exists inside nested merged-forward XML.
    const senderSelect = wrapper.get('[data-testid="forward-sender-select"]')
    await senderSelect.setValue('法务小王')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 1 / 1 条匹配（共 60 条）')
    expect(wrapper.text()).toContain('法务小王')
    expect(wrapper.text()).toContain('附件报价单条款已审核通过')

    // Clear filter restores full count.
    await wrapper.get('[data-testid="forward-clear-filter"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('共 60 条子消息（含嵌套 5 条）')
    expect(wrapper.findAll('mark.chat-history-highlight')).toHaveLength(0)

    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('also supports local search, sender filter, highlighting, popout, and export inside ChatOverlays modal without backend calls', async () => {
    const fetchSpy = vi.fn(() => { throw new Error('must not call network') })
    vi.stubGlobal('fetch', fetchSpy)
    vi.stubGlobal('$fetch', fetchSpy)

    const records = buildSixtySubMessagesFixture()
    const state = makeBaseHistoryState({
      chatHistoryModalVisible: ref(true),
      chatHistoryModalTitle: ref('合并转发弹窗测试'),
      chatHistoryModalRecords: ref(records)
    })

    const wrapper = mount(ChatOverlays, {
      props: { state },
      global: { stubs: { ChatHistoryFloatingWindows: true, ChatExportDialog: true, ErrorNotice: true } }
    })
    mounted.push(wrapper)

    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('共 60 条子消息（含嵌套 5 条）')
    expect(wrapper.find('[data-testid="forward-open-popout"]').exists()).toBe(false)

    await wrapper.get('[data-testid="forward-search-input"]').setValue('报价单')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 1 / 3 条匹配（共 60 条）')
    expect(wrapper.findAll('mark.chat-history-highlight').length).toBeGreaterThanOrEqual(3)

    await wrapper.get('[data-testid="forward-sender-select"]').setValue('李四')
    await nextTick()
    expect(wrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 1 / 1 条匹配（共 60 条）')
    expect(wrapper.text()).toContain('更新后的报价单已发送给财务同事')

    // Export Markdown from ChatOverlays modal works without any network call.
    const capturedBlobs = []
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn((blob) => {
        capturedBlobs.push(blob)
        return 'blob:modal-export'
      })
      static revokeObjectURL = vi.fn()
    })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await wrapper.get('[data-testid="forward-export-md"]').trigger('click')
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(await capturedBlobs[0].text()).toContain(PROVENANCE_DECLARATION)

    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('exports provenance-safe Markdown and TXT without fabricating top-level anchors and enforces privacy mode redaction', async () => {
    const records = buildSixtySubMessagesFixture()
    records.push({
      id: 'rec-link',
      renderType: 'link',
      senderDisplayName: '陈总',
      sourcename: '陈总',
      fullTime: '2026-04-01 11:20:00',
      title: '机密合同链接标题',
      content: '绝密摘要说明',
      url: 'https://secret.example.test/contract?id=42',
      from: '内部法务平台',
      fromnewmsgid: '9007199254740998888'
    })

    // 1. Standard Markdown export
    const md = buildChatHistoryExport({
      title: '项目沟通群的聊天记录',
      records,
      format: 'markdown',
      privacyMode: false,
      exportedAt: new Date('2026-04-02T09:30:00')
    })
    expect(md.filename).toMatch(/\.md$/)
    expect(md.totalCount).toBe(61)
    expect(md.nestedCount).toBe(5)
    expect(md.content).toContain(`来源声明：${PROVENANCE_DECLARATION}`)
    expect(md.content).toContain('不包含也不伪造原会话顶层消息锚点')
    expect(md.content).toContain('嵌套消息三：附件报价单条款已审核通过')
    expect(md.content).toContain('https://secret.example.test/contract?id=42')
    // Must NEVER leak or fabricate top-level anchors or DB identifiers.
    expect(md.content).not.toContain('message_0:Msg_fake')
    expect(md.content).not.toContain('9007199254740993')
    expect(md.content).not.toContain('9007199254740999999')
    expect(md.content).not.toContain('srcMsgLocalid')
    expect(md.content).not.toContain('fromnewmsgid')

    // 2. Standard TXT export
    const txt = buildChatHistoryExport({
      title: '项目沟通群的聊天记录',
      records,
      format: 'txt',
      privacyMode: false,
      exportedAt: new Date('2026-04-02T09:30:00')
    })
    expect(txt.filename).toMatch(/\.txt$/)
    expect(txt.content).toContain(`来源声明：${PROVENANCE_DECLARATION}`)
    expect(txt.content).toContain('嵌套消息五：同步抄送归档')
    expect(txt.content).not.toContain('message_0:Msg_fake')
    expect(txt.content).not.toContain('9007199254740998888')

    // 3. Privacy mode enabled: redacts title, senders, text, URLs, and filename; preserves provenance header.
    for (const format of ['markdown', 'txt']) {
      const redacted = buildChatHistoryExport({
        title: '核心客户报价群',
        records,
        format,
        privacyMode: true,
        exportedAt: new Date('2026-04-02T09:30:00')
      })
      expect(redacted.filename).toBe(format === 'markdown' ? 'merged-forward-redacted.md' : 'merged-forward-redacted.txt')
      expect(redacted.content).toContain(`来源声明：${PROVENANCE_DECLARATION}`)
      expect(redacted.content).toContain('隐私模式：已开启')
      expect(redacted.content).not.toContain('核心客户报价群')
      expect(redacted.content).not.toContain('张三')
      expect(redacted.content).not.toContain('法务小王')
      expect(redacted.content).not.toContain('陈总')
      expect(redacted.content).not.toContain('报价单')
      expect(redacted.content).not.toContain('机密合同链接标题')
      expect(redacted.content).not.toContain('secret.example.test')
      expect(redacted.content).toContain('[隐私模式下已脱敏链接]')
    }

    // 4. UI export button triggers Blob download with redacted text in privacy mode and masks native <select> options.
    const capturedBlobs = []
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn((blob) => {
        capturedBlobs.push(blob)
        return 'blob:forward-export'
      })
      static revokeObjectURL = vi.fn()
    })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const state = makeBaseHistoryState({
      privacyMode: ref(true),
      floatingWindows: ref([{
        id: 'fw-privacy',
        kind: 'chatHistory',
        title: '机密项目群',
        info: { isChatRoom: true },
        records,
        x: 10,
        y: 10,
        width: 560,
        height: 600,
        zIndex: 80
      }])
    })
    const wrapper = mount(ChatHistoryFloatingWindows, { props: { state } })
    mounted.push(wrapper)

    // Native <option> elements must NOT leak plaintext sender names in privacy mode.
    const optionTexts = wrapper.findAll('[data-testid="forward-sender-select"] option').map((o) => o.text())
    expect(optionTexts.join(' ')).not.toContain('张三')
    expect(optionTexts.join(' ')).not.toContain('法务小王')
    expect(optionTexts.join(' ')).not.toContain('陈总')

    await wrapper.get('[data-testid="forward-export-md"]').trigger('click')
    await wrapper.get('[data-testid="forward-export-txt"]').trigger('click')
    expect(clickSpy).toHaveBeenCalledTimes(2)
    expect(capturedBlobs).toHaveLength(2)

    const mdDownloaded = await capturedBlobs[0].text()
    const txtDownloaded = await capturedBlobs[1].text()
    expect(mdDownloaded).toContain(PROVENANCE_DECLARATION)
    expect(mdDownloaded).not.toContain('报价单')
    expect(mdDownloaded).not.toContain('法务小王')
    expect(txtDownloaded).toContain(PROVENANCE_DECLARATION)
    expect(txtDownloaded).not.toContain('机密合同链接标题')
  })

  it('opens desktop standalone forward viewer with sanitized payload and surfaces IPC errors explicitly', async () => {
    const openForwardViewerWindow = vi.fn(async () => ({ ok: true, windowId: 7 }))
    window.wechatDesktop = {
      __brand: 'xwechat',
      openForwardViewerWindow
    }
    const records = buildSixtySubMessagesFixture()
    const state = makeBaseHistoryState({
      selectedAccount: ref('acc_main'),
      privacyMode: ref(false),
      floatingWindows: ref([{
        id: 'fw-desktop',
        kind: 'chatHistory',
        title: '项目沟通群的聊天记录',
        info: { isChatRoom: true },
        records,
        x: 10,
        y: 10,
        width: 560,
        height: 600,
        zIndex: 80
      }])
    })
    const wrapper = mount(ChatHistoryFloatingWindows, { props: { state } })
    mounted.push(wrapper)

    const popoutBtn = wrapper.get('[data-testid="forward-open-popout"]')
    await popoutBtn.trigger('click')
    await flushPromises()

    expect(openForwardViewerWindow).toHaveBeenCalledTimes(1)
    const sent = openForwardViewerWindow.mock.calls[0][0]
    expect(sent.account).toBe('acc_main')
    expect(sent.title).toBe('项目沟通群的聊天记录')
    expect(sent.records).toHaveLength(55)
    expect(sent.records[54].children).toHaveLength(5)
    // Serialized IPC payload must strip top-level anchor fields.
    expect(sent.records[0]).not.toHaveProperty('anchor')
    expect(sent.records[0]).not.toHaveProperty('fromnewmsgid')
    expect(sent.records[0]).not.toHaveProperty('serverId')

    openForwardViewerWindow.mockRejectedValueOnce(new Error('应用已锁定，暂不能打开独立合并转发窗口'))
    await popoutBtn.trigger('click')
    await flushPromises()
    expect(showErrorAlert).toHaveBeenCalledWith(expect.stringContaining('应用已锁定'))
  })

  it('standalone forward-viewer.vue requires desktop bridge, supports search/export, and wipes all content immediately on lock or clear', async () => {
    // 1. Without desktop bridge -> explicit notice, no silent empty data.
    const webWrapper = mount(ForwardViewerPage)
    mounted.push(webWrapper)
    await flushPromises()
    expect(webWrapper.get('[data-testid="forward-viewer-error"]').text()).toContain('仅用于桌面端独立合并转发窗口')

    // 2. With desktop forward viewer bridge -> full search, nested expansion, export, and lock/clear wipe.
    const listeners = {}
    const payload = serializeForwardViewerPayload({
      account: 'acc_main',
      title: '独立子窗合并转发',
      info: { isChatRoom: true },
      records: buildSixtySubMessagesFixture(),
      privacyMode: false
    })
    window.wechatDesktop = {
      __brand: 'xwechat',
      isForwardWindow: true,
      getForwardViewerContext: vi.fn(async () => payload),
      onAppLockChanged: (cb) => { listeners.lock = cb; return vi.fn() },
      onBackendChanging: (cb) => { listeners.backend = cb; return vi.fn() },
      onForwardViewerClear: (cb) => { listeners.clear = cb; return vi.fn() },
      onForwardViewerPrivacyChanged: (cb) => { listeners.privacy = cb; return vi.fn() }
    }

    const fetchSpy = vi.fn(() => { throw new Error('must not fetch backend') })
    vi.stubGlobal('fetch', fetchSpy)

    const deskWrapper = mount(ForwardViewerPage)
    mounted.push(deskWrapper)
    await flushPromises()

    expect(deskWrapper.get('[data-testid="forward-viewer-title"]').text()).toBe('独立子窗合并转发')
    expect(deskWrapper.get('[data-testid="forward-match-status"]').text()).toContain('共 60 条子消息（含嵌套 5 条）')
    // Must not render nested "open in popout" button inside standalone viewer itself.
    expect(deskWrapper.find('[data-testid="forward-open-popout"]').exists()).toBe(false)

    // Toggle expanding nested chatHistory card inline without filtering.
    await deskWrapper.get('[data-testid="forward-nested-toggle-54"]').trigger('click')
    await nextTick()
    expect(deskWrapper.text()).toContain('嵌套消息五：同步抄送归档')

    // Search nested keyword inside standalone window.
    await deskWrapper.get('[data-testid="forward-search-input"]').setValue('报价单')
    await nextTick()
    expect(deskWrapper.get('[data-testid="forward-match-status"]').text()).toContain('第 1 / 3 条匹配（共 60 条）')
    expect(deskWrapper.text()).toContain('附件报价单条款已审核通过')

    // Privacy toggle signal from main process takes effect immediately and redacts export.
    listeners.privacy(true)
    await nextTick()
    expect(deskWrapper.find('[data-testid="forward-viewer-privacy-badge"]').exists()).toBe(true)

    const exportedBlobs = []
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn((blob) => {
        exportedBlobs.push(blob)
        return 'blob:standalone-export'
      })
      static revokeObjectURL = vi.fn()
    })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    await deskWrapper.get('[data-testid="forward-export-txt"]').trigger('click')
    expect(clickSpy).toHaveBeenCalledTimes(1)
    const exportedTxt = await exportedBlobs[0].text()
    expect(exportedTxt).toContain(PROVENANCE_DECLARATION)
    expect(exportedTxt).not.toContain('报价单')
    expect(exportedTxt).not.toContain('法务小王')

    // Lock signal immediately wipes all content from state & DOM.
    listeners.lock(true)
    await nextTick()
    expect(deskWrapper.get('[data-testid="forward-viewer-cleared"]').text()).toContain('应用已锁定')
    expect(deskWrapper.text()).not.toContain('报价单')
    expect(deskWrapper.text()).not.toContain('法务小王')
    expect(deskWrapper.text()).not.toContain('独立子窗合并转发')
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('discards late getForwardViewerContext responses when lock fires while loading', async () => {
    let resolveContext
    let onLock
    window.wechatDesktop = {
      __brand: 'xwechat',
      isForwardWindow: true,
      getForwardViewerContext: vi.fn(() => new Promise((resolve) => { resolveContext = resolve })),
      onAppLockChanged: (cb) => { onLock = cb; return vi.fn() },
      onBackendChanging: () => vi.fn(),
      onForwardViewerClear: () => vi.fn(),
      onForwardViewerPrivacyChanged: () => vi.fn()
    }

    const wrapper = mount(ForwardViewerPage)
    mounted.push(wrapper)
    await nextTick()

    onLock(true)
    await nextTick()
    resolveContext({
      account: 'acc_main',
      title: '敏感记录',
      isChatRoom: true,
      privacyMode: false,
      records: [{ id: '1', renderType: 'text', senderDisplayName: '张三', content: '绝密信息' }]
    })
    await flushPromises()

    expect(wrapper.get('[data-testid="forward-viewer-cleared"]').text()).toContain('已清空')
    expect(wrapper.text()).not.toContain('敏感记录')
    expect(wrapper.text()).not.toContain('绝密信息')
  })

  it('keeps helper utilities deterministic for empty inputs and sender counts', () => {
    const records = buildSixtySubMessagesFixture()
    const senders = collectChatHistorySenders(records)
    expect(senders.find((s) => s.name === '法务小王')?.count).toBe(2)
    expect(filterChatHistoryRecords([], { keyword: 'abc' })).toMatchObject({
      hasFilter: true,
      totalCount: 0,
      matchedCount: 0,
      items: []
    })
  })
})
