import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { effectScope, ref } from 'vue'
import { createHash, webcrypto } from 'node:crypto'
import ChatExportDialog from '../components/chat/ChatExportDialog.vue'
import { useChatExport } from '../composables/chat/useChatExport'
import * as browserIncremental from '../lib/chat/browser-incremental-export'

const scopes = []
afterEach(() => { scopes.splice(0).forEach(scope => scope.stop()) })

function setup({ types = ['link'], privacy = false, transcribe = false, available = true } = {}) {
  const api = {
    createChatExport: vi.fn().mockImplementation(({ privacy_mode }) =>
      Promise.resolve(exportReceipt({ options: { privacyMode: privacy_mode }, status: 'queued' }))),
    getVoiceTranscriptionStatus: vi.fn().mockResolvedValue({ available, reason: '请先下载模型' }),
    getChatExportTargets: vi.fn().mockResolvedValue({ targets: [] }),
  }
  const scope = effectScope()
  scopes.push(scope)
  const selectedAccount = ref('test-account')
  const privacyMode = ref(privacy)
  const state = scope.run(() => useChatExport({ api, apiBase: ref(''), contacts: ref([]),
    selectedAccount, selectedContact: ref(null), privacyMode }))
  state.exportSelectedUsernames.value = ['friend']
  state.exportFolderHandle.value = {}
  state.exportMessageTypes.value = types
  state.exportTranscribeVoice.value = transcribe
  return { state, api, selectedAccount, privacyMode, scope }
}

