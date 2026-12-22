import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { defineComponent, effectScope, ref } from 'vue'
import ChatMinutesDialog from '../components/chat/ChatMinutesDialog.vue'
import { showMinutesPrint, useChatMinutes } from '../composables/chat/useChatMinutes'
import { useChatSearch } from '../composables/chat/useChatSearch'
import { saveAttachmentDownload } from '../utils/attachmentDownload'
import { showErrorAlert } from '../composables/useErrorNotice'

vi.mock('~/composables/useAiApi', () => ({ useAiApi: () => ({ request: vi.fn(async (_, options) => ({ ...options.query, targets: [{ profile_id: 'profile-local', recipient: 'test', revision: 1, granted: true }] })) }) }))
vi.mock('~/utils/attachmentDownload', { spy: true })
vi.mock('~/composables/useErrorNotice', () => ({ showErrorAlert: vi.fn() }))

const profile = { id: 'profile-local', revision: 1, name: '本机模型', model: 'local-name' }
const ID = '9'.repeat(32)
const record = { title: '讨论纪要', scope: '当前会话', overview: '讨论结论', sections: [
  { title: '要点', points: [{ text: '<script>只是字面文本</script>', sources: ['来源：08:00 文本'] }] }
] }
const createJson = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' }
})
const activeScopes = []
const wrappers = []
const configure = () => {
  const selectedAccount = ref('a')
  const selectedContact = ref({ username: 'room' })
  const active = ref(true)
  const privacyMode = ref(false)
  const isPopoutMode = ref(false)
  const fetcher = vi.fn().mockResolvedValueOnce(createJson({ profiles: [profile] }))
  vi.stubGlobal('fetch', fetcher)
  const scope = effectScope()
  activeScopes.push(scope)
  const state = scope.run(() => useChatMinutes({ selectedAccount, selectedContact, active, privacyMode, isPopoutMode }))
  return { state, selectedContact, selectedAccount, privacyMode, isPopoutMode, fetcher }
}

