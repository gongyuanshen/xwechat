import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { usePrivacyStore } from '../stores/privacy'
import DecryptPage from '../pages/decrypt.vue'

const api = vi.hoisted(() => ({
  getPlatformCapabilities: vi.fn(), getKeys: vi.fn(), getSavedKeys: vi.fn(), getImageKey: vi.fn(),
}))
vi.mock('~/composables/useApi', () => ({ useApi: () => api }))

let wrapper
const originalClient = process.client
beforeEach(() => {
  vi.stubGlobal('ref', ref)
  setActivePinia(createPinia())
  process.client = true
  sessionStorage.clear()
  localStorage.clear()
  vi.resetAllMocks()
  api.getPlatformCapabilities.mockResolvedValue({ platform: 'windows' })
})
afterEach(() => {
  wrapper?.unmount()
  process.client = originalClient
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const mountPage = async () => {
  wrapper = mount(DecryptPage, { global: { stubs: {
    Stepper: true,
    ErrorNotice: { props: ['message'], template: '<p role="alert">{{ message }}</p>' },
    GuideDialog: {
      props: ['open', 'title', 'description', 'note'], emits: ['primary'],
      template: '<div v-if="open" role="dialog">{{ title }} {{ description }} {{ note }}<button @click="$emit(\'primary\')">开始扫描</button></div>'
    },
  } } })
  await flushPromises()
  return wrapper.findAll('button').find(button => button.text() === '一键获取数据库密钥')
}

test('a directory-only handoff fills the field once without requesting credentials or logging the path', async () => {
  const log = vi.spyOn(console, 'info')
  const privacy = usePrivacyStore()
  privacy.set(true)
  sessionStorage.setItem('selectedAccount', JSON.stringify({ data_dir: 'D:\\data\\private-directory' }))
  await mountPage()
  expect(wrapper.get('#dbPath').element.value).toBe('D:\\data\\private-directory\\db_storage')
  expect(wrapper.get('#dbPath').classes()).toContain('privacy-blur')
  privacy.set(false)
  await nextTick()
  expect(wrapper.get('#dbPath').classes()).not.toContain('privacy-blur')
  expect(sessionStorage.getItem('selectedAccount')).toBeNull()
  expect(api.getKeys).not.toHaveBeenCalled()
  expect(api.getSavedKeys).not.toHaveBeenCalled()
  expect(api.getImageKey).not.toHaveBeenCalled()
  expect(JSON.stringify(log.mock.calls)).not.toContain('private-directory')
})

test('manual input is collapsed and masked; invalid input reopens the field without submitting', async () => {
  await mountPage()
  const field = wrapper.get('#key')
  const details = field.element.closest('details')
  expect(details.open).toBe(false)
  expect(field.attributes('type')).toBe('password')
  await wrapper.get('#dbPath').setValue('D:\\data\\private-directory\\db_storage')
  await field.setValue('g'.repeat(64))
  await wrapper.get('form').trigger('submit')
  expect(details.open).toBe(true)
  expect(wrapper.text()).toContain('有效的十六进制字符串')
  expect(wrapper.text()).not.toContain('g'.repeat(64))
  expect(api.getKeys).not.toHaveBeenCalled()
})

test('stream failures surface locally without logging the event URL or malformed payload', async () => {
  const info = vi.spyOn(console, 'info').mockImplementation(() => {})
  const error = vi.spyOn(console, 'error').mockImplementation(() => {})
  const logDebug = vi.fn()
  const stream = { close: vi.fn() }
  vi.stubGlobal('wechatDesktop', { logDebug })
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('EventSource', class {
    constructor(url) { stream.url = url; return stream }
  })
  await mountPage()
  await wrapper.get('#dbPath').setValue('D:\\private-path\\db_storage')
  await wrapper.get('#key').setValue('a'.repeat(64))
  await wrapper.get('form').trigger('submit')
  await stream.onmessage({ data: 'private-payload' })
  await nextTick()
  expect(wrapper.text()).toContain('数据库进度消息处理失败')
  stream.onerror({ target: stream })
  await nextTick()
  expect(wrapper.text()).toContain('SSE连接中断')
  expect(stream.close).toHaveBeenCalledOnce()
  expect(JSON.stringify([info.mock.calls, error.mock.calls, logDebug.mock.calls])).not.toMatch(/private-path|private-payload|a{64}/)
})

test('a failed preparation request shows the error locally without logging account or directory', async () => {
  const log = vi.spyOn(console, 'info').mockImplementation(() => {})
  const failure = vi.spyOn(console, 'error').mockImplementation(() => {})
  const logDebug = vi.fn()
  vi.stubGlobal('wechatDesktop', { logDebug })
  sessionStorage.setItem('selectedAccount', JSON.stringify({ data_dir: 'D:\\private-source', account_name: 'private-account' }))
  api.getSavedKeys.mockRejectedValue(new Error('private-source read error'))
  api.getImageKey.mockRejectedValue(new Error('private-account read error'))
  await mountPage()
  expect(api.getSavedKeys).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('读取已保存密钥失败')
  expect(logDebug).toHaveBeenCalledWith('decrypt-page', 'prefill:error', {})
  expect(JSON.stringify([log.mock.calls, failure.mock.calls, logDebug.mock.calls])).not.toMatch(/private-source|private-account/)
})

test('a slow platform check cannot consume another selection or overwrite a manual path', async () => {
  let finish
  api.getPlatformCapabilities.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  sessionStorage.setItem('selectedAccount', JSON.stringify({ data_dir: 'D:\\first', account_name: 'fixture-a' }))
  await mountPage()
  expect(sessionStorage.getItem('selectedAccount')).toBeNull()
  await wrapper.get('#dbPath').setValue('D:\\manual\\db_storage')
  const later = JSON.stringify({ data_dir: 'D:\\later' })
  sessionStorage.setItem('selectedAccount', later)
  finish({ platform: 'windows' })
  await flushPromises()
  expect(wrapper.get('#dbPath').element.value).toBe('D:\\manual\\db_storage')
  expect(sessionStorage.getItem('selectedAccount')).toBe(later)
  expect(api.getSavedKeys).not.toHaveBeenCalled()
  expect(api.getImageKey).not.toHaveBeenCalled()
})

test('a malformed directory handoff is removed and reported without echoing private data', async () => {
  const log = vi.spyOn(console, 'error')
  const debug = vi.spyOn(console, 'info')
  sessionStorage.setItem('selectedAccount', 'invalid-private-directory')
  await mountPage()
  expect(wrapper.get('[role="alert"]').text()).toContain('请重新选择')
  expect(sessionStorage.getItem('selectedAccount')).toBeNull()
  expect([...log.mock.calls, ...debug.mock.calls].flat().join(' ')).not.toContain('invalid-pr')
  expect(wrapper.text()).not.toContain('private-directory')
  expect(api.getKeys).not.toHaveBeenCalled()
})

test('offline page hides Hook guidance and shows an inline missing-path error', async () => {
  const acquire = await mountPage()
  expect(wrapper.text()).toContain('离线模式')
  expect(wrapper.text()).not.toContain('Hook')
  await acquire.trigger('click')
  expect(wrapper.get('[role="alert"]').text()).toContain('db_storage')
  expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
})

test('offline page submits the specified database path and displays a verified pure-scan result', async () => {
  api.getKeys.mockResolvedValue({ status: 0, data: { method: 'pure_memory', db_key: 'a'.repeat(64) } })
  const acquire = await mountPage()
  await wrapper.get('#dbPath').setValue('D:\\xwechat_files\\wxid_test\\db_storage')
  await acquire.trigger('click')
  expect(wrapper.get('[role="dialog"]').text()).not.toMatch(/Hook|重启/)
  await wrapper.get('[role="dialog"] button').trigger('click')
  await flushPromises()
  expect(wrapper.get('#key').element.value).toBe('a'.repeat(64))
  expect(wrapper.text()).toContain('通过纯源码内存扫描获取，并通过数据库验证')
  expect(api.getKeys).toHaveBeenCalledWith(expect.objectContaining({ key_mode: 'pure_memory', db_storage_path: 'D:\\xwechat_files\\wxid_test\\db_storage' }))
})

test('platform detection failure stays visible and acquisition explicitly retries before scanning', async () => {
  api.getPlatformCapabilities.mockRejectedValueOnce(new Error('capabilities unavailable'))
  const acquire = await mountPage()
  expect(wrapper.get('[role="alert"]').text()).toContain('capabilities unavailable')
  expect(acquire.element.disabled).toBe(false)
  expect(wrapper.text()).not.toContain('正在检测系统')
  expect(api.getKeys).not.toHaveBeenCalled()
  await wrapper.get('#dbPath').setValue('D:\\xwechat_files\\wxid_test\\db_storage')
  await acquire.trigger('click')
  await flushPromises()
  expect(api.getPlatformCapabilities).toHaveBeenCalledTimes(2)
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.get('[role="dialog"]').text()).toContain('获取前请确认微信已登录')
  expect(api.getKeys).not.toHaveBeenCalled()
})

test('repeated platform detection failure never starts a key request', async () => {
  api.getPlatformCapabilities.mockRejectedValue(new Error('capabilities still unavailable'))
  const acquire = await mountPage()
  await wrapper.get('#dbPath').setValue('D:\\xwechat_files\\wxid_test\\db_storage')
  await acquire.trigger('click')
  await flushPromises()
  expect(api.getPlatformCapabilities).toHaveBeenCalledTimes(2)
  expect(wrapper.get('[role="alert"]').text()).toContain('capabilities still unavailable')
  expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
  expect(api.getKeys).not.toHaveBeenCalled()
  expect(acquire.element.disabled).toBe(false)
})

test('image step exposes a retry after capability failure and enables only an affirmative capability', async () => {
  api.getPlatformCapabilities.mockRejectedValueOnce(new Error('scan resources unavailable'))
    .mockResolvedValue({ platform: 'windows', image_key_memory_scan: true })
  await mountPage()
  wrapper.vm.$.setupState.currentStep = 1
  await nextTick()
  const unavailable = wrapper.get('[data-testid="image-key-memory-scan-unavailable"]')
  expect(unavailable.text()).toContain('scan resources unavailable')
  expect(wrapper.findAll('button').find(button => button.text() === '扫描资源不可用').element.disabled).toBe(true)
  await unavailable.get('button').trigger('click')
  await flushPromises()
  expect(api.getPlatformCapabilities).toHaveBeenCalledTimes(2)
  expect(wrapper.find('[data-testid="image-key-memory-scan-unavailable"]').exists()).toBe(false)
  expect(wrapper.findAll('button').find(button => button.text() === '扫描微信内存').element.disabled).toBe(false)
})

test('a Windows response without the scan capability does not implicitly enable image scanning', async () => {
  await mountPage()
  wrapper.vm.$.setupState.currentStep = 1
  await nextTick()
  expect(wrapper.findAll('button').find(button => button.text() === '扫描资源不可用').element.disabled).toBe(true)
  expect(wrapper.get('[data-testid="image-key-memory-scan-unavailable"]').text()).toContain('后端未提供图片密钥扫描能力，请检查后端能力检测结果。')
})