const deferred = () => {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

const zipJob = id => ({ exportId: id, status: 'done', zipPath: id + '.zip', options: { outputMode: 'zip' } })

const exportReceipt = (changes = {}) => ({
  status: 'success',
  job: {
    exportId: 'a123456789ab', account: 'test-account', status: 'running',
    background: false, options: { privacyMode: false }, ...changes,
  },
})

const browserZipTarget = () => {
  const writable = { write: vi.fn().mockResolvedValue(), close: vi.fn().mockResolvedValue(), abort: vi.fn().mockResolvedValue() }
  const handle = { getFileHandle: vi.fn().mockResolvedValue({ createWritable: vi.fn().mockResolvedValue(writable) }) }
  return { handle, writable }
}

describe('立即浏览器 ZIP 保存归属', () => {
  it('账号切换中止旧下载，迟到的旧响应不碰目录或新任务状态', async () => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    const firstDownload = deferred()
    const secondDownload = deferred()
    const fetch = vi.fn().mockReturnValueOnce(firstDownload.promise).mockReturnValueOnce(secondDownload.promise)
    vi.stubGlobal('fetch', fetch)
    const { state, selectedAccount } = setup({ types: ['text'] })
    const first = browserZipTarget(), second = browserZipTarget()
    try {
      state.exportFolderHandle.value = first.handle
      state.exportJob.value = zipJob('old')
      const oldSave = state.saveExportToSelectedFolder()
      expect(fetch).toHaveBeenCalledTimes(1)
      selectedAccount.value = 'second-account'
      state.exportFolderHandle.value = second.handle
      state.exportJob.value = zipJob('new')
      const newSave = state.saveExportToSelectedFolder()
      firstDownload.resolve(new Response('old'))
      await oldSave
      expect(first.handle.getFileHandle).not.toHaveBeenCalled()
      expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
      expect(state.exportSaveBusy.value).toBe(true)
      expect(state.exportSaveState.value).toBe('saving')
      expect(state.exportSaveMsg.value).toBe('')
      secondDownload.resolve(new Response('new'))
      await newSave
      expect(second.handle.getFileHandle).toHaveBeenCalledWith('new.zip', { create: true })
      expect(second.writable.close).toHaveBeenCalledTimes(1)
      expect(state.exportSaveMsg.value).toContain('new.zip')
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('写入中的页面销毁会中止写流，不关闭提交 ZIP', async () => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    const fetch = vi.fn().mockResolvedValue(new Response('fixture zip bytes'))
    vi.stubGlobal('fetch', fetch)
    const { state, scope } = setup({ types: ['text'] })
    const { handle, writable } = browserZipTarget()
    const writing = deferred()
    writable.write.mockReturnValueOnce(writing.promise)
    try {
      state.exportFolderHandle.value = handle
      state.exportJob.value = zipJob('in-progress')
      const saving = state.saveExportToSelectedFolder()
      await vi.waitFor(() => expect(writable.write).toHaveBeenCalledTimes(1))
      scope.stop()
      writing.resolve()
      await saving
      expect(writable.close).not.toHaveBeenCalled()
      expect(writable.abort).toHaveBeenCalledTimes(1)
      expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
      expect(state.exportSaveMsg.value).toBe('')
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('旧账号的取消回包不会重灌已完成 ZIP，也不会读取旧任务', async () => {
    const { state, api, selectedAccount } = setup({ types: ['text'] })
    const cancellation = deferred()
    api.cancelChatExport = vi.fn().mockReturnValue(cancellation.promise)
    api.getChatExport = vi.fn().mockResolvedValue({ job: zipJob('old') })
    state.exportJob.value = { ...zipJob('old'), status: 'running' }
    const cancelling = state.cancelCurrentExport()
    selectedAccount.value = 'second-account'
    state.exportJob.value = zipJob('new')
    cancellation.resolve()
    await cancelling
    expect(api.getChatExport).not.toHaveBeenCalled()
    expect(state.exportJob.value.exportId).toBe('new')
  })

  it('非脱敏 ZIP 下载在开启隐私模式后停止，且没有自动重试', async () => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    const response = deferred()
    const fetch = vi.fn().mockReturnValue(response.promise)
    vi.stubGlobal('fetch', fetch)
    const { state, privacyMode } = setup({ types: ['text'] })
    const { handle } = browserZipTarget()
    try {
      state.exportFolderHandle.value = handle
      state.exportJob.value = zipJob('unredacted')
      const saving = state.saveExportToSelectedFolder()
      privacyMode.value = true
      response.resolve(new Response('unredacted'))
      await saving
      expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
      expect(handle.getFileHandle).not.toHaveBeenCalled()
      expect(state.exportSaveError.value).toContain('隐私模式')
      privacyMode.value = false
      await Promise.resolve()
      expect(fetch).toHaveBeenCalledTimes(1)
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('原生写流已经开始关闭时不假装回滚，也不发布旧账号的保存成功', async () => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('fixture zip bytes')))
    const { state, selectedAccount } = setup({ types: ['text'] })
    const { handle, writable } = browserZipTarget()
    const closing = deferred()
    writable.close.mockReturnValueOnce(closing.promise)
    try {
      state.exportFolderHandle.value = handle
      state.exportJob.value = zipJob('closing')
      const saving = state.saveExportToSelectedFolder()
      await vi.waitFor(() => expect(writable.close).toHaveBeenCalledTimes(1))
      selectedAccount.value = 'second-account'
      closing.resolve()
      await saving
      expect(writable.abort).not.toHaveBeenCalled()
      expect(state.exportSaveState.value).toBe('idle')
      expect(state.exportSaveMsg.value).toBe('')
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('ZIP 写入失败后换目录仍能手动保存，不自动重复下载', async () => {
    const wasClient = process.client
    process.client = true
    const oldTarget = browserZipTarget()
    oldTarget.writable.write.mockRejectedValueOnce(new Error('fixture write failed'))
    const newTarget = browserZipTarget()
    vi.stubGlobal('showDirectoryPicker', vi.fn().mockResolvedValue(newTarget.handle))
    const fetch = vi.fn().mockImplementation(() => Promise.resolve(new Response('fixture zip bytes')))
    vi.stubGlobal('fetch', fetch)
    const { state } = setup({ types: ['text'] })
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
      global: { stubs: { ErrorNotice: true } },
    })
    try {
      state.exportFolderHandle.value = oldTarget.handle
      state.exportFolder.value = '浏览器目录：first'
      state.exportJob.value = { ...zipJob('retry'), zipPath: 'C:\\server-profile\\account\\retry.zip' }
      await state.saveExportToSelectedFolder()
      expect(oldTarget.writable.abort).toHaveBeenCalledTimes(1)
      const result = wrapper.get('.chat-export-result')
      expect(wrapper.get('.chat-export-task-status').text()).toBe('保存失败')
      expect(result.get('strong').text()).toBe('ZIP 文件已生成')
      expect(result.classes()).not.toContain('chat-export-result--success')
      expect(result.get('.chat-export-repair-button').text()).toBe('重试写入目录')
      expect(result.text()).toContain('浏览器目录：first')
      expect(result.text()).not.toContain('浏览器目录：浏览器目录：')
      expect(result.text()).not.toContain('server-profile')
      await state.chooseExportFolder()
      await wrapper.vm.$nextTick()
      expect(fetch).toHaveBeenCalledTimes(1)
      await wrapper.findAll('button').find(button => button.text() === '保存到目录').trigger('click')
      await vi.waitFor(() => expect(state.exportSaveState.value).toBe('success'))
      expect(newTarget.handle.getFileHandle).toHaveBeenCalledWith('retry.zip', { create: true })
      expect(fetch.mock.calls[0][1].signal).not.toBe(fetch.mock.calls[1][1].signal)
      expect(wrapper.get('.chat-export-task-status').text()).toBe('已完成')
      state.closeExportModal()
      state.openExportModal()
      await wrapper.vm.$nextTick()
      expect(state.exportSaveState.value).toBe('success')
      expect(fetch).toHaveBeenCalledTimes(2)
    } finally {
      wrapper.unmount()
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('ZIP 在更换目录时完成会等待选择结果，随后只自动保存一次', async () => {
    const wasClient = process.client
    process.client = true
    const previous = browserZipTarget(), chosen = browserZipTarget()
    const picker = deferred()
    vi.stubGlobal('showDirectoryPicker', vi.fn().mockReturnValue(picker.promise))
    const fetch = vi.fn().mockResolvedValue(new Response('fixture zip bytes'))
    vi.stubGlobal('fetch', fetch)
    const { state } = setup({ types: ['text'] })
    try {
      state.exportFolderHandle.value = previous.handle
      const selecting = state.chooseExportFolder()
      state.exportJob.value = zipJob('ready-while-picking')
      await Promise.resolve()
      expect(fetch).not.toHaveBeenCalled()
      picker.resolve(chosen.handle)
      await selecting
      await vi.waitFor(() => expect(state.exportSaveState.value).toBe('success'))
      expect(previous.handle.getFileHandle).not.toHaveBeenCalled()
      expect(chosen.handle.getFileHandle.mock.calls).toEqual([['ready-while-picking.zip', { create: true }]])
      expect(chosen.writable.close).toHaveBeenCalledTimes(1)
      expect(fetch).toHaveBeenCalledTimes(1)
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })
})

describe('即时导出进度归属', () => {
  let originalClient
  let streams
  beforeEach(() => {
    originalClient = process.client
    process.client = true
    streams = []
    vi.useFakeTimers()
    vi.stubGlobal('EventSource', class {
      close = vi.fn()
      constructor() { streams.push(this) }
    })
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    process.client = originalClient
  })

  const begin = async () => {
    const context = setup({ types: ['text'] })
    const { state, api } = context
    api.createChatExport.mockResolvedValue(exportReceipt())
    api.getChatExport = vi.fn()
    state.exportModalOpen.value = true
    await Promise.resolve()
    await state.startChatExport()
    return context
  }

  it.each([
    ['不存在', { status: 'success', job: null }],
    ['未成功', { ...exportReceipt(), status: 'error' }],
    ['其他账号', exportReceipt({ account: 'another' })],
    ['后台任务', exportReceipt({ background: true })],
    ['无效状态', exportReceipt({ status: 'unknown' })],
    ['与请求不同的隐私模式', exportReceipt({ options: { privacyMode: true } })],
    ['与请求不同的输出方式', exportReceipt({ options: { privacyMode: false, outputMode: 'folder' } })],
  ])('创建回执%s时不接管任务或清掉上一份保存结果', async (_, response) => {
    const { state, api } = setup({ types: ['text'] })
    state.exportJob.value = zipJob('previous')
    state.exportSaveState.value = 'success'
    api.createChatExport.mockResolvedValue(response)
    await state.startChatExport()
    expect(state.exportError.value).toContain('回执')
    expect(state.exportJob.value.exportId).toBe('previous')
    expect(state.exportSaveState.value).toBe('success')
    expect(streams).toHaveLength(0)
  })

  it.each([
    ['无效 JSON', '{'],
    ['其他账号', JSON.stringify(exportReceipt({ account: 'another', status: 'done' }).job)],
    ['不同编号', JSON.stringify(exportReceipt({ exportId: 'other', status: 'done' }).job)],
    ['不同隐私状态', JSON.stringify(exportReceipt({ status: 'done', options: { privacyMode: true } }).job)],
    ['队列任务', JSON.stringify(exportReceipt({ status: 'done', background: true }).job)],
  ])('拒绝%s的推送并保留此前状态', async (_, data) => {
    const { state } = await begin()
    streams[0].onmessage({ data })
    expect(state.exportError.value).toContain('进度')
    expect(streams[0].close).toHaveBeenCalledOnce()
    expect(state.exportJob.value).toEqual(exportReceipt().job)
    expect(state.exportSaveState.value).toBe('idle')
  })

  it('断流不静默轮询，重开面板只订阅原任务，忽略旧源的迟到数据', async () => {
    const { state, api } = await begin()
    streams[0].onerror()
    await vi.advanceTimersByTimeAsync(2500)
    expect(api.getChatExport).not.toHaveBeenCalled()
    expect(state.exportError.value).toContain('重新打开')
    state.closeExportModal()
    await Promise.resolve()
    state.openExportModal()
    await Promise.resolve()
    expect(streams).toHaveLength(2)
    const done = { data: JSON.stringify(exportReceipt({ status: 'done' }).job) }
    streams[0].onmessage(done)
    expect(state.exportJob.value.status).toBe('running')
    streams[1].onmessage(done)
    expect(state.exportJob.value.status).toBe('done')
    expect(streams[1].close).toHaveBeenCalledOnce()
    expect(api.createChatExport).toHaveBeenCalledOnce()
  })

  it('同一轮关闭再打开也会更换订阅，不接受旧面板完成事件', async () => {
    const { state } = await begin()
    state.closeExportModal()
    state.openExportModal()
    await Promise.resolve()
    expect(streams[0].close).toHaveBeenCalledOnce()
    expect(streams).toHaveLength(2)
    streams[0].onmessage({ data: JSON.stringify(exportReceipt({ status: 'done' }).job) })
    expect(state.exportJob.value.status).toBe('running')
  })

  it('后端未确认取消时不继续读取或伪造已取消', async () => {
    const { state, api } = await begin()
    api.cancelChatExport = vi.fn().mockResolvedValue({ status: 'error' })
    await state.cancelCurrentExport()
    expect(state.exportError.value).toContain('取消回执')
    expect(state.exportCancelRequested.value).toBe(false)
    expect(api.getChatExport).not.toHaveBeenCalled()
    expect(state.exportJob.value.status).toBe('running')
  })

  it('拒绝其他账号的后台创建回执', async () => {
    const { state, api } = setup({ types: ['text'] })
    api.createChatExport.mockResolvedValue(exportReceipt({ background: true, account: 'other' }))
    await state.startChatExport({ background: true })
    expect(state.exportError.value).toContain('后台任务回执')
    expect(state.exportQueuedNotice.value).toBe('')
  })

  it('无推送环境的轮询逐次执行，切换账号中止请求，迟到结果不起效', async () => {
    vi.stubGlobal('EventSource', undefined)
    const { state, api, selectedAccount } = await begin()
    const pending = deferred()
    api.getChatExport.mockReturnValue(pending.promise)
    await vi.advanceTimersByTimeAsync(3600)
    expect(api.getChatExport).toHaveBeenCalledOnce()
    const { signal } = api.getChatExport.mock.calls[0][1]
    selectedAccount.value = 'another'
    expect(signal.aborted).toBe(true)
    pending.resolve(exportReceipt({ status: 'done' }))
    await vi.advanceTimersByTimeAsync(1500)
    expect(state.exportJob.value).toBeNull()
    expect(api.getChatExport).toHaveBeenCalledOnce()
  })

  it('轮询读取失败时停止并显示错误', async () => {
    vi.stubGlobal('EventSource', undefined)
    const { state, api } = await begin()
    api.getChatExport.mockRejectedValue(new Error('读取进度失败'))
    await vi.advanceTimersByTimeAsync(3600)
    expect(api.getChatExport).toHaveBeenCalledOnce()
    expect(state.exportError.value).toContain('读取进度失败')
    expect(state.exportJob.value.status).toBe('running')
  })

  it('取消后的迟到查询不能覆盖推送已确认的终态', async () => {
    const { state, api } = await begin()
    const pending = deferred()
    api.cancelChatExport = vi.fn().mockResolvedValue({ status: 'success' })
    api.getChatExport.mockReturnValue(pending.promise)
    const cancelling = state.cancelCurrentExport()
    await Promise.resolve()
    expect(api.getChatExport).toHaveBeenCalledOnce()
    streams[0].onmessage({ data: JSON.stringify(exportReceipt({ status: 'cancelled' }).job) })
    pending.resolve(exportReceipt())
    await cancelling
    expect(state.exportJob.value.status).toBe('cancelled')
  })
})

describe('导出媒体与语音模型选项', () => {
  it.each([
    { format: 'html', privacy: false, expected: true },
    { format: 'json', privacy: false, expected: false },
    { format: 'html', privacy: true, expected: false },
  ])('远程缩略图仅在 HTML 且非隐私模式启用：%j', async ({ format, privacy, expected }) => {
    const { state, api } = setup({ privacy })
    state.exportFormat.value = format
    state.exportDownloadRemoteMedia.value = true
    await state.startChatExport()
    expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({ download_remote_media: expected }))
  })

  it('只选择链接和小程序时仍打包本地图片', async () => {
    const { state, api } = setup()
    await state.startChatExport()
    expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
      include_media: true, media_kinds: ['image'], download_remote_media: false, transcribe_voice: false,
    }))
  })

  it.each([
    { privacy: false, types: ['voice'], expected: true },
    { privacy: true, types: ['voice'], expected: false },
    { privacy: false, types: ['text'], expected: false },
  ])('转写选项遵循语音筛选和隐私模式：%j', async ({ privacy, types, expected }) => {
    const { state, api } = setup({ privacy, types, transcribe: true })
    await state.startChatExport()
    expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({ transcribe_voice: expected }))
    expect(api.getVoiceTranscriptionStatus).toHaveBeenCalledTimes(expected ? 1 : 0)
  })

  it('模型不可用时给出原因，不创建转写导出任务', async () => {
    const { state, api } = setup({ types: ['voice'], transcribe: true, available: false })
    await state.startChatExport()
    expect(api.createChatExport).not.toHaveBeenCalled()
    expect(state.exportError.value).toBe('请先下载模型')
  })

  it.each([
    { types: ['image'], privacy: false, enabled: false, expected: false },
    { types: ['image'], privacy: false, enabled: true, expected: true },
    { types: ['chatHistory'], privacy: false, enabled: true, expected: true },
    { types: ['text'], privacy: false, enabled: true, expected: false },
    { types: ['image'], privacy: true, enabled: true, expected: false },
  ])('只在明确启用且导出图片时读取媒体密钥：%j', async ({ types, privacy, enabled, expected }) => {
    const { state, api } = setup({ types, privacy })
    expect(state.exportExtractImageKeys.value).toBe(false)
    state.exportExtractImageKeys.value = enabled
    await state.startChatExport()
    expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({ allow_process_key_extract: expected }))
  })
})

describe.each(['weclone_csv', 'compact_json', 'chatlab_jsonl'])('%s ZIP 导出', (format) => {
  it.each([false, true])('保留筛选、遵循隐私设置且不请求联网或读取进程：privacy=%s', async (privacy) => {
    const types = ['text', 'image', 'voice']
    const { state, api } = setup({ types, privacy, transcribe: true })
    state.exportDownloadRemoteMedia.value = true
    state.exportExtractImageKeys.value = true
    state.exportFormat.value = format
    state.exportStartLocal.value = '2026-01-01T08:30'
    state.exportEndLocal.value = '2026-01-02T10:45'

    await state.startChatExport()

    expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
      account: 'test-account', scope: 'selected', usernames: ['friend'], format, output_mode: 'zip',
      message_types: types, media_kinds: ['image', 'voice'], include_media: !privacy, privacy_mode: privacy,
      start_time: Date.parse('2026-01-01T08:30') / 1000, end_time: Date.parse('2026-01-02T10:45') / 1000,
      download_remote_media: false, allow_process_key_extract: false, transcribe_voice: !privacy,
    }))
  })

  it('直接提交不兼容的增量目录时报告错误，不提交、不改变选择', async () => {
    const { state, api } = setup({ types: ['voice'], transcribe: true })
    state.exportFormat.value = format
    state.exportOutputMode.value = 'folder'
    await state.startChatExport()
    expect(state.exportError.value).toContain('仅支持 ZIP')
    expect(api.getVoiceTranscriptionStatus).not.toHaveBeenCalled()
    expect(api.createChatExport).not.toHaveBeenCalled()
    expect(state.exportOutputMode.value).toBe('folder')
    expect(state.exportFormat.value).toBe(format)
    expect(state.exportSelectedUsernames.value).toEqual(['friend'])
  })

  it('面板双向禁用不兼容的选项，仅在支持的格式中显示原有媒体设置', async () => {
    const { state } = setup({ types: ['image'] })
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
    })
    try {
      const radio = value => wrapper.get(`input[type="radio"][value="${value}"]`)
      expect(radio('html').element.checked).toBe(true)
      expect(radio('zip').element.checked).toBe(true)
      expect(radio(format).element.closest('label').textContent).toContain('仅 ZIP')
      await radio('folder').setValue()
      expect(radio(format).element.disabled).toBe(true)
      expect(radio('html').element.checked).toBe(true)
      await radio('zip').setValue()
      expect(radio(format).element.disabled).toBe(false)
      await radio(format).setValue()
      expect(radio('folder').element.disabled).toBe(true)
      expect(wrapper.text()).not.toContain('导出前获取图片密钥')
      expect(wrapper.text()).not.toContain('下载远程缩略图')
      await radio('html').setValue()
      expect(radio('folder').element.disabled).toBe(false)
      expect(wrapper.text()).toContain('导出前获取图片密钥')
      expect(wrapper.text()).toContain('下载远程缩略图')
      expect(state.exportSelectedUsernames.value).toEqual(['friend'])
    } finally {
      wrapper.unmount()
    }
  })
})

