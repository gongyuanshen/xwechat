import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive, ref } from 'vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))

const NOTICE = '原生注入发送暂不支持图片与文件，请直接在微信客户端发送'
const image = { id: 1, kind: 'image', account: 'account', username: 'peer', display_name: '甲', path: 'C:\\照片\\图.png', name: '图.png', sizeBytes: 512, previewDataUrl: 'data:image/png;base64,aW1hZ2U=' }
const file = { id: 2, kind: 'file', account: 'account', username: 'peer', display_name: '甲', path: 'C:\\资料\\报告.pdf', name: '报告.pdf', sizeBytes: 2048 }

describe('原生注入模式下附件发送禁用与错误提示', () => {
  let wrapper, state, api

  beforeEach(() => {
    vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
    state = reactive({ selectedAccount: 'account', selectedContact: { username: 'peer', name: '甲' }, refreshSelectedMessages: vi.fn() })
    api = {
      sendChatImage: vi.fn().mockRejectedValue({
        status: 422,
        code: 'WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED',
        message: '当前原生注入版本暂不支持发送图片或文件',
      }),
      sendChatFile: vi.fn().mockRejectedValue({
        status: 422,
        code: 'WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED',
        message: '当前原生注入版本暂不支持发送图片或文件',
      }),
      sendChatMessage: vi.fn().mockResolvedValue({ success: true }),
    }
    wrapper = mount(MessageInputWorkspace, { props: { state, api } })
  })

  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('图片和文件按钮均禁用并清晰标注中文提示，文字发送仍正常可用', async () => {
    const imgBtn = wrapper.get('.chat-input-btn-image')
    const fileBtn = wrapper.get('.chat-input-btn-file')
    expect(imgBtn.attributes('disabled')).toBeDefined()
    expect(imgBtn.attributes('aria-disabled')).toBe('true')
    expect(imgBtn.attributes('title')).toBe(NOTICE)
    expect(fileBtn.attributes('disabled')).toBeDefined()
    expect(fileBtn.attributes('aria-disabled')).toBe('true')
    expect(fileBtn.attributes('title')).toBe(NOTICE)
    expect(wrapper.get('[data-testid="native-attachment-notice"]').text()).toBe(NOTICE)

    await wrapper.get('textarea').setValue('纯文本发送正常')
    await wrapper.get('.chat-input-btn-send').trigger('click')
    await flushPromises()
    expect(api.sendChatMessage).toHaveBeenCalledOnce()
    expect(api.sendChatImage).not.toHaveBeenCalled()
    expect(api.sendChatFile).not.toHaveBeenCalled()
  })

  it('若保留待发送附件，列表与发送按钮标明不支持；直接调用发送会展示 422 错误且绝不静默丢弃附件', async () => {
    wrapper.vm.selectedAttachments.push({ ...image }, { ...file })
    await flushPromises()

    expect(wrapper.findAll('.chat-input-attachment-name').map(n => n.text())).toEqual(['图.png', '报告.pdf'])
    expect(wrapper.get('.chat-input-attachments').text()).toContain(NOTICE)
    expect(wrapper.get('.chat-input-btn-send-attachments').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.chat-input-btn-send-attachments').attributes('title')).toBe(NOTICE)

    await wrapper.vm.handleSendAttachment()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.get('[role="alert"]').text()).toContain('当前原生注入版本暂不支持发送图片或文件')
    expect(wrapper.findAll('.chat-input-attachment-name').map(n => n.text())).toEqual(['图.png', '报告.pdf'])
    expect(state.refreshSelectedMessages).not.toHaveBeenCalled()
  })

  it('用户可手动移除保留列表中的单个附件，不会误触发发送', async () => {
    wrapper.vm.selectedAttachments.push({ ...image }, { ...file })
    await flushPromises()
    await wrapper.findAll('.chat-input-attachment-remove')[0].trigger('click')
    expect(wrapper.findAll('.chat-input-attachment-name').map(n => n.text())).toEqual(['报告.pdf'])
    expect(api.sendChatImage).not.toHaveBeenCalled()
    expect(api.sendChatFile).not.toHaveBeenCalled()
  })
})
