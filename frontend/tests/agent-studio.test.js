import { agentSettings, approvals } from './fixtures/agent-routing'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ChatAgentPanel from '../components/chat/ChatAgentPanel.vue'
import AgentStudioDialog from '../components/chat/AgentStudioDialog.vue'

const saved = { id: 'a'.repeat(32), title: '产品例会', relationship: '同事', goal: '敲定时间', boundaries: '不擅作主张', approval: 'manual' }
let wrapper, request, state
beforeEach(() => {
  state = ref({ selected: {}, drafts: {}, pinned: {} })
  request = vi.fn(async (path, options = {}) => {
    if (path === '/settings') return agentSettings([{ id: 'local', name: '本地', model: 'model' }], { profile_id: 'local', model_id: 'model' })
    if (path === '/permissions') return approvals(options.query, 'local', 'model', 'other')
    if (path.includes('/model-capabilities')) return { metadata: {} }
    if (path === '/conversations') return [{ username: 'team', name: '项目群' }]
    if (path === '/agent/specialists') return options.method === 'POST' ? { ...options.body, id: 'b'.repeat(32) } : [saved]
    if (path === '/agent/threads') {
      if (options.method !== 'POST') return []
      return { id: 'new', ...options.body, messages: [], title: '新的对话', specialist: { id: saved.id, title: saved.title } }
    }
    if (path.endsWith('/messages')) return { id: 'turn', thread_id: 'new', account: 'a', status: 'completed', answer: '收到', citations: [], timeline: [] }
    throw new Error(path)
  })
  vi.stubGlobal('useState', () => state)
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.stubGlobal('useAiApi', () => ({ request, agentEvents: () => () => {} }))
})
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.unstubAllGlobals() })

const open = async (component, props = {}) => {
  wrapper = mount(component, {
    attachTo: document.body, props: { account: 'a', ...props },
    global: { stubs: { AiSidebar: true, AgentLibraryScopePicker: true } }
  })
  await flushPromises()
  return component === AgentStudioDialog ? new DOMWrapper(document.body) : wrapper
}
async function click(selector) {
  await new DOMWrapper(document.body).get(selector).trigger('click')
  await flushPromises()
}
async function advance() {
  await new DOMWrapper(document.body).get('dialog form').trigger('submit')
  await flushPromises()
}
const writes = path => request.mock.calls.filter(([url, opts]) => url === path && opts.method === 'POST')

it('应用上锁时关闭专员向导并取消未完成的读取', async () => {
  let lock
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged: listener => { lock = listener; return vi.fn() },
    onBackendChanging: () => vi.fn()
  })
  await open(ChatAgentPanel, { presentation: 'page' })
  await click('[aria-label="沟通专员"]')
  const [, options] = request.mock.calls.find(([path]) => path === '/agent/specialists')
  expect(document.getElementById('studio-title')).toBeTruthy()
  lock(true)
  await flushPromises()
  expect(options.signal.aborted).toBe(true)
  expect(document.getElementById('studio-title')).toBeNull()
})

it.each(['跨部门协作', '客户跟进', '家校沟通', '会议约时间'])('通过 %s 模板完成四轮问答，保存前不调用模型或发送', async title => {
  const w = await open(AgentStudioDialog, { privacyMode: true })
  expect(w.get('dialog').element.open).toBe(true)
  await w.findAll('.templates button').find(item => item.text().includes(title)).trigger('click')
  expect(w.get('input').element.value).toBe(title)
  expect(w.get('textarea').classes()).toContain('privacy-blur')
  for (const [i, key] of ['对象关系', '沟通目标', '禁区边界'].entries()) {
    expect(w.get('[role=status]').text()).toContain('第 ' + (i + 1) + ' / 4 轮')
    const answer = w.get('textarea[aria-label="' + key + '"]')
    expect(answer.element.value).not.toBe('')
    await answer.setValue(key + ' 示例')
    await advance()
  }
  expect(w.get('[role=status]').text()).toContain('第 4 / 4 轮')
  expect(w.get('[value=preview]').element.checked).toBe(true)
  await w.get('[value=review]').setValue()
  expect(request).toHaveBeenCalledTimes(1)
  await advance()
  expect(request).toHaveBeenCalledTimes(2)
  expect(writes('/agent/specialists')[0][1]).toMatchObject({
    query: { account: 'a' }, retry: 0,
    body: { title, relationship: '对象关系 示例', goal: '沟通目标 示例', boundaries: '禁区边界 示例', approval: 'review' }
  })
  expect(wrapper.emitted('select')).toEqual([[{ id: 'b'.repeat(32), title }]])
})

it('回到上一轮保留输入，读取或保存失败不会假装成功', async () => {
  request.mockRejectedValueOnce(new Error('读取中断'))
  const w = await open(AgentStudioDialog)
  expect(w.get('[role=alert]').text()).toContain('读取中断')
  await click('dialog > button')
  await click('details button:last-child')
  await w.get('textarea').setValue('  ')
  expect(w.get('[type=submit]').attributes('disabled')).toBeDefined()
  await w.get('textarea').setValue('伙伴')
  await advance()
  await click('footer button:first-child')
  expect(w.get('textarea').element.value).toBe('伙伴')
  await advance(); await advance(); await advance()
  expect(w.get('[value=manual]').element.checked).toBe(true)
  request.mockRejectedValueOnce(new Error('保存失败'))
  await advance()
  expect(w.get('[role=alert]').text()).toContain('保存失败')
  expect(w.get('dl').text()).toContain('伙伴')
  expect(wrapper.emitted('select')).toBeUndefined()
  expect(writes('/agent/specialists')[0][1].body.id).toBeUndefined()
})

