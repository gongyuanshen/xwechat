import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useApi } from '~/composables/useApi'
import GlobalExportDialog from '~/components/GlobalExportDialog.vue'
import ChatExportJobs from '~/components/ChatExportJobs.vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { usePrivacyStore } from '~/stores/privacy'
import * as browserIncremental from '~/lib/chat/browser-incremental-export'

const wrappers = []
let originalClient
const errorNotice = { props: ['message'], template: '<div role="alert">{{ message }}</div>' }
const render = (component, props) => {
  const wrapper = mount(component, { props, global: { stubs: { ErrorNotice: errorNotice } } })
  wrappers.push(wrapper)
  return wrapper
}
const button = (wrapper, text) => wrapper.findAll('button').find(node => node.text() === text)
const job = (status, extra = {}) => ({
  exportId: 'x1', account: 'account-a', background: true, status, createdAt: 1760000000,
  options: { format: 'weclone_csv' }, ...extra,
})
const result = (jobs = [], concurrency = 1) => ({ jobs, concurrency })
const deferred = () => {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

beforeEach(() => {
  originalClient = process.client
  process.client = false
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('useApi', useApi)
  for (const [name, value] of Object.entries({ computed, onBeforeUnmount, onMounted, watch })) vi.stubGlobal(name, value)
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  process.client = originalClient
  vi.restoreAllMocks()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('后台聊天导出任务', () => {
  it('并发配置损坏时，没有默认替换值，且只有明确保存才恢复调度', async () => {
    let concurrency = null
    const request = vi.fn(async (_url, options) => {
      if (options.method === 'PATCH') {
        concurrency = options.body.concurrency
        return { concurrency }
      }
      if (concurrency === null) return options.onResponseError({ response: {
        status: 409, _data: { detail: { code: 'chat_export_queue_settings_invalid', message: '并发设置已损坏' } },
      } })
      return result([job('paused')], concurrency)
    })
    vi.stubGlobal('$fetch', request)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.text()).toContain('并发设置已损坏')
    expect(wrapper.text()).toContain('可能启动已经入队的任务')
    const submit = button(wrapper, '保存并恢复调度')
    expect(submit.element.disabled).toBe(true)
    await wrapper.get('form').trigger('submit')
    expect(request).toHaveBeenCalledTimes(1)
    await wrapper.get('form select').setValue('3')
    expect(request).toHaveBeenCalledTimes(1)
    expect(submit.element.disabled).toBe(false)
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(request).toHaveBeenNthCalledWith(2, '/chat/exports/queue', expect.objectContaining({
      method: 'PATCH', retry: 0, body: { concurrency: 3 },
    }))
    expect(request).toHaveBeenNthCalledWith(3, '/chat/exports', expect.objectContaining({
      query: { account: 'account-a', background: true },
    }))
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.get('select').element.value).toBe('3')
    expect(wrapper.text()).toContain('已暂停')
  })

  it('并发配置读不到时只报错，不开放替换，也不请求写入', async () => {
    const request = vi.fn().mockRejectedValue(Object.assign(new Error('无法读取后台导出并发设置'), {
      code: 'chat_export_queue_settings_unreadable',
    }))
    vi.stubGlobal('$fetch', request)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.text()).toContain('无法读取后台导出并发设置')
    expect(wrapper.find('form').exists()).toBe(false)
    expect(request).toHaveBeenCalledTimes(1)
    expect(request.mock.calls[0][0]).toBe('/chat/exports')
  })

  it('备份微信账号不读取聊天队列；导出任务只显示当前账号的聊天队列', async () => {
    const store = useChatAccountsStore()
    store.selectedAccount = 'account-a'
    vi.spyOn(store, 'ensureLoaded').mockResolvedValue()
    const request = vi.fn().mockResolvedValue(result())
    vi.stubGlobal('$fetch', request)
    const wrapper = render(GlobalExportDialog, { open: true })
    expect(wrapper.text()).toContain('归档内容')
    expect(wrapper.text()).toContain('备份微信账号')
    expect(wrapper.text()).toContain('开始导出')
    expect(request).not.toHaveBeenCalled()
    await wrapper.setProps({ queueOnly: true })
    expect(wrapper.text()).toContain('聊天导出任务')
    await flushPromises()
    expect(request).toHaveBeenCalledWith('/chat/exports', expect.objectContaining({
      query: { account: 'account-a', background: true }, retry: 0,
    }))
    expect(wrapper.text()).toContain('当前账号还没有后台导出任务')
    expect(wrapper.text()).not.toContain('开始导出')
    expect(wrapper.text()).not.toContain('归档内容')
  })

  it('限制暂停、继续、取消和下载操作，确认后台回应后刷新', async () => {
    let status = 'queued'
    let concurrency = 1
    const request = vi.fn(async (url, options) => {
      if (options.method === 'PATCH') concurrency = options.body.concurrency
      if (url.endsWith('/pause')) status = 'paused'
      if (url.endsWith('/resume')) status = 'running'
      if (options.method === 'DELETE') status = 'cancelled'
      if (url === '/chat/exports') return result([
        job(status),
        job('finalizing', { exportId: 'x2' }),
        job('done', { exportId: 'x3', zipReady: true, fileName: 'local.zip' }),
        job('cancelling', { exportId: 'x4' }),
      ], concurrency)
      return { concurrency }
    })
    vi.stubGlobal('$fetch', request)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.findAll('li')[1].findAll('button')).toHaveLength(0)
    expect(wrapper.findAll('li')[3].findAll('button')).toHaveLength(0)
    expect(wrapper.text()).toContain('正在取消')
    expect(wrapper.text()).toContain('local.zip')
    expect(wrapper.get('a[download]').attributes('href')).toBe('/api/chat/exports/x3/download?account=account-a')

    await wrapper.get('select').setValue('4')
    await flushPromises()
    expect(request).toHaveBeenCalledWith('/chat/exports/queue', expect.objectContaining({ method: 'PATCH', body: { concurrency: 4 }, retry: 0 }))
    expect(wrapper.get('select').element.value).toBe('4')

    await button(wrapper, '暂停').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已暂停')
    expect(request).toHaveBeenCalledWith('/chat/exports/x1/pause', expect.objectContaining({
      method: 'POST', query: { account: 'account-a' }, retry: 0,
    }))
    await button(wrapper, '继续').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('导出中')
    expect(request).toHaveBeenCalledWith('/chat/exports/x1/resume', expect.objectContaining({
      method: 'POST', query: { account: 'account-a' }, retry: 0,
    }))
    await button(wrapper, '取消任务').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已取消')
    expect(request).toHaveBeenCalledWith('/chat/exports/x1', expect.objectContaining({
      method: 'DELETE', query: { account: 'account-a' }, retry: 0,
    }))
  })

  it('切换账号即中止旧请求，迟到的旧结果不显示', async () => {
    const previous = deferred()
    const request = vi.fn((url, options) => options.query.account === 'account-a'
      ? previous.promise
      : Promise.resolve(result([job('paused', { account: 'account-b', options: { format: 'json' } })])))
    vi.stubGlobal('$fetch', request)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    const oldSignal = request.mock.calls[0][1].signal
    await wrapper.setProps({ account: 'account-b' })
    expect(oldSignal.aborted).toBe(true)
    previous.resolve(result([job('running')]))
    await flushPromises()
    expect(wrapper.text()).toContain('JSON 导出')
    expect(wrapper.text()).not.toContain('WeClone')
    expect(wrapper.text()).not.toContain('导出中')
  })

  it('拒绝服务端返回的其他账号记录，不将其显示为正常空队列', async () => {
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue(result([job('done', { account: 'other', zipReady: true })])))
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('其他账号')
    expect(wrapper.find('a[download]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('还没有后台导出任务')
  })

  it('暂停请求被拒绝时展示错误，任务仍显示后台确认的运行状态', async () => {
    const request = vi.fn(async (url) => {
      if (url.endsWith('/pause')) throw new Error('归档已进入提交阶段')
      return result([job('running')])
    })
    vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.stubGlobal('$fetch', request)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    await button(wrapper, '暂停').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('归档已进入提交阶段')
    expect(wrapper.text()).toContain('导出中')
    expect(wrapper.text()).not.toContain('已暂停')
    expect(request.mock.calls.filter(([url]) => url.endsWith('/pause'))).toHaveLength(1)
  })

  it('隐私模式隐藏任务错误内的账号、路径和未脱敏归档，已脱敏结果仍可下载', async () => {
    usePrivacyStore().privacyMode = true
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue(result([
      job('error', { error: 'G:/Account A/file account-a secret', zipPath: 'G:/Account A/file', fileName: 'secrets.zip' }),
      job('done', { exportId: 'x2', zipReady: true }),
      job('done', { exportId: 'x3', zipReady: true, options: { format: 'json', privacyMode: true } }),
    ])))
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.text()).not.toMatch(/Account A|account-a|secret/)
    expect(wrapper.text()).toContain('隐私模式已隐藏这份未脱敏的归档下载')
    expect(wrapper.findAll('a[download]')).toHaveLength(1)
    expect(wrapper.get('a[download]').attributes('href')).toContain('/x3/')
  })

  it('已确认的桌面目录显示原保存位置，不提供浏览器写入或 ZIP 下载；隐私模式隐藏路径', async () => {
    const privacy = usePrivacyStore()
    const directory = 'G:\\私密目录\\聊天增量'
    const picker = vi.fn()
    vi.stubGlobal('wechatDesktop', { chooseDirectory: picker })
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue(result([
      job('done', { folderReady: true, folderPath: directory, options: { format: 'json', outputMode: 'folder' } }),
      job('error', { exportId: 'x2', folderReady: false, folderPath: 'G:\\未完成', options: { format: 'json', outputMode: 'folder' } }),
      job('done', { exportId: 'x3', folderReady: false, folderUnavailable: true, folderPath: '', options: { format: 'json', outputMode: 'folder' } }),
      job('done', { exportId: 'x4', folderReady: false, folderUnavailable: false, options: { format: 'json', outputMode: 'folder' } }),
    ])))
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    const [saved, failed, unavailable, browser] = wrapper.findAll('li')
    expect(saved.text()).toContain('增量目录已更新')
    expect(saved.text()).toContain(directory)
    expect(failed.text()).not.toContain('增量目录已更新')
    expect(failed.text()).not.toContain('未完成')
    expect(unavailable.text()).toContain('任务已完成，原保存目录已不可用。')
    expect(browser.text()).not.toContain('原保存目录已不可用')
    expect(wrapper.find('a[download]').exists()).toBe(false)
    expect(button(wrapper, '选择目录并保存')).toBeUndefined()
    expect(picker).not.toHaveBeenCalled()

    privacy.privacyMode = true
    await wrapper.vm.$nextTick()
    expect(saved.text()).toContain('增量目录已更新')
    expect(saved.text()).not.toContain(directory)
    expect(unavailable.text()).toContain('任务已完成，原保存目录已不可用。')
  })

  it('即时创建和进度查询不自动重试，关闭面板可以取消查询', async () => {
    const request = vi.fn()
    vi.stubGlobal('$fetch', request)
    const api = useApi()
    const { signal } = new AbortController()
    await api.createChatExport({ account: 'account-a' })
    await api.getChatExport('x1', { signal })
    expect(request).toHaveBeenNthCalledWith(1, '/chat/exports', expect.objectContaining({ method: 'POST', retry: 0 }))
    expect(request).toHaveBeenNthCalledWith(2, '/chat/exports/x1', expect.objectContaining({ signal, retry: 0 }))
  })

  it('后台创建明确传入标识，网络错误不自动重发', async () => {
    const request = vi.fn().mockResolvedValue({ job: job('queued') })
    vi.stubGlobal('$fetch', request)
    await useApi().createChatExport({ account: 'account-a', background: true, directory_layout: 'by-conversation' })
    expect(request).toHaveBeenCalledWith('/chat/exports', expect.objectContaining({
      method: 'POST', retry: 0, body: expect.objectContaining({
        account: 'account-a', background: true, directory_layout: 'by-conversation',
      }),
    }))
  })

  it('待保存的目录只在用户点击时调起读写选择器，切换账号中止旧保存', async () => {
    const previous = deferred()
    const pick = vi.fn().mockResolvedValue({ name: 'archive' })
    vi.stubGlobal('showDirectoryPicker', pick)
    vi.stubGlobal('navigator', { locks: {} })
    vi.stubGlobal('crypto', { subtle: {} })
    const save = vi.spyOn(browserIncremental, 'saveQueuedBrowserIncrement').mockReturnValue(previous.promise)
    vi.stubGlobal('$fetch', vi.fn(async (_url, options) => options.query.account === 'account-a'
      ? result([job('awaiting_save', { options: { format: 'json', outputMode: 'folder' } })]) : result()))
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.text()).toContain('待保存')
    expect(wrapper.text()).not.toContain('归档文件已不可用')
    expect(pick).not.toHaveBeenCalled()
    await button(wrapper, '选择目录并保存').trigger('click')
    await flushPromises()
    expect(pick).toHaveBeenCalledWith({ mode: 'readwrite' })
    expect(save).toHaveBeenCalledTimes(1)
    const request = save.mock.calls[0][0]
    expect(request).toEqual(expect.objectContaining({ account: 'account-a', exportId: 'x1', selected: { name: 'archive' } }))
    await wrapper.setProps({ account: 'account-b' })
    expect(request.signal.aborted).toBe(true)
    previous.resolve()
    await flushPromises()
    expect(wrapper.text()).not.toContain('待保存')
    expect(wrapper.text()).toContain('还没有后台导出任务')
  })

  it('浏览器没有交付目录权限时显示原因不明的选择结果，保留待保存任务', async () => {
    const pick = vi.fn().mockRejectedValue(new DOMException('fixture picker cancelled or denied', 'AbortError'))
    vi.stubGlobal('showDirectoryPicker', pick)
    vi.stubGlobal('navigator', { locks: {} })
    vi.stubGlobal('crypto', { subtle: {} })
    const save = vi.spyOn(browserIncremental, 'saveQueuedBrowserIncrement')
    const list = vi.fn().mockResolvedValue(result([job('awaiting_save', { options: { format: 'json', outputMode: 'folder' } })]))
    vi.stubGlobal('$fetch', list)
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    await button(wrapper, '选择目录并保存').trigger('click')
    await flushPromises()
    expect(pick).toHaveBeenCalledTimes(1)
    expect(save).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('未取得可用目录')
    expect(wrapper.text()).toContain('待保存')
    expect(list.mock.calls.every(([, options]) => !options.method || options.method === 'GET')).toBe(true)
  })

  it('后台任务列表为 chatlab_jsonl 展示「JSONL（流式）」格式标签', async () => {
    const privacy = usePrivacyStore()
    privacy.privacyMode = true
    vi.stubGlobal('$fetch', vi.fn().mockResolvedValue(result([
      job('done', { fileName: 'secret_chat.zip', options: { format: 'chatlab_jsonl', outputMode: 'zip' } }),
    ])))
    const wrapper = render(ChatExportJobs, { account: 'account-a' })
    await flushPromises()
    expect(wrapper.text()).toContain('JSONL（流式）')
    expect(wrapper.text()).not.toContain('secret_chat.zip')
  })
})
