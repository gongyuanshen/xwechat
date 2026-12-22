import { flushPromises, mount } from '@vue/test-utils'
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import DesktopTitleBar from '../components/DesktopTitleBar.vue'
import { useThemeStore } from '../stores/theme'

let view
beforeEach(() => {
  process.client = true
  for (const [name, fn] of Object.entries({ computed, onBeforeUnmount, onMounted, watch })) vi.stubGlobal(name, fn)
})
afterEach(() => {
  view?.unmount()
  delete window.wechatDesktop
  delete process.client
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('applies the stored theme once per mounted native title bar, not once per app or sidebar init', async () => {
  const setTitleBarTheme = vi.fn().mockResolvedValue(true)
  window.wechatDesktop = { windowControlsMode: 'overlay', setTitleBarTheme }
  localStorage.setItem('ui.theme', 'dark')
  const store = useThemeStore()
  store.init()
  expect(document.documentElement.dataset.theme).toBe('dark')
  expect(setTitleBarTheme).not.toHaveBeenCalled()
  view = mount(DesktopTitleBar)
  store.init()
  await flushPromises()
  expect(setTitleBarTheme.mock.calls).toEqual([['dark']])
  store.toggle()
  await flushPromises()
  expect(setTitleBarTheme.mock.calls).toEqual([['dark'], ['light']])
  expect(view.find('[role="alert"]').exists()).toBe(false)
})

it('surfaces an IPC rejection or a negative native receipt and clears it only after success', async () => {
  const denied = new Error('此接口只允许受信任的桌面窗口调用')
  const log = vi.spyOn(console, 'error').mockImplementation(() => {})
  const setTitleBarTheme = vi.fn().mockRejectedValueOnce(denied).mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  window.wechatDesktop = { windowControlsMode: 'overlay', isSessionWindow: true, setTitleBarTheme }
  const store = useThemeStore()
  view = mount(DesktopTitleBar)
  await flushPromises()
  expect(view.get('[role="alert"]').text()).toBe('标题栏主题同步失败')
  expect(log).toHaveBeenCalledWith(expect.stringContaining('DesktopTitleBar'), denied)
  store.toggle()
  await flushPromises()
  expect(view.get('[role="alert"]').text()).toBe('标题栏主题未应用')
  store.toggle()
  await flushPromises()
  expect(view.find('[role="alert"]').exists()).toBe(false)
})

it('does not let a late rejection override the current theme', async () => {
  const pending = Promise.withResolvers()
  const setTitleBarTheme = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValueOnce(true)
  window.wechatDesktop = { windowControlsMode: 'overlay', setTitleBarTheme }
  view = mount(DesktopTitleBar)
  useThemeStore().toggle()
  await flushPromises()
  pending.reject(new Error('previous theme failed'))
  await flushPromises()
  expect(setTitleBarTheme).toHaveBeenCalledTimes(2)
  expect(view.find('[role="alert"]').exists()).toBe(false)
})