it('拒绝损坏的专员与审批被更改的保存结果，空白创建不默认授权', async () => {
  request.mockResolvedValueOnce([{ ...saved, approval: 'unknown' }])
  const w = await open(AgentStudioDialog)
  expect(w.get('[role=alert]').text()).toContain('配置返回格式异常')
  await click('dialog > button')
  await w.findAll('button').find(button => button.text() === '从空白创建').trigger('click')
  expect(w.get('input').element.value).toBe('')
  await w.get('input').setValue('新专员')
  for (const answer of ['同事', '问候', '不追问']) {
    await w.get('textarea').setValue(answer)
    await advance()
  }
  expect(w.get('[value=preview]').element.checked).toBe(true)
  request.mockImplementationOnce(async (path, { body }) => ({ ...body, id: saved.id, approval: 'review' }))
  await advance()
  expect(w.get('[role=alert]').text()).toContain('保存结果与填写的专员配置不一致')
  expect(wrapper.emitted('select')).toBeUndefined()
})

it.each(['chat', 'library'])('选用与停用只换新对话，保留未发送的问题和原 %s 范围', async source => {
  const library = { account: 'a', folder_id: 'folder', version_id: 'v2', version_name: '旧版', version_number: 2, item_count: 2 }
  const w = await open(ChatAgentPanel, { presentation: 'page', privacyMode: true, libraryTarget: source === 'library' ? library : null })
  if (source === 'chat') {
    await click('[aria-label="选择聊天范围"]')
    await w.get('input[aria-label="所有聊天"]').setValue(false)
    await w.get('input[value=team]').setValue(true)
    await click('[aria-label="应用聊天范围"]')
  }
  expect(request.mock.calls.some(([url]) => url === '/agent/specialists')).toBe(false)
  await w.get('textarea').setValue('约一下时间')
  await click('[aria-label="沟通专员"]')
  await click('details .primary')
  expect(document.querySelector('dialog')).toBeNull()
  expect(w.get('[aria-label="沟通专员"] .privacy-blur').text()).toBe(saved.title)
  expect(w.get('textarea').element.value).toBe('约一下时间')
  expect(writes('/agent/threads')).toHaveLength(0)
  await click('.agent-send')
  const expected = source === 'library' ? { library_scope: { folder_id: 'folder', version_id: 'v2' } } : { chat_scope: ['team'] }
  expect(writes('/agent/threads')[0][1].body).toEqual({ account: 'a', username: '', origin: 'agent', specialist_id: saved.id, ...expected })
  expect(writes('/agent/threads/new/messages')[0][1].body.text).toBe('约一下时间')
  await w.get('textarea').setValue('未发送的第二个问题')
  await click('[aria-label="沟通专员"]')
  await new DOMWrapper(document.body).findAll('dialog button').find(button => button.text() === '不使用专员').trigger('click')
  await flushPromises()
  expect(w.vm.thread).toBeNull()
  expect(w.vm.specialist).toBeNull()
  expect(w.get('textarea').element.value).toBe('未发送的第二个问题')
  if (source === 'library') expect(w.vm.libraryScope.version_id).toBe('v2')
  else expect(w.vm.chatScope).toEqual(['team'])
})

it('切换账号后取消未完成的创建，迟到的响应不能替新账号选中旧专员', async () => {
  const w = await open(ChatAgentPanel, { presentation: 'page' })
  await click('[aria-label="沟通专员"]')
  await click('.templates button')
  await advance(); await advance(); await advance()
  let finish
  request.mockImplementationOnce((path, { body }) => new Promise(resolve => { finish = () => resolve({ id: saved.id, ...body }) }))
  await advance()
  expect(document.querySelector('dialog [type=submit]').disabled).toBe(true)
  await w.setProps({ account: 'b' })
  expect(writes('/agent/specialists')[0][1].signal.aborted).toBe(true)
  finish()
  await flushPromises()
  expect(document.querySelector('dialog')).toBeNull()
  expect(w.vm.specialist).toBeUndefined()
  expect(writes('/agent/threads')).toHaveLength(0)
})

it('按账号保留尚未发送的选用项，主动新建普通对话会清除专员，聊天侧栏没有该入口', async () => {
  const w = await open(ChatAgentPanel, { presentation: 'page' })
  await click('[aria-label="沟通专员"]')
  await click('details .primary')
  expect(w.vm.specialist.id).toBe(saved.id)
  await w.setProps({ account: 'b' }); await flushPromises()
  expect(w.vm.specialist).toBeUndefined()
  await w.setProps({ account: 'a' }); await flushPromises()
  expect(w.vm.specialist.id).toBe(saved.id)
  await click('[aria-label="新建 AI 对话"]')
  expect(w.vm.specialist).toBeUndefined()
  await w.setProps({ presentation: 'panel', contact: { username: 'team' } }); await flushPromises()
  expect(w.find('[aria-label="沟通专员"]').exists()).toBe(false)
})
