import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SidebarRail from '../components/SidebarRail.vue'
import { SIDEBAR_KEY } from '../lib/sidebar-layout'

let route
let accounts
let navigate
let themeState
let wrapper
let resizeObservers
let mediaListeners
let reducedMotionMatches

vi.mock('pinia', () => ({ storeToRefs: (store) => store }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => accounts }))
vi.mock('~/stores/privacy', () => ({ usePrivacyStore: () => ({ privacyMode: ref(false), toggle: vi.fn() }) }))
vi.mock('~/stores/theme', () => ({ useThemeStore: () => themeState }))

const setMockElementGeometry = (el, top, height) => {
  Object.defineProperty(el, 'offsetTop', { value: top, configurable: true })
  Object.defineProperty(el, 'offsetHeight', { value: height, configurable: true })
}

beforeEach(() => {
  process.client = true
  localStorage.clear()
  route = reactive({ path: '/chat', query: {} })
  accounts = {
    selectedAccount: ref('acc_1'),
    switchableAccounts: ref(['acc_1']),
    accountInfoByName: ref({}),
    ensureLoaded: vi.fn(async () => {}),
  }
  navigate = vi.fn(async () => {})
  themeState = reactive({
    isDark: false,
    reducedMotion: false,
    init: vi.fn(),
    toggle: vi.fn(),
  })

  resizeObservers = []
  class MockResizeObserver {
    constructor(callback) {
      this.callback = callback
      this.observed = new Set()
      resizeObservers.push(this)
    }
    observe(target) {
      this.observed.add(target)
    }
    unobserve(target) {
      this.observed.delete(target)
    }
    disconnect() {
      this.observed.clear()
    }
    trigger() {
      this.callback([], this)
    }
  }
  vi.stubGlobal('ResizeObserver', MockResizeObserver)

  mediaListeners = new Set()
  reducedMotionMatches = false
  vi.stubGlobal('matchMedia', vi.fn((query) => ({
    matches: query.includes('prefers-reduced-motion') ? reducedMotionMatches : false,
    media: query,
    addEventListener: (_event, cb) => mediaListeners.add(cb),
    removeEventListener: (_event, cb) => mediaListeners.delete(cb),
  })))

  for (const [name, value] of Object.entries({
    useRoute: () => route,
    useRouter: () => ({ currentRoute: ref(route), push: navigate }),
    navigateTo: navigate,
    useApiBase: () => '/api',
    useApi: () => ({ getChatAccountInfo: vi.fn(), deleteChatAccount: vi.fn() }),
    useSettingsDialog: () => ({ open: ref(false), focusTarget: ref(''), openDialog: vi.fn(), closeDialog: vi.fn() }),
    useState: (_key, init) => ref(typeof init === 'function' ? init() : null),
  })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  localStorage.clear()
  delete process.client
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const mountRail = () => mount(SidebarRail, {
  global: {
    stubs: {
      GlobalExportDialog: true,
      ErrorNotice: true,
    },
  },
})

describe('SidebarRail sliding liquid glass lens', () => {
  it('positions dynamically from active button offsetTop and offsetHeight on route, pins, warning bar, and ResizeObserver updates', async () => {
    wrapper = mountRail()
    await flushPromises()
    await nextTick()

    const chatBtn = wrapper.get('button[aria-label="聊天"]').element
    const contactsBtn = wrapper.get('button[aria-label="联系人"]').element
    const agentBtn = wrapper.get('button[aria-label="Agent"]').element

    // Non-uniform geometry proves we never hardcode idx * 56px.
    setMockElementGeometry(chatBtn, 4, 54)
    setMockElementGeometry(contactsBtn, 62, 58)
    setMockElementGeometry(agentBtn, 250, 64)

    resizeObservers[0].trigger()
    await nextTick()

    const lens = wrapper.get('.nav-liquid-lens')
    expect(lens.classes()).toContain('key-glass')
    expect(lens.classes()).toContain('key-glass-accent')
    expect(lens.classes()).toContain('is-visible')
    expect(lens.attributes('aria-hidden')).toBe('true')
    expect(lens.element.style.transform).toBe('translateY(4px) scale(1.02)')
    expect(lens.element.style.height).toBe('54px')
    expect(lens.element.style.opacity).toBe('1')

    // Route change updates lens to active pin's live offsetTop/offsetHeight.
    route.path = '/agent'
    await flushPromises()
    await nextTick()
    expect(lens.element.style.transform).toBe('translateY(250px) scale(1.02)')
    expect(lens.element.style.height).toBe('64px')

    // ResizeObserver change (e.g. warning bar or font scaling shifting offsetTop/height) updates lens.
    setMockElementGeometry(agentBtn, 312, 70)
    resizeObservers[0].trigger()
    await nextTick()
    expect(lens.element.style.transform).toBe('translateY(312px) scale(1.02)')
    expect(lens.element.style.height).toBe('70px')

    // Pins change via editor re-syncs lens to new active button geometry.
    await wrapper.get('button[aria-label="更多"]').trigger('click')
    await wrapper.get('.rail-edit').trigger('click')
    await wrapper.get('button[aria-label="上移Agent"]').trigger('click')
    await wrapper.get('.rail-save').trigger('click')
    await flushPromises()
    await nextTick()

    const movedAgentBtn = wrapper.get('button[aria-label="Agent"]').element
    setMockElementGeometry(movedAgentBtn, 188, 56)
    resizeObservers[0].trigger()
    await nextTick()
    expect(lens.element.style.transform).toBe('translateY(188px) scale(1.02)')
    expect(lens.element.style.height).toBe('56px')
  })

  it('adds zero text nodes inside .nav-liquid-lens so .rail-pins.text() remains exact', async () => {
    wrapper = mountRail()
    await flushPromises()
    await nextTick()

    expect(wrapper.get('.nav-liquid-lens').text()).toBe('')
    expect(wrapper.get('.rail-pins').text()).toBe('聊天联系人朋友圈收藏Agent文件')
  })

  it('smoothly hides the lens when the active route is not in .rail-pins or when readError leaves pins empty', async () => {
    route.path = '/matters'
    wrapper = mountRail()
    await flushPromises()
    await nextTick()

    const lens = wrapper.get('.nav-liquid-lens')
    expect(lens.classes()).not.toContain('is-visible')
    expect(lens.element.style.opacity).toBe('0')

    // Switching back to a pinned route shows the lens again.
    route.path = '/contacts'
    await flushPromises()
    await nextTick()
    const contactsBtn = wrapper.get('button[aria-label="联系人"]').element
    setMockElementGeometry(contactsBtn, 72, 52)
    resizeObservers[0].trigger()
    await nextTick()
    expect(lens.classes()).toContain('is-visible')
    expect(lens.element.style.opacity).toBe('1')
    expect(lens.element.style.transform).toBe('translateY(72px) scale(1.02)')

    // Corrupt storage triggers warning bar and empty pins -> lens hides cleanly.
    wrapper.unmount()
    localStorage.setItem(SIDEBAR_KEY, 'corrupt-json')
    wrapper = mountRail()
    await flushPromises()
    await nextTick()
    expect(wrapper.get('.rail-pins [role="alert"]').text()).toContain('读取失败')
    expect(wrapper.get('.nav-liquid-lens').element.style.opacity).toBe('0')
  })

  it('disables lens transition under prefers-reduced-motion and themeStore.reducedMotion', async () => {
    reducedMotionMatches = true
    wrapper = mountRail()
    await flushPromises()
    await nextTick()

    expect(wrapper.get('.nav-liquid-lens').classes()).toContain('is-reduced-motion')

    // Media query change to false removes class, then themeStore.reducedMotion re-enables it.
    for (const cb of mediaListeners) cb({ matches: false })
    await nextTick()
    expect(wrapper.get('.nav-liquid-lens').classes()).not.toContain('is-reduced-motion')

    themeState.reducedMotion = true
    await nextTick()
    expect(wrapper.get('.nav-liquid-lens').classes()).toContain('is-reduced-motion')

    const source = fs.readFileSync(path.resolve(__dirname, '../components/SidebarRail.vue'), 'utf8')
    expect(source).toMatch(/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?\.nav-liquid-lens\s*\{[\s\S]*?transition:\s*none;/)
    expect(source).not.toContain('#e7e7e7')
    expect(source).not.toContain('#07b75b')
  })
})
