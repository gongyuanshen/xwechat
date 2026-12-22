import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../app.vue'
import DesktopTitleBar from '../components/DesktopTitleBar.vue'
import FluidStatusPill from '../components/FluidStatusPill.vue'
import { PRIVACY_MODE_KEY } from '../lib/privacy-mode'
import { BASE_SURFACE_STORAGE_KEY, KEY_LIQUIDITY_STORAGE_KEY } from '../lib/ui-appearance'
import { UI_THEME_KEY } from '../lib/ui-theme'
import { useFluidStatusStore } from '../stores/fluidStatus'
import { usePrivacyStore } from '../stores/privacy'
import { useThemeStore } from '../stores/theme'
import { useSettingsDialog } from '../composables/useSettingsDialog'

let route
let navigateToMock
let routerPushMock
let wrapper

beforeEach(() => {
  process.client = true
  localStorage.clear()
  route = reactive({ path: '/contacts', query: {} })
  navigateToMock = vi.fn(async (target) => {
    route.path = typeof target === 'string' ? target : target?.path || '/chat'
  })
  routerPushMock = vi.fn(async (target) => {
    route.path = typeof target === 'string' ? target : target?.path || '/chat'
  })
  for (const [name, value] of Object.entries({
    computed,
    onBeforeUnmount,
    onMounted,
    watch,
    storeToRefs,
    useRoute: () => route,
    useRouter: () => ({
      currentRoute: ref(route),
      push: routerPushMock,
      beforeEach: vi.fn(() => vi.fn()),
    }),
    navigateTo: navigateToMock,
  })) {
    vi.stubGlobal(name, value)
  }
})

