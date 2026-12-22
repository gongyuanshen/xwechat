import { mount } from '@vue/test-utils'
import { defineComponent, nextTick } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MessageItem from '../components/chat/MessageItem.vue'

const ContactProfileCardStub = {
  name: 'ContactProfileCard',
  template: '<div class="chat-contact-card"><div class="contact-card-body"></div></div>'
}

const createState = (overrides = {}) => ({
  privacyMode: false,
  onMessageAvatarMouseEnter: vi.fn(),
  onMessageAvatarMouseLeave: vi.fn(),
  openMediaContextMenu: vi.fn(),
  closeContactProfileCard: vi.fn(),
  contactProfileCardOpen: true,
  contactProfileCardMessageId: 'a',
  highlightServerIdStr: '',
  highlightMessageId: '',
  isMentionContactProfileCardForMessage: () => false,
  ...overrides
})

const createMessage = (overrides = {}) => ({
  id: 'a',
  sender: '好友',
  renderType: 'text',
  content: 'hi',
  isSent: false,
  ...overrides
})

const mountInMessageList = (state = createState(), message = createMessage()) => {
  const Host = defineComponent({
    components: { MessageItem },
    setup() {
      return { state, message }
    },
    template: '<div class="message-list"><MessageItem :message="message" :state="state" /></div>'
  })
  return mount(Host, {
    attachTo: document.body,
    global: {
      directives: {
        chatLazySrc: () => {},
        chatMediaPerf: () => {}
      },
      stubs: {
        MessageContent: true,
        ContactProfileCard: ContactProfileCardStub
      }
    }
  })
}

const zeroRect = () => ({
  top: 0,
  bottom: 0,
  left: 0,
  right: 0,
  width: 0,
  height: 0,
  x: 0,
  y: 0,
  toJSON: () => ({})
})

describe('MessageItem 联系人名片弹层', () => {
  let wrapper = null
  const originalScrollHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollHeight')

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.restoreAllMocks()
    if (originalScrollHeight) {
      Object.defineProperty(HTMLElement.prototype, 'scrollHeight', originalScrollHeight)
    } else {
      delete HTMLElement.prototype.scrollHeight
    }
  })

  it('通过 Teleport 挂载到 body，脱离消息行层叠上下文', async () => {
    wrapper = mountInMessageList()
    await nextTick()

    const layer = document.body.querySelector('.chat-contact-card-layer')
    expect(layer).not.toBeNull()
    expect(wrapper.element.contains(layer)).toBe(false)
    expect(layer.querySelector('.chat-contact-card')).not.toBeNull()
  })

  it('底部消息下方空间不足时向上翻转，并按可用上方高度设置最大高度变量', async () => {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function mockRect() {
      if (this.classList?.contains('message-list')) {
        return { ...zeroRect(), top: 0, bottom: 700, left: 0, right: 1000, width: 1000, height: 700 }
      }
      if (this.querySelector?.(':scope > .message-avatar')) {
        return { ...zeroRect(), top: 600, bottom: 638, left: 100, right: 138, width: 38, height: 38 }
      }
      return zeroRect()
    })

    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', {
      configurable: true,
      get() {
        return this.classList?.contains('contact-card-body') ? 400 : 0
      }
    })

    wrapper = mountInMessageList()
    await nextTick()
    await nextTick()

    const layer = document.body.querySelector('.chat-contact-card-layer')
    expect(layer).not.toBeNull()
    expect(layer.style.visibility).toBe('')
    expect(layer.style.top).toBe('190px')
    // bounds.top = Math.max(MARGIN=8, listRect.top=0) = 8; above = 600 - 8 - 8 = 584; max-height = 584 - 2 = 582px
    expect(layer.style.getPropertyValue('--contact-profile-max-height')).toBe('582px')
  })
})
