import { readFileSync } from 'node:fs'
import { webcrypto } from 'node:crypto'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { transform as transformLightningCss } from 'lightningcss'
import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as THREE from 'three'
import AiSidebar from '~/components/chat/AiSidebar.vue'
import ContentSearchResults from '~/components/search/ContentSearchResults.vue'
import LocalSearchSettings from '~/components/LocalSearchSettings.vue'
import MessageContent from '~/components/chat/MessageContent.vue'
import MessageList from '~/components/chat/MessageList.vue'
import SettingsDialog from '~/components/SettingsDialog.vue'
import MattersPage from '~/pages/matters.vue'
import { useChatMessages } from '~/composables/chat/useChatMessages'
import { useMessageRecognition } from '~/composables/chat/useMessageRecognition'
import { KEY_LIQUIDITY_STORAGE_KEY } from '~/lib/ui-appearance'
import { createEchoWorld } from '~/lib/wrapped-echo-world'
import { useThemeStore } from '~/stores/theme'

const echoSpy = vi.hoisted(() => ({
  pixelRatios: [],
  passes: [],
  reflectors: 0,
}))

vi.mock('three', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    WebGLRenderer: class {
      constructor() {
        this.debug = {}
        this.info = { autoReset: false, reset() {}, render: { calls: 1, triangles: 1 } }
      }
      setPixelRatio(ratio) { echoSpy.pixelRatios.push(ratio) }
      setSize() {}
      dispose() {}
      getContext() { return { finish() {} } }
    },
  }
})
vi.mock('three/addons/postprocessing/EffectComposer.js', () => ({
  EffectComposer: class {
    addPass(pass) { echoSpy.passes.push(pass) }
    setSize() {}
    dispose() {}
    render() {}
  },
}))
vi.mock('three/addons/postprocessing/UnrealBloomPass.js', () => ({
  UnrealBloomPass: class {
    constructor() { this.__isBloom = true }
    dispose() {}
  },
}))
vi.mock('three/addons/postprocessing/OutputPass.js', () => ({
  OutputPass: class { dispose() {} },
}))
vi.mock('three/addons/objects/Reflector.js', () => ({
  Reflector: class extends THREE.Object3D {
    constructor() { super(); echoSpy.reflectors += 1 }
    dispose() {}
  },
}))

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8')