afterEach(() => {
  vi.useRealTimers()
  wrapper?.unmount()
  wrapper = null
  delete window.wechatDesktop
  delete process.client
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('useFluidStatusStore & FluidStatusPill', () => {
  it('enforces priority order 1 > 2 > 3 > 4 and converges sync success to quiet state after 8s', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-04-01T10:00:00Z'))

    const fluid = useFluidStatusStore()
    fluid.setAccount('acc_a')
    fluid.updateNeedsReview({ count: 2, username: 'wxid_secret_contact' })
    fluid.updateSyncStatus({ phase: 'error', message: '快照刷新失败', newCount: 7 })
    fluid.setAiAnalyzing(true, '林晚')

    wrapper = mount(FluidStatusPill)
    await nextTick()

    // Priority 1 wins over 2, 3, 4 and never renders routing username or nickname.
    let pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.attributes('data-priority')).toBe('1')
    expect(pill.text()).toBe('2 条消息发送结果待核实 · 去核实 →')
    expect(pill.text()).not.toContain('wxid_secret_contact')
    expect(pill.text()).not.toContain('林晚')
    expect(pill.find('.fluid-dot--amber').exists()).toBe(true)

    // Clear Priority 1 -> Priority 2 (error) wins over 3, 4.
    fluid.updateNeedsReview({ count: 0 })
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.attributes('data-priority')).toBe('2')
    expect(pill.text()).toContain('快照刷新失败')
    expect(pill.text()).toContain('重试同步')
    expect(pill.find('.fluid-dot--error').exists()).toBe(true)

    // Priority 2 source_busy shows amber dot.
    fluid.updateSyncStatus({ phase: 'source_busy', message: '微信源库正忙' })
    await nextTick()
    expect(wrapper.get('[data-testid="fluid-status-pill"]').find('.fluid-dot--amber').exists()).toBe(true)

    // Clear Priority 2 to success -> Priority 3 (aiAnalyzing) wins over 4.
    fluid.updateSyncStatus({ phase: 'success', newCount: 12, at: Date.now() })
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.attributes('data-priority')).toBe('3')
    expect(pill.text()).toBe('AI 正在分析当前会话…')
    expect(pill.text()).not.toContain('林晚')
    expect(pill.find('.fluid-dot--ai.cloud-dot').exists()).toBe(true)

    // Clear Priority 3 -> Priority 4 (sync success) shows emerald dot + new count.
    fluid.setAiAnalyzing(false)
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.attributes('data-priority')).toBe('4')
    expect(pill.text()).toBe('已增量同步 · 12 条新消息')
    expect(pill.classes()).not.toContain('is-quiet')
    expect(pill.find('.fluid-dot--success.cloud-dot').exists()).toBe(true)

    // After 8 seconds, sync success converges into quiet clickable state.
    vi.advanceTimersByTime(8000)
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.classes()).toContain('is-quiet')
    expect(pill.text()).toBe('已增量同步')
    expect(pill.find('.cloud-dot').exists()).toBe(false)

    // Idle state renders nothing.
    fluid.reset()
    await nextTick()
    expect(wrapper.find('[data-testid="fluid-status-pill"]').exists()).toBe(false)
  })

  it('hides sensitive counts and error details in privacyMode without exposing contact names', async () => {
    const fluid = useFluidStatusStore()
    const privacy = usePrivacyStore()
    privacy.set(true)

    fluid.updateNeedsReview({ count: 3, username: 'wxid_hidden_user' })
    wrapper = mount(FluidStatusPill)
    await nextTick()

    let pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.text()).toBe('存在发送结果待核实 · 去核实 →')
    expect(pill.text()).not.toContain('3')
    expect(pill.text()).not.toContain('wxid_hidden_user')

    fluid.updateNeedsReview({ count: 0 })
    fluid.updateSyncStatus({ phase: 'error', message: 'C:\\Users\\secret\\db locked' })
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.text()).toBe('增量同步异常 · 重试同步')
    expect(pill.text()).not.toContain('C:\\Users\\secret')

    fluid.updateSyncStatus({ phase: 'success', newCount: 9 })
    await nextTick()
    pill = wrapper.get('[data-testid="fluid-status-pill"]')
    expect(pill.text()).toBe('已增量同步')
    expect(pill.text()).not.toContain('9')
  })

  it('dispatches expected actions on click and respects /chat and /agent route rules', async () => {
    const fluid = useFluidStatusStore()
    fluid.updateNeedsReview({ count: 1, username: 'wxid_peer_1' })

    wrapper = mount(FluidStatusPill)
    await nextTick()

    // Priority 1 from /contacts -> navigates to /chat and dispatches focus-needs-review with username.
    await wrapper.get('[data-testid="fluid-status-pill"]').trigger('click')
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledWith('/chat')
    expect(fluid.pendingAction).toMatchObject({
      type: 'focus-needs-review',
      username: 'wxid_peer_1',
    })
    const firstSeq = fluid.pendingAction.seq
    expect(fluid.consumeAction(firstSeq + 99)).toBe(false)
    expect(fluid.pendingAction).not.toBeNull()
    expect(fluid.consumeAction(firstSeq)).toBe(true)
    expect(fluid.pendingAction).toBeNull()

    // Priority 2 from /favorites -> navigates to /chat and dispatches retry-sync.
    route.path = '/favorites'
    fluid.updateNeedsReview({ count: 0 })
    fluid.updateSyncStatus({ phase: 'error', message: '同步失败' })
    await nextTick()
    await wrapper.get('[data-testid="fluid-status-pill"]').trigger('click')
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledTimes(2)
    expect(fluid.pendingAction).toMatchObject({ type: 'retry-sync' })
    fluid.consumeAction(fluid.pendingAction.seq)

    // Priority 3 on /agent -> no-op.
    route.path = '/agent'
    fluid.updateSyncStatus({ phase: 'idle' })
    fluid.setAiAnalyzing(true)
    await nextTick()
    await wrapper.get('[data-testid="fluid-status-pill"]').trigger('click')
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledTimes(2)
    expect(fluid.pendingAction).toBeNull()

    // Priority 3 on /chat -> dispatches open-ai-drawer without redundant navigation.
    route.path = '/chat/wxid_peer_1'
    await nextTick()
    await wrapper.get('[data-testid="fluid-status-pill"]').trigger('click')
    await flushPromises()
    expect(navigateToMock).toHaveBeenCalledTimes(2)
    expect(fluid.pendingAction).toMatchObject({ type: 'open-ai-drawer' })
    fluid.consumeAction(fluid.pendingAction.seq)

    // Priority 4 -> dispatches trigger-refresh.
    fluid.setAiAnalyzing(false)
    fluid.updateSyncStatus({ phase: 'success', newCount: 4 })
    await nextTick()
    await wrapper.get('[data-testid="fluid-status-pill"]').trigger('click')
    await flushPromises()
    expect(fluid.pendingAction).toMatchObject({ type: 'trigger-refresh' })

    // Switching account clears previous account's volatile status.
    fluid.setAccount('acc_other')
    expect(fluid.needsReviewCount).toBe(0)
    expect(fluid.syncPhase).toBe('idle')
    expect(fluid.pendingAction).toBeNull()
  })
})

