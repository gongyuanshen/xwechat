import { readFileSync } from 'node:fs'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConversationPane from '../components/chat/ConversationPane.vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'
import MessageContent from '../components/chat/MessageContent.vue'
import { resetQuoteLayoutTestCache, useQuoteLayout, QUOTE_LAYOUT_QUOTE_TOP } from '../utils/quoteLayout'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const chatCss = read('../assets/css/chat.css')
const paneSource = read('../components/chat/ConversationPane.vue')
const composerSource = read('../components/chat/MessageInputWorkspace.vue')

// Return the declaration block of the first rule whose selector text matches exactly.
const ruleBody = (css, selector) => {
  const start = css.indexOf(`${selector} {`)
  expect(start, `missing rule ${selector}`).toBeGreaterThanOrEqual(0)
  return css.slice(start, css.indexOf('}', start))
}

let observed
const installResizeObserver = () => {
  observed = new Map()
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback) { this.callback = callback }
    observe(element) { observed.set(element, this.callback) }
    disconnect() { for (const [element, callback] of observed) if (callback === this.callback) observed.delete(element) }
  })
}
const sizeElement = (element, { height, top = 0 }) => {
  Object.defineProperty(element, 'offsetHeight', { configurable: true, get: () => height })
  Object.defineProperty(element, 'offsetTop', { configurable: true, get: () => top })
}

const paneState = (overrides = {}) => ({
  selectedAccount: 'wx_user_001',
  selectedContact: { username: 'room@chatroom', name: '项目群', isGroup: true },
  messages: [],
  searchContext: ref({ active: false }),
  messageTypeFilter: ref('image'),
  messageTypeFilterOptions: [{ value: 'all', label: '全部' }, { value: 'image', label: '图片' }],
  senderFilterUsername: ref('wxid_bob'),
  senderFilterDisplayName: ref('鲍勃'),
  clearSenderFilter: vi.fn(),
  groupPins: { visible: true, items: [], status: 'idle', expanded: false, reason: '', toggle: vi.fn(), refresh: vi.fn(), open: vi.fn() },
  privacyMode: false,
  aiSidebarOpen: false,
  isLoadingMessages: ref(false),
  isRefreshingMessages: ref(false),
  isJumpingToFirst: false,
  voiceSidebarOpen: false,
  resourceSidebarOpen: false,
  messageSearchOpen: false,
  groupMembersSidebarOpen: false,
  showJumpToBottom: ref(true),
  groupAnnouncement: '本周五发版',
  groupAnnouncementOpen: false,
  openGroupAnnouncement: vi.fn(),
  closeGroupAnnouncement: vi.fn(),
  toggleAiSidebar: vi.fn(),
  refreshSelectedMessages: vi.fn(),
  refreshChatFromWechat: vi.fn(),
  toggleVoiceSidebar: vi.fn(),
  toggleResourceSidebar: vi.fn(),
  toggleMessageSearch: vi.fn(),
  toggleGroupMembersSidebar: vi.fn(),
  scrollToBottom: vi.fn(),
  ...overrides
})

beforeEach(() => {
  vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
  resetQuoteLayoutTestCache()
})

