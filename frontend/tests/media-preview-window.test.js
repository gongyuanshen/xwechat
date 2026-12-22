import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import ChatOverlays from '~/components/chat/ChatOverlays.vue'
import MediaPreviewPage from '~/pages/media-preview.vue'
import { useChatEditing } from '~/composables/chat/useChatEditing'
import { useChatHistoryWindows } from '~/composables/chat/useChatHistoryWindows'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { PRIVACY_MODE_KEY } from '~/lib/privacy-mode'

describe('Desktop independent media preview window (#28)', () => {
  let wrapper = null
  const previousClient = process.client

  beforeEach(() => {
    process.client = true
    localStorage.clear()
    delete window.wechatDesktop
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    delete window.wechatDesktop
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    process.client = previousClient
  })

  function mountChatOverlays({ desktopBridge = null } = {}) {
    if (desktopBridge) window.wechatDesktop = desktopBridge
    let state
    wrapper = mount(defineComponent({
      setup() {
        const props = {
          api: {},
          suspended: ref(false),
          apiBase: '/api',
          selectedAccount: ref('acc1'),
          selectedContact: ref({ username: 'friend', name: '张三' }),
          privacyMode: ref(false),
          searchContext: ref({ active: false }),
        }
        const messages = useChatMessages(props)
        state = {
          ...props,
          ...messages,
          ...useChatEditing(props),
          ...useChatHistoryWindows({ ...props, openImagePreview: messages.openImagePreview }),
          timeSidebarOpen: false,
          messageSearchOpen: false,
          exportModalOpen: false,
          chatHistoryModalVisible: false,
        }
        return () => h(ChatOverlays, { state })
      },
    }), {
      global: {
        stubs: { ChatHistoryFloatingWindows: true },
        config: { warnHandler: () => {} },
      },
    })
    return { state }
  }

  it('shows popout entry in ChatOverlays only on desktop, passes scoped payload, and closes overlay after opening', async () => {
    const gallery = [
      { id: 'message_0:Msg_1:1', url: '/api/chat/media/image?account=acc1&username=friend&md5=m1' },
      { id: 'message_0:Msg_1:2', url: '/api/chat/media/image?account=acc1&username=friend&md5=m2' },
    ]
    vi.stubGlobal('fetch', vi.fn(async () => new Response('IMG', {
      headers: { 'Content-Type': 'image/png', 'X-Image-Variant': 'original' },
    })))
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn(() => 'blob:main-preview')
      static revokeObjectURL = vi.fn()
    })

    // Web mode: popout button is hidden
    const web = mountChatOverlays({ desktopBridge: null })
    await web.state.openImagePreview(gallery[0].url, gallery)
    await flushPromises()
    expect(wrapper.get('[data-testid="lightbox-image-quality"]').text()).toBe('原图')
    expect(wrapper.get('[data-testid="lightbox-save-image"]').text()).toBe('保存原图')
    expect(wrapper.find('[data-testid="lightbox-open-media-window"]').exists()).toBe(false)

    web.state.openVideoPreview('/api/chat/media/video?account=acc1&username=friend&md5=v1', '')
    await nextTick()
    expect(wrapper.find('[data-testid="video-preview-open-media-window"]').exists()).toBe(false)
    wrapper.unmount()

    // Desktop mode: popout button is visible on both image and video previews
    const openMediaPreviewWindow = vi.fn(async () => ({ ok: true, created: true, windowId: 10 }))
    const desk = mountChatOverlays({ desktopBridge: { openMediaPreviewWindow } })
    await desk.state.openImagePreview(gallery[1].url, gallery)
    await flushPromises()

    const btn = wrapper.get('[data-testid="lightbox-open-media-window"]')
    await btn.trigger('click')
    await flushPromises()
    expect(openMediaPreviewWindow).toHaveBeenCalledTimes(1)
    const sentPayload = openMediaPreviewWindow.mock.calls[0][0]
    expect(sentPayload.account).toBe('acc1')
    expect(sentPayload.username).toBe('friend')
    expect(sentPayload.currentIndex).toBe(1)
    expect(sentPayload.items.map((item) => item.messageId)).toEqual(['message_0:Msg_1:1', 'message_0:Msg_1:2'])
    // Main-window lightbox closes so main chat is unobstructed
    expect(desk.state.previewImageUrl.value).toBeNull()

    // Video preview popout also works
    desk.state.allMessages.value.friend = [
      {
        id: 'message_0:Msg_1:9',
        renderType: 'video',
        videoUrl: '/api/chat/media/video?account=acc1&username=friend&md5=v9',
        videoThumbUrl: '/api/chat/media/video_thumb?account=acc1&username=friend&md5=v9',
      },
    ]
    desk.state.openVideoPreview(
      '/api/chat/media/video?account=acc1&username=friend&md5=v9',
      '/api/chat/media/video_thumb?account=acc1&username=friend&md5=v9'
    )
    await nextTick()
    await wrapper.get('[data-testid="video-preview-open-media-window"]').trigger('click')
    await flushPromises()
    expect(openMediaPreviewWindow).toHaveBeenCalledTimes(2)
    expect(openMediaPreviewWindow.mock.calls[1][0].items[0]).toMatchObject({
      kind: 'video',
      messageId: 'message_0:Msg_1:9',
      url: '/api/chat/media/video?account=acc1&username=friend&md5=v9',
    })
    expect(desk.state.previewVideoUrl.value).toBeNull()
  })

  it('matches main-window quality badge and save copy across 3 images, supports switch/zoom/rotate/loopback streaming/locate, and clears on lock or account switch', async () => {
    const requests = []
    const revoked = []
    let blobSeq = 0
    vi.stubGlobal('fetch', vi.fn((url, { signal }) => new Promise((resolve) => {
      requests.push({
        url: String(url),
        signal,
        respond: (blob, variant) => resolve({
          ok: true,
          status: 200,
          headers: new Headers({ 'Content-Type': blob.type || 'image/png', 'X-Image-Variant': variant }),
          async blob() { return blob },
        }),
      })
    })))
    vi.stubGlobal('URL', class extends URL {
      static createObjectURL = vi.fn(() => `blob:standalone-${++blobSeq}`)
      static revokeObjectURL = vi.fn((u) => revoked.push(u))
    })

    let clearListener = null
    let lockListener = null
    const copyImageToClipboard = vi.fn(async () => ({ ok: true }))
    const saveMediaAs = vi.fn(async () => ({ ok: true, canceled: false, path: 'D:\\img.png' }))
    const locateMediaPreviewMessage = vi.fn(async () => ({ ok: true }))

    const contextPayload = {
      account: 'acc1',
      username: 'friend',
      conversationName: '张三',
      privacyMode: false,
      currentIndex: 0,
      items: [
        { id: 'message_0:Msg_1:1', messageId: 'message_0:Msg_1:1', kind: 'image', url: '/api/chat/media/image?account=acc1&username=friend&md5=p1' },
        { id: 'message_0:Msg_1:2', messageId: 'message_0:Msg_1:2', kind: 'image', url: '/api/chat/media/image?account=acc1&username=friend&md5=p2' },
        { id: 'message_0:Msg_1:3', messageId: 'message_0:Msg_1:3', kind: 'image', url: '/api/chat/media/image?account=acc1&username=friend&md5=p3' },
      ],
    }

    window.wechatDesktop = {
      isMediaPreviewWindow: true,
      getMediaPreviewContext: vi.fn(async () => contextPayload),
      locateMediaPreviewMessage,
      copyImageToClipboard,
      saveMediaAs,
      onMediaPreviewContext: vi.fn(() => () => {}),
      onMediaPreviewClear: vi.fn((cb) => { clearListener = cb; return () => {} }),
      onAppLockChanged: vi.fn((cb) => { lockListener = cb; return () => {} }),
      onBackendChanging: vi.fn(() => () => {}),
    }

    wrapper = mount(MediaPreviewPage)
    await flushPromises()
    expect(requests.length).toBe(1)

    // 1. Large (>8 MB) original image -> streams via loopback apiUrl + expectedImageVariant (0 bytes over IPC!)
    const largeArrayBufferSpy = vi.fn(async () => { throw new Error('must not clone large blob bytes') })
    const largeBlob = { size: 12 * 1024 * 1024, type: 'image/png', arrayBuffer: largeArrayBufferSpy }
    requests[0].respond(largeBlob, 'original')
    await flushPromises()

    expect(wrapper.get('[data-testid="media-preview-counter"]').text()).toBe('1 / 3')
    expect(wrapper.get('[data-testid="media-preview-quality-badge"]').text()).toBe('原图')
    expect(wrapper.get('[data-testid="media-preview-save"]').text()).toBe('保存原图')

    // Copy & Save use loopback /api/ channel with expectedImageVariant & imageScope
    await wrapper.get('[data-testid="media-preview-copy-image"]').trigger('click')
    await flushPromises()
    expect(largeArrayBufferSpy).not.toHaveBeenCalled()
    expect(copyImageToClipboard).toHaveBeenLastCalledWith({
      sourceUrl: '/api/chat/media/image?account=acc1&username=friend&md5=p1&anchor=message_0%3AMsg_1%3A1',
      expectedImageVariant: 'original',
      imageScope: { account: 'acc1', username: 'friend' },
    })

    await wrapper.get('[data-testid="media-preview-save"]').trigger('click')
    await flushPromises()
    expect(saveMediaAs).toHaveBeenLastCalledWith({
      sourceUrl: '/api/chat/media/image?account=acc1&username=friend&md5=p1&anchor=message_0%3AMsg_1%3A1',
      expectedImageVariant: 'original',
      kind: 'image',
      defaultFileName: 'wechat_image.png',
      imageScope: { account: 'acc1', username: 'friend' },
    })

    // Zoom & rotate
    await wrapper.get('[data-testid="media-preview-zoom-in"]').trigger('click')
    await wrapper.get('[data-testid="media-preview-rotate-right"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="media-preview-image"]').attributes('style')).toContain('rotate(90deg)')
    expect(wrapper.get('[data-testid="media-preview-zoom-reset"]').text()).toBe('112%')

    // Locate original message sends exact account, username, messageId
    await wrapper.get('[data-testid="media-preview-locate-message"]').trigger('click')
    await flushPromises()
    expect(locateMediaPreviewMessage).toHaveBeenCalledWith({
      account: 'acc1',
      username: 'friend',
      messageId: 'message_0:Msg_1:1',
    })

    // 2. Switch to image 2 (thumbnail) then immediately to image 3 (unknown) -> image 2 aborted and late response discarded!
    await wrapper.get('[data-testid="media-preview-next"]').trigger('click')
    await nextTick()
    expect(revoked).toContain('blob:standalone-1')
    expect(requests.length).toBe(2)

    await wrapper.get('[data-testid="media-preview-next"]').trigger('click')
    await nextTick()
    expect(requests[1].signal.aborted).toBe(true)
    expect(requests.length).toBe(3)

    // Respond to image 3 first, then late image 2 -> image 3 stays displayed!
    requests[2].respond(new Blob(['IMG-3'], { type: 'image/jpeg' }), 'unknown')
    await flushPromises()
    requests[1].respond(new Blob(['LATE-2'], { type: 'image/png' }), 'thumbnail')
    await flushPromises()

    expect(wrapper.get('[data-testid="media-preview-counter"]').text()).toBe('3 / 3')
    expect(wrapper.get('[data-testid="media-preview-quality-badge"]').text()).toBe('画质未知')
    expect(wrapper.get('[data-testid="media-preview-save"]').text()).toBe('保存图片（画质未知）')

    // 3. Account switch / clear event immediately clears content and revokes blob
    clearListener({ reason: 'account-changed' })
    await nextTick()
    expect(wrapper.get('[data-testid="media-preview-cleared"]').text()).toContain('账号已切换')
    expect(wrapper.find('[data-testid="media-preview-image"]').exists()).toBe(false)

    // 4. Lock event clears as well
    lockListener(true)
    await nextTick()
    expect(wrapper.get('[data-testid="media-preview-cleared"]').text()).toContain('应用已锁定')
  })

  it('rejects external URLs and cross-session URLs and clears immediately on privacy mode change', async () => {
    window.wechatDesktop = {
      isMediaPreviewWindow: true,
      getMediaPreviewContext: vi.fn(async () => ({
        account: 'acc1',
        username: 'friend',
        privacyMode: false,
        currentIndex: 0,
        items: [{ id: 'x1', kind: 'image', url: 'https://evil.invalid/track.png' }],
      })),
      onMediaPreviewContext: vi.fn(() => () => {}),
      onMediaPreviewClear: vi.fn(() => () => {}),
      onAppLockChanged: vi.fn(() => () => {}),
      onBackendChanging: vi.fn(() => () => {}),
    }
    wrapper = mount(MediaPreviewPage)
    await flushPromises()
    expect(wrapper.get('[data-testid="media-preview-error"]').text()).toContain('非本机或跨会话')
    wrapper.unmount()

    // Video preview + privacy mode storage change clears immediately
    window.wechatDesktop.getMediaPreviewContext = vi.fn(async () => ({
      account: 'acc1',
      username: 'friend',
      privacyMode: false,
      currentIndex: 0,
      items: [{
        id: 'message_0:Msg_1:50',
        messageId: 'message_0:Msg_1:50',
        kind: 'video',
        url: '/api/chat/media/video?account=acc1&username=friend&md5=vvv',
      }],
    }))
    wrapper = mount(MediaPreviewPage)
    await flushPromises()
    expect(wrapper.get('[data-testid="media-preview-video"]').attributes('src')).toBe(
      '/api/chat/media/video?account=acc1&username=friend&md5=vvv'
    )
    expect(wrapper.get('[data-testid="media-preview-quality-badge"]').text()).toBe('视频')
    expect(wrapper.get('[data-testid="media-preview-save"]').text()).toBe('保存视频')

    localStorage.setItem(PRIVACY_MODE_KEY, '1')
    window.dispatchEvent(new StorageEvent('storage', { key: PRIVACY_MODE_KEY, newValue: '1' }))
    await nextTick()
    expect(wrapper.get('[data-testid="media-preview-cleared"]').text()).toContain('隐私模式已开启')
    expect(wrapper.find('[data-testid="media-preview-video"]').exists()).toBe(false)
  })

  it('app.vue isolates isMediaPreviewWindow shell and routes main-window locate events to /chat', async () => {
    const { createPinia, setActivePinia, storeToRefs } = await import('pinia')
    const { computed, onBeforeUnmount, onMounted, watch } = await import('vue')
    const { useSettingsDialog } = await import('~/composables/useSettingsDialog')
    const { useErrorReference } = await import('~/composables/useErrorReference')
    const { default: App } = await import('~/app.vue')

    setActivePinia(createPinia())
    const states = new Map()
    const useStateStub = (key, init) => {
      if (!states.has(key)) states.set(key, ref(typeof init === 'function' ? init() : null))
      return states.get(key)
    }
    const currentRoute = ref({ path: '/library', query: {} })
    const push = vi.fn(async (nextPath) => { currentRoute.value = { path: nextPath, query: {} } })
    let guardFn = null
    const router = {
      currentRoute,
      push,
      beforeEach: vi.fn((fn) => { guardFn = fn; return () => { guardFn = null } }),
    }
    const originalUa = navigator.userAgent
    Object.defineProperty(window.navigator, 'userAgent', {
      value: 'Mozilla/5.0 Electron/35.0.0 Chrome/134.0.0.0',
      configurable: true,
    })
    for (const [k, v] of Object.entries({
      computed,
      onBeforeUnmount,
      onMounted,
      ref,
      watch,
      storeToRefs,
      useRoute: () => currentRoute.value,
      useRouter: () => router,
      useState: useStateStub,
      useApiBase: () => '/api',
      useSettingsDialog,
      useErrorReference,
      navigateTo: vi.fn(async () => true),
      useApi: () => ({ listChatAccounts: vi.fn(async () => ({ accounts: [] })) }),
    })) {
      vi.stubGlobal(k, v)
    }

    try {
      // 1. Main window receives media-preview:locate-message -> stores target & navigates to /chat
      let locateCb = null
      window.wechatDesktop = {
        __brand: 'xwechat',
        onOpenSettings: vi.fn(() => () => {}),
        onMediaPreviewLocateMessage: vi.fn((cb) => { locateCb = cb; return () => {} }),
        takeMediaPreviewLocateMessage: vi.fn(async () => null),
      }
      wrapper = mount(App, {
        global: {
          stubs: {
            SidebarRail: true,
            DesktopTitleBar: true,
            SearchReturnBar: true,
            NuxtPage: true,
            SettingsDialog: true,
            ErrorReferenceDialog: true,
            GuideDialog: true,
          },
        },
      })
      await flushPromises()
      expect(typeof locateCb).toBe('function')
      locateCb({ account: 'acc1', username: 'friend', messageId: 'message_0:Msg_1:42' })
      await flushPromises()
      expect(states.get('media-preview-locate-target').value).toMatchObject({
        account: 'acc1',
        username: 'friend',
        messageId: 'message_0:Msg_1:42',
      })
      expect(push).toHaveBeenCalledWith('/chat')
      wrapper.unmount()

      // 2. Media preview window hides sidebar, blocks non-/media-preview route, and skips account hydration
      currentRoute.value = { path: '/media-preview', query: { popout: '1' } }
      window.wechatDesktop = {
        __brand: 'xwechat',
        isMediaPreviewWindow: true,
      }
      wrapper = mount(App, {
        global: {
          stubs: {
            SidebarRail: { template: '<aside data-testid="sidebar" />' },
            DesktopTitleBar: true,
            SearchReturnBar: { template: '<div data-testid="search-return" />' },
            NuxtPage: { template: '<div data-testid="nuxt-page" />' },
            SettingsDialog: true,
            ErrorReferenceDialog: true,
            GuideDialog: true,
          },
        },
      })
      await flushPromises()
      expect(wrapper.find('[data-testid="sidebar"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="search-return"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="nuxt-page"]').exists()).toBe(true)
      expect(guardFn?.({ path: '/media-preview' })).toBe(true)
      expect(guardFn?.({ path: '/chat' })).toBe(false)
    } finally {
      Object.defineProperty(window.navigator, 'userAgent', {
        value: originalUa,
        configurable: true,
      })
    }
  })
})
