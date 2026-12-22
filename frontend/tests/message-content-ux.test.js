import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MessageContent from '~/components/chat/MessageContent.vue'
import {
  SOLITAIRE_COLLAPSE_LINE_THRESHOLD,
  SOLITAIRE_THRESHOLD_STORAGE_KEY,
  parseSolitaireMessage,
  reloadSolitaireThreshold,
  setSolitaireThreshold,
} from '~/utils/solitaire'
import {
  QUOTE_LAYOUT_BODY_TOP,
  QUOTE_LAYOUT_QUOTE_TOP,
  QUOTE_LAYOUT_STORAGE_KEY,
  reloadQuoteLayout,
  resetQuoteLayoutTestCache,
  useQuoteLayout,
} from '~/utils/quoteLayout'

let wrapper

const buildLongSolitaire = (count = 10) => {
  const lines = ['#接龙', '周五晚上羽毛球报名', '']
  for (let i = 1; i <= count; i += 1) {
    lines.push(`${i}. 成员${i}`)
  }
  return lines.join('\n')
}

const mountMessage = (message, stateOverrides = {}) => {
  const state = {
    selectedContact: { username: 'room@chatroom' },
    privacyMode: false,
    parseTextWithEmoji: (text) => [{ type: 'text', content: String(text || '') }],
    isQuotedVoice: () => false,
    isQuotedLink: () => false,
    isQuotedImage: () => false,
    getQuotedLinkText: () => '',
    getVoiceDurationInSeconds: () => 0,
    ...stateOverrides,
  }
  wrapper = mount(MessageContent, {
    props: { state, message },
    global: {
      directives: {
        chatLazySrc: () => {},
        chatMediaPerf: () => {},
      },
      stubs: {
        ChatLocationCard: true,
        FileTypeIcon: true,
        ImageGroupStack: true,
        LinkCard: true,
        ErrorNotice: true,
      },
    },
  })
  return wrapper
}

beforeEach(() => {
  localStorage.clear()
  reloadSolitaireThreshold()
  resetQuoteLayoutTestCache()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  localStorage.clear()
  resetQuoteLayoutTestCache()
  vi.restoreAllMocks()
})

describe('A5.5 long #接龙 folding', () => {
  it('detects and folds multi-line #接龙 messages exceeding threshold while leaving short ones unfolded', () => {
    const shortSolitaire = ['#接龙', '周六聚餐', '1. 张三', '2. 李四', '3. 王五'].join('\n')
    const shortParsed = parseSolitaireMessage(shortSolitaire)
    expect(shortParsed.isSolitaire).toBe(true)
    expect(shortParsed.shouldFold).toBe(false)
    expect(shortParsed.itemCount).toBe(3)

    const longSolitaire = buildLongSolitaire(10)
    const longParsed = parseSolitaireMessage(longSolitaire)
    expect(SOLITAIRE_COLLAPSE_LINE_THRESHOLD).toBe(8)
    expect(longParsed.isSolitaire).toBe(true)
    expect(longParsed.shouldFold).toBe(true)
    expect(longParsed.itemCount).toBe(10)
    expect(longParsed.previewText).toContain('#接龙')
    expect(longParsed.previewText).not.toContain('10. 成员10')

    const normalLongText = Array.from({ length: 12 }, (_, idx) => `普通第 ${idx + 1} 行`).join('\n')
    expect(parseSolitaireMessage(normalLongText).shouldFold).toBe(false)
  })

  it('renders long #接龙 collapsed by default in MessageContent and toggles expand/collapse', async () => {
    const content = buildLongSolitaire(10)
    mountMessage({
      id: 'msg-solitaire-1',
      renderType: 'text',
      content,
      isSent: false,
    })

    const toggle = wrapper.get('[data-testid="solitaire-toggle"]')
    expect(toggle.text()).toBe('展开接龙（共 10 项）')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.text()).toContain('#接龙')
    expect(wrapper.text()).not.toContain('10. 成员10')

    await toggle.trigger('click')
    await nextTick()
    expect(toggle.text()).toBe('收起接龙')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.text()).toContain('10. 成员10')

    await toggle.trigger('click')
    await nextTick()
    expect(toggle.text()).toBe('展开接龙（共 10 项）')
    expect(wrapper.text()).not.toContain('10. 成员10')
  })

  it('persists an inclusive threshold, updates mounted bubbles and resets expansion on a change', async () => {
    setSolitaireThreshold('4')
    mountMessage({ id: 'live', renderType: 'text', content: '#接龙\n1. 甲\n2. 乙\n3. 丙' })
    const toggle = () => wrapper.find('[data-testid=solitaire-toggle]')
    expect(toggle().exists()).toBe(false)
    setSolitaireThreshold('3')
    await nextTick()
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBe('3')
    expect(toggle().attributes('aria-expanded')).toBe('false')
    await toggle().trigger('click')
    expect(toggle().attributes('aria-expanded')).toBe('true')
    localStorage.setItem(SOLITAIRE_THRESHOLD_STORAGE_KEY, '2')
    window.dispatchEvent(new StorageEvent('storage', { key: SOLITAIRE_THRESHOLD_STORAGE_KEY }))
    await nextTick()
    expect(toggle().attributes('aria-expanded')).toBe('false')
    expect(wrapper.text()).not.toContain('2. 乙')
  })

  it('reports corrupt storage rather than silently applying eight lines or rewriting it', () => {
    localStorage.setItem(SOLITAIRE_THRESHOLD_STORAGE_KEY, 'not-a-number')
    reloadSolitaireThreshold()
    mountMessage({ id: 'corrupt', renderType: 'text', content: buildLongSolitaire(10) })
    expect(wrapper.get('[role=alert]').text()).toContain('接龙折叠行数')
    expect(wrapper.find('[data-testid=solitaire-toggle]').exists()).toBe(false)
    expect(wrapper.text()).toContain('10. 成员10')
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBe('not-a-number')
  })

  it('does not show fold toggle for short #接龙 or regular multi-line messages', () => {
    mountMessage({
      id: 'msg-short-solitaire',
      renderType: 'text',
      content: '#接龙\n1. 甲\n2. 乙\n3. 丙',
      isSent: true,
    })
    expect(wrapper.find('[data-testid="solitaire-toggle"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('3. 丙')
  })
})

