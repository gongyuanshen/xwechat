import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, reactive, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))
import { useApi } from '../composables/useApi'

const NOTICE = '原生注入发送暂不支持图片与文件，请直接在微信客户端发送'
const image = {
  id: 1,
  kind: 'image',
  account: 'wx_account',
  username: 'wx_peer',
  display_name: '甲',
  sizeBytes: 512,
  path: 'C:\\照片\\测试.png',
  name: '测试.png',
  previewDataUrl: 'data:image/png;base64,aW1hZ2U='
}

describe('图片发送按钮禁用与接口契约', () => {
  let state
  let api
  let wrapper

  beforeEach(() => {
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} }))
    state = reactive({
      selectedAccount: 'wx_account',
      selectedContact: { username: 'wx_peer', name: '甲' },
      refreshSelectedMessages: vi.fn()
    })
    api = {
      sendChatImage: vi.fn().mockRejectedValue({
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

  it('图片按钮禁用并展示原生不支持说明，直接调用选图不丢失文字草稿', async () => {
    await wrapper.get('textarea').setValue('保留文字')
    const btn = wrapper.get('.chat-input-btn-image')
    expect(btn.attributes('disabled')).toBeDefined()
    expect(btn.attributes('title')).toBe(NOTICE)

    wrapper.vm.handlePickAttachment('image')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.get('[role="alert"]').text()).toContain(NOTICE)
    expect(wrapper.get('textarea').element.value).toBe('保留文字')
    expect(api.sendChatImage).not.toHaveBeenCalled()
  })

  it('直接调用图片发送失败时展示错误并保留图片预览与文字草稿', async () => {
    await wrapper.get('textarea').setValue('草稿')
    wrapper.vm.selectedAttachments.push({ ...image })
    await flushPromises()

    await wrapper.vm.handleSendAttachment()
    await flushPromises()

    expect(wrapper.get('[role="alert"]').text()).toContain('WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED')
    expect(wrapper.find('.chat-input-image-preview').exists()).toBe(true)
    expect(wrapper.get('textarea').element.value).toBe('草稿')
    expect(state.refreshSelectedMessages).not.toHaveBeenCalled()
  })

  it('useApi 使用独立图片 endpoint，只发送图片路径与明确目标并禁用重试', async () => {
    setActivePinia(createPinia())
    vi.stubGlobal('useApiBase', () => 'http://127.0.0.1:10392/api')
    const fetch = vi.fn().mockResolvedValue({ success: false })
    vi.stubGlobal('$fetch', fetch)
    const client = useApi()
    expect(typeof client.sendChatImage).toBe('function')
    await client.sendChatImage({
      account: 'wx_account', username: 'wx_peer', display_name: '甲', image_path: image.path,
      content: '不可自动混发', previewDataUrl: image.previewDataUrl
    })
    expect(fetch).toHaveBeenCalledExactlyOnceWith('/chat/send/image', expect.objectContaining({
      method: 'POST', retry: 0, body: {
        account: 'wx_account', username: 'wx_peer', display_name: '甲', image_path: image.path
      }
    }))
  })
})
