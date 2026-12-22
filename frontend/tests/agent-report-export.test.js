import { agentSettings, approvals } from './fixtures/agent-routing'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ChatAgentPanel from '../components/chat/ChatAgentPanel.vue'

vi.mock('~/utils/attachmentDownload', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    saveAttachmentDownload: vi.fn(),
  }
})
import { saveAttachmentDownload } from '~/utils/attachmentDownload'

const SRC_1 = '1'.repeat(24)
const SRC_2 = '2'.repeat(24)
const SRC_3 = '3'.repeat(24)

const completedRun = {
  id: 'run-with-citations',
  thread_id: 'thread-1',
  status: 'completed',
  answer: `项目核对结论 [[${SRC_1}]] [[${SRC_2}]] [[${SRC_3}]]`,
  coverage_state: 'partial',
  coverage_warnings: ['部分范围仍有未读取的消息'],
  citations: [
    { source: SRC_1, username: 'first', name: '会话一', sender: '林舟', time: 1700000001, text: '原文 1', anchor: 'm:t:1' },
    { source: SRC_2, username: 'second', name: '设计群', sender: '陈青', time: 1700000002, text: '原文 2', anchor: 'm:t:2' },
    { source: SRC_3, username: 'first', name: '会话一', sender: '我', time: 1700000003, text: '原文 3', anchor: 'm:t:3' },
  ],
  references: [],
  timeline: [],
  updated_at: 100,
}

const completedThread = {
  id: 'thread-1',
  account: 'acc',
  username: 'first',
  title: '项目复盘问答',
  scope: ['first', 'second'],
  latest_run: completedRun.id,
  messages: [
    { id: 'q1', role: 'user', text: '汇总一下进展', run_id: completedRun.id },
    { id: 'a1', role: 'assistant', text: completedRun.answer, run_id: completedRun.id, citations: completedRun.citations, references: [] },
  ],
}

const pdfPayload = {
  filename: '项目复盘问答.pdf',
  document: {
    title: '项目复盘问答',
    subtitle: 'AI 助手回答 · 账号：acc · 未保存到资料夹（直接导出）',
    edit_notice: '正文编辑标识：未保存的 AI 助手原始回答（未人工编辑）。',
    warnings: ['部分范围仍有未读取的消息'],
    metadata: [{ label: '查询范围', value: '2 个聊天：会话一、设计群' }],
    sections: [{ title: '正文内容', body: '项目核对结论' }],
    citations: [
      { number: 1, conversation: '会话一', sender: '林舟', time: '2026-12-10 09:00:00', text: '原文 1', anchor: 'm:t:1', source_id: SRC_1, account: 'acc' },
      { number: 2, conversation: '设计群', sender: '陈青', time: '2026-12-10 09:05:00', text: '原文 2', anchor: 'm:t:2', source_id: SRC_2, account: 'acc' },
      { number: 3, conversation: '会话一', sender: '我', time: '2026-12-10 09:10:00', text: '原文 3', anchor: 'm:t:3', source_id: SRC_3, account: 'acc' },
    ],
    references: [],
  },
}

let state, request, wrapper