describe('floating liquid glass header and top banner stack', () => {
  it('mounts header tools immediately and keeps all three conditional banners inside the floating stack', async () => {
    installResizeObserver()
    const state = paneState()
    const wrapper = mount(ConversationPane, { props: { state }, global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true } } })
    try {
      const refresh = wrapper.get('[data-testid="chat-refresh"]')
      await refresh.trigger('click')
      expect(state.refreshChatFromWechat).toHaveBeenCalledOnce()
      expect(wrapper.get('[aria-label="从这段聊天提问"]').exists()).toBe(true)
      expect(wrapper.get('[aria-label="媒体资源"]').exists()).toBe(true)
      expect(wrapper.get('[data-testid="chat-session-detail-btn"]').exists()).toBe(true)
      expect(wrapper.get('.chat-header-tools').text()).toContain('查本会话')
      // Low-frequency tools stay reachable with their labels.
      expect(wrapper.get('[aria-label="语音转文字"]').exists()).toBe(true)
      expect(wrapper.get('[aria-controls="group-members-sidebar"]').attributes('aria-label')).toBe('更多（群成员）')
      expect(wrapper.get('[title="查看群公告"]').exists()).toBe(true)

      const pane = wrapper.get('.conversation-pane')
      expect(pane.classes()).toEqual(expect.arrayContaining(['island', 'island-chat']))
      const stack = wrapper.get('[data-testid="chat-top-stack"]')
      const children = [...stack.element.children]
      expect(children[0].classList.contains('chat-header')).toBe(true)
      expect(children[0].classList.contains('key-glass')).toBe(true)
      expect(children[1].matches('[data-testid="group-pins"]')).toBe(true)
      expect(children[2].matches('[data-testid="sender-filter-banner"]')).toBe(true)
      expect(children[3].matches('[data-testid="type-filter-banner"]')).toBe(true)
      expect(children[3].textContent).toContain('清除类型筛选')

      sizeElement(stack.element, { height: 148, top: 12 })
      observed.get(stack.element)()
      expect(pane.element.style.getPropertyValue('--chat-top-occupied-height')).toBe('160px')

      await wrapper.get('[data-testid="clear-sender-filter-btn"]').trigger('click')
      expect(state.clearSenderFilter).toHaveBeenCalledOnce()
      await wrapper.get('[data-testid="type-filter-banner"]').trigger('click')
      expect(state.messageTypeFilter.value).toBe('all')
    } finally {
      wrapper.unmount()
    }
    expect(observed.size).toBe(0)
  })

  it('positions the jump-to-bottom button from the live composer height instead of a fixed offset', async () => {
    const state = paneState({ messageTypeFilter: ref(''), senderFilterUsername: ref('') })
    const wrapper = mount(ConversationPane, { props: { state }, global: { stubs: { MessageList: true, MessageInputWorkspace: true, GuideDialog: true } } })
    const jump = wrapper.get('.jump-to-bottom-btn')
    expect(jump.classes()).toContain('key-glass')
    expect(jump.classes()).not.toContain('bottom-44')
    await jump.trigger('click')
    expect(state.scrollToBottom).toHaveBeenCalledOnce()
    wrapper.unmount()

    expect(paneSource).not.toContain('bottom-44')
    const rule = ruleBody(chatCss, '.conversation-pane .jump-to-bottom-btn')
    expect(rule).toContain('bottom: calc(var(--composer-occupied-height, 84px) + 18px)')
    expect(rule).toContain('z-index: 25')
    const stack = ruleBody(chatCss, '.chat-top-stack')
    expect(stack).toContain('z-index: 20')
    expect(stack).not.toMatch(/(^|[^-])height:\s*58px/)
    const header = ruleBody(chatCss, '.conversation-pane .chat-top-stack > .chat-header')
    expect(header).toContain('min-height: 58px')
    expect(header).not.toMatch(/(^|[^-])height:\s*58px/)
  })

  it('pads the full-height stream by both floating layers and fades it beneath them', () => {
    const list = ruleBody(chatCss, '.conversation-pane .message-list')
    expect(list).toContain('z-index: 10')
    expect(list).toContain('calc(var(--chat-top-occupied-height, 84px) + 12px)')
    expect(list).toContain('calc(var(--composer-occupied-height, 84px) + 18px)')
    expect(ruleBody(chatCss, '.conversation-pane .message-list.stream-mask')).toContain('mask-image')
    expect(read('../components/chat/MessageList.vue')).toContain('stream-mask')
  })
})

