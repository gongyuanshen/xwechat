import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import DiagnosticsPanel from '../components/DiagnosticsPanel.vue'
import { usePrivacyStore } from '../stores/privacy'

const originalClient = process.client
afterEach(() => { process.client = originalClient; vi.unstubAllGlobals() })

it('starts no renderer observer while off, ignores stale startup and sends duration only when enabled', async () => {
  let settingsChange, dispose, finishStatus
  const off = vi.fn()
  const recordRendererLongFrame = vi.fn()
  const observe = vi.fn(), disconnect = vi.fn()
  let deliver
  class Observer {
    static supportedEntryTypes = ['long-animation-frame']
    constructor(callback) { deliver = callback }
    observe(options) { observe(options) }
    disconnect() { disconnect() }
  }
  vi.stubGlobal('PerformanceObserver', Observer)
  vi.stubGlobal('defineNuxtPlugin', fn => fn)
  vi.stubGlobal('wechatDesktop', {
    recordRendererLongFrame,
    getPerfSamplerStatus: () => new Promise(resolve => { finishStatus = resolve }),
    onSettingsChanged(fn) { settingsChange = fn; return off },
  })
  const start = (await import('../plugins/desktop-perf.client.js')).default
  start({ vueApp: { onUnmount(fn) { dispose = fn } } })
  expect(observe).not.toHaveBeenCalled()
  settingsChange({ perfSamplerEnabled: true })
  expect(observe).toHaveBeenCalledExactlyOnceWith({ type: 'long-animation-frame' })
  finishStatus({ enabled: false }); await flushPromises()
  deliver({ getEntries: () => [{ duration: 83, scripts: ['private source URL'] }] })
  expect(recordRendererLongFrame).toHaveBeenCalledExactlyOnceWith(83)
  settingsChange({ perfSamplerEnabled: false })
  expect(disconnect).toHaveBeenCalledTimes(1)
  deliver({ getEntries: () => [{ duration: 160 }] })
  expect(recordRendererLongFrame).toHaveBeenCalledTimes(1)
  dispose()
  expect(off).toHaveBeenCalledTimes(1)
})

it('does not report export success from incomplete desktop replies', async () => {
  vi.stubGlobal('wechatDesktop', {
    getPerfSamplerStatus: async () => ({ enabled: false, sampleCount: 1, longFrameCount: 0, failed: false, startedAt: new Date(0).toISOString() }),
    exportDiagnostics: async () => ({ ok: true }),
  })
  const wrapper = mount(DiagnosticsPanel, { props: { isDesktopEnv: true },
    global: { stubs: { ErrorNotice: { props: ['message'], template: '<p>{{ message }}</p>' } } } })
  try {
    await flushPromises()
    await wrapper.get('[data-testid="diag-export-btn"]').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="diag-export-result"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="diag-export-error"]').text()).toContain('未确认文件已经保存')
  } finally { wrapper.unmount() }
})

const stopped = { enabled: false, sampleCount: 1, longFrameCount: 0, failed: false, startedAt: new Date(1000).toISOString() }

it('keeps the switch off and shows the error if the desktop does not confirm enabling', async () => {
  process.client = true
  const getPerfSamplerStatus = vi.fn().mockResolvedValue(stopped)
  vi.stubGlobal('wechatDesktop', { getPerfSamplerStatus, setPerfSamplerEnabled: async () => stopped })
  const wrapper = mount(DiagnosticsPanel, { props: { isDesktopEnv: true },
    global: { stubs: { ErrorNotice: { props: ['message'], template: '<p>{{ message }}</p>' } } } })
  try {
    await flushPromises()
    await wrapper.get('[role="switch"]').trigger('click')
    await flushPromises()
    expect(getPerfSamplerStatus).toHaveBeenCalledTimes(2)
    expect(wrapper.get('[role="switch"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-testid="perf-action-error"]').text()).toContain('未确认性能采样开关已切换')
  } finally { wrapper.unmount() }
})

it('keeps the newer sampler failure when a slow startup read finishes last', async () => {
  process.client = true
  let finish, changed
  vi.stubGlobal('wechatDesktop', {
    getPerfSamplerStatus: vi.fn().mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
      .mockResolvedValueOnce({ ...stopped, failed: true }),
    onSettingsChanged(fn) { changed = fn; return vi.fn() },
  })
  const wrapper = mount(DiagnosticsPanel, { props: { isDesktopEnv: true },
    global: { stubs: { ErrorNotice: { props: ['message'], template: '<p>{{ message }}</p>' } } } })
  try {
    changed({ perfSamplerEnabled: false }); await flushPromises()
    finish({ ...stopped, enabled: true }); await flushPromises()
    expect(wrapper.get('[role="switch"]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-testid="perf-status-card"]').text()).toContain('采样失败')
  } finally { wrapper.unmount() }
})

it('masks native save paths, reports missing backend and does not carry a receipt into a new capture', async () => {
  process.client = true
  const privacy = usePrivacyStore()
  privacy.set(true)
  const saved = { ok: true, bytes: 500, backendIncluded: false, path: 'C:\\Users\\PRIVATE\\test.json' }
  vi.stubGlobal('wechatDesktop', {
    getPerfSamplerStatus: async () => stopped,
    exportPerfReport: async () => saved,
    exportDiagnostics: async () => ({ ...saved, path: 'C:\\Users\\PRIVATE\\test.zip' }),
    setPerfSamplerEnabled: async () => ({ ...stopped, enabled: true, startedAt: new Date(2000).toISOString() }),
  })
  const wrapper = mount(DiagnosticsPanel, { props: { isDesktopEnv: true } })
  try {
    await flushPromises()
    for (const name of ['perf', 'diag']) {
      await wrapper.get(`[data-testid="${name}-export-btn"]`).trigger('click'); await flushPromises()
      const receipt = wrapper.get(`[data-testid="${name}-export-result"]`)
      expect(receipt.get('.privacy-blur').text()).toContain('PRIVATE')
      expect(receipt.text()).toContain('后端诊断不可用')
    }
    await wrapper.get('[role="switch"]').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="perf-export-result"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diag-export-result"]').exists()).toBe(true)
    window.wechatDesktop.exportDiagnostics = async () => ({ canceled: true })
    await wrapper.get('[data-testid="diag-export-btn"]').trigger('click'); await flushPromises()
    expect(wrapper.find('[data-testid="diag-export-result"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="diag-export-error"]').exists()).toBe(false)
  } finally { privacy.set(false); wrapper.unmount() }
})