describe('A5.6 quote layout toggle in MessageContent', () => {
  const sampleQuoteMessage = () => ({
    id: 'msg-quote-1',
    renderType: 'quote',
    content: '好的，收到！',
    quoteTitle: '张三',
    quoteContent: '请确认一下下午会议议程',
    isSent: true,
  })

  it('renders body above quote by default and reorders live when toggled to quote-top', async () => {
    mountMessage(sampleQuoteMessage())

    const stack = wrapper.get('.wechat-quote-stack')
    expect(stack.attributes('data-quote-layout')).toBe(QUOTE_LAYOUT_BODY_TOP)
    const initialChildren = stack.element.children
    expect(initialChildren[0].classList.contains('msg-bubble')).toBe(true)
    expect(initialChildren[1].classList.contains('wechat-quote-preview')).toBe(true)

    const { setQuoteLayout } = useQuoteLayout()
    setQuoteLayout(QUOTE_LAYOUT_QUOTE_TOP)
    await nextTick()

    expect(stack.attributes('data-quote-layout')).toBe(QUOTE_LAYOUT_QUOTE_TOP)
    const updatedChildren = stack.element.children
    expect(updatedChildren[0].classList.contains('wechat-quote-preview')).toBe(true)
    expect(updatedChildren[1].classList.contains('msg-bubble')).toBe(true)
  })

  it('flags invalid stored quote layout as corrupt without overwriting storage', () => {
    localStorage.setItem(QUOTE_LAYOUT_STORAGE_KEY, 'corrupt-mode')
    const snapshot = reloadQuoteLayout()
    expect(snapshot.corrupt).toBe(true)
    expect(snapshot.error).toContain('无效')
    expect(localStorage.getItem(QUOTE_LAYOUT_STORAGE_KEY)).toBe('corrupt-mode')

    const { resetCorruptQuoteLayout, quoteLayoutCorrupt } = useQuoteLayout()
    expect(quoteLayoutCorrupt.value).toBe(true)
    resetCorruptQuoteLayout()
    expect(quoteLayoutCorrupt.value).toBe(false)
    expect(localStorage.getItem(QUOTE_LAYOUT_STORAGE_KEY)).toBe(QUOTE_LAYOUT_BODY_TOP)
  })
})