afterEach(() => {
  while (wrappers.length) wrappers.pop().unmount()
  while (activeScopes.length) activeScopes.pop().stop()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

it('shows a missing binding only until an explicit saved model is selected', async () => {
  const { state, fetcher } = configure()
  fetcher.mockReset().mockResolvedValueOnce(createJson({ profiles: [profile], error: '请选择纪要模型' }))
  await state.open()
  expect(state.error.value).toBe('请选择纪要模型')
  state.modelId.value = profile.id
  expect(state.error.value).toBe('')
  state.modelId.value = ''
  expect(state.error.value).toBe('请选择纪要模型')
})

it('requires explicit saved model and requests latest scope without reading displayed chat', async () => {
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.docx' }))
  await state.open()
  expect(fetcher).toHaveBeenCalledWith('/api/chat/minutes/models', expect.objectContaining({ redirect: 'error' }))
  await state.generate()
  expect(fetcher).toHaveBeenCalledTimes(1)
  state.modelId.value = profile.id
  await state.generate()
  expect(fetcher.mock.calls[1][0]).toBe('/api/chat/minutes')
  const request = fetcher.mock.calls[1][1]
  expect(request).toMatchObject({ method: 'POST', redirect: 'error' })
  expect(JSON.parse(request.body)).toEqual({ account: 'a', username: 'room', selected_model: { profile_id: profile.id, model_id: profile.model, revision: 1 }, follow: false, format: 'docx' })
  expect(state.result.value).toEqual({ id: ID, filename: ID + '.docx', format: 'docx' })
  expect(state.outputLabel.value).toBe('下载 Word')
  fetcher.mockResolvedValueOnce(new Response(new Uint8Array([1, 2, 3]), {
    headers: { 'Content-Disposition': "attachment; filename*=UTF-8''chat.docx" }
  }))
  saveAttachmentDownload.mockImplementationOnce(() => {})
  await state.openOutput()
  expect(fetcher.mock.calls[2][0]).toBe('/api/chat/minutes/' + ID + '/download?account=a')
  expect(saveAttachmentDownload).toHaveBeenCalledWith({ filename: 'chat.docx', blob: expect.any(Blob) })
})

it.each(['docx', 'pdf'])('refuses a %s generation receipt naming a different file despite the right extension', async (format) => {
  const desktop = { renderChatMinutesPdf: vi.fn(), cancelChatMinutesPdf: vi.fn(), openChatMinutes: vi.fn() }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: '8'.repeat(32) + '.' + format, document: record }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = format
  await state.generate()
  await state.openOutput()
  expect(state.result.value).toBeNull()
  expect(state.error.value).toBe('后端返回的纪要文件名与文件标识不一致')
  expect(desktop.renderChatMinutesPdf).not.toHaveBeenCalled()
  expect(desktop.openChatMinutes).not.toHaveBeenCalled()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('refuses a desktop PDF receipt for another artifact and does not open it', async () => {
  const desktop = { renderChatMinutesPdf: vi.fn().mockResolvedValue({ filename: '8'.repeat(32) + '.pdf' }),
    cancelChatMinutesPdf: vi.fn(), openChatMinutes: vi.fn() }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  await state.generate()
  await state.openOutput()
  expect(desktop.renderChatMinutesPdf).toHaveBeenCalledExactlyOnceWith({ account: 'a', id: ID, document: record })
  expect(state.result.value).toBeNull()
  expect(state.error.value).toBe('桌面端未确认指定的 PDF 已保存')
  expect(desktop.openChatMinutes).not.toHaveBeenCalled()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('aborts and discards an old generation without invoking desktop PDF after an account switch', async () => {
  const desktop = { renderChatMinutesPdf: vi.fn(), openChatMinutes: vi.fn() }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, selectedAccount, fetcher } = configure()
  let finish
  fetcher.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  const generation = state.generate()
  await flushPromises()
  selectedAccount.value = 'b'
  expect(fetcher.mock.calls[1][1].signal.aborted).toBe(true)
  finish(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await generation
  expect(desktop.renderChatMinutesPdf).not.toHaveBeenCalled()
  expect(state.result.value).toBeNull()
  expect(state.request.value).toBeNull()
})

it.each(['项目', ''])('renders with exact scoped desktop IPC for query %j and revokes access to old output', async keyword => {
  let revoke
  const desktop = {
    onChatMinutesAccessRevoked(callback) { revoke = callback },
    renderChatMinutesPdf: vi.fn().mockResolvedValue({ filename: ID + '.pdf' }),
    cancelChatMinutesPdf: vi.fn(),
    openChatMinutes: vi.fn().mockResolvedValue(true)
  }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await state.open({ keyword, hits: [{ username: 'room', id: 'anchor' }], render_types: 'text' })
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  await state.generate()
  expect(JSON.parse(fetcher.mock.calls[1][1].body).search).toEqual({
    keyword, hits: [{ username: 'room', id: 'anchor' }], render_types: 'text'
  })
  expect(desktop.renderChatMinutesPdf).toHaveBeenCalledWith({ account: 'a', id: ID, document: record })
  await state.openOutput()
  expect(desktop.openChatMinutes).toHaveBeenCalledWith({ account: 'a', id: ID, format: 'pdf' })
  revoke()
  await state.openOutput()
  expect(state.result.value).toBeNull()
  expect(desktop.openChatMinutes).toHaveBeenCalledTimes(1)
})

it.each(['dialog close', 'same-account conversation change'])('cancels the exact pending native save on %s and ignores its late result', async (action) => {
  let finish
  const desktop = {
    renderChatMinutesPdf: vi.fn(() => new Promise(resolve => { finish = resolve })),
    cancelChatMinutesPdf: vi.fn().mockResolvedValue(false),
    openChatMinutes: vi.fn(),
  }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, selectedContact, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  const pending = state.generate()
  await vi.waitFor(() => expect(desktop.renderChatMinutesPdf).toHaveBeenCalledOnce())
  expect(state.busy.value).toBe('save-pdf')
  if (action === 'dialog close') state.close()
  else selectedContact.value = { username: 'different-room' }
  state.close()
  expect(desktop.cancelChatMinutesPdf).toHaveBeenCalledExactlyOnceWith({ account: 'a', id: ID })
  finish({ filename: ID + '.pdf' })
  await pending
  await state.openOutput()
  expect(state.request.value).toBeNull()
  expect(state.result.value).toBeNull()
  expect(desktop.openChatMinutes).not.toHaveBeenCalled()
  expect(showErrorAlert).not.toHaveBeenCalled()
})

it('surfaces rejected native cancellation via the app error notice without old scope details', async () => {
  let finish
  const desktop = {
    renderChatMinutesPdf: vi.fn(() => new Promise(resolve => { finish = resolve })),
    cancelChatMinutesPdf: vi.fn().mockRejectedValue(new Error('private path')),
    openChatMinutes: vi.fn(),
  }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  const pending = state.generate()
  await vi.waitFor(() => expect(desktop.renderChatMinutesPdf).toHaveBeenCalledOnce())
  state.close()
  await vi.waitFor(() => expect(showErrorAlert).toHaveBeenCalledExactlyOnceWith('未能确认取消本地 PDF。已保存的文件不会自动删除。'))
  finish({filename: ID + '.pdf'})
  await pending
})

it('discards a host-revoked pending PDF without requesting IPC that the lock denies', async () => {
  let finish, revoke
  const desktop = {
    onChatMinutesAccessRevoked(callback) { revoke = callback },
    renderChatMinutesPdf: vi.fn(() => new Promise(resolve => { finish = resolve })),
    cancelChatMinutesPdf: vi.fn(),
    openChatMinutes: vi.fn(),
  }
  vi.stubGlobal('wechatDesktop', desktop)
  const { state, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.pdf', document: record }))
  await state.open()
  state.modelId.value = profile.id
  state.format.value = 'pdf'
  const pending = state.generate()
  await vi.waitFor(() => expect(desktop.renderChatMinutesPdf).toHaveBeenCalledOnce())
  revoke()
  finish({ filename: ID + '.pdf' })
  await pending
  expect(desktop.cancelChatMinutesPdf).not.toHaveBeenCalled()
  expect(state.result.value).toBeNull()
})

it('suppresses entry in privacy or popout mode and surfaces error without regenerating', async () => {
  const { state, fetcher, privacyMode, isPopoutMode } = configure()
  privacyMode.value = true
  await state.open()
  privacyMode.value = false
  isPopoutMode.value = true
  await state.open()
  expect(fetcher).not.toHaveBeenCalled()
  isPopoutMode.value = false
  fetcher.mockResolvedValueOnce(createJson({ detail: '本机模型不可用' }, 503))
  await state.open()
  state.modelId.value = profile.id
  await state.generate()
  expect(state.error.value).toBe('本机模型不可用')
  expect(state.result.value).toBeNull()
  expect(fetcher).toHaveBeenCalledTimes(2)
})

it('does not trigger a browser file save after the conversation changes during download', async () => {
  const { state, selectedContact, fetcher } = configure()
  fetcher.mockResolvedValueOnce(createJson({ id: ID, filename: ID + '.docx' }))
  await state.open()
  state.modelId.value = profile.id
  await state.generate()
  let finish
  fetcher.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const download = state.openOutput()
  selectedContact.value = { username: 'different-room' }
  expect(fetcher.mock.calls[2][1].signal.aborted).toBe(true)
  finish(new Response(new Uint8Array([1]), { headers: { 'Content-Disposition': "attachment; filename*=UTF-8''chat.docx" } }))
  await download
  expect(saveAttachmentDownload).not.toHaveBeenCalled()
  expect(state.result.value).toBeNull()
})

it('prints a local document as literal structure without creating markup from model text', () => {
  const printDocument = document.implementation.createHTMLDocument('')
  const popup = {
    document: printDocument, opener: window, addEventListener: vi.fn(),
    focus: vi.fn(), print: vi.fn(), close: vi.fn(),
  }
  vi.spyOn(window, 'open').mockReturnValue(popup)
  expect(showMinutesPrint(record)).toBe(popup)
  expect(window.open).toHaveBeenCalledOnce()
  expect(popup.opener).toBeNull()
  expect(printDocument.querySelector('script')).toBeNull()
  expect(printDocument.querySelector('li').textContent).toContain('<script>')
  expect(printDocument.querySelector('meta[http-equiv="Content-Security-Policy"]').content).toContain("default-src 'none'")
  expect(popup.print).toHaveBeenCalledOnce()
})

it('shows the plan billing link only while the selected minutes model uses it', async () => {
  const model = { id: 'plan', name: 'ChatGPT', model: 'listed', plan: true }
  const wrapper = mount(ChatMinutesDialog, {
    props: { scope: '会话', profiles: [model, profile], modelId: model.id, format: 'docx',
      busy: '', error: '', outputLabel: '' },
    global: { stubs: { teleport: true } }
  })
  wrappers.push(wrapper)
  expect(wrapper.get('a').attributes('href')).toBe('https://chatgpt.com/settings/usage')
  expect(wrapper.text()).toContain('使用 ChatGPT 套餐')
  await wrapper.setProps({ modelId: profile.id })
  expect(wrapper.text()).not.toContain('ChatGPT 套餐')
  expect(wrapper.find('a').exists()).toBe(false)
})

it('shows readable scope, no profiles state, and the explicit PDF print action', async () => {
  const wrapper = mount(ChatMinutesDialog, {
    props: { scope: '当前会话 · 已加载的前 2 条关键词结果', profiles: [], modelId: '', format: 'pdf',
      busy: '', error: '', outputLabel: '' },
    global: { stubs: { teleport: true } }
  })
  wrappers.push(wrapper)
  expect(wrapper.text()).toContain('已加载的前 2 条关键词结果')
  expect(wrapper.text()).toContain('尚未配置')
  expect(wrapper.get('button[type="submit"]').element.disabled).toBe(true)
  await wrapper.setProps({ outputLabel: '打印或另存 PDF', result: { format: 'pdf', document: record } })
  expect(wrapper.text()).toContain('纪要已就绪')
  expect(wrapper.text()).not.toContain('纪要已保存')
  await wrapper.findAll('button').find(button => button.text() === '打印或另存 PDF').trigger('click')
  expect(wrapper.emitted('open-output')).toHaveLength(1)
})

const mountSearch = search => {
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.spyOn(console, 'info').mockImplementation(() => {})
  let state
  const wrapper = mount(defineComponent({ setup() {
    state = useChatSearch({ api: { searchChatMessages: search, listChatSearchSenders: vi.fn().mockResolvedValue({ status: 'success', senders: [] }) }, contacts: ref([{ username: 'room' }]),
      selectedAccount: ref('a'), selectedContact: ref({ username: 'room' }), privacyMode: ref(true),
      selectContact: vi.fn(), searchContext: ref({ active: false }) })
    return () => null
  } }))
  wrappers.push(wrapper)
  return state
}

const minutesCriteria = { scope: 'conversation', username: 'room', retrieval_mode: 'keyword',
  sender: 'alice', session_type: '', start_time: 123, end_time: 456 }

it.each([['项目', 'text'], ['', 'file,link']])('keeps at most 80 fresh result anchors with query %j and types %s', async (query, types) => {
  const hits = [{ username: 'unrelated', id: 'wrong' }, { username: 'room', id: 'm0' },
    ...Array.from({ length: 84 }, (_, index) => ({ username: 'room', id: 'm' + index, text: 'message body must not be sent' }))]
  const search = vi.fn().mockResolvedValue({ status: 'success', hits, total: hits.length })
  const state = mountSearch(search)
  await state.applySavedSearch({ ...minutesCriteria, query, render_types: types })
  expect(search).toHaveBeenCalledWith(expect.objectContaining({ q: query, username: 'room', render_types: types }))
  const selected = state.minutesSearchSelection.value
  expect(selected).toEqual({ keyword: query, render_types: types, sender: 'alice', start_time: 123, end_time: 456,
    hits: Array.from({ length: 80 }, (_, index) => ({ username: 'room', id: 'm' + index })) })
  state.messageSearchRenderType.value = 'image'
  expect(state.minutesSearchSelection.value).toBeNull()
})

it.each([
  { scope: 'global', query: '', render_types: 'file' },
  { retrieval_mode: 'hybrid', query: '项目', render_types: 'file' },
])('does not select minutes evidence from %j', async criteria => {
  const search = vi.fn().mockResolvedValue({ status: 'success', hits: [{ username: 'room', id: 'anchor' }] })
  const state = mountSearch(search)
  await state.applySavedSearch({ ...minutesCriteria, ...criteria })
  expect(search).toHaveBeenCalledOnce()
  expect(state.minutesSearchSelection.value).toBeNull()
})

it('does not expose late type-only results after the selected type changed', async () => {
  let finish
  const search = vi.fn(() => new Promise(resolve => { finish = resolve }))
  const state = mountSearch(search)
  const pending = state.applySavedSearch({ ...minutesCriteria, query: '', render_types: 'file' })
  await vi.waitFor(() => expect(search).toHaveBeenCalledOnce())
  state.messageSearchRenderType.value = 'voice'
  finish({ status: 'success', hits: [{ username: 'room', id: 'anchor' }] })
  await pending
  expect(state.minutesSearchSelection.value).toBeNull()
})