beforeEach(() => {
  state = ref({ selected: { 'acc:first': completedThread.id }, drafts: {}, pinned: {} })
  request = vi.fn(async (path, options = {}) => {
    if (path === '/settings') return agentSettings([{ id: 'model', name: '测试服务', model: 'fixture' }], { profile_id: 'model', model_id: 'fixture' })
    if (path === '/permissions') return approvals(options.query, 'local', 'model')
    if (path === '/agent/threads') return options.query?.account === 'acc' ? [{ ...completedThread, latest_run_status: 'completed' }] : []
    if (path === `/agent/threads/${completedThread.id}`) return { ...completedThread }
    if (path === `/agent/runs/${completedRun.id}`) return { ...completedRun }
    return []
  })
  vi.stubGlobal('useAiApi', () => ({ request, events: () => () => {}, agentEvents: () => () => {} }))
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.stubGlobal('useState', () => state)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  delete window.wechatDesktop
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const mountPanel = (extraProps = {}) =>
  mount(ChatAgentPanel, {
    attachTo: document.body,
    props: {
      account: 'acc',
      contact: { username: 'first', name: '会话一' },
      contacts: [{ username: 'first', name: '会话一' }, { username: 'second', name: '设计群' }],
      ...extraProps,
    },
    global: { stubs: { AiSidebar: true, Teleport: true } },
  })

describe('ChatAgentPanel 直接导出 Word 与 PDF (#22)', () => {
  it('网页端导出 Word 零额外模型请求，清晰隐藏 PDF 入口并提示仅桌面端支持', async () => {
    const fetcher = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([0x50, 0x4b, 0x03, 0x04]), {
        status: 200,
        headers: {
          'Content-Type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
          'Content-Disposition': "attachment; filename=library.docx; filename*=UTF-8''%E9%A1%B9%E7%9B%AE%E5%A4%8D%E7%9B%98%E9%97%AE%E7%AD%94.docx",
        },
      }),
    )
    vi.stubGlobal('fetch', fetcher)

    wrapper = mountPanel()
    await flushPromises()
    request.mockClear()

    const actions = wrapper.find('.agent-export-actions')
    expect(actions.exists()).toBe(true)
    expect(actions.text()).toContain('保存报告')
    expect(actions.text()).toContain('导出 Word')
    expect(actions.findAll('button').some(b => b.text().includes('导出 PDF'))).toBe(false)
    expect(actions.text()).toContain('导出 PDF 仅桌面端支持')

    const wordBtn = actions.findAll('button').find(b => b.text() === '导出 Word')
    await wordBtn.trigger('click')
    await flushPromises()

    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(fetcher.mock.calls[0][0]).toBe(`/api/library/runs/${completedRun.id}/export?account=acc&format=docx`)
    expect(fetcher.mock.calls[0][1]).toMatchObject({ redirect: 'error', signal: expect.any(AbortSignal) })
    expect(saveAttachmentDownload).toHaveBeenCalledWith({ filename: '项目复盘问答.docx', blob: expect.any(Blob) })
    expect(actions.text()).toContain('已导出 项目复盘问答.docx')
    // Zero AI model calls triggered
    expect(request).not.toHaveBeenCalled()
  })

  it('桌面端导出 PDF 复用结构化文档走 exportReportPdf IPC，支持取消、锁屏(423/epoch)、切号与隐私保护', async () => {
    let emitLock = null
    const exportReportPdf = vi.fn().mockResolvedValue({ ok: true, canceled: false, filename: '项目复盘问答.pdf', bytes: 2048 })
    window.wechatDesktop = {
      exportReportPdf,
      onAppLockChanged: (cb) => { emitLock = cb; return () => { emitLock = null } },
      onBackendChanging: () => () => {},
    }
    const fetcher = vi.fn(async () => new Response(JSON.stringify(pdfPayload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetcher)

    wrapper = mountPanel()
    await flushPromises()
    request.mockClear()

    const actions = wrapper.find('.agent-export-actions')
    const pdfBtn = actions.findAll('button').find(b => b.text() === '导出 PDF')
    expect(pdfBtn).toBeTruthy()
    expect(actions.text()).not.toContain('导出 PDF 仅桌面端支持')

    // 1) Happy path desktop PDF export
    await pdfBtn.trigger('click')
    await flushPromises()
    expect(fetcher).toHaveBeenCalledWith(
      `/api/library/runs/${completedRun.id}/export?account=acc&format=pdf`,
      expect.objectContaining({ redirect: 'error', signal: expect.any(AbortSignal) }),
    )
    expect(exportReportPdf).toHaveBeenCalledWith({
      account: 'acc',
      filename: '项目复盘问答.pdf',
      document: pdfPayload.document,
    })
    expect(actions.text()).toContain('已导出 项目复盘问答.pdf')
    expect(request).not.toHaveBeenCalled()

    // 2) Cancel returns cleanly with no alert
    exportReportPdf.mockResolvedValueOnce({ ok: false, canceled: true })
    await pdfBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)

    // 3) Backend HTTP 423 surfaces explicit lock error and never calls desktop IPC
    exportReportPdf.mockClear()
    fetcher.mockResolvedValueOnce(new Response(JSON.stringify({ detail: '应用已锁定，请先解锁。' }), {
      status: 423,
      headers: { 'Content-Type': 'application/json' },
    }))
    await pdfBtn.trigger('click')
    await flushPromises()
    expect(exportReportPdf).not.toHaveBeenCalled()
    expect(wrapper.find('[role="alert"]').text()).toContain('应用已锁定')

    // 4) Privacy mode blocks PDF export explicitly before calling backend or desktop IPC
    fetcher.mockClear()
    exportReportPdf.mockClear()
    await wrapper.setProps({ privacyMode: true })
    await pdfBtn.trigger('click')
    await flushPromises()
    expect(fetcher).not.toHaveBeenCalled()
    expect(exportReportPdf).not.toHaveBeenCalled()
    expect(wrapper.find('[role="alert"]').text()).toContain('隐私模式下暂不能导出 PDF')
    await wrapper.setProps({ privacyMode: false })

    // 5) Locking mid-flight aborts fetch and discards late response
    let resolveInflight
    fetcher.mockImplementationOnce(() => new Promise(resolve => { resolveInflight = resolve }))
    exportReportPdf.mockClear()
    await pdfBtn.trigger('click')
    const inflightSignal = fetcher.mock.calls.at(-1)[1].signal
    expect(inflightSignal.aborted).toBe(false)
    emitLock(true)
    await flushPromises()
    expect(inflightSignal.aborted).toBe(true)
    resolveInflight(new Response(JSON.stringify(pdfPayload), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    await flushPromises()
    expect(exportReportPdf).not.toHaveBeenCalled()
    emitLock(false)
    await flushPromises()

    // 6) Account switch mid-flight aborts fetch and never calls desktop IPC
    let resolveAccountSwitch
    fetcher.mockImplementationOnce(() => new Promise(resolve => { resolveAccountSwitch = resolve }))
    exportReportPdf.mockClear()
    await pdfBtn.trigger('click')
    const accSignal = fetcher.mock.calls.at(-1)[1].signal
    await wrapper.setProps({ account: 'other-account' })
    await flushPromises()
    expect(accSignal.aborted).toBe(true)
    resolveAccountSwitch(new Response(JSON.stringify(pdfPayload), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    await flushPromises()
    expect(exportReportPdf).not.toHaveBeenCalled()
  })

  it('独立会话子窗不暴露桌面主窗口 PDF 导出按钮', async () => {
    window.wechatDesktop = {
      isSessionWindow: true,
      exportReportPdf: vi.fn(),
      onAppLockChanged: () => () => {},
      onBackendChanging: () => () => {},
    }
    wrapper = mountPanel()
    await flushPromises()
    const actions = wrapper.find('.agent-export-actions')
    expect(actions.findAll('button').some(b => b.text().includes('导出 PDF'))).toBe(false)
    expect(actions.text()).toContain('导出 PDF 仅桌面端支持')
  })
})
