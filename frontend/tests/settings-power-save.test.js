import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import SettingsDialog from '~/components/SettingsDialog.vue'

describe('SettingsDialog desktop power-save guard (#26)', () => {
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
    process.client = true
    delete window.wechatDesktop
    setUserAgent(originalUserAgent)
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    delete window.wechatDesktop
    setUserAgent(originalUserAgent)
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  const mountSettings = async ({ desktopBridge = null } = {}) => {
    if (desktopBridge) {
      setUserAgent('Mozilla/5.0 Electron/35.0.0 Chrome/134.0.0.0')
      window.wechatDesktop = desktopBridge
    } else {
      setUserAgent('Mozilla/5.0 Chrome/134.0.0.0')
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

    wrapper = shallowMount(SettingsDialog, {
      props: { open: true },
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
  }

  it('shows desktop-only notice and disables toggle in web environment without desktop bridge', async () => {
    await mountSettings({ desktopBridge: null })

    const section = wrapper.get('[data-testid="desktop-power-save-setting"]')
    expect(section.text()).toContain('任务运行期间阻止系统休眠')
    expect(wrapper.get('[data-testid="desktop-power-save-switch"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="desktop-power-save-status"]').text()).toContain('仅桌面端可用')
  })

  it('displays default off status, toggles prevent-sleep on, shows active reasons, reacts to push updates, and surfaces errors explicitly', async () => {
    let statusListener = null
    const unsubscribe = vi.fn()
    let currentStatus = {
      enabled: false,
      holding: false,
      blockerCount: 0,
      state: 'disabled',
      reasons: [],
      activeTasks: [],
      summary: '未开启：默认允许系统按电源计划自动休眠',
      lastCheckedAt: null,
      lastError: '',
    }

    const getPowerSaveStatus = vi.fn(async () => ({ ...currentStatus }))
    const setPreventSleepDuringActiveTasks = vi.fn(async (enabled) => {
      if (enabled) {
        currentStatus = {
          enabled: true,
          holding: true,
          blockerCount: 1,
          state: 'active',
          reasons: ['自动回复运行中', '存在未到期定时发送（2 项）'],
          activeTasks: [
            { kind: 'auto_reply', label: '自动回复运行中', count: 1 },
            { kind: 'scheduled_send', label: '存在未到期定时发送', count: 2 },
          ],
          summary: '保活中（防止应用挂起）：自动回复运行中、存在未到期定时发送（2 项）',
          lastCheckedAt: '2026-12-16T06:00:00.000Z',
          lastError: '',
        }
      } else {
        currentStatus = {
          enabled: false,
          holding: false,
          blockerCount: 0,
          state: 'disabled',
          reasons: [],
          activeTasks: [],
          summary: '未开启：默认允许系统按电源计划自动休眠',
          lastCheckedAt: '2026-12-16T06:00:05.000Z',
          lastError: '',
        }
      }
      return { ...currentStatus }
    })

    await mountSettings({
      desktopBridge: {
        getAutoLaunch: vi.fn(async () => false),
        getSilentStart: vi.fn(async () => false),
        getCloseBehavior: vi.fn(async () => 'tray'),
        getGlobalHotkey: vi.fn(async () => ({ hotkey: '', registered: false, error: '' })),
        getBackendPort: vi.fn(async () => 10392),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getOutputDirChangeProgress: vi.fn(async () => ({ active: false })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false })),
        getPowerSaveStatus,
        setPreventSleepDuringActiveTasks,
        onPowerSaveStatusChanged: vi.fn((cb) => {
          statusListener = cb
          return unsubscribe
        }),
      },
    })

    expect(getPowerSaveStatus).toHaveBeenCalledTimes(1)
    expect(wrapper.get('[data-testid="desktop-power-save-switch"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-testid="desktop-power-save-lease-count"]').text()).toContain('0')
    expect(wrapper.get('[data-testid="desktop-power-save-badge"]').text()).toBe('未开启')

    // Enable prevent-sleep -> holds 1 lease and displays active task reasons
    await wrapper.get('[data-testid="desktop-power-save-switch"]').trigger('click')
    await flushPromises()
    expect(setPreventSleepDuringActiveTasks).toHaveBeenCalledWith(true)
    expect(wrapper.get('[data-testid="desktop-power-save-switch"]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-testid="desktop-power-save-badge"]').text()).toBe('保活中')
    expect(wrapper.get('[data-testid="desktop-power-save-lease-count"]').text()).toContain('1')
    expect(wrapper.get('[data-testid="desktop-power-save-reasons"]').text()).toContain('自动回复运行中')
    expect(wrapper.get('[data-testid="desktop-power-save-reasons"]').text()).toContain('存在未到期定时发送（2 项）')

    // Push update on lock -> immediately shows released lease count 0
    statusListener({
      enabled: true,
      holding: false,
      blockerCount: 0,
      state: 'locked',
      reasons: [],
      activeTasks: [],
      summary: '已暂停保活：应用或系统已锁定，防休眠租约已释放',
      lastCheckedAt: '2026-12-16T06:01:00.000Z',
      lastError: '',
    })
    await nextTick()
    expect(wrapper.get('[data-testid="desktop-power-save-badge"]').text()).toBe('锁定已释放')
    expect(wrapper.get('[data-testid="desktop-power-save-lease-count"]').text()).toContain('0')
    expect(wrapper.find('[data-testid="desktop-power-save-reasons"]').exists()).toBe(false)

    // Toggle error is explicitly displayed instead of swallowed
    setPreventSleepDuringActiveTasks.mockRejectedValueOnce(new Error('写入桌面设置失败'))
    await wrapper.get('[data-testid="desktop-power-save-switch"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-testid="desktop-power-save-error"]').text()).toContain('写入桌面设置失败')

    wrapper.unmount()
    wrapper = null
    expect(unsubscribe).toHaveBeenCalledTimes(1)
  })
})