describe('DesktopTitleBar fluid pill & IPC guards', () => {
  it('renders FluidStatusPill in main window, hides it in child windows, never calls setWindowBaseSurface, and refreshes material on settingsChanged', async () => {
    const fluid = useFluidStatusStore()
    fluid.updateSyncStatus({ phase: 'success', newCount: 5 })

    let settingsCb = null
    const getWindowMaterialStatus = vi.fn().mockResolvedValue({ supported: false, platform: 'win32', mode: 'none', baseSurface: 'clear' })
    const setWindowBaseSurface = vi.fn()
    const setTitleBarTheme = vi.fn().mockResolvedValue(true)

    window.wechatDesktop = {
      windowControlsMode: 'overlay',
      setTitleBarTheme,
      getWindowMaterialStatus,
      setWindowBaseSurface,
      onSettingsChanged: (cb) => {
        settingsCb = cb
        return vi.fn()
      },
    }

    wrapper = mount(DesktopTitleBar)
    await flushPromises()
    expect(wrapper.find('[data-testid="fluid-status-pill"]').exists()).toBe(true)
    expect(setWindowBaseSurface).not.toHaveBeenCalled()
    expect(getWindowMaterialStatus).toHaveBeenCalledTimes(1)

    settingsCb?.({ windowBaseSurface: 'solid' })
    await flushPromises()
    expect(getWindowMaterialStatus).toHaveBeenCalledTimes(2)
    expect(setWindowBaseSurface).not.toHaveBeenCalled()

    // Child window (session / forward / media-preview) hides FluidStatusPill and never calls setWindowBaseSurface.
    for (const flag of ['isSessionWindow', 'isForwardWindow', 'isMediaPreviewWindow']) {
      wrapper.unmount()
      const childSetBase = vi.fn()
      window.wechatDesktop = {
        windowControlsMode: 'overlay',
        [flag]: true,
        setTitleBarTheme,
        setWindowBaseSurface: childSetBase,
      }
      wrapper = mount(DesktopTitleBar)
      await flushPromises()
      expect(wrapper.find('[data-testid="fluid-status-pill"]').exists()).toBe(false)
      expect(childSetBase).not.toHaveBeenCalled()
    }
  })
})

describe('app.vue ambient backdrop & unified cross-window storage sync', () => {
  it('renders .app-ambient-backdrop on clear mode, hides on solid and media-preview, and syncs storage keys cleanly', async () => {
    const states = {}
    vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(init())))
    vi.stubGlobal('useSettingsDialog', useSettingsDialog)
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue({ accounts: ['acc_1'], chat_accounts: ['acc_1'] }))
    Object.defineProperty(navigator, 'userAgent', { value: 'Electron/45.0', configurable: true })

    route.path = '/chat'
    window.wechatDesktop = { __brand: 'xwechat' }

    const StubEmpty = defineComponent({ render: () => null })
    wrapper = mount(App, {
      global: {
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'chat') }),
        },
        stubs: {
          SearchReturnBar: true,
        },
      },
    })
    await flushPromises()
    await nextTick()

    const themeStore = useThemeStore()
    const privacyStore = usePrivacyStore()

    // Default clear surface without native Mica -> ambient backdrop renders with 3 bands.
    expect(wrapper.find('.app-ambient-backdrop').exists()).toBe(true)
    expect(wrapper.findAll('.app-ambient-band')).toHaveLength(3)

    // Cross-window storage event syncs baseSurface -> solid hides ambient backdrop.
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'solid')
    window.dispatchEvent(new StorageEvent('storage', { key: BASE_SURFACE_STORAGE_KEY, newValue: 'solid' }))
    await nextTick()
    expect(themeStore.effectiveBaseSurface).toBe('solid')
    expect(wrapper.find('.app-ambient-backdrop').exists()).toBe(false)

    // Cross-window storage event syncs theme, keyLiquidity, and privacyMode.
    localStorage.setItem(UI_THEME_KEY, 'dark')
    window.dispatchEvent(new StorageEvent('storage', { key: UI_THEME_KEY, newValue: 'dark' }))
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '55')
    window.dispatchEvent(new StorageEvent('storage', { key: KEY_LIQUIDITY_STORAGE_KEY, newValue: '55' }))
    localStorage.setItem(PRIVACY_MODE_KEY, '1')
    window.dispatchEvent(new StorageEvent('storage', { key: PRIVACY_MODE_KEY, newValue: '1' }))
    await nextTick()
    expect(themeStore.theme).toBe('dark')
    expect(themeStore.keyLiquidity).toBe(55)
    expect(privacyStore.privacyMode).toBe(true)

    // Media preview window forces cinema dark solid and ignores clear baseSurface storage events.
    wrapper.unmount()
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    route.path = '/media-preview'
    route.query = { popout: '1' }
    window.wechatDesktop = { __brand: 'xwechat', isMediaPreviewWindow: true }

    wrapper = mount(App, {
      global: {
        components: {
          SidebarRail: StubEmpty,
          DesktopTitleBar: StubEmpty,
          NuxtPage: defineComponent({ inheritAttrs: false, render: () => h('main', 'preview') }),
        },
        stubs: {
          SearchReturnBar: true,
        },
      },
    })
    await flushPromises()
    await nextTick()
    expect(themeStore.isMediaPreviewWindow).toBe(true)
    expect(themeStore.effectiveBaseSurface).toBe('solid')
    expect(wrapper.find('.app-ambient-backdrop').exists()).toBe(false)

    window.dispatchEvent(new StorageEvent('storage', { key: BASE_SURFACE_STORAGE_KEY, newValue: 'clear' }))
    await nextTick()
    expect(themeStore.effectiveBaseSurface).toBe('solid')
    expect(wrapper.find('.app-ambient-backdrop').exists()).toBe(false)
  })
})