describe('WeClone CSV 固定目录布局', () => {
  it.each([false, true])('隐藏布局且不传旧布局，切回精简 JSON 保留选择：background=%s', async (background) => {
    const { state, api } = setup({ types: ['image'] })
    api.createChatExport.mockResolvedValue(exportReceipt({ background, status: background ? 'queued' : 'done' }))
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
      global: { stubs: { ErrorNotice: true } },
    })
    try {
      const layout = 'select:has(option[value="by-type"])'
      const submit = () => wrapper.findAll('button').find(button =>
        button.text() === (background ? '加入后台队列' : '开始导出')).trigger('click')
      await wrapper.get(layout).setValue('by-type')
      await wrapper.get('input[value="weclone_csv"]').setValue()
      expect(wrapper.find(layout).exists()).toBe(false)
      expect(wrapper.text()).toContain('WeClone CSV 使用固定目录布局')
      expect(state.exportDirectoryLayout.value).toBe('by-type')
      await submit()
      expect(api.createChatExport).toHaveBeenCalledTimes(1)
      expect(api.createChatExport.mock.calls[0][0]).toMatchObject({ format: 'weclone_csv', output_mode: 'zip' })
      expect(api.createChatExport.mock.calls[0][0]).not.toHaveProperty('directory_layout')
      expect(api.createChatExport.mock.calls[0][0].background).toBe(background ? true : undefined)

      await wrapper.get('input[value="compact_json"]').setValue()
      expect(wrapper.get(layout).element.value).toBe('by-type')
      await submit()
      expect(api.createChatExport).toHaveBeenNthCalledWith(2, expect.objectContaining({
        format: 'compact_json', directory_layout: 'by-type',
      }))

      await wrapper.get('input[value="chatlab_jsonl"]').setValue()
      expect(wrapper.get('input[value="chatlab_jsonl"]').element.closest('label').textContent).toContain('JSONL（流式）')
      expect(wrapper.get('.chat-export-summary').text()).toContain('JSONL（流式）')
      expect(wrapper.get(layout).element.value).toBe('by-type')
      await submit()
      expect(api.createChatExport).toHaveBeenNthCalledWith(3, expect.objectContaining({
        format: 'chatlab_jsonl', output_mode: 'zip', directory_layout: 'by-type',
      }))
    } finally {
      wrapper.unmount()
    }
  })
})

