import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))
import { useApi } from '../composables/useApi'

const NOTICE = '原生注入发送暂不支持图片与文件，请直接在微信客户端发送'
const file = {
  id: 1,
  account: 'wx_account',
  username: 'wx_peer',
  display_name: '甲',
  path: 'C:\\资料\\报告.pdf',
  name: '报告.pdf',
  sizeBytes: 2048,
  kind: 'file'
}

describe('文件发送按钮禁用与接口契约', () => {
  let state
  let api
  let wrapper

  beforeEach(() => {
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
    state = reactive({ selectedAccount: 'wx_account', selectedContact: { username: 'wx_peer', name: '甲' }, refreshSelectedMessages: vi.fn() })
    api = {
      sendChatFile: vi.fn().mockRejectedValue({
        status: 422,
        code: 'WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED',
        message: '当前原生注入版本暂不支持发送图片或文件'
      }),
      sendChatMessage: vi.fn().mockResolvedValue({ success: true })
    }
    wrapper = mount(MessageInputWorkspace, { props: { state, api } })
  })

  afterEach(() => {
    wrapper.unmount()
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('文件按钮禁用并展示原生不支持说明，直接调用选文件展示错误且保留草稿', async () => {
    await wrapper.get('textarea').setValue('正文保留')
    const btn = wrapper.get('.chat-input-btn-file')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('title')).toBe(NOTICE)

    wrapper.vm.handlePickAttachment('file')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.get('[role="alert"]').text()).toContain(NOTICE)
    expect(wrapper.get('textarea').element.value).toBe('正文保留')
    expect(api.sendChatFile).not.toHaveBeenCalled()
  })

  it('保留文件列表展示大小与不支持提示，发送失败绝不静默丢弃文件', async () => {
    wrapper.vm.selectedAttachments.push({ ...file })
    await flushPromises()
    expect(wrapper.get('.chat-input-body').text()).toContain('报告.pdf')
    expect(wrapper.get('.chat-input-attachment-size').text()).toBe('2.00 KB')
    expect(wrapper.get('.chat-input-btn-send-attachments').attributes('disabled')).toBeDefined()

    await wrapper.vm.handleSendAttachment()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.get('.chat-input-body').text()).toContain('报告.pdf')
    expect(state.refreshSelectedMessages).not.toHaveBeenCalled()
  })

  it('文件 API 只传目标和路径并显式禁用重试', async () => {
    setActivePinia(createPinia())
    vi.stubGlobal('useApiBase', () => 'http://127.0.0.1:10392/api')
    const fetch = vi.fn().mockResolvedValue({ success: false })
    vi.stubGlobal('$fetch', fetch)
    await useApi().sendChatFile({ account: 'a', username: 'u', file_path: file.path, content: '不发送正文', sizeBytes: 2048 })
    expect(fetch).toHaveBeenCalledExactlyOnceWith('/chat/send/file', expect.objectContaining({
      method: 'POST', retry: 0, body: { account: 'a', username: 'u', display_name: null, file_path: file.path }
    }))
  })
})
