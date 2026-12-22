import { readFileSync } from 'node:fs'
import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatInsightsPanel from '~/components/chat/ChatInsightsPanel.vue'
import MessageList from '~/components/chat/MessageList.vue'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'
import SettingsDialog from '~/components/SettingsDialog.vue'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { parseTextWithEmoji } from '~/lib/wechat-emojis'
import { useThemeStore } from '~/stores/theme'

vi.mock('~/composables/useApi', () => ({ useApi: () => ({}) }))

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8')

describe('scroll & compositor performance optimizations', () => {
  let wrapper = null

  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.stubGlobal('process', { ...process, client: true })
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    document.documentElement.removeAttribute('data-base-surface')
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    localStorage.clear()
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    document.documentElement.removeAttribute('data-base-surface')
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('parseTextWithEmoji uses plain-text fast path, preserves all emoji tokens, and handles cache & long strings', () => {
    expect(parseTextWithEmoji('')).toEqual([])
    expect(parseTextWithEmoji('普通中文消息 123 hello')).toEqual([
      { type: 'text', content: '普通中文消息 123 hello' },
    ])

    const mixed = parseTextWithEmoji('你好[微笑]再来一个/::)和[未知表情]')
    expect(mixed).toEqual([
      { type: 'text', content: '你好' },
      { type: 'emoji', content: '[微笑]', emojiSrc: '/wxemoji/Expression_1@2x.png' },
      { type: 'text', content: '再来一个' },
      { type: 'emoji', content: '/::)', emojiSrc: '/wxemoji/Expression_1@2x.png' },
      { type: 'text', content: '和[未知表情]' },
    ])
    // Cache hit returns the frozen cached parsed segments reference for short strings.
    expect(parseTextWithEmoji('你好[微笑]再来一个/::)和[未知表情]')).toBe(mixed)
    expect(Object.isFrozen(mixed)).toBe(true)
    expect(Object.isFrozen(mixed[0])).toBe(true)

    // True LRU: refreshing an old entry keeps it cached past 512 distinct insertions.
    const hotKey = '热键[微笑]lru-sentinel'
    const hotFirst = parseTextWithEmoji(hotKey)
    for (let i = 0; i < 400; i++) parseTextWithEmoji(`填充-${i}[微笑]`)
    expect(parseTextWithEmoji(hotKey)).toBe(hotFirst)
    for (let i = 400; i < 560; i++) parseTextWithEmoji(`填充-${i}[微笑]`)
    expect(parseTextWithEmoji(hotKey)).toBe(hotFirst)

    // Strings longer than the cache threshold (>500 chars) still parse accurately.
    const longPrefix = 'a'.repeat(520)
    const longParsed = parseTextWithEmoji(`${longPrefix}[旺柴]tail`)
    expect(longParsed).toHaveLength(3)
    expect(longParsed[1]).toEqual({
      type: 'emoji',
      content: '[旺柴]',
      emojiSrc: '/wxemoji/new/Yellowdog.png',
    })
  })

  it('themeStore toggles html[data-compositor="software"] from preload isSoftwareCompositing flag', () => {
    window.wechatDesktop = { isSoftwareCompositing: true }
    const store = useThemeStore()
    store.init()
    expect(store.isSoftwareCompositing).toBe(true)
    expect(document.documentElement.getAttribute('data-compositor')).toBe('software')

    window.wechatDesktop = { isSoftwareCompositing: false }
    store.applyTheme()
    expect(store.isSoftwareCompositing).toBe(false)
    expect(document.documentElement.getAttribute('data-compositor')).toBeNull()
  })

  it('useMessageWindow keeps items stable during intra-span scrolls and skips DOM rects when unwindowed', async () => {
    const onMessageScroll = vi.fn()
    const searchContext = ref({ active: false })
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver)

    let scrollTop = 0
    let state
    let exposedItems
    const mountList = (count) => {
      wrapper?.unmount()
      wrapper = mount(defineComponent({
        setup() {
          const contact = ref({ username: 'room' })
          const account = ref('acc')
          state = useChatMessages({
            api: {}, apiBase: '/api', selectedAccount: account, selectedContact: contact,
            privacyMode: ref(false), searchContext,
          })
          state.allMessages.value.room = Array.from({ length: count }, (_, i) => state.normalizeMessage({
            id: `m${i}`, content: `消息 ${i}`, createTime: 1000 + i, renderType: 'text',
          }))
          return () => h(MessageList, {
            ref: (inst) => { exposedItems = inst },
            state: { ...state, selectedAccount: account, selectedContact: contact, searchContext, onMessageScroll },
          })
        },
      }), {
        attachTo: document.body,
        global: {
          stubs: {
            ErrorNotice: true,
            MessageItem: defineComponent({
              props: ['message'],
              render() { return h('div', { 'data-msg-id': this.message.id }, this.message.content) },
            }),
          },
        },
      })
      const container = wrapper.get('.message-list').element
      const body = wrapper.get('[data-message-window-body]').element
      Object.defineProperties(container, {
        clientHeight: { configurable: true, get: () => 400 },
        clientWidth: { configurable: true, get: () => 600 },
        scrollHeight: { configurable: true, get: () => count * 72 },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (v) => { scrollTop = v },
        },
      })
      return { container, body }
    }

    // 1. Windowed (>96 messages): tiny scroll inside overscan must NOT allocate a new items array.
    const windowedDom = mountList(220)
    vi.spyOn(windowedDom.container, 'getBoundingClientRect').mockReturnValue({ top: 0, height: 400, bottom: 400 })
    vi.spyOn(windowedDom.body, 'getBoundingClientRect').mockImplementation(() => ({
      top: -scrollTop, height: 220 * 72, bottom: 220 * 72 - scrollTop,
    }))
    scrollTop = 2000
    windowedDom.container.dispatchEvent(new Event('scroll'))
    await nextTick()
    const itemsBefore = exposedItems.items
    // Scroll by 4px — still inside the same [first, last] visibility span.
    scrollTop = 2004
    windowedDom.container.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(exposedItems.items).toBe(itemsBefore)

    // Scroll far enough to shift the span -> items updates cleanly.
    scrollTop = 4500
    windowedDom.container.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(exposedItems.items).not.toBe(itemsBefore)

    // 2. Unwindowed (<=96 messages): scrolling does not call getBoundingClientRect() on body/container.
    scrollTop = 0
    const shortDom = mountList(20)
    const rectSpy = vi.spyOn(shortDom.body, 'getBoundingClientRect')
    scrollTop = 120
    shortDom.container.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(rectSpy).not.toHaveBeenCalled()
  })

  it('SessionListPanel only attaches global capture scroll listener while floating search/menu is open and disables glint in software mode', async () => {
    document.documentElement.setAttribute('data-compositor', 'software')
    const addSpy = vi.spyOn(window, 'addEventListener')
    const removeSpy = vi.spyOn(window, 'removeEventListener')
    class MockResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', MockResizeObserver)

    const contacts = Array.from({ length: 10 }, (_, i) => ({
      id: `id-${i}`, username: `u-${i}`, name: `好友 ${i}`, lastMessage: 'hi',
      lastMessageTime: '', unreadCount: 0, isGroup: false, isEnterpriseGroup: false, isTop: false,
    }))
    const state = {
      searchQuery: ref(''),
      selectedAccount: ref('acc'),
      selectedContact: ref(null),
      contacts: ref(contacts),
      filteredContacts: computed(() => contacts),
      isLoadingContacts: ref(false),
      contactsError: ref(''),
      showSearchAccountSwitcher: ref(false),
      availableAccounts: ref([]),
      privacyMode: ref(false),
      sessionListWidth: ref(300),
      sessionListResizing: ref(false),
      canOpenSessionPopout: ref(true),
      canOpenSessionDetailForContact: () => true,
      openSessionDetailForContact: vi.fn(),
      openSessionPopout: vi.fn(),
      selectContact: vi.fn(),
      onSessionListResizerPointerDown: vi.fn(),
      resetSessionListWidth: vi.fn(),
      onAvatarError: vi.fn(),
      parseTextWithEmoji: (text) => [{ type: 'text', content: text }],
    }
    wrapper = mount(SessionListPanel, {
      props: { state },
      attachTo: document.body,
      global: { stubs: { SnapshotRefreshControl: true, ErrorNotice: true } },
    })
    await nextTick()

    // No permanent global scroll listener on mount.
    expect(addSpy.mock.calls.filter(([evt]) => evt === 'scroll')).toHaveLength(0)

    // Opening context menu attaches a passive capture scroll listener, and closing removes it.
    await wrapper.get('.session-list-item').trigger('contextmenu', { clientX: 80, clientY: 80 })
    await nextTick()
    const scrollAdds = addSpy.mock.calls.filter(([evt]) => evt === 'scroll')
    expect(scrollAdds).toHaveLength(1)
    expect(scrollAdds[0][2]).toEqual({ capture: true, passive: true })

    window.dispatchEvent(new Event('scroll'))
    await nextTick()
    expect(removeSpy.mock.calls.filter(([evt]) => evt === 'scroll')).toHaveLength(1)

    // Software compositor skips pointermove glint writes (--mx / --my).
    const panelEl = wrapper.get('.session-list-panel').element
    panelEl.dispatchEvent(new Event('pointermove'))
    expect(panelEl.style.getPropertyValue('--mx')).toBe('')
  })

  it('SettingsDialog coalesces rapid scroll events into one rAF layout pass and cancels pending rAF on unmount', async () => {
    const rafQueue = []
    let nextRafId = 1
    const cancelSpy = vi.fn((id) => {
      const idx = rafQueue.findIndex((item) => item.id === id)
      if (idx >= 0) rafQueue.splice(idx, 1)
    })
    vi.stubGlobal('requestAnimationFrame', vi.fn((cb) => {
      const id = nextRafId++
      rafQueue.push({ id, cb })
      return id
    }))
    vi.stubGlobal('cancelAnimationFrame', cancelSpy)
    for (const [name, value] of Object.entries({
      computed, nextTick, onBeforeUnmount, onMounted, ref, watch,
      useApi: () => ({
        listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
        getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
        getSavedKeys: vi.fn(async () => ({ keys: {} })),
      }),
      useApiBase: () => '/api',
      $fetch: vi.fn(async () => ({})),
    })) {
      vi.stubGlobal(name, value)
    }

    wrapper = shallowMount(SettingsDialog, {
      props: { open: true, focusTarget: '' },
      global: {
        stubs: {
          ErrorNotice: true, AiSettings: true, LocalAccelerationSettings: true,
          StorageSettings: true, ApplicationBackupSettings: true,
          NotificationSettings: true, DiagnosticsPanel: true, McpClientScopes: true,
        },
      },
    })
    await flushPromises()

    const scrollHost = wrapper.get('.settings-scroll-body').element
    Object.defineProperty(scrollHost, 'scrollTop', { configurable: true, writable: true, value: 300 })
    const rectSpy = vi.spyOn(scrollHost, 'getBoundingClientRect').mockReturnValue({ top: 0 })

    // Fire 8 rapid scroll events in the same frame -> only 1 rAF scheduled, 0 synchronous layout reads.
    for (let i = 0; i < 8; i++) {
      scrollHost.scrollTop = 300 + i * 20
      scrollHost.dispatchEvent(new Event('scroll'))
    }
    expect(rafQueue).toHaveLength(1)
    expect(rectSpy).not.toHaveBeenCalled()

    // Flush the single animation frame -> layout read happens once.
    rafQueue.shift().cb(16)
    expect(rectSpy).toHaveBeenCalledTimes(1)

    // Schedule another scroll rAF and unmount -> pending rAF must be cancelled cleanly.
    scrollHost.dispatchEvent(new Event('scroll'))
    expect(rafQueue).toHaveLength(1)
    const pendingId = rafQueue[0].id
    wrapper.unmount()
    wrapper = null
    expect(cancelSpy).toHaveBeenCalledWith(pendingId)
  })

  it('chat-media-perf shares one IntersectionObserver across many v-chat-lazy-src images', async () => {
    vi.stubGlobal('defineNuxtPlugin', (fn) => fn)
    const { default: chatMediaPerfPlugin } = await import('~/plugins/chat-media-perf.client')
    const instances = []
    class FakeIO {
      constructor(callback, options) {
        this.callback = callback
        this.options = options
        this.observed = new Set()
        instances.push(this)
      }
      observe(el) { this.observed.add(el) }
      unobserve(el) { this.observed.delete(el) }
      disconnect() { this.observed.clear() }
    }
    vi.stubGlobal('IntersectionObserver', FakeIO)

    const directives = {}
    const nuxtApp = { vueApp: { directive: (name, def) => { directives[name] = def } } }
    chatMediaPerfPlugin(nuxtApp)

    const imgs = [document.createElement('img'), document.createElement('img'), document.createElement('img')]
    imgs.forEach((img, idx) => {
      directives['chat-lazy-src'].mounted(img, { value: `/api/img/${idx}` })
    })

    // Strictly ONE shared IntersectionObserver for all 3 images.
    expect(instances).toHaveLength(1)
    expect(instances[0].observed.size).toBe(3)

    // Intersecting the second image applies src and unobserves ONLY that image.
    instances[0].callback([{ target: imgs[1], isIntersecting: true }])
    expect(imgs[1].getAttribute('src')).toBe('/api/img/1')
    expect(imgs[0].getAttribute('src')).toBeNull()
    expect(instances[0].observed.has(imgs[1])).toBe(false)
    expect(instances[0].observed.size).toBe(2)

    // Unmounting image 0 cleans up observation cleanly.
    directives['chat-lazy-src'].beforeUnmount(imgs[0])
    expect(instances[0].observed.has(imgs[0])).toBe(false)
    expect(instances[0].observed.size).toBe(1)
  })

  it('keeps redundant backdrop-filter and feTurbulence out of scroll-hot surfaces while preserving keycap preview', () => {
    const tailwindCss = read('../assets/css/tailwind.css')
    const chatCss = read('../assets/css/chat.css')

    expect(tailwindCss).not.toContain('feTurbulence')
    expect(chatCss).not.toContain('feTurbulence')

    const ruleBody = (css, selector) => {
      const start = css.indexOf(`${selector} {`)
      expect(start, `missing selector ${selector}`).toBeGreaterThanOrEqual(0)
      return css.slice(start, css.indexOf('}', start))
    }

    for (const selector of ['.app-shell', '.rail-frosted-bed', '.island', '.glass-modal-backdrop', '.glass-modal-panel']) {
      expect(ruleBody(tailwindCss, selector)).not.toContain('backdrop-filter')
    }
    expect(tailwindCss).toContain("html[data-compositor='software'] .key-glass")
    expect(tailwindCss).toContain("html[data-compositor='software'] .stream-mask")
    expect(tailwindCss).toContain('.settings-keycap-preview-strip .key-glass')
    expect(ruleBody(tailwindCss, '.app-ambient-band')).not.toContain('filter:')
    expect(chatCss).toContain("html[data-compositor='software'] .conversation-pane .message-list.stream-mask")
    expect(chatCss).toContain('.message-window-row')

    // Verify Tailwind backdrop-blur / blur-3xl utilities and non-passive scroll blockers are cleaned up across pages.
    for (const rel of [
      '../components/chat/ResourceSidebar.vue',
      '../components/chat/ChatOverlays.vue',
      '../pages/sns.vue',
      '../pages/detection-result.vue',
      '../pages/import.vue',
      '../pages/decrypt-result.vue',
      '../pages/media-preview.vue',
    ]) {
      const src = read(rel)
      expect(src, `${rel} must not use backdrop-blur`).not.toMatch(/\bbackdrop-blur(?:-[\w-]+)?\b/)
      expect(src, `${rel} must not use blur-3xl`).not.toContain('blur-3xl')
    }
    expect(read('../components/chat/AssistantThread.vue')).toContain('@scroll.capture.passive="onScroll"')
    expect(read('../components/UiSelect.vue')).toContain("document.addEventListener('scroll', onScroll, { capture: true, passive: true })")
    expect(read('../components/wrapped/echo/EchoExperience.vue')).toContain("html[data-compositor='software'] .echo-readout")
  })

  it('ChatInsightsPanel skips glint pointermove in software mode and caches bounding rect in GPU mode', async () => {
    const makeState = () => ({
      range: { start: 1700000000, end: 1700604800 },
      member: ref(''),
      members: ref([]),
      membersLoading: ref(false),
      tasks: ref([]),
      activeTask: ref(null),
      labelsEnabled: ref(false),
      loading: ref(false),
      busy: ref(false),
      error: ref(''),
      running: ref(false),
      includeHidden: ref(false),
      historyConfirmation: ref(''),
      historyNotice: ref(''),
      removeHistory: vi.fn(),
      profilesLoading: ref(false),
      profilesError: ref(''),
      modelChoice: ref({ profile_id: '', model_id: '' }),
      loadProfiles: vi.fn(),
      loadHistory: vi.fn(),
      loadMembers: vi.fn(),
      selectTask: vi.fn(),
      create: vi.fn(),
      cancel: vi.fn(),
    })

    // 1. Software compositing mode: no glint writes and no getBoundingClientRect calls on pointermove.
    window.wechatDesktop = { isSoftwareCompositing: true }
    useThemeStore().init()
    wrapper = mount(ChatInsightsPanel, {
      props: { state: makeState(), contact: { username: 'friend', name: '好友' } },
      attachTo: document.body,
      global: { stubs: { InsightRadar: true, InsightEvidence: true, MessageRecognitionControl: true } },
    })
    await nextTick()
    const swPanel = wrapper.get('.chat-insights-panel').element
    const swRectSpy = vi.spyOn(swPanel, 'getBoundingClientRect')
    swPanel.dispatchEvent(new Event('pointermove'))
    expect(swRectSpy).not.toHaveBeenCalled()
    expect(swPanel.style.getPropertyValue('--mx')).toBe('')
    wrapper.unmount()

    // 2. GPU mode: bounding rect is cached on pointerenter across repeated pointermoves.
    window.wechatDesktop = { isSoftwareCompositing: false }
    useThemeStore().init()
    wrapper = mount(ChatInsightsPanel, {
      props: { state: makeState(), contact: { username: 'friend', name: '好友' } },
      attachTo: document.body,
      global: { stubs: { InsightRadar: true, InsightEvidence: true, MessageRecognitionControl: true } },
    })
    await nextTick()
    const gpuPanel = wrapper.get('.chat-insights-panel').element
    const gpuRectSpy = vi.spyOn(gpuPanel, 'getBoundingClientRect').mockReturnValue({ left: 10, top: 20, width: 400, height: 600 })
    gpuPanel.dispatchEvent(new Event('pointerenter'))
    for (let i = 0; i < 6; i++) {
      gpuPanel.dispatchEvent(new MouseEvent('pointermove', { clientX: 50 + i * 5, clientY: 80 + i * 5 }))
    }
    expect(gpuRectSpy).toHaveBeenCalledTimes(1)
  })

  it('sns.vue updateSnsVisiblePostWindow uses binary search + early exit instead of O(N) full-list rect scan', () => {
    const snsSource = read('../pages/sns.vue')
    const start = snsSource.indexOf('const updateSnsVisiblePostWindow = () => {')
    const end = snsSource.indexOf('const scheduleSnsVisibleWindowUpdate =', start)
    expect(start).toBeGreaterThan(-1)
    expect(end).toBeGreaterThan(start)
    const fnSource = snsSource.slice(start, end)

    let rectReads = 0
    const nodes = Array.from({ length: 200 }, (_, index) => ({
      getAttribute: (attr) => (attr === 'data-sns-post-index' ? String(index) : null),
      getBoundingClientRect: () => {
        rectReads += 1
        const top = index * 200 - 16000
        return { top, bottom: top + 180 }
      },
    }))
    const scrollEl = {
      getBoundingClientRect: () => ({ top: 0, bottom: 700 }),
      querySelectorAll: () => nodes,
    }
    const runner = new Function(
      'process',
      'timelineScrollEl',
      `let snsVisiblePostStart = 0, snsVisiblePostEnd = -1; ${fnSource}; updateSnsVisiblePostWindow(); return { snsVisiblePostStart, snsVisiblePostEnd };`
    )
    const result = runner({ client: true }, { value: scrollEl })
    expect(result).toEqual({ snsVisiblePostStart: 80, snsVisiblePostEnd: 83 })
    expect(rectReads).toBeLessThan(25)
  })
})
