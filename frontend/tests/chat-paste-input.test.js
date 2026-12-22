import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))

const NOTICE = '原生注入发送暂不支持图片与文件，请直接在微信客户端发送'

describe('聊天输入区粘贴附件（原生注入模式）', () => {
  let wrapper, state, api

  beforeEach(() => {
    vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
    state = reactive({ selectedAccount: 'account', selectedContact: { username: 'peer', name: '甲' } })
    api = { sendChatImage: vi.fn(), sendChatFile: vi.fn(), sendChatMessage: vi.fn() }
    wrapper = mount(MessageInputWorkspace, { props: { state, api } })
  })

  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  const paste = (files = [], text = '') => {
    const event = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'clipboardData', { value: { files, getData: () => text } })
    wrapper.get('textarea').element.dispatchEvent(event)
    return event
  }

  it('粘贴图片或文件时阻止插入并显示原生不支持提示，保留已有草稿且绝不触发发送', async () => {
    await wrapper.get('textarea').setValue('保留草稿')
    const screenshot = new File(['image'], 'image.png', { type: 'image/png' })
    const event = paste([screenshot], '不应插入的图片 HTML 替代文字')
    await flushPromises()

    expect(event.defaultPrevented).toBe(true)
    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.get('[role="alert"]').text()).toContain(NOTICE)
    expect(wrapper.get('textarea').element.value).toBe('保留草稿')
    for (const send of Object.values(api)) expect(send).not.toHaveBeenCalled()
  })

  it('文字、文件路径文本和空剪贴板保持浏览器默认粘贴，不弹出错误', async () => {
    for (const text of ['你好', 'C:\\资料\\报告.pdf', '']) {
      expect(paste([], text).defaultPrevented).toBe(false)
    }
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })
})
