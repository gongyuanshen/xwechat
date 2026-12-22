import { readFileSync } from 'node:fs'
import { fileURLToPath, URL as NodeURL } from 'node:url'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SettingsDialog from '~/components/SettingsDialog.vue'
import { useThemeStore } from '~/stores/theme'
import {
  BASE_SURFACE_STORAGE_KEY,
  FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY,
  KEY_LIQUIDITY_PRESETS,
  KEY_LIQUIDITY_STORAGE_KEY,
} from '~/lib/ui-appearance'
import {
  QUOTE_LAYOUT_BODY_TOP,
  QUOTE_LAYOUT_QUOTE_TOP,
  QUOTE_LAYOUT_STORAGE_KEY,
  reloadQuoteLayout,
  resetQuoteLayoutTestCache,
} from '~/utils/quoteLayout'

describe('SettingsDialog appearance & material controls', () => {
  let wrapper = null
  const originalUserAgent = navigator.userAgent

  const setUserAgent = (ua) => {
    Object.defineProperty(window.navigator, 'userAgent', {
      value: ua,
      configurable: true,
    })
  }

  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.stubGlobal('process', { ...process, client: true })
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    setUserAgent(originalUserAgent)
    resetQuoteLayoutTestCache()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    localStorage.clear()
    delete window.wechatDesktop
    document.documentElement.removeAttribute('data-compositor')
    setUserAgent(originalUserAgent)
    resetQuoteLayoutTestCache()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  const mountSettings = async ({ focusTarget = '', desktopBridge = null, initTheme = true } = {}) => {
    if (desktopBridge) {
      setUserAgent('Mozilla/5.0 Electron/45.0.0 Chrome/136.0.0.0')
      window.wechatDesktop = desktopBridge
    } else {
      setUserAgent('Mozilla/5.0 Chrome/136.0.0.0')
    }

    const apiMock = {
      listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      getSavedKeys: vi.fn(async () => ({ keys: {} })),
    }
    for (const [name, value] of Object.entries({
      computed,
      nextTick,
      onBeforeUnmount,
      onMounted,
      ref,
      watch,
      useApi: () => apiMock,
      useApiBase: () => '/api',
      $fetch: vi.fn(async () => ({})),
    })) {
      vi.stubGlobal(name, value)
    }

    const themeStore = useThemeStore()
    if (initTheme) {
      themeStore.init()
    }

    wrapper = shallowMount(SettingsDialog, {
      props: { open: true, focusTarget },
      global: {
        stubs: {
          ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
          AiSettings: true,
          LocalAccelerationSettings: true,
          StorageSettings: true,
          ApplicationBackupSettings: true,
          NotificationSettings: true,
          DiagnosticsPanel: true,
          McpClientScopes: true,
        },
      },
    })
    await flushPromises()
    return { themeStore }
  }

  it('renders appearance as the first section, removes standalone dark toggle from desktop, and keeps glass nav styling', async () => {
    await mountSettings()

    const navButtons = wrapper.findAll('aside button')
    expect(navButtons[0].text()).toBe('外观与材质')
    expect(navButtons[1].text()).toBe('桌面与运行')
    expect(navButtons.map(b => b.text())).not.toContain('本地加速')
    expect(wrapper.findComponent({ name: 'LocalAccelerationSummaryRow' }).exists()).toBe(true)
    expect(navButtons[0].classes()).toContain('key-glass')
    expect(navButtons[0].classes()).toContain('key-glass-accent')
    expect(navButtons[0].find('.settings-nav-active-bar').exists()).toBe(true)

    expect(wrapper.get('.settings-dialog').classes()).toContain('z-[20000]')
    expect(wrapper.get('.settings-dialog-panel').classes()).toContain('rounded-[22px]')

    // Standalone light/dark toggle button is removed from desktop section while guide button stays
    expect(wrapper.text()).not.toContain('切换深色模式')
    expect(wrapper.text()).not.toContain('切换浅色模式')
    expect(wrapper.text()).toContain('打开引导页')
  })

  it('toggles baseSurface between clear and solid and shows Win11 Mica or ambient fallback status', async () => {
    const getWindowMaterialStatus = vi.fn(async () => ({
      supported: true,
      platform: 'win32',
      mode: 'mica',
      baseSurface: 'clear',
    }))
    const setWindowBaseSurface = vi.fn(async (surface) => ({
      ok: true,
      appliedMaterial: surface === 'clear' ? 'mica' : 'none',
      supported: true,
    }))

    const { themeStore } = await mountSettings({
      desktopBridge: {
        getAutoLaunch: vi.fn(async () => false),
        getSilentStart: vi.fn(async () => false),
        getCloseBehavior: vi.fn(async () => 'tray'),
        getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
        getBackendPort: vi.fn(async () => 10392),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
        getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
        getWindowMaterialStatus,
        setWindowBaseSurface,
      },
    })

    expect(wrapper.get('[data-testid="base-surface-clear"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-testid="base-surface-clear"]').classes()).toContain('key-glass-accent')
    expect(wrapper.get('[data-testid="desktop-material-status"]').text()).toContain('Mica')

    await wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await flushPromises()
    expect(themeStore.baseSurface).toBe('solid')
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('solid')
    expect(wrapper.get('[data-testid="base-surface-solid"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-testid="desktop-material-status"]').text()).toContain('纯色')

    // When unsupported on desktop, clear mode notes ambient fallback
    await wrapper.get('[data-testid="base-surface-clear"]').trigger('click')
    await flushPromises()
    themeStore.desktopMaterialStatus = { supported: false, platform: 'win32', mode: 'none', baseSurface: 'clear' }
    await nextTick()
    expect(wrapper.get('[data-testid="desktop-material-status"]').text()).toContain('柔光底板')
  })

  it('controls keyLiquidity via slider and 3 snap presets and renders live keycap preview buttons', async () => {
    const { themeStore } = await mountSettings()

    const previewStrip = wrapper.get('[data-testid="key-liquidity-preview-strip"]')
    expect(previewStrip.find('.key-glass').exists()).toBe(true)
    expect(previewStrip.find('.key-glass-accent').exists()).toBe(true)
    expect(previewStrip.find('.key-send').exists()).toBe(true)

    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('88%')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('晶透液态玻璃')

    const slider = wrapper.get('[data-testid="key-liquidity-slider"]')
    await slider.setValue('20')
    await slider.trigger('input')
    await nextTick()
    expect(themeStore.keyLiquidity).toBe(20)
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('20')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('20%')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('哑光磨砂键')

    for (const preset of KEY_LIQUIDITY_PRESETS) {
      await wrapper.get(`[data-testid="key-liquidity-preset-${preset.id}"]`).trigger('click')
      await nextTick()
      expect(themeStore.keyLiquidity).toBe(preset.value)
      expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain(`${preset.value}%`)
    }

    // Color theme switching in section ③
    await wrapper.get('[data-testid="appearance-theme-dark"]').trigger('click')
    await nextTick()
    expect(themeStore.theme).toBe('dark')
    expect(wrapper.get('[data-testid="appearance-theme-dark"]').attributes('aria-checked')).toBe('true')
    await wrapper.get('[data-testid="appearance-theme-light"]').trigger('click')
    await nextTick()
    expect(themeStore.theme).toBe('light')
  })

  it('surfaces corrupt appearanceError and IPC save failures in ErrorNotice without hiding them', async () => {
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'broken-surface')
    const { themeStore } = await mountSettings()

    expect(themeStore.appearanceError).toBeTruthy()
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('broken-surface')
    const errorNotice = wrapper.get('[data-testid="appearance-error-notice"]')
    expect(errorNotice.text()).toBeTruthy()

    // IPC failure on toggle also surfaces visibly
    vi.spyOn(themeStore, 'setBaseSurface').mockRejectedValueOnce(new Error('写入窗口材质失败'))
    await wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('写入窗口材质失败')
  })

  it('shows clear notice when system reducedTransparency is enabled while defaulting to independent in-app control', async () => {
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88')

    const { themeStore } = await mountSettings()
    themeStore.reducedTransparency = true
    await nextTick()

    const notice = wrapper.get('[data-testid="reduced-transparency-notice"]')
    expect(notice.text()).toContain('检测到系统已关闭透明效果，当前按应用内设置显示，可开启跟随')
    expect(wrapper.get('[data-testid="reduced-transparency-quick-toggle"]').text()).toContain('开启跟随系统')
    expect(wrapper.get('[data-testid="follow-reduced-transparency-switch"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-testid="key-liquidity-slider"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="base-surface-clear"]').attributes('disabled')).toBeUndefined()
    expect(wrapper.get('[data-testid="desktop-material-status"]').text()).toContain('柔光底板')
    expect(themeStore.baseSurface).toBe('clear')
    expect(themeStore.keyLiquidity).toBe(88)
    expect(themeStore.effectiveBaseSurface).toBe('clear')
    expect(themeStore.effectiveKeyLiquidity).toBe(88)
    expect(localStorage.getItem(BASE_SURFACE_STORAGE_KEY)).toBe('clear')
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('88')
  })

  it('routes focusTarget quote-layout to appearance while keeping chat-display & privacy routed to chat-display, and preserves all quote-layout testids', async () => {
    await mountSettings({ focusTarget: 'quote-layout' })
    expect(wrapper.get('header h2').text()).toBe('外观与材质')

    const appearanceSection = wrapper.get('[data-testid="settings-appearance-section"]')
    expect(appearanceSection.find('[data-testid="quote-layout-setting"]').exists()).toBe(true)
    expect(appearanceSection.find('[data-testid="quote-layout-quote-top"]').exists()).toBe(true)
    expect(appearanceSection.find('[data-testid="quote-layout-body-top"]').exists()).toBe(true)
    expect(appearanceSection.find('[data-testid="quote-layout-preview"]').exists()).toBe(true)
    expect(appearanceSection.find('[data-testid="quote-preview-body"]').exists()).toBe(true)
    expect(appearanceSection.find('[data-testid="quote-preview-quoted"]').exists()).toBe(true)

    // Preview bubble upgraded off legacy bg-[#95EC69]
    const previewBody = appearanceSection.get('[data-testid="quote-preview-body"]')
    expect(previewBody.classes()).not.toContain('bg-[#95EC69]')
    expect(previewBody.classes()).toContain('settings-quote-preview-bubble')

    // Quote layout is no longer inside chat-display section
    const chatDisplaySection = wrapper.get('[data-testid="settings-chat-display-section"]')
    expect(chatDisplaySection.find('[data-testid="quote-layout-setting"]').exists()).toBe(false)

    // Switching quote layout works inside appearance section
    expect(appearanceSection.get('[data-testid="quote-layout-preview"]').attributes('data-layout')).toBe(QUOTE_LAYOUT_BODY_TOP)
    await appearanceSection.get('[data-testid="quote-layout-quote-top"]').trigger('click')
    await nextTick()
    expect(appearanceSection.get('[data-testid="quote-layout-preview"]').attributes('data-layout')).toBe(QUOTE_LAYOUT_QUOTE_TOP)

    // Corrupt quote layout still renders quote-layout-reset inside appearance section
    wrapper.unmount()
    localStorage.setItem(QUOTE_LAYOUT_STORAGE_KEY, 'corrupt-layout')
    reloadQuoteLayout()
    await mountSettings({ focusTarget: 'quote-layout' })
    expect(wrapper.get('[data-testid="settings-appearance-section"]').find('[data-testid="quote-layout-reset"]').exists()).toBe(true)

    // chat-display and privacy still route to chat-display section
    await wrapper.setProps({ focusTarget: 'chat-display' })
    await flushPromises()
    expect(wrapper.get('header h2').text()).toBe('聊天与隐私')

    await wrapper.setProps({ focusTarget: 'privacy' })
    await flushPromises()
    expect(wrapper.get('header h2').text()).toBe('聊天与隐私')
  })

  it('defaults to full 0..100 control under OS reducedTransparency and locks/unlocks via explicit follow toggle without hiding OS state', async () => {
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
    localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88')

    const { themeStore } = await mountSettings()
    themeStore.reducedTransparency = true
    await nextTick()

    const slider = wrapper.get('[data-testid="key-liquidity-slider"]')
    const followSwitch = wrapper.get('[data-testid="follow-reduced-transparency-switch"]')
    const quickToggle = wrapper.get('[data-testid="reduced-transparency-quick-toggle"]')

    // Default state: follow is OFF -> full 0..100 control while banner explains OS reduced-transparency is active
    expect(followSwitch.attributes('aria-checked')).toBe('false')
    expect(slider.attributes('disabled')).toBeUndefined()
    expect(slider.element.value).toBe('88')
    expect(wrapper.find('[data-testid="key-liquidity-locked-hint"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toBe('88% · 晶透液态玻璃')
    expect(wrapper.get('[data-testid="reduced-transparency-notice"]').text()).toContain('检测到系统已关闭透明效果，当前按应用内设置显示，可开启跟随')
    expect(quickToggle.text()).toContain('开启跟随系统')

    // Dragging to leftmost (0% = matte) and rightmost (100% = crystal liquid glass) updates live DOM tokens immediately
    await slider.setValue('0')
    await slider.trigger('change')
    await nextTick()
    expect(themeStore.keyLiquidity).toBe(0)
    expect(themeStore.effectiveKeyLiquidity).toBe(0)
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('0')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.86)')

    await slider.setValue('100')
    await slider.trigger('change')
    await nextTick()
    expect(themeStore.keyLiquidity).toBe(100)
    expect(themeStore.effectiveKeyLiquidity).toBe(100)
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('100')
    expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('7px')
    expect(document.documentElement.style.getPropertyValue('--key-software-bg')).toBe('rgba(240, 250, 246, 0.04)')

    // Opting into follow via quick toggle locks slider & presets at effective 0% while saved 100% stays intact
    await quickToggle.trigger('click')
    await nextTick()
    expect(themeStore.followSystemReducedTransparency).toBe(true)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('true')
    expect(followSwitch.attributes('aria-checked')).toBe('true')
    expect(slider.attributes('disabled')).toBeDefined()
    expect(slider.element.value).toBe('0')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('0%')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('100%')
    expect(wrapper.find('[data-testid="key-liquidity-locked-hint"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="reduced-transparency-notice"]').text()).toContain('已随系统“降低透明度”临时关闭透明效果')
    for (const preset of KEY_LIQUIDITY_PRESETS) {
      expect(wrapper.get(`[data-testid="key-liquidity-preset-${preset.id}"]`).attributes('disabled')).toBeDefined()
    }

    // Programmatic input while locked must not overwrite saved keyLiquidity
    slider.element.value = '40'
    await slider.trigger('input')
    await slider.trigger('change')
    await nextTick()
    expect(themeStore.keyLiquidity).toBe(100)
    expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('100')

    // Disabling follow via switch unlocks back to saved 100%
    await followSwitch.trigger('click')
    await nextTick()
    expect(themeStore.followSystemReducedTransparency).toBe(false)
    expect(localStorage.getItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY)).toBe('false')
    expect(slider.attributes('disabled')).toBeUndefined()
    expect(slider.element.value).toBe('100')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toBe('100% · 晶透液态玻璃')
  })

  it('surfaces storage write failures when toggling followSystemReducedTransparency and keeps aligned software glass tokens in tailwind.css', async () => {
    const { themeStore } = await mountSettings()
    vi.spyOn(themeStore, 'setFollowSystemReducedTransparency').mockImplementationOnce(() => {
      throw new Error('保存系统跟随开关失败')
    })

    await wrapper.get('[data-testid="follow-reduced-transparency-switch"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('保存系统跟随开关失败')

    const tailwindCss = readFileSync(fileURLToPath(new NodeURL('../assets/css/tailwind.css', import.meta.url)), 'utf8')
    expect(tailwindCss).toContain('background-color: var(--key-software-bg,')
    expect(tailwindCss).toContain('background-color: var(--key-software-bg-accent,')
    expect(tailwindCss).toContain('.glass-slider:disabled')
    // Preview strip in software mode must not force background-color: transparent away from main UI buttons
    expect(tailwindCss).not.toMatch(/\.settings-keycap-preview-strip\s+\.key-glass[^{]*\{[^}]*background-color:\s*transparent/)
  })

  it('flushes pending slider drags on mid-drag system lock and preserves keyLiquidity save errors when toggling follow switch', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const rafQueue = []
    vi.stubGlobal('requestAnimationFrame', vi.fn((cb) => {
      rafQueue.push(cb)
      return rafQueue.length
    }))
    vi.stubGlobal('cancelAnimationFrame', vi.fn())

    try {
      localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'clear')
      localStorage.setItem(KEY_LIQUIDITY_STORAGE_KEY, '88')
      localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'true')

      const { themeStore } = await mountSettings()
      expect(themeStore.followSystemReducedTransparency).toBe(true)
      const slider = wrapper.get('[data-testid="key-liquidity-slider"]')

      // Start dragging to 30% (preview runs via rAF, 180ms persist timer still pending)
      slider.element.value = '30'
      await slider.trigger('input')
      rafQueue.shift()?.(16)
      expect(themeStore.keyLiquidity).toBe(30)
      expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('88')

      // OS enables reduced transparency mid-drag while following -> pending 30% must flush to storage instead of desyncing badge & storage
      themeStore.reducedTransparency = true
      await nextTick()
      expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('30')
      expect(themeStore.keyLiquidity).toBe(30)
      expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('已保存 30%')
      expect(document.documentElement.dataset.baseSurface).toBe('solid')
      expect(document.documentElement.style.getPropertyValue('--key-blur')).toBe('24px')

      // Unlock and drag to 42%, then click follow switch before 180ms while keyLiquidity persist fails
      await wrapper.get('[data-testid="reduced-transparency-quick-toggle"]').trigger('click')
      await nextTick()
      slider.element.value = '42'
      await slider.trigger('input')
      rafQueue.shift()?.(32)
      expect(themeStore.keyLiquidity).toBe(42)

      const originalSetItem = localStorage.setItem.bind(localStorage)
      const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementation((key, val) => {
        if (key === KEY_LIQUIDITY_STORAGE_KEY) {
          throw new Error('滑块持久化失败')
        }
        return originalSetItem(key, val)
      })
      try {
        await wrapper.get('[data-testid="follow-reduced-transparency-switch"]').trigger('click')
        await nextTick()
      } finally {
        setItemSpy.mockRestore()
      }

      // keyLiquidity rolled back to last persisted 30% AND error was NOT swallowed by follow toggle succeeding
      expect(themeStore.keyLiquidity).toBe(30)
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('滑块持久化失败')
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves prior desktop material sync errors across slider drags, presets, follow toggle, and OS lock flush until baseSurface succeeds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const rafQueue = []
    vi.stubGlobal('requestAnimationFrame', vi.fn((cb) => {
      rafQueue.push(cb)
      return rafQueue.length
    }))
    vi.stubGlobal('cancelAnimationFrame', vi.fn())

    try {
      const setWindowBaseSurface = vi.fn()
        .mockRejectedValueOnce(new Error('DWM 材质同步失败'))
        .mockResolvedValue({ ok: true, appliedMaterial: 'none', supported: true })

      const { themeStore } = await mountSettings({
        desktopBridge: {
          getAutoLaunch: vi.fn(async () => false),
          getSilentStart: vi.fn(async () => false),
          getCloseBehavior: vi.fn(async () => 'tray'),
          getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
          getBackendPort: vi.fn(async () => 10392),
          getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
          getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
          getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
          getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
          getWindowMaterialStatus: vi.fn(async () => ({ supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' })),
          setWindowBaseSurface,
        },
      })

      // Trigger desktop material sync failure on baseSurface change
      await wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
      await flushPromises()
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      // Adjusting slider (input preview + change commit) and clicking preset MUST NOT clear desktop material sync error
      const slider = wrapper.get('[data-testid="key-liquidity-slider"]')
      slider.element.value = '45'
      await slider.trigger('input')
      rafQueue.shift()?.(16)
      await slider.trigger('change')
      await nextTick()
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      await wrapper.get('[data-testid="key-liquidity-preset-translucent"]').trigger('click')
      await nextTick()
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      // Toggling followSystemReducedTransparency MUST NOT clear desktop material sync error
      const followSwitch = wrapper.get('[data-testid="follow-reduced-transparency-switch"]')
      await followSwitch.trigger('click')
      await nextTick()
      expect(themeStore.followSystemReducedTransparency).toBe(true)
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      // Mid-drag OS reducedTransparency lock triggers flushPendingKeyLiquidity() -> MUST NOT clear desktop material sync error
      slider.element.value = '60'
      await slider.trigger('input')
      rafQueue.shift()?.(32)
      themeStore.reducedTransparency = true
      await nextTick()
      expect(localStorage.getItem(KEY_LIQUIDITY_STORAGE_KEY)).toBe('60')
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      // Unlocking via quick toggle MUST NOT clear desktop material sync error
      await wrapper.get('[data-testid="reduced-transparency-quick-toggle"]').trigger('click')
      await nextTick()
      expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('DWM 材质同步失败')

      // Concurrent slider save failure shows BOTH errors; retrying slider clears ONLY slider error
      const originalSetItem = localStorage.setItem.bind(localStorage)
      const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementation((key, val) => {
        if (key === KEY_LIQUIDITY_STORAGE_KEY) {
          throw new Error('滑块存储受限')
        }
        return originalSetItem(key, val)
      })
      try {
        await wrapper.get('[data-testid="key-liquidity-preset-frosted"]').trigger('click')
        await nextTick()
      } finally {
        setItemSpy.mockRestore()
      }
      const combinedError = wrapper.get('[data-testid="appearance-error-notice"]').text()
      expect(combinedError).toContain('DWM 材质同步失败')
      expect(combinedError).toContain('滑块存储受限')

      await wrapper.get('[data-testid="key-liquidity-preset-frosted"]').trigger('click')
      await nextTick()
      const afterSliderFix = wrapper.get('[data-testid="appearance-error-notice"]').text()
      expect(afterSliderFix).not.toContain('滑块存储受限')
      expect(afterSliderFix).toContain('DWM 材质同步失败')

      // Retrying baseSurface and succeeding clears the desktop material sync error completely
      await wrapper.get('[data-testid="base-surface-clear"]').trigger('click')
      await flushPromises()
      expect(wrapper.find('[data-testid="appearance-error-notice"]').exists()).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('locks baseSurface radios when saved follow=true and system reducedTransparency is applied, keeps solid-preference status copy honest, and themes preview strip for dark mode', async () => {
    const setWindowBaseSurface = vi.fn(async (surface) => ({
      ok: true,
      appliedMaterial: surface === 'clear' ? 'mica' : 'none',
      supported: true,
    }))
    localStorage.setItem(BASE_SURFACE_STORAGE_KEY, 'solid')
    localStorage.setItem(FOLLOW_SYSTEM_REDUCED_TRANSPARENCY_STORAGE_KEY, 'true')

    const { themeStore } = await mountSettings({
      desktopBridge: {
        getAutoLaunch: vi.fn(async () => false),
        getSilentStart: vi.fn(async () => false),
        getCloseBehavior: vi.fn(async () => 'tray'),
        getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
        getBackendPort: vi.fn(async () => 10392),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
        getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
        getWindowMaterialStatus: vi.fn(async () => ({ supported: true, platform: 'win32', mode: 'none', baseSurface: 'solid' })),
        setWindowBaseSurface,
      },
    })

    themeStore.reducedTransparency = true
    await nextTick()

    const clearRadio = wrapper.get('[data-testid="base-surface-clear"]')
    const solidRadio = wrapper.get('[data-testid="base-surface-solid"]')
    expect(clearRadio.attributes('disabled')).toBeDefined()
    expect(solidRadio.attributes('disabled')).toBeDefined()

    // Status copy must honestly reflect saved solid preference instead of promising to restore clear surface
    const lockedSolidStatus = wrapper.get('[data-testid="desktop-material-status"]').text()
    expect(lockedSolidStatus).toContain('纯色')
    expect(lockedSolidStatus).not.toContain('恢复内置柔光磨砂底板')
    expect(lockedSolidStatus).not.toContain('恢复通透底板')

    // Clicking locked baseSurface radio must not mutate preference or call IPC
    await clearRadio.trigger('click')
    await flushPromises()
    expect(themeStore.baseSurface).toBe('solid')
    expect(setWindowBaseSurface).not.toHaveBeenCalled()

    // Unlocking preserves solid preference and reports accurate banner copy
    await wrapper.get('[data-testid="reduced-transparency-quick-toggle"]').trigger('click')
    await nextTick()
    expect(clearRadio.attributes('disabled')).toBeUndefined()
    const unlockedNotice = wrapper.get('[data-testid="reduced-transparency-notice"]').text()
    expect(unlockedNotice).toContain('检测到系统已关闭透明效果，当前按应用内设置显示，可开启跟随')
    expect(unlockedNotice).toContain('纯色底板')
    expect(unlockedNotice).not.toContain('已改用内置柔光磨砂底板')

    // Preview strip reflects light & dark theme modifier class
    const previewStrip = wrapper.get('[data-testid="key-liquidity-preview-strip"]')
    expect(previewStrip.classes()).not.toContain('settings-keycap-preview-strip--dark')
    await wrapper.get('[data-testid="appearance-theme-dark"]').trigger('click')
    await nextTick()
    expect(previewStrip.classes()).toContain('settings-keycap-preview-strip--dark')
  })

  it('prevents ghost component errors after store recovery, avoids substring suppression across error domains, and snaps slider DOM value back on rollback', async () => {
    const setWindowBaseSurface = vi.fn()
      .mockRejectedValueOnce(new Error('权限不足'))
      .mockResolvedValue({ ok: true, appliedMaterial: 'mica', supported: true })

    const { themeStore } = await mountSettings({
      desktopBridge: {
        getAutoLaunch: vi.fn(async () => false),
        getSilentStart: vi.fn(async () => false),
        getCloseBehavior: vi.fn(async () => 'tray'),
        getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
        getBackendPort: vi.fn(async () => 10392),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
        getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
        getWindowMaterialStatus: vi.fn(async () => ({ supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' })),
        setWindowBaseSurface,
      },
    })

    // 1. Real store desktop IPC failure -> external store recovery must NOT leave a ghost component error
    await wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toBe('同步桌面窗口材质失败：权限不足')

    // 2. Substring collision: an unrelated mocked action throwing '权限不足' (substring of store error) MUST NOT be swallowed
    vi.spyOn(themeStore, 'setFollowSystemReducedTransparency').mockImplementationOnce(() => {
      throw new Error('权限不足')
    })
    await wrapper.get('[data-testid="follow-reduced-transparency-switch"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toBe('同步桌面窗口材质失败：权限不足；权限不足')

    // Succeeding follow toggle clears only follow error; external themeStore.setBaseSurface clears store error with ZERO ghost notice
    await wrapper.get('[data-testid="follow-reduced-transparency-switch"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toBe('同步桌面窗口材质失败：权限不足')

    await themeStore.setBaseSurface('clear')
    await flushPromises()
    expect(themeStore.appearanceError).toBeNull()
    expect(wrapper.find('[data-testid="appearance-error-notice"]').exists()).toBe(false)

    // 3. clearAppearanceError() also clears component-only fallback errors
    vi.spyOn(themeStore, 'setBaseSurface').mockRejectedValueOnce(new Error('临时组件异常'))
    await wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('临时组件异常')
    themeStore.clearAppearanceError()
    await nextTick()
    expect(wrapper.find('[data-testid="appearance-error-notice"]').exists()).toBe(false)

    // 4. Native range input DOM .value rolls back to 88 when a same-tick @change persist fails
    const slider = wrapper.get('[data-testid="key-liquidity-slider"]')
    expect(slider.element.value).toBe('88')
    const setItemSpy = vi.spyOn(localStorage, 'setItem').mockImplementationOnce(() => {
      throw new Error('滑块写入失败')
    })
    try {
      slider.element.value = '40'
      await slider.trigger('change')
      await nextTick()
    } finally {
      setItemSpy.mockRestore()
    }
    expect(themeStore.keyLiquidity).toBe(88)
    expect(slider.element.value).toBe('88')
    expect(wrapper.get('[data-testid="key-liquidity-badge"]').text()).toContain('88%')
    expect(wrapper.get('[data-testid="appearance-error-notice"]').text()).toContain('滑块写入失败')
  })

  it('distinguishes key-liquidity scope copy honestly between software compositing and GPU compositing modes', async () => {
    const expectedGpuCopy = '独立控制悬浮按钮、导航选中胶囊、悬浮顶栏/输入框与分段开关：最左与底层磨砂一致，最右为最通透的液态玻璃'
    const expectedSoftwareCopy = '当前为软件合成模式，悬浮顶栏/输入框为防滚字透底保持不透明缎面，其余悬浮按钮、侧栏胶囊、会话选中项与分段开关随滑块调节（开启 GPU 加速后悬浮顶栏/输入框亦支持透底玻璃）'

    const createDesktopBridge = (isSoftwareCompositing) => ({
      isSoftwareCompositing,
      getAutoLaunch: vi.fn(async () => false),
      getSilentStart: vi.fn(async () => false),
      getCloseBehavior: vi.fn(async () => 'tray'),
      getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
      getBackendPort: vi.fn(async () => 10392),
      getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
      getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
      getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
      getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
      getWindowMaterialStatus: vi.fn(async () => ({ supported: false, platform: 'win32', mode: 'none', baseSurface: 'clear' })),
      setWindowBaseSurface: vi.fn(async () => ({ ok: true, appliedMaterial: 'none', supported: false })),
    })

    // Software compositing desktop mode (Windows default): copy must accurately explain opaque chat header/composer vs slider-driven controls
    const { themeStore } = await mountSettings({
      desktopBridge: createDesktopBridge(true),
    })
    expect(themeStore.isSoftwareCompositing).toBe(true)
    expect(document.documentElement.getAttribute('data-compositor')).toBe('software')
    expect(wrapper.get('[data-testid="key-liquidity-description"]').text()).toBe(expectedSoftwareCopy)

    // Reactive flip to GPU compositing restores full description
    themeStore.isSoftwareCompositing = false
    await nextTick()
    expect(wrapper.get('[data-testid="key-liquidity-description"]').text()).toBe(expectedGpuCopy)

    // Desktop GPU compositing mode initializes directly with full description
    wrapper.unmount()
    wrapper = null
    setActivePinia(createPinia())
    const { themeStore: gpuThemeStore } = await mountSettings({
      desktopBridge: createDesktopBridge(false),
    })
    expect(gpuThemeStore.isSoftwareCompositing).toBe(false)
    expect(document.documentElement.getAttribute('data-compositor')).toBeNull()
    expect(wrapper.get('[data-testid="key-liquidity-description"]').text()).toBe(expectedGpuCopy)
  })

  it('does not leave a ghost base-surface error notice when an external themeStore.setBaseSurface supersedes a pending dialog click and the stale IPC rejects', async () => {
    let rejectStaleFirst
    let resolveExternalSecond
    let resolveStaleFalseThird
    let resolveExternalFourth
    const setWindowBaseSurface = vi.fn()
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectStaleFirst = reject }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveExternalSecond = resolve }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveStaleFalseThird = resolve }))
      .mockImplementationOnce(() => new Promise((resolve) => { resolveExternalFourth = resolve }))

    const { themeStore } = await mountSettings({
      desktopBridge: {
        isSoftwareCompositing: true,
        getAutoLaunch: vi.fn(async () => false),
        getSilentStart: vi.fn(async () => false),
        getCloseBehavior: vi.fn(async () => 'tray'),
        getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
        getBackendPort: vi.fn(async () => 10392),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
        getPowerSaveStatus: vi.fn(async () => ({ enabled: false, holding: false, blockerCount: 0, state: 'disabled', reasons: [], activeTasks: [], summary: '' })),
        getWindowMaterialStatus: vi.fn(async () => ({ supported: true, platform: 'win32', mode: 'mica', baseSurface: 'clear' })),
        setWindowBaseSurface,
      },
    })

    const revBefore = themeStore.appearanceErrorRevisions.baseSurface

    // 1. Dialog click starts IPC #1, then external setBaseSurface starts IPC #2 and succeeds; stale IPC #1 rejects
    const dialogClick1 = wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await Promise.resolve()
    const externalCall2 = themeStore.setBaseSurface('clear')
    await Promise.resolve()
    resolveExternalSecond({ ok: true, appliedMaterial: 'mica', supported: true })
    await externalCall2
    rejectStaleFirst(new Error('stale DWM timeout'))
    await dialogClick1
    await flushPromises()

    expect(themeStore.appearanceError).toBeNull()
    expect(themeStore.appearanceErrorRevisions.baseSurface).toBe(revBefore)
    expect(wrapper.find('[data-testid="appearance-error-notice"]').exists()).toBe(false)

    // 2. Same superseding scenario when stale IPC resolves { ok: false }
    const dialogClick3 = wrapper.get('[data-testid="base-surface-solid"]').trigger('click')
    await Promise.resolve()
    const externalCall4 = themeStore.setBaseSurface('clear')
    await Promise.resolve()
    resolveExternalFourth({ ok: true, appliedMaterial: 'mica', supported: true })
    await externalCall4
    resolveStaleFalseThird({ ok: false, error: 'stale ok=false' })
    await dialogClick3
    await flushPromises()

    expect(themeStore.appearanceError).toBeNull()
    expect(themeStore.appearanceErrorRevisions.baseSurface).toBe(revBefore)
    expect(wrapper.find('[data-testid="appearance-error-notice"]').exists()).toBe(false)
  })
})