describe('聊天后台队列', () => {
  it('即时增量在浏览器确认之前明确显示文件就绪，而不是已更新', async () => {
    const { state } = setup()
    state.exportJob.value = { exportId: 'local-folder-job', status: 'done', options: { outputMode: 'folder' } }
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
    })
    try {
      expect(wrapper.get('.chat-export-folder-result__main strong').text()).toBe('增量文件已准备')
      state.exportSaveState.value = 'success'
      await wrapper.vm.$nextTick()
      expect(wrapper.get('.chat-export-folder-result__main strong').text()).toBe('增量目录已更新')
    } finally {
      wrapper.unmount()
    }
  })

  it('可在真实面板不选目录加入后台队列，且不开始原前台任务轮询', async () => {
    const { state, api } = setup({ types: ['text'] })
    state.exportFolderHandle.value = null
    api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'q1', background: true }))
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
    })
    try {
      await wrapper.get('select:has(option[value="by-type"])').setValue('by-type')
      await wrapper.findAll('button').find(button => button.text() === '加入后台队列').trigger('click')
      expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
        background: true, output_dir: null, output_mode: 'zip', usernames: ['friend'], directory_layout: 'by-type',
      }))
      expect(state.exportQueuedNotice.value).toContain('更多 → 导出任务')
      expect(state.exportJob.value).toBeNull()
      expect(wrapper.text()).toContain('已加入后台队列')
    } finally {
      wrapper.unmount()
    }
  })

  it('桌面增量必须从原生选择器取得目录，入队时不传浏览器基线', async () => {
    const wasClient = process.client
    process.client = true
    const directory = 'G:\\导出\\聊天记录'
    const chooseDirectory = vi.fn().mockResolvedValue({ canceled: false, filePaths: [directory] })
    const browserPicker = vi.fn()
    vi.stubGlobal('wechatDesktop', { chooseDirectory })
    vi.stubGlobal('showDirectoryPicker', browserPicker)
    const { state, api } = setup({ types: ['text'] })
    state.exportFolderHandle.value = null
    state.exportOutputMode.value = 'folder'
    api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'native', background: true }))
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
      global: { stubs: { ErrorNotice: true } },
    })
    try {
      await wrapper.vm.$nextTick()
      const action = () => wrapper.findAll('button').find(button => button.text() === '加入后台队列')
      expect(action().attributes('title')).toContain('直接更新')
      await action().trigger('click')
      expect(state.exportError.value).toBe('请先选择导出目录')
      expect(api.createChatExport).not.toHaveBeenCalled()
      await wrapper.findAll('button').find(button => button.text() === '选择目录').trigger('click')
      expect(chooseDirectory).toHaveBeenCalledTimes(1)
      expect(browserPicker).not.toHaveBeenCalled()
      expect(state.exportFolder.value).toBe(directory)
      const change = () => wrapper.findAll('button').find(button => button.text() === '更改')
      chooseDirectory.mockResolvedValueOnce({ canceled: true, filePaths: [] })
      await change().trigger('click')
      expect(state.exportError.value).toBe('')
      chooseDirectory.mockRejectedValueOnce(Object.assign(new Error('系统未能打开目录选择器'), { name: 'AbortError' }))
      await change().trigger('click')
      expect(state.exportError.value).toBe('系统未能打开目录选择器')
      expect(state.exportFolder.value).toBe(directory)
      expect(api.createChatExport).not.toHaveBeenCalled()
      await action().trigger('click')
      expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
        background: true, output_dir: directory, output_mode: 'folder', baseline: null, missing_files: [],
      }))
      expect(api.createChatExport.mock.calls[0][0]).not.toHaveProperty('baseline_sha256')
      expect(state.exportQueuedNotice.value).toContain('直接更新所选目录')
      expect(state.exportQueuedNotice.value).not.toContain('选择原目录并保存')
      expect(state.exportJob.value).toBeNull()
    } finally {
      wrapper.unmount()
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('桌面后台重置基线会明确提示并保留选择，后台 ZIP 仍不发送桌面路径', async () => {
    vi.stubGlobal('wechatDesktop', { chooseDirectory: vi.fn() })
    try {
      const { state, api } = setup({ types: ['text'] })
      state.exportOutputMode.value = 'folder'
      state.exportFolder.value = 'G:\\导出'
      state.exportResetBaseline.value = true
      await state.startChatExport({ background: true })
      expect(state.exportError.value).toContain('重置基线需要立即更新')
      expect(state.exportResetBaseline.value).toBe(true)
      expect(state.exportOutputMode.value).toBe('folder')
      expect(api.createChatExport).not.toHaveBeenCalled()

      state.exportOutputMode.value = 'zip'
      api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'zip', background: true }))
      await state.startChatExport({ background: true })
      expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
        background: true, output_mode: 'zip', output_dir: null, reset_baseline: false,
      }))
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('不默默去掉用户选择的语音转写，也不把增量目录转成 ZIP', async () => {
    const { state, api } = setup({ types: ['voice'], transcribe: true })
    await state.startChatExport({ background: true })
    expect(state.exportError.value).toContain('语音转写')
    expect(state.exportTranscribeVoice.value).toBe(true)
    expect(api.getVoiceTranscriptionStatus).not.toHaveBeenCalled()
    state.exportOutputMode.value = 'folder'
    await state.startChatExport({ background: true })
    expect(state.exportError.value).toContain('仅支持 ZIP')
    expect(state.exportOutputMode.value).toBe('folder')
    expect(api.createChatExport).not.toHaveBeenCalled()
  })

  it('浏览器增量可以排入后台，并携带实际基线字节的摘要但不传本机路径', async () => {
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    vi.stubGlobal('navigator', { locks: {} })
    vi.stubGlobal('crypto', webcrypto)
    try {
      const { state, api } = setup({ types: ['text'] })
      state.exportOutputMode.value = 'folder'
      const baseline = JSON.stringify({ files: {}, folderName: state.exportFolderNamePreview.value }, null, 2) + '\n'
      state.exportFolderHandle.value = {
        name: state.exportFolderNamePreview.value,
        getDirectoryHandle: vi.fn(),
        async *entries() {},
        getFileHandle: async (name) => {
          if (name !== '.wechat-chat-export.json') throw new DOMException('missing', 'NotFoundError')
          return { getFile: async () => new Blob([baseline]) }
        },
      }
      api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'q1', background: true }))
      await state.startChatExport({ background: true })
      expect(api.createChatExport).toHaveBeenCalledWith(expect.objectContaining({
        background: true, output_dir: null, output_mode: 'folder',
        baseline_sha256: createHash('sha256').update(baseline).digest('hex'),
        baseline: JSON.parse(baseline),
      }))
      expect(state.exportQueuedNotice.value).toContain('选择原目录并保存')
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it.each([
    ['picker abort', 'AbortError', '未取得可用目录', true],
    ['unreadable folder', 'NotAllowedError', '读取所选目录失败', false],
    ['unreadable baseline', 'NotReadableError', '读取所选目录失败', false],
  ])('浏览器选择目录失败不伪装成基线损坏或新目录：%s', async (_case, name, message, keepsOld) => {
    const wasClient = process.client
    process.client = true
    const failure = new DOMException('fixture access failure', name)
    const picker = vi.fn()
    if (keepsOld) picker.mockRejectedValue(failure)
    else picker.mockResolvedValue({
      name: 'new-folder',
      getDirectoryHandle: vi.fn(),
      getFileHandle: name === 'NotAllowedError'
        ? vi.fn().mockRejectedValue(failure)
        : vi.fn().mockResolvedValue({ getFile: vi.fn().mockRejectedValue(failure) }),
    })
    vi.stubGlobal('showDirectoryPicker', picker)
    const { state, api } = setup({ types: ['text'] })
    state.exportFolder.value = '浏览器目录：old-folder'
    state.exportFolderHandle.value = { name: 'old-folder' }
    state.exportBaselineStatus.value = 'ready'
    state.exportOutputMode.value = 'folder'
    try {
      await state.chooseExportFolder()
      expect(state.exportError.value).toContain(message)
      expect(state.exportFolder.value).toBe(keepsOld ? '浏览器目录：old-folder' : '')
      expect(state.exportBaselineStatus.value).toBe(keepsOld ? 'ready' : 'unknown')
      expect(api.createChatExport).not.toHaveBeenCalled()
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('目录读取完成后才能入队，入队预检中也不能换目录', async () => {
    const wasClient = process.client
    process.client = true
    let finishRead
    const missingChild = vi.fn()
      .mockImplementationOnce(() => new Promise(resolve => { finishRead = resolve }))
      .mockRejectedValue(new DOMException('missing child', 'NotFoundError'))
    const target = { name: 'target-parent', getDirectoryHandle: missingChild,
      getFileHandle: vi.fn().mockRejectedValue(new DOMException('missing baseline', 'NotFoundError')) }
    const pick = vi.fn().mockResolvedValue(target)
    vi.stubGlobal('showDirectoryPicker', pick)
    vi.stubGlobal('navigator', { locks: {} })
    vi.stubGlobal('crypto', webcrypto)
    const { state, api } = setup({ types: ['text'] })
    state.exportOutputMode.value = 'folder'
    try {
      const choosing = state.chooseExportFolder()
      await vi.waitFor(() => expect(missingChild).toHaveBeenCalledTimes(1))
      expect(state.exportFolderSelectionBusy.value).toBe(true)
      await state.startChatExport({ background: true })
      expect(api.createChatExport).not.toHaveBeenCalled()
      finishRead(null)
      await choosing
      let release
      api.createChatExport.mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
      const submission = state.startChatExport({ background: true })
      await vi.waitFor(() => expect(api.createChatExport).toHaveBeenCalledTimes(1))
      expect(state.exportFolderSelectionBusy.value).toBe(true)
      await state.chooseExportFolder()
      state.clearExportFolderSelection()
      expect(pick).toHaveBeenCalledTimes(1)
      expect(state.exportFolderHandle.value).toBe(target)
      release(exportReceipt({ exportId: 'queued-folder', background: true }))
      await submission
      expect(state.exportFolderSelectionBusy.value).toBe(false)
    } finally {
      process.client = wasClient
      vi.unstubAllGlobals()
    }
  })

  it('即时增量保存使用入队时的基线，并复用同一目录提交逻辑', async () => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    vi.stubGlobal('crypto', webcrypto)
    const apply = vi.spyOn(browserIncremental, 'applyBrowserIncrement').mockResolvedValue()
    const { state, api } = setup({ types: ['text'] })
    state.exportOutputMode.value = 'folder'
    const oldBytes = JSON.stringify({ files: {}, folderName: state.exportFolderNamePreview.value })
    state.exportFolderHandle.value = {
      name: state.exportFolderNamePreview.value,
      getDirectoryHandle: vi.fn(),
      async *entries() {},
      getFileHandle: async () => ({ getFile: async () => new Blob([oldBytes]) }),
    }
    const manifest = { files: [], state: { size: 12, sha256: 'f'.repeat(64), unchanged: false } }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ manifest })))
    api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'immediate', status: 'done', options: { outputMode: 'folder', privacyMode: false } }))
    try {
      await state.startChatExport()
      await vi.waitFor(() => expect(state.exportSaveState.value).toBe('success'))
      expect(apply).toHaveBeenCalledWith(expect.objectContaining({
        exportId: 'immediate',
        selected: state.exportFolderHandle.value,
        manifest: {
          ...manifest,
          previousBaselineSha256: createHash('sha256').update(oldBytes).digest('hex'),
          resultBaselineSha256: manifest.state.sha256,
        },
      }))
    } finally {
      state.stopExportPolling()
      process.client = wasClient
      apply.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it.each([[false, false], [true, false], [true, true]])(
    '立即增量确认失败后只读复核并重新确认：服务端首轮已提交=%s，收到无效回执=%s', async (committed, invalidReceipt) => {
    const wasClient = process.client
    process.client = true
    vi.stubGlobal('showDirectoryPicker', vi.fn())
    const stateSha = 'f'.repeat(64)
    const manifest = { folderName: 'archive', files: [], state: { size: 12, sha256: stateSha } }
    const apply = vi.spyOn(browserIncremental, 'applyBrowserIncrement')
      .mockImplementation(async ({ confirm }) => confirm(stateSha))
    let staged = true
    let posts = 0
    const fetch = vi.fn(async (url, options) => {
      if (url.endsWith('/files')) return staged ? Response.json({ manifest }) : new Response(null, { status: 409 })
      expect(url).toMatch(/\/commit$/)
      expect(options.method).toBe('POST')
      if (++posts === 1) {
        if (committed) staged = false
        if (invalidReceipt) return Response.json({ status: 'unknown' })
        throw new TypeError('fixture lost reply')
      }
      staged = false
      return Response.json({ status: 'success' })
    })
    vi.stubGlobal('fetch', fetch)
    const { state, api } = setup({ types: ['text'] })
    state.exportOutputMode.value = 'folder'
    state.exportFolderHandle.value = {
      name: 'archive', getDirectoryHandle: vi.fn().mockRejectedValue(new DOMException('missing', 'NotFoundError')),
      getFileHandle: vi.fn().mockRejectedValue(new DOMException('missing', 'NotFoundError')),
    }
    api.createChatExport.mockResolvedValue(exportReceipt({ exportId: 'immediate', status: 'done', options: { outputMode: 'folder', privacyMode: false } }))
    state.exportFolder.value = '浏览器目录：archive'
    const wrapper = mount(ChatExportDialog, {
      props: { state: { ...state, privacyMode: ref(false), selectedContact: ref(null) } },
      global: { stubs: { ErrorNotice: true } },
    })
    try {
      await state.startChatExport()
      await vi.waitFor(() => expect(state.exportSaveState.value).toBe('error'))
      expect(posts).toBe(1)
      const retry = wrapper.get('.chat-export-folder-result__main .chat-export-repair-button')
      expect(wrapper.get('.chat-export-task-status').text()).toBe('保存待确认')
      expect(retry.text()).toBe('重新核对并确认')
      expect(wrapper.get('.chat-export-folder-result__save-state').text()).toBe('浏览器目录：archive')
      expect(state.exportSaveError.value).not.toContain('浏览器目录保存失败')
      state.closeExportModal()
      state.openExportModal()
      await wrapper.vm.$nextTick()
      expect(wrapper.get('.chat-export-task-status').text()).toBe('保存待确认')
      expect(posts).toBe(1)
      await retry.trigger('click')
      await vi.waitFor(() => expect(state.exportSaveState.value).toBe('success'))
      expect(fetch.mock.calls.map(([url]) => url.split('/').at(-1))).toEqual(['files', 'commit', 'commit'])
      expect(apply.mock.calls[1][0]).toMatchObject({ confirmOnly: true })
      expect(state.exportSaveMsg.value).toContain('未重新写入')
      expect(wrapper.get('.chat-export-task-status').text()).toBe('已完成')
    } finally {
      wrapper.unmount()
      state.stopExportPolling()
      process.client = wasClient
      apply.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('切换账号后抛弃迟到的旧会话清单，保留新账号的选择', async () => {
    const { state, api, selectedAccount } = setup()
    let finishFirst
    api.getChatExportTargets
      .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
      .mockResolvedValueOnce({ targets: [{ username: 'friend-b', displayName: 'Friend B' }] })
    state.openExportModal()
    selectedAccount.value = 'second-account'
    expect(state.exportModalOpen.value).toBe(false)
    state.openExportModal()
    await vi.waitFor(() => expect(state.exportSelectedUsernames.value).toEqual(['friend-b']))
    finishFirst({ targets: [{ username: 'friend-a', displayName: 'Friend A' }] })
    await Promise.resolve()
    expect(state.exportSelectedUsernames.value).toEqual(['friend-b'])
    expect(state.exportFilteredContacts.value.map(contact => contact.username)).toEqual(['friend-b'])
  })
})