describe('floating liquid glass input capsule', () => {
  const mountComposer = (stateOverrides = {}) => {
    const host = document.createElement('div')
    host.className = 'conversation-pane island-chat'
    const list = document.createElement('div')
    list.className = 'message-list'
    host.append(list)
    const mountPoint = document.createElement('div')
    host.append(mountPoint)
    document.body.append(host)
    const state = reactive({
      selectedAccount: 'acc_1',
      selectedContact: { username: 'wxid_peer', name: '张三', isGroup: false },
      activeSessionNeedsReviewOperations: [{
        operationId: 'op-1', intentId: 'intent-1', errorCode: 'WECHAT_NATIVE_SEND_UNKNOWN', receiptState: 'needs_review', content: '待核实'
      }],
      reviewSendOperation: vi.fn(),
      ...stateOverrides
    })
    const wrapper = mount(MessageInputWorkspace, { props: { state, api: {} }, attachTo: mountPoint })
    return { host, wrapper, state }
  }

  it('keeps a separate non-clipping glass backdrop and lets popovers escape the capsule', async () => {
    installResizeObserver()
    const { host, wrapper } = mountComposer()
    try {
      const root = wrapper.element
      expect(root.classList.contains('message-input-workspace')).toBe(true)
      expect(root.classList.contains('floating-input-capsule')).toBe(true)
      expect(root.firstElementChild.classList.contains('input-glass-backdrop')).toBe(true)
      expect(root.firstElementChild.classList.contains('key-glass-surface')).toBe(true)
      expect(root.firstElementChild.getAttribute('aria-hidden')).toBe('true')
      expect(wrapper.get('.chat-input-btn-send').classes()).toContain('key-send')

      await wrapper.get('[data-testid="chat-input-btn-emoji"]').trigger('click')
      const picker = wrapper.get('[data-testid="wechat-emoji-picker"]')
      expect(picker.element.parentElement).toBe(root)
      expect(picker.element.closest('.input-glass-backdrop')).toBeNull()

      sizeElement(root, { height: 196 })
      observed.get(root)()
      expect(host.style.getPropertyValue('--composer-occupied-height')).toBe('208px')
    } finally {
      wrapper.unmount()
      host.remove()
    }
    expect(observed.size).toBe(0)

    const capsule = ruleBody(chatCss, '.message-input-workspace.floating-input-capsule')
    expect(capsule).toContain('position: absolute')
    expect(capsule).toContain('bottom: 12px')
    expect(capsule).toContain('z-index: 25')
    expect(capsule).toContain('border-radius: 22px')
    expect(capsule).toContain('overflow: visible')
    expect(capsule).not.toContain('overflow: hidden')
    const backdrop = ruleBody(chatCss, '.floating-input-capsule > .input-glass-backdrop')
    for (const declaration of ['position: absolute', 'inset: 0', 'border-radius: inherit', 'overflow: hidden', 'pointer-events: none', 'z-index: 0']) {
      expect(backdrop).toContain(declaration)
    }
    expect(ruleBody(chatCss, '.floating-input-capsule > :is(.wechat-emoji-picker, .mention-picker-popover)')).toContain('z-index: 50')
    expect(composerSource).not.toMatch(/\.message-input-workspace\s*\{[^}]*overflow:\s*hidden/)
  })

  it('shows needs_review and pending attachment confirmations prominently at the top of the capsule', async () => {
    const { host, wrapper, state } = mountComposer()
    try {
      wrapper.vm.selectedAttachments.push({
        id: 1, kind: 'file', account: 'acc_1', username: 'wxid_peer', display_name: '张三', path: 'C:\\a.pdf', name: 'a.pdf', sizeBytes: 10,
        confirmation: { code: 'WECHAT_ATTACHMENT_UNCONFIRMED', message: '结果未明' }
      })
      await flushPromises()
      const root = wrapper.element
      const banner = wrapper.get('[data-testid="session-needs-review-banner"]')
      const pending = wrapper.get('.chat-input-file-pending')
      const toolbar = wrapper.get('.chat-input-toolbar')
      for (const node of [banner, pending]) {
        expect(node.element.parentElement).toBe(root)
        expect(node.element.compareDocumentPosition(toolbar.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
        expect(node.attributes('style') || '').not.toContain('display: none')
      }
      expect(banner.find('[data-testid="banner-review-observed-sent-btn"]').exists()).toBe(true)
      expect(banner.find('[data-testid="banner-review-confirmed-not-sent-btn"]').exists()).toBe(true)
      expect(pending.find('.chat-input-file-confirm').exists()).toBe(true)
      expect(pending.find('.chat-input-file-retry-ready').exists()).toBe(true)
      await banner.get('[data-testid="banner-review-observed-sent-btn"]').trigger('click')
      expect(state.reviewSendOperation).toHaveBeenCalledWith(expect.objectContaining({ operationId: 'op-1', resolution: 'observed_sent' }))
    } finally {
      wrapper.unmount()
      host.remove()
    }
  })
})

describe('satin porcelain bubbles and recessed quote well', () => {
  it('keeps the quote preview a sibling of the message bubble in both layouts', async () => {
    const wrapper = mount(MessageContent, {
      props: {
        message: { id: 'q1', renderType: 'quote', content: '收到', quoteTitle: '张三', quoteContent: '议程', isSent: false },
        state: {
          privacyMode: false,
          parseTextWithEmoji: text => [{ type: 'text', content: String(text || '') }],
          isQuotedVoice: () => false, isQuotedLink: () => false, isQuotedImage: () => false,
          getQuotedLinkText: () => '', getVoiceDurationInSeconds: () => 0
        }
      },
      global: { directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} }, stubs: { ChatLocationCard: true, FileTypeIcon: true, ImageGroupStack: true, LinkCard: true, ErrorNotice: true } }
    })
    const check = () => {
      const stack = wrapper.get('.wechat-quote-stack').element
      const bubble = stack.querySelector(':scope > .msg-bubble')
      const quote = stack.querySelector(':scope > .wechat-quote-preview')
      expect(bubble).not.toBeNull()
      expect(quote).not.toBeNull()
      expect(bubble.contains(quote)).toBe(false)
      expect(bubble.classList.contains('bubble-tail-l')).toBe(true)
      expect(bubble.className).not.toContain('95EC69')
      expect(quote.classList.contains('quote-well')).toBe(true)
    }
    check()
    useQuoteLayout().setQuoteLayout(QUOTE_LAYOUT_QUOTE_TOP)
    await nextTick()
    expect(wrapper.get('.wechat-quote-stack').element.firstElementChild.classList.contains('wechat-quote-preview')).toBe(true)
    check()
    wrapper.unmount()
  })

  it('removes every legacy diamond tail and uses directional micro corners', () => {
    for (const legacy of [
      /\.bubble-tail-[lr]::after/,
      /\.sent-message::after/,
      /\.received-message::before/,
      /\.voice-sent::after/,
      /\.voice-received::before/,
      /\.wechat-voice-sent::after/,
      /\.wechat-voice-received::before/
    ]) {
      expect(chatCss).not.toMatch(legacy)
    }
    expect(ruleBody(chatCss, '.msg-bubble.bubble-tail-l,\n.wechat-voice-bubble.wechat-voice-received')).toContain('border-radius: 18px 18px 18px 6px')
    expect(ruleBody(chatCss, '.msg-bubble.bubble-tail-r,\n.wechat-voice-bubble.wechat-voice-sent')).toContain('border-radius: 18px 18px 6px 18px')
    const quote = ruleBody(chatCss, '.wechat-quote-preview')
    expect(quote).toContain('border-radius: 11px')
    expect(quote).toContain('border-left: 3px solid var(--accent')
    expect(chatCss).toMatch(/@media \(prefers-reduced-motion: reduce\)\s*\{\s*\.message-locate-highlight::before/)
    for (const source of [chatCss, paneSource, composerSource]) expect(source.includes('chat-' + 'composer')).toBe(false)
  })
})
