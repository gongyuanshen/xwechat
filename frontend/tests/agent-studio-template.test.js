import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AgentStudioDialog from '../components/chat/AgentStudioDialog.vue'

const existing = {
  id: 'a'.repeat(32),
  title: '产品例会',
  relationship: '跨部门伙伴',
  goal: '确认里程碑与负责人',
  boundaries: '不替对方团队承诺排期',
  approval: 'manual',
}

const exportedTemplate = {
  template_version: 1,
  title: existing.title,
  relationship: existing.relationship,
  goal: existing.goal,
  boundaries: existing.boundaries,
  approval: existing.approval,
}

let wrapper, request, createdBlob, clickedDownloads

beforeEach(() => {
  createdBlob = null
  clickedDownloads = []
  request = vi.fn(async (path, options = {}) => {
    if (path === '/agent/specialists' && !options.method) return [existing]
    if (path === `/agent/specialists/${existing.id}/export`) return { ...exportedTemplate }
    if (path === '/agent/specialists/import-preview' && options.method === 'POST') {
      return { ...options.body, duplicate_title: options.body.title === existing.title, existing_count: options.body.title === existing.title ? 1 : 0 }
    }
    if (path === '/agent/specialists/import' && options.method === 'POST') {
      const { template_version, ...fields } = options.body
      return { id: 'c'.repeat(32), ...fields }
    }
    throw new Error(`unexpected request: ${path}`)
  })
  vi.stubGlobal('useAiApi', () => ({ request }))
  vi.stubGlobal('URL', {
    createObjectURL: vi.fn(blob => { createdBlob = blob; return 'blob:specialist-template' }),
    revokeObjectURL: vi.fn(),
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
    clickedDownloads.push({ href: this.href, download: this.download })
  })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function openDialog(props = {}) {
  wrapper = mount(AgentStudioDialog, {
    attachTo: document.body,
    props: { account: 'acc_a', ...props },
  })
  await flushPromises()
  return new DOMWrapper(document.body)
}

async function selectImportFile(view, content, name = 'template.json') {
  const input = view.get('input[type="file"]')
  const file = {
    name,
    text: async () => content,
  }
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
  await input.trigger('change')
  await flushPromises()
}

describe('沟通专员模板导入与导出（Item 33）', () => {
  it('导出模板只包含 6 个白名单字段，不含 ID、账号、密钥或聊天记录', async () => {
    const view = await openDialog()
    const exportBtn = view.findAll('details button').find(btn => btn.text() === '导出模板')
    expect(exportBtn).toBeTruthy()
    await exportBtn.trigger('click')
    await flushPromises()

    expect(request).toHaveBeenCalledWith(
      `/agent/specialists/${existing.id}/export`,
      expect.objectContaining({ query: { account: 'acc_a' }, retry: 0 }),
    )
    expect(clickedDownloads).toHaveLength(1)
    expect(clickedDownloads[0].download).toContain('specialist-')
    expect(createdBlob).toBeTruthy()
    const downloadedText = await createdBlob.text()
    const parsed = JSON.parse(downloadedText)
    expect(Object.keys(parsed).sort()).toEqual(['approval', 'boundaries', 'goal', 'relationship', 'template_version', 'title'])
    expect(parsed).toEqual(exportedTemplate)
    expect(view.text()).toContain('已导出模板')
  })

  it('从文件导入先展示完整预览和重名警告，确认后新建独立 ID 不覆盖原专员', async () => {
    const view = await openDialog({ privacyMode: true })
    await selectImportFile(view, JSON.stringify(exportedTemplate))

    expect(request).toHaveBeenCalledWith(
      '/agent/specialists/import-preview',
      expect.objectContaining({ method: 'POST', query: { account: 'acc_a' }, body: exportedTemplate }),
    )
    // Preview shows parsed fields, privacy blur, boundary note, and duplicate-title warning with 0 import writes yet.
    const preview = view.get('.import-preview')
    expect(preview.text()).toContain('版本 v1')
    expect(preview.text()).toContain('已存在同名专员')
    expect(preview.text()).toContain('不会覆盖原有专员')
    expect(preview.text()).toContain('不会从模板迁移')
    expect(preview.get('dl').classes()).toContain('privacy-blur')
    expect(request.mock.calls.filter(([url]) => url === '/agent/specialists/import')).toHaveLength(0)

    const confirmBtn = preview.findAll('button').find(btn => btn.text() === '确认导入')
    await confirmBtn.trigger('click')
    await flushPromises()

    const importCalls = request.mock.calls.filter(([url]) => url === '/agent/specialists/import')
    expect(importCalls).toHaveLength(1)
    expect(importCalls[0][1].body).toEqual(exportedTemplate)
    // Both original and newly imported same-title specialists exist side-by-side.
    expect(view.findAll('details')).toHaveLength(2)
    expect(view.find('.import-preview').exists()).toBe(false)
    expect(view.text()).toContain('已导入新专员')
  })

  it('遇到损坏 JSON 或额外敏感字段时整份拒绝，且不发起写入请求', async () => {
    const view = await openDialog()

    await selectImportFile(view, '{broken json')
    expect(view.get('[role="alert"]').text()).toContain('损坏或不是有效的 JSON')
    expect(view.find('.import-preview').exists()).toBe(false)

    for (const bad of [
      { ...exportedTemplate, api_key: 'sk-secret' },
      { ...exportedTemplate, auto_send: true },
      { ...exportedTemplate, account: 'other_acc' },
      { ...exportedTemplate, contacts: ['wxid_1'] },
      { ...exportedTemplate, id: 'a'.repeat(32) },
      { ...exportedTemplate, template_version: 2 },
    ]) {
      await selectImportFile(view, JSON.stringify(bad))
      expect(view.get('[role="alert"]').text()).toContain('已拒绝导入')
      expect(view.find('.import-preview').exists()).toBe(false)
    }

    const writeCalls = request.mock.calls.filter(([url]) => url.includes('/import'))
    expect(writeCalls).toHaveLength(0)
  })

  it('超过 64 KiB 的模板文件在读取正文前直接拒绝，不发起任何导入请求', async () => {
    const view = await openDialog()
    const input = view.get('input[type="file"]')
    const textSpy = vi.fn(async () => JSON.stringify(exportedTemplate))
    Object.defineProperty(input.element, 'files', {
      value: [{ name: 'huge.json', size: 64 * 1024 + 1, text: textSpy }],
      configurable: true,
    })
    await input.trigger('change')
    await flushPromises()

    expect(textSpy).not.toHaveBeenCalled()
    expect(view.get('[role="alert"]').text()).toContain('64 KiB')
    expect(request.mock.calls.filter(([url]) => url.includes('/import'))).toHaveLength(0)
  })

  it('取消导入预览时关闭预览且不写入任何记录', async () => {
    const view = await openDialog()
    await selectImportFile(view, JSON.stringify({ ...exportedTemplate, title: '客户回访' }))
    expect(view.find('.import-preview').exists()).toBe(true)
    expect(view.find('.duplicate-warning').exists()).toBe(false)

    const cancelBtn = view.find('.import-preview').findAll('button').find(btn => btn.text() === '取消导入')
    await cancelBtn.trigger('click')
    await flushPromises()

    expect(view.find('.import-preview').exists()).toBe(false)
    expect(request.mock.calls.filter(([url]) => url === '/agent/specialists/import')).toHaveLength(0)
  })
})