describe('Round 2 performance & UI regressions', () => {
  let wrapper = null
  let world = null

  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.stubGlobal('process', { ...process, client: true })
    vi.stubGlobal('crypto', webcrypto)
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('watch', watch)
    vi.stubGlobal('nextTick', nextTick)
    vi.stubGlobal('onMounted', onMounted)
    vi.stubGlobal('onBeforeUnmount', onBeforeUnmount)
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    document.documentElement.removeAttribute('data-base-surface')
    echoSpy.pixelRatios = []
    echoSpy.passes = []
    echoSpy.reflectors = 0
  })

  afterEach(() => {
    world?.dispose()
    world = null
    wrapper?.unmount()
    wrapper = null
    localStorage.clear()
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    document.documentElement.removeAttribute('data-base-surface')
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('useMessageRecognition does zero SHA-256 hashing, zero /state POSTs, and zero timers during scroll pagination when disabled', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const digestSpy = vi.spyOn(webcrypto.subtle, 'digest')
    const account = ref('acc')
    const contact = ref({ username: 'friend' })
    const messages = ref([])
    const modelChoice = ref({ profile_id: 'p', model_id: 'm' })
    const request = vi.fn(async (path, options) => {
      if (path.endsWith('/state')) return { scope_id: 'friend', enabled: false, items: [], batch: null, mood: null }
      if (path.endsWith('/settings')) return { scope_id: 'friend', enabled: options.body.enabled, items: [], batch: null, mood: null }
      if (path === '/permissions') return { targets: [{ profile_id: 'p', recipient: 'synthetic', granted: true }] }
      return { id: 'b1', scope_id: 'friend', status: 'running', progress: { total: 1, analyzed: 0 }, items: [], mood: null, error: null }
    })

    let state
    wrapper = mount(defineComponent({
      setup() {
        state = useMessageRecognition({
          account, contact, messages, modelChoice,
          api: { request, events: () => () => {} },
        })
        return () => null
      },
    }))
    await flushPromises()
    await nextTick()
    expect(state.ready.value).toBe(true)
    expect(state.enabled.value).toBe(false)
    expect(vi.getTimerCount()).toBe(0)

    const initialStateCalls = request.mock.calls.filter(([p]) => p.endsWith('/state')).length
    expect(initialStateCalls).toBe(1)
    digestSpy.mockClear()

    // Simulate 3 upward pagination pages (150 incoming text messages) while disabled.
    for (let page = 1; page <= 3; page += 1) {
      const batch = Array.from({ length: 50 }, (_, i) => ({
        id: `db:t:${page * 100 + i}`,
        serverIdStr: String(page * 100 + i),
        createTime: page * 100 + i,
        content: `历史消息 ${page}-${i}`,
        renderType: 'text',
        isSent: false,
      }))
      messages.value = [...batch, ...messages.value]
      await flushPromises()
      await nextTick()
    }

    expect(digestSpy).not.toHaveBeenCalled()
    expect(request.mock.calls.filter(([p]) => p.endsWith('/state'))).toHaveLength(initialStateCalls)
    expect(state.pending.value).toBe(150)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('useMessageWindow caches origin across scrolls, rAF-coalesces onMessageScroll, and skips unchanged ResizeObserver Map clones', async () => {
    const rafQueue = []
    let nextRafId = 1
    vi.stubGlobal('requestAnimationFrame', vi.fn((cb) => {
      const id = nextRafId++
      rafQueue.push({ id, cb })
      return id
    }))
    vi.stubGlobal('cancelAnimationFrame', vi.fn((id) => {
      const idx = rafQueue.findIndex(item => item.id === id)
      if (idx >= 0) rafQueue.splice(idx, 1)
    }))

    let roCallback = null
    class MockRO {
      constructor(cb) { roCallback = cb }
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', MockRO)

    const onMessageScroll = vi.fn()
    const searchContext = ref({ active: false })
    let scrollTop = 0
    let state
    wrapper = mount(defineComponent({
      setup() {
        const contact = ref({ username: 'room' })
        const account = ref('acc')
        state = useChatMessages({
          api: {}, apiBase: '/api', selectedAccount: account, selectedContact: contact,
          privacyMode: ref(false), searchContext,
        })
        state.allMessages.value.room = Array.from({ length: 160 }, (_, i) => state.normalizeMessage({
          id: `m${i}`, content: `消息 ${i}`, createTime: 1000 + i, renderType: 'text',
        }))
        return () => h(MessageList, {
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
      scrollHeight: { configurable: true, get: () => 160 * 72 },
      scrollTop: { configurable: true, get: () => scrollTop, set: (v) => { scrollTop = v } },
    })
    const bodyRectSpy = vi.spyOn(body, 'getBoundingClientRect').mockImplementation(() => ({
      top: -scrollTop, height: 160 * 72, bottom: 160 * 72 - scrollTop,
    }))
    vi.spyOn(container, 'getBoundingClientRect').mockReturnValue({ top: 0, height: 400, bottom: 400 })

    // 6 rapid scroll events in the same frame: origin read once, onMessageScroll coalesced into 1 rAF.
    for (let i = 1; i <= 6; i += 1) {
      scrollTop = i * 20
      container.dispatchEvent(new Event('scroll'))
    }
    expect(bodyRectSpy).toHaveBeenCalledTimes(1)
    expect(onMessageScroll).toHaveBeenCalledTimes(0)
    expect(rafQueue).toHaveLength(1)
    rafQueue.shift().cb(16)
    expect(onMessageScroll).toHaveBeenCalledTimes(1)
    expect(onMessageScroll.mock.calls[0][0]?.currentTarget).toBe(container)

    // Toggling hasMoreMessages above windowBody invalidates cachedOrigin so next scroll re-measures.
    state.messagesMeta.value.room = { ...(state.messagesMeta.value.room || {}), hasMore: true }
    await nextTick()
    scrollTop = 160
    container.dispatchEvent(new Event('scroll'))
    expect(bodyRectSpy).toHaveBeenCalledTimes(2)
    if (rafQueue.length) rafQueue.shift().cb(32)

    // ResizeObserver firing with unchanged row height should not clone heights Map or recompute items.
    const rowEl = wrapper.get('[data-message-window-key]').element
    Object.defineProperty(rowEl, 'offsetHeight', { configurable: true, get: () => 72 })
    roCallback([{ target: rowEl }])
    await nextTick()
    const OriginalMap = globalThis.Map
    let mapClones = 0
    class CountingMap extends OriginalMap {
      constructor(...args) {
        if (args.length && args[0] instanceof OriginalMap) mapClones += 1
        super(...args)
      }
    }
    globalThis.Map = CountingMap
    try {
      roCallback([{ target: rowEl }])
      expect(mapClones).toBe(0)
    } finally {
      globalThis.Map = OriginalMap
    }
  })

  it('SettingsDialog rAF-throttles liquidity slider input without synchronous localStorage writes and debounces heavy sections during scroll', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const rafQueue = []
    let nextRafId = 1
    vi.stubGlobal('requestAnimationFrame', vi.fn((cb) => {
      const id = nextRafId++
      rafQueue.push({ id, cb })
      return id
    }))
    vi.stubGlobal('cancelAnimationFrame', vi.fn((id) => {
      const idx = rafQueue.findIndex(item => item.id === id)
      if (idx >= 0) rafQueue.splice(idx, 1)
    }))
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

    const themeStore = useThemeStore()
    themeStore.init()
    const setItemSpy = vi.spyOn(Storage.prototype, 'setItem')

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
    setItemSpy.mockClear()

    const slider = wrapper.get('[data-testid="key-liquidity-slider"]')
    for (const val of ['30', '40', '50', '60']) {
      slider.element.value = val
      await slider.trigger('input')
    }
    // Badge updates immediately, 1 rAF scheduled, 0 synchronous localStorage writes.
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('60%')
    expect(rafQueue).toHaveLength(1)
    expect(setItemSpy).not.toHaveBeenCalled()

    // Flush single rAF -> preview tokens updated, still 0 localStorage writes.
    rafQueue.shift().cb(16)
    expect(themeStore.keyLiquidity).toBe(60)
    expect(setItemSpy).not.toHaveBeenCalled()

    // Release slider (@change) -> persists once immediately.
    await slider.trigger('change')
    expect(setItemSpy).toHaveBeenCalledWith(KEY_LIQUIDITY_STORAGE_KEY, '60')
    expect(setItemSpy).toHaveBeenCalledTimes(1)

    // Clicking storage nav activates StorageSettings immediately.
    const navButtons = wrapper.findAll('aside button')
    const storageBtn = navButtons.find(b => b.text().includes('磁盘占用'))
    await storageBtn.trigger('click')
    await nextTick()
    expect(wrapper.findComponent({ name: 'StorageSettings' }).props('active')).toBe(true)

    // Closing and reopening SettingsDialog at top must not fire a ghost StorageSettings activation.
    await wrapper.setProps({ open: false })
    await nextTick()
    await wrapper.setProps({ open: true, focusTarget: '' })
    await nextTick()
    expect(wrapper.findComponent({ name: 'StorageSettings' }).props('active')).toBe(false)
  })

  it('LocalSearchSettings does not run 1.5s polling while idle, stops on cancelled jobs, and cleans up on unmount race', async () => {
    vi.useFakeTimers()
    const request = vi.fn(async (path) => {
      if (path.includes('/status')) {
        return {
          config: { enabled: false },
          models: [{ id: 'm1', name: 'M1', job: { status: 'cancelled' } }],
          device: {},
          jobs: [],
        }
      }
      return []
    })
    const stopEvents = vi.fn()
    const localSearchEvents = vi.fn(() => stopEvents)
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: [] })))
    vi.stubGlobal('useAiApi', () => ({ request, localSearchEvents }))
    vi.stubGlobal('useRoute', () => ({ params: {} }))

    wrapper = mount(LocalSearchSettings, { global: { stubs: { teleport: true } } })
    await flushPromises()
    const afterMount = request.mock.calls.filter(([p]) => p.includes('/status')).length
    await vi.advanceTimersByTimeAsync(9000)
    await flushPromises()
    expect(request.mock.calls.filter(([p]) => p.includes('/status'))).toHaveLength(afterMount)
    expect(vi.getTimerCount()).toBe(0)
    wrapper.unmount()

    // Unmounting while initial refresh(true) is still pending must not leak SSE or polling interval.
    let resolveStatus
    const pendingRequest = vi.fn((path) => {
      if (path.includes('/status')) return new Promise(resolve => { resolveStatus = resolve })
      return Promise.resolve([])
    })
    localSearchEvents.mockClear()
    vi.stubGlobal('useAiApi', () => ({ request: pendingRequest, localSearchEvents }))
    wrapper = mount(LocalSearchSettings, { global: { stubs: { teleport: true } } })
    wrapper.unmount()
    wrapper = null
    resolveStatus({ config: { enabled: true }, models: [], device: {}, jobs: [{ id: 'j1', status: 'running' }] })
    await flushPromises()
    expect(localSearchEvents).not.toHaveBeenCalled()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('matters.vue stops 2s polling for past-due matters whose on-time reminder already fired without advance reminder', async () => {
    vi.useFakeTimers()
    const pastDue = Math.floor(Date.now() / 1000) - 3600
    vi.stubGlobal('useHead', vi.fn())
    vi.stubGlobal('useState', (_k, init) => ref(init ? init() : null))
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: ['acc'], chatAccounts: ['acc'] })))
    vi.stubGlobal('useMattersApi', () => ({
      list: vi.fn(async () => [{
        id: 'm1',
        title: '已提醒过的事项',
        status: 'todo',
        due_at: pastDue,
        reminder_enabled: true,
        reminder_revision: 1,
        notified_revision: 1,
        advance_notified_revision: 0,
        revision: 1,
        source: { sender: 'u1', text: 'test', create_time: pastDue - 600 },
        history: [],
      }]),
      get: vi.fn(),
      update: vi.fn(),
    }))
    vi.stubGlobal('useDesktopSuspended', () => ref(false))
    vi.stubGlobal('useSearchVisit', () => ({ open: vi.fn() }))

    wrapper = shallowMount(MattersPage, {
      global: { stubs: { MatterCalendar: true, MatterSaveDialog: true } },
    })
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('AiSidebar does not keep an idle 1s interval when no task is running', async () => {
    vi.useFakeTimers()
    const routing = { version: 1, bindings: {}, errors: {}, features: {}, effective: {} }
    const request = vi.fn(async (path) => {
      if (path === '/settings') return { routing, profiles: [], presets: [] }
      return []
    })
    vi.stubGlobal('useAiApi', () => ({ request, events: () => () => {} }))
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
    wrapper = mount(AiSidebar, { props: { account: 'acc', contact: { username: 'friend' }, contacts: [] } })
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('MessageContent memoizes chatHistoryPreviewLines (single call per render) and adds lazy/async on inline emoji img', () => {
    const getChatHistoryPreviewLines = vi.fn(() => ['张三：你好', '李四：收到'])
    const directives = { 'chat-lazy-src': {}, 'chat-media-perf': {} }
    wrapper = mount(MessageContent, {
      props: {
        message: { id: 'h1', renderType: 'chatHistory', title: '聊天记录', isSent: false },
        state: { getChatHistoryPreviewLines, openChatHistoryModal: vi.fn() },
      },
      global: { stubs: { ErrorNotice: true }, directives },
    })
    expect(getChatHistoryPreviewLines).toHaveBeenCalledTimes(1)
    wrapper.unmount()

    wrapper = mount(MessageContent, {
      props: {
        message: { id: 't1', renderType: 'text', content: '[微笑]', isSent: false },
        state: {
          parseTextWithEmoji: () => [{ type: 'emoji', content: '[微笑]', emojiSrc: '/wxemoji/Expression_1@2x.png' }],
        },
      },
      global: { stubs: { ErrorNotice: true }, directives },
    })
    const img = wrapper.get('img')
    expect(img.attributes('loading')).toBe('lazy')
    expect(img.attributes('decoding')).toBe('async')
  })

  it('ContentSearchResults caches row metadata without repeated JSON.stringify/snippet per render', async () => {
    const stringifySpy = vi.spyOn(JSON, 'stringify')
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('useRoute', () => ({ path: '/search', query: {} }))
    vi.stubGlobal('useState', (_k, init) => ref(init ? init() : null))
    vi.stubGlobal('$fetch', vi.fn(async (_url, opts) => {
      const source = opts?.query?.source || 'chat'
      return {
        account: 'acc', source, status: 'ready', snapshotGeneration: 'g1', elapsed_ms: 1, has_more: false,
        coverage: { available: 1, searched: 1, message: 'ok', counts: {} },
        items: source === 'chat' ? [{ source: 'chat', username: 'u1', id: 'm1', title: '张三', snippet: '张三\n命中正文', matched_fields: ['content'] }] : [],
      }
    }))
    wrapper = mount(ContentSearchResults, { props: { account: 'acc', q: '正文' } })
    stringifySpy.mockClear()
    await wrapper.vm.search()
    await flushPromises()
    // Exactly 1 JSON.stringify for the 1 result row instead of 3x per render.
    const rowStringifies = stringifySpy.mock.calls.filter(([arg]) => Array.isArray(arg) && arg[0] === 'chat')
    expect(rowStringifies).toHaveLength(1)
    expect(wrapper.get('.search-snippet').text()).toBe('命中正文')
  })

  it('wrapped-echo-world skips UnrealBloomPass & Reflector and caps pixelRatio at 1 under software compositing', () => {
    document.documentElement.setAttribute('data-compositor', 'software')
    Object.defineProperty(window, 'devicePixelRatio', { configurable: true, value: 2 })
    Object.defineProperty(document, 'fonts', { configurable: true, get: () => ({ ready: Promise.resolve() }) })
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
    vi.spyOn(window, 'matchMedia').mockReturnValue({ matches: false, addEventListener() {}, removeEventListener() {} })
    vi.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 800, height: 600, left: 0, top: 0, right: 800, bottom: 600 })
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(new Proxy({ fillText: vi.fn(), measureText: () => ({ width: 40 }) }, { get: (t, k) => (k in t ? t[k] : () => {}) }))

    world = createEchoWorld(document.createElement('canvas'), {
      year: 2024,
      data: { months: [], hours: [], contacts: [], phrases: [], emojis: [] },
      motion: false,
    })
    world.setScene(0)

    expect(echoSpy.pixelRatios).toEqual([1])
    expect(echoSpy.passes.some(pass => pass.__isBloom)).toBe(false)
    expect(echoSpy.reflectors).toBe(0)
  })

  it('verifies CSS & static performance invariants across stylesheets and long-list components', () => {
    const tailwindCss = read('../assets/css/tailwind.css')
    const chatCss = read('../assets/css/chat.css')
    const exportCss = read('../assets/css/export-panels.css')
    const recordCss = read('../assets/css/record-pages.css')
    const sessionPanel = read('../components/chat/SessionListPanel.vue')
    const inputWorkspace = read('../components/chat/MessageInputWorkspace.vue')
    const settingsDialog = read('../components/SettingsDialog.vue')
    const sidebarRail = read('../components/SidebarRail.vue')
    const imageGroup = read('../components/chat/ImageGroupStack.vue')
    const sns = read('../pages/sns.vue')

    // Software keycap tokens + solid-mode preservation + disabled preview backdrop-filter + zero-blur privacy redaction + no .wrapped-noise
    expect(tailwindCss).toContain("html[data-compositor='software']:not([data-base-surface='solid'])")
    expect(tailwindCss).toContain("html[data-compositor='software'] .key-glass:not(.key-glass-accent)")
    expect(tailwindCss).toContain('background-image: var(--key-fill);')
    expect(tailwindCss).toContain("html:not([data-compositor='software']) .settings-scroll-body .settings-keycap-preview-strip .key-glass")
    expect(tailwindCss).toContain("html[data-compositor='software'] .privacy-blur:not(:hover)")
    expect(tailwindCss).toContain("html[data-compositor='software'] :is(img, video, canvas, svg).privacy-blur:not(:hover)")
    expect(tailwindCss).toContain("html[data-compositor='software'] .wrapped-privacy :is(.wrapped-privacy-name, .wrapped-privacy-message, .wrapped-privacy-keyword) *")
    expect(tailwindCss).not.toContain('.wrapped-noise')

    // Chat bubble software shadows & software privacy override
    expect(chatCss).toContain("html[data-compositor='software'] .msg-bubble.bubble-tail-l")
    expect(chatCss).toContain("html[data-compositor='software'] .privacy-blur:not(:hover)")
    expect(chatCss).toContain("html[data-compositor='software'] :is(img, video, canvas, svg).privacy-blur:not(:hover)")

    // Area 2 UI defects fixed
    expect(sessionPanel).toContain("html[data-compositor='software'] .session-list-item--selected")
    expect(settingsDialog).not.toContain('bg-[#f3f3f3]')
    expect(inputWorkspace).toContain('overflow-x: hidden;')
    expect(inputWorkspace).not.toContain('flex-wrap: nowrap;')

    // Area 5 permanent will-change: transform removed
    expect(exportCss).not.toContain('will-change: transform')
    expect(sidebarRail).not.toContain('will-change: transform')
    expect(imageGroup).not.toContain('will-change: transform')

    // Area 5 sns.vue & long-list content-visibility
    expect(sns).not.toContain('drop-shadow-md')
    expect(sns).toContain('content-visibility: auto')
    expect(recordCss).toContain('content-visibility: auto')
    for (const rel of [
      '../components/BizMessages.vue',
      '../pages/contacts.vue',
      '../components/chat/GroupMembersSidebar.vue',
      '../pages/favorites.vue',
      '../pages/revokes.vue',
      '../pages/forward-viewer.vue',
      '../components/chat/ChatOverlays.vue',
      '../pages/calls.vue',
      '../components/TimeMachineMessage.vue',
      '../pages/library.vue',
      '../components/search/AttachmentBrowser.vue',
      '../components/search/ContentSearchResults.vue',
    ]) {
      expect(read(rel), `${rel} should set content-visibility: auto`).toMatch(/content-visibility:\s*auto/)
    }
  })

  it('uses fully opaque satin gradients (zero alpha bleed-through) for floating chat overlays in software compositing mode', () => {
    const chatCss = read('../assets/css/chat.css')
    const extractBlock = (anchor) => {
      const start = chatCss.indexOf(anchor)
      expect(start, `missing selector block starting with: ${anchor}`).toBeGreaterThanOrEqual(0)
      const openBrace = chatCss.indexOf('{', start)
      const closeBrace = chatCss.indexOf('}', openBrace)
      expect(openBrace).toBeGreaterThan(start)
      expect(closeBrace).toBeGreaterThan(openBrace)
      return {
        selectors: chatCss.slice(start, openBrace),
        body: chatCss.slice(openBrace + 1, closeBrace),
      }
    }

    const lightBlock = extractBlock("html[data-compositor='software'] .conversation-pane .chat-top-stack > .chat-header,")
    const darkBlock = extractBlock("html[data-compositor='software'][data-theme='dark'] .conversation-pane .chat-top-stack > .chat-header,")

    for (const [label, block] of [['light', lightBlock], ['dark', darkBlock]]) {
      expect(block.selectors, `${label} rule must cover top banners`).toContain(':is(.group-pins, .chat-sender-filter-banner, .chat-type-filter-banner)')
      expect(block.selectors, `${label} rule must cover input capsule backdrop`).toContain('.floating-input-capsule > .input-glass-backdrop')
      expect(block.selectors, `${label} rule must cover jump-to-bottom button`).toContain('.conversation-pane .jump-to-bottom-btn')

      expect(block.body, `${label} rule must declare an opaque linear-gradient`).toMatch(/background:\s*linear-gradient\([^;]*#[0-9a-f]{6}\b[^;]*#[0-9a-f]{6}\b[^;]*\)/i)
      expect(block.body, `${label} rule must declare an opaque 6-digit hex background-color`).toMatch(/background-color:\s*#[0-9a-f]{6}\s*;/i)

      // No alpha channel syntax allowed when backdrop-filter is disabled, or scrolling bubbles bleed through sharply.
      expect(block.body, `${label} rule must not use rgba/hsla/transparent/color-mix`).not.toMatch(/\b(?:rgba|hsla|transparent|color-mix)\b/i)
      expect(block.body, `${label} rule must not use modern slash-alpha syntax`).not.toMatch(/\/\s*(?:0?\.\d+|(?:\d{1,2})%)/)
      expect(block.body, `${label} rule must not use 4- or 8-digit hex alpha`).not.toMatch(/#(?:[0-9a-f]{4}|[0-9a-f]{8})\b/i)
    }

    expect(lightBlock.body).toMatch(/-webkit-backdrop-filter:\s*none\s*;\s*backdrop-filter:\s*none\s*;/)

    // Verify computed-style cascade for all floating chat overlays in light & dark software compositing modes,
    // including competing translucent .key-glass / .key-glass-surface rules from tailwind.css.
    const tailwindCss = read('../assets/css/tailwind.css')
    const agentCss = read('../assets/css/agent.css')
    const keyGlassStart = tailwindCss.indexOf("html[data-compositor='software'] .key-glass,")
    const keyGlassEnd = tailwindCss.indexOf(":is(html[data-compositor='software']", keyGlassStart)
    expect(keyGlassStart).toBeGreaterThanOrEqual(0)
    expect(keyGlassEnd).toBeGreaterThan(keyGlassStart)

    const styleEl = document.createElement('style')
    styleEl.textContent = `${tailwindCss.slice(keyGlassStart, keyGlassEnd)}\n${chatCss}\n${agentCss}`
    document.head.appendChild(styleEl)
    const createOverlayHost = () => {
      const host = document.createElement('div')
      host.className = 'conversation-pane'
      host.innerHTML = `
        <div class="chat-top-stack">
          <div class="chat-header key-glass"></div>
          <section class="group-pins"></section>
          <div class="chat-sender-filter-banner"></div>
          <button class="chat-type-filter-banner"></button>
        </div>
        <div class="floating-input-capsule">
          <div class="input-glass-backdrop key-glass-surface"></div>
        </div>
        <button class="jump-to-bottom-btn key-glass"></button>
        <div class="agent-panel">
          <button class="agent-new-content key-glass"></button>
        </div>
      `
      document.body.appendChild(host)
      return {
        host,
        targets: [
          host.querySelector('.chat-header'),
          host.querySelector('.group-pins'),
          host.querySelector('.chat-sender-filter-banner'),
          host.querySelector('.chat-type-filter-banner'),
          host.querySelector('.input-glass-backdrop'),
          host.querySelector('.jump-to-bottom-btn'),
          host.querySelector('.agent-new-content'),
        ],
      }
    }
    try {
      document.documentElement.setAttribute('data-compositor', 'software')

      for (const baseSurface of ['clear', 'solid']) {
        document.documentElement.setAttribute('data-base-surface', baseSurface)
        for (const [theme, expectedBgColors, expectedStops] of [
          ['light', ['#f6fcfa', 'rgb(246, 252, 250)'], ['#fcfffe', 'rgb(252, 255, 254)']],
          ['dark', ['#192722', 'rgb(25, 39, 34)'], ['#1d2d27', 'rgb(29, 45, 39)']],
        ]) {
          if (theme === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
          else document.documentElement.removeAttribute('data-theme')

          const { host, targets } = createOverlayHost()
          try {
            for (const el of targets) {
              const cs = window.getComputedStyle(el)
              expect(cs.backdropFilter, `${baseSurface}/${theme} ${el.className} backdrop-filter`).toBe('none')
              expect(expectedBgColors, `${baseSurface}/${theme} ${el.className} opaque background-color`).toContain(cs.backgroundColor.toLowerCase())
              expect(cs.backgroundImage, `${baseSurface}/${theme} ${el.className} opaque gradient`).toContain('linear-gradient(')
              expect(cs.backgroundImage, `${baseSurface}/${theme} ${el.className} no rgba bleed`).not.toContain('rgba(')
              expect(
                expectedStops.some(stop => cs.backgroundImage.toLowerCase().includes(stop)),
                `${baseSurface}/${theme} ${el.className} expected satin gradient stop in "${cs.backgroundImage}"`
              ).toBe(true)
            }
          } finally {
            host.remove()
          }
        }
      }

      // Hardware compositing mode (no data-compositor='software') must not receive the software opaque override.
      document.documentElement.removeAttribute('data-compositor')
      document.documentElement.removeAttribute('data-theme')
      document.documentElement.setAttribute('data-base-surface', 'clear')
      const { host: gpuHost } = createOverlayHost()
      try {
        const gpuBackdrop = window.getComputedStyle(gpuHost.querySelector('.input-glass-backdrop'))
        expect(gpuBackdrop.backdropFilter).not.toBe('none')
        expect(['#f6fcfa', 'rgb(246, 252, 250)']).not.toContain(gpuBackdrop.backgroundColor.toLowerCase())
      } finally {
        gpuHost.remove()
      }
    } finally {
      document.documentElement.removeAttribute('data-theme')
      document.documentElement.removeAttribute('data-base-surface')
      styleEl.remove()
    }
  })

  it('preserves standard unprefixed backdrop-filter through LightningCSS minification (Electron 45 / Chromium ignores -webkit-backdrop-filter)', () => {
    const extractCss = (rel) => {
      const src = read(rel)
      if (!rel.endsWith('.vue')) return src
      const { descriptor } = parseSfc(src, { filename: rel })
      return descriptor.styles.map(s => s.content).join('\n')
    }

    // Tailwind @apply directives are expanded before LightningCSS runs in Vite; isolate the layer-3 glass/software rules from tailwind.css.
    const tailwindCss = read('../assets/css/tailwind.css')
    const tailwindGlassStart = tailwindCss.indexOf('  .key-glass {')
    const tailwindGlassEnd = tailwindCss.indexOf('  .glass-modal-backdrop {', tailwindGlassStart)
    expect(tailwindGlassStart).toBeGreaterThanOrEqual(0)
    expect(tailwindGlassEnd).toBeGreaterThan(tailwindGlassStart)

    const sources = [
      ['chat.css', read('../assets/css/chat.css')],
      ['tailwind.css (key-glass & software rules)', tailwindCss.slice(tailwindGlassStart, tailwindGlassEnd)],
      ['agent.css', read('../assets/css/agent.css')],
      ['SessionListPanel.vue', extractCss('../components/chat/SessionListPanel.vue')],
      ['EchoExperience.vue', extractCss('../components/wrapped/echo/EchoExperience.vue')],
    ]

    for (const [label, css] of sources) {
      const minified = transformLightningCss({
        filename: label,
        code: Buffer.from(css),
        minify: true,
        targets: { chrome: 111 << 16, safari: 16 << 16 },
      }).code.toString('utf8')

      // Every rule block containing -webkit-backdrop-filter MUST also emit standard backdrop-filter,
      // otherwise Chromium/Electron 45 ignores it completely (leaving blur active in software mode or broken in GPU mode).
      const blocks = minified.match(/[^{}]+\{[^{}]*\}/g) || []
      const webkitOnlyBlocks = blocks.filter(block => (
        /(?:^|[;{])\s*-webkit-backdrop-filter\s*:/.test(block)
        && !/(?:^|[;{])\s*backdrop-filter\s*:/.test(block)
      ))
      expect(webkitOnlyBlocks, `${label} must not emit -webkit-backdrop-filter without standard backdrop-filter`).toEqual([])

      if (label === 'chat.css') {
        expect(minified).toContain('html[data-compositor=software] .wechat-link-finder-author{-webkit-backdrop-filter:none;backdrop-filter:none;')
        expect(minified).toMatch(/backdrop-filter:none;background:#f6fcfa linear-gradient\(160deg,#fcfffe(?:\s+0%)?,#f1faf6(?:\s+100%)?\)/)
        expect(minified).toContain('backdrop-filter:blur(var(--key-blur,9px))')
      }
      if (label === 'EchoExperience.vue') {
        expect(minified).toContain('html[data-compositor=software] .echo-readout{-webkit-backdrop-filter:none;backdrop-filter:none;')
        expect(minified).toContain('html[data-compositor=software] .echo-local-dialog::backdrop{-webkit-backdrop-filter:none;backdrop-filter:none;')
      }
    }
  })
})
