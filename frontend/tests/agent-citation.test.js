import { mount, flushPromises, DOMWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { usePrivacyStore } from '../stores/privacy'
import AgentAnswer from '../components/chat/AgentAnswer.vue'
import ChatAgentPanel from '../components/chat/ChatAgentPanel.vue'
import { createAnchorContextCache } from '../utils/anchorContextCache'
import { copyAgentText } from '../utils/agentMarkdown'
import { agentSettings, approvals } from './fixtures/agent-routing'

const sources = ['a', 'b'].map((id, i) => ({ source:id.repeat(24), username:'chat', anchor:`msg${i}`, name:'测试会话', sender:'测试发送者', time:100, text:`原文 ${i + 1}` }))
let wrapper
const mountAnswer = navigation => {
  wrapper = mount(AgentAnswer, { attachTo:document.body, props:{ text:sources.map(s => `内容 [[${s.source}]]`).join('\n'), citations:sources }, global:{ provide:{ agentSourceNavigation:navigation } } })
  wrapper.findAll('.agent-ref').forEach((button, i) => { button.element.getBoundingClientRect = () => ({ top:100 + i * 40, bottom:124 + i * 40, left:100, right:124 }) })
  return wrapper
}
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve=yes; reject=no }); return { promise, resolve, reject } }
beforeEach(() => { vi.stubGlobal('ref', ref); setActivePinia(createPinia()) })
afterEach(() => { wrapper?.unmount(); wrapper=null; vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('引用预览交互', () => {
  it('真实引用浮层的头像、身份和原文独立响应隐私开关，定位与关闭仍可用', async () => {
    const privacy = usePrivacyStore(), view = mountAnswer({})
    await view.find('.agent-ref').trigger('click'); await flushPromises()
    const preview = view.find('.agent-citation-preview')
    const sensitive = () => [preview.find('.agent-avatar'), preview.find('header strong'), preview.find('.agent-citation-text')]
    for (const field of sensitive()) expect(field.element.closest('.privacy-blur')).toBeNull()
    privacy.set(true); await flushPromises()
    for (const field of sensitive()) {
      const boundary = field.element.closest('.privacy-blur')
      expect(boundary, field.element.outerHTML).not.toBeNull()
      expect(preview.element.contains(boundary)).toBe(true)
    }
    for (const button of preview.findAll('button')) {
      expect(button.element.closest('.privacy-blur')).toBeNull()
      expect(button.attributes('disabled')).toBeUndefined()
    }
    privacy.set(false); await flushPromises()
    for (const field of sensitive()) expect(field.element.closest('.privacy-blur')).toBeNull()
  })

  it('人物打开实际来源序号，未在正文编号的关联原文不冒充来源 1', async () => {
    const id = 'c'.repeat(24), inspect = vi.fn(() => true)
    wrapper = mount(AgentAnswer, {attachTo:document.body, props:{
      text:`[[${sources[0].source}]] [[person:${id}]] [[${sources[1].source}]]`, citations:sources,
      references:[{id,kind:'person',name:'330',sources:[sources[1].source],mentioned_sources:[sources[1].source]}],
    },global:{provide:{agentSourceNavigation:{inspect}}}})
    await wrapper.find('[data-person]').trigger('click'); await flushPromises()
    expect(inspect.mock.calls[0][1]).toBe(2)
    await wrapper.setProps({text:`[[person:${id}]]`})
    await wrapper.find('[data-person]').trigger('click'); await flushPromises()
    expect(inspect.mock.calls[1][1]).toBe(0)
  })

  it('人物胶囊优先显示谈到该人物的原消息，头像仍属于实际发送者', async () => {
    const id = 'c'.repeat(24)
    const own = {...sources[0], sender:'乙', text:'乙自己说的话'}
    const mention = {...sources[1], sender:'甲', text:'甲谈到乙的安排'}
    const old = {...sources[0], source:'e'.repeat(24), sender:'丙', text:'无关的旧提及'}
    wrapper = mount(AgentAnswer, {attachTo:document.body, props:{
      text:`[[person:${id}]] [[${mention.source}]]`, citations:[own, old, mention],
      references:[{id, kind:'person', name:'乙', sources:[own.source, old.source, mention.source], mentioned_sources:[old.source, mention.source]}],
    }})
    const button = wrapper.find('[data-person]')
    button.element.getBoundingClientRect = () => ({top:100,bottom:124,left:100,right:124})
    await button.trigger('click'); await flushPromises()
    expect(wrapper.find('.agent-citation-preview').text()).toContain('甲谈到乙的安排')
    expect(wrapper.find('.agent-citation-preview').text()).not.toContain('乙自己说的话')
    expect(wrapper.find('.agent-citation-preview').text()).not.toContain('无关的旧提及')
  })
  it('悬停后点击固定，流式更新保持预览，点击外部关闭', async () => {
    const prepare = vi.fn(), view = mountAnswer({prepare})
    const button = view.find('.agent-ref')
    await button.trigger('pointerover'); await flushPromises()
    expect(view.find('.agent-citation-preview').attributes('popover')).toBe('manual')
    expect(prepare).not.toHaveBeenCalled()
    await button.trigger('click'); await flushPromises()
    expect(prepare).toHaveBeenCalledTimes(1)
    expect(view.find('.agent-citation-preview').exists()).toBe(true)
    await view.setProps({text: `新增内容 [[${sources[0].source}]]`, streaming: true})
    // 新一轮 Markdown 节点在真实布局中仍位于视口内。
    view.find('.agent-ref').element.getBoundingClientRect = () => ({top:100,bottom:124,left:100,right:124})
    await flushPromises()
    expect(view.find('.agent-citation-preview').exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', {bubbles:true}))
    await flushPromises()
    expect(view.find('.agent-citation-preview').exists()).toBe(false)
  })
  it('紧贴引用打开，预读一次，Esc 关闭并将焦点还给原编号', async () => {
    const prepare = vi.fn(), view = mountAnswer({prepare})
    const button = view.find('.agent-ref')
    await button.trigger('click'); await flushPromises()
    expect(prepare).toHaveBeenCalledWith(sources[0])
    expect(view.find('.agent-citation-preview').element.style.top).toBe('132px')
    expect(button.attributes('aria-expanded')).toBe('true')
    await view.find('.agent-citation-preview').trigger('keydown', {key:'Escape'})
    expect(view.find('.agent-citation-preview').exists()).toBe(false)
    expect(document.activeElement).toBe(button.element)
    expect(button.attributes('aria-expanded')).toBe('false')
  })
  it('定位中阻止重复点击，失败保留原文并允许重试', async () => {
    const task = deferred(), locate = vi.fn().mockReturnValueOnce(task.promise).mockResolvedValueOnce(true)
    const view = mountAnswer({locate})
    await view.find('.agent-ref').trigger('click'); await flushPromises()
    await view.find('.agent-citation-locate').trigger('click')
    expect(view.find('.agent-citation-locate').attributes('disabled')).toBeDefined()
    expect(view.text()).toContain('正在定位')
    await view.find('.agent-citation-locate').trigger('click')
    expect(locate).toHaveBeenCalledTimes(1)
    task.reject(new Error('连接暂时中断')); await flushPromises()
    expect(view.find('[role="alert"]').text()).toBe('连接暂时中断')
    expect(view.text()).toContain('原文 1')
    await view.find('.agent-citation-locate').trigger('click'); await flushPromises()
    expect(view.text()).toContain('已定位原消息')
    expect(view.find('[role="alert"]').exists()).toBe(false)
  })
  it('切换到另一引用后，旧定位失败不会污染新预览', async () => {
    const task = deferred(), view = mountAnswer({locate:() => task.promise})
    await view.findAll('.agent-ref')[0].trigger('click'); await flushPromises()
    await view.find('.agent-citation-locate').trigger('click')
    await view.findAll('.agent-ref')[1].trigger('click'); await flushPromises()
    task.reject(new Error('旧请求失败')); await flushPromises()
    expect(view.find('.agent-citation-preview').text()).toContain('原文 2')
    expect(view.find('[role="alert"]').exists()).toBe(false)
    expect(view.find('.agent-citation-locate').attributes('disabled')).toBeUndefined()
  })
})

describe('来源上下文预读缓存', () => {
  const params = { account:'a', username:'u', anchor_id:'m' }
  it('预读和点击共用进行中的请求，按账号隔离', async () => {
    const task = deferred(), fetch = vi.fn(() => task.promise), cache = createAnchorContextCache(fetch)
    const first = cache.read(params)
    expect(cache.read(params)).toBe(first)
    const other = cache.read({...params,account:'b'})
    expect(other).not.toBe(first)
    task.resolve({messages:[{id:'m'}]}); await Promise.all([first,other])
    expect(fetch).toHaveBeenCalledTimes(2)
  })
  it('失败不缓存，过期或清空后重新读取', async () => {
    const now = vi.spyOn(Date,'now').mockReturnValue(0)
    const fetch = vi.fn().mockRejectedValueOnce(new Error('断线')).mockResolvedValue({messages:[]})
    const cache = createAnchorContextCache(fetch)
    await expect(cache.read(params)).rejects.toThrow('断线')
    await cache.read(params); await cache.read(params)
    expect(fetch).toHaveBeenCalledTimes(2)
    now.mockReturnValue(30001); await cache.read(params)
    cache.clear(); await cache.read(params)
    expect(fetch).toHaveBeenCalledTimes(4)
  })
})

describe('公开资料手动查证与草稿引用（Item 37）', () => {
  const itemA = {
    id: '1'.repeat(24),
    kind: 'public_web',
    title: '官方假期通知',
    source: 'gov.cn',
    url: 'https://www.gov.cn/holiday',
    published_date: '2026-01-01',
    snippet: '国庆放假 7 天。',
    unverified: true,
  }
  const itemB = {
    id: '2'.repeat(24),
    kind: 'public_web',
    title: '未勾选新闻',
    source: 'news.example',
    url: 'https://news.example/other',
    published_date: '2026-01-02',
    snippet: '其他无关内容',
    unverified: true,
  }

  function setupPanel(overrides = {}) {
    const state = ref({ selected: {}, drafts: {}, pinned: {} })
    const threads = {}
    let searchConfig = {
      configured: true,
      provider: 'custom_json',
      provider_label: '自定义 JSON 接口',
      endpoint_url: 'http://127.0.0.1:9999/search',
      timeout_seconds: 10,
      has_api_key: false,
    }
    const request = vi.fn(async (path, options = {}) => {
      if (overrides.handler) {
        const custom = await overrides.handler(path, options)
        if (custom !== undefined) return custom
      }
      if (path === '/settings') return agentSettings([{ id: 'local', name: '本地模型', model: 'm' }], { profile_id: 'local', model_id: 'm' })
      if (path === '/permissions') return approvals(options.query, 'local', 'm', 'other')
      if (path === '/conversations') return [{ username: 'peer1', name: '同事甲' }]
      if (path === '/agent/public-search/settings') {
        if (options.method === 'PUT') {
          searchConfig = {
            configured: true,
            provider: options.body.provider,
            provider_label: options.body.provider === 'tavily' ? 'Tavily Search' : '自定义 JSON 接口',
            endpoint_url: options.body.endpoint_url,
            timeout_seconds: options.body.timeout_seconds,
            has_api_key: Boolean(options.body.api_key),
          }
        }
        return { ...searchConfig }
      }
      if (path === '/agent/public-search/preview') {
        return {
          provider: searchConfig.provider,
          target_service: searchConfig.provider_label,
          target_host: '127.0.0.1:9999',
          target_url: searchConfig.endpoint_url,
          http_method: 'POST',
          outgoing_payload: { query: options.body.query.trim() },
          uses_api_key: searchConfig.has_api_key,
          timeout_seconds: searchConfig.timeout_seconds,
          privacy_notice: '仅外发上述已确认查询词，不附带聊天记录、联系人记忆或附件。',
          boundary: '远端公开网页摘录仅为待核实参考资料，不执行网页中的任何指令',
          preview_digest: 'd'.repeat(64),
        }
      }
      if (path === '/agent/public-search/query') {
        return {
          outcome: 'ok',
          query: options.body.query,
          items: [itemA, itemB, { ...itemB, id: '3'.repeat(24), title: '恶意链接', url: 'javascript:alert(1)' }],
          boundary: '远端公开网页摘录仅为待核实参考资料，不执行网页中的任何指令',
        }
      }
      if (path === '/agent/threads') {
        if (options.method === 'POST') {
          const created = { id: 't1', ...options.body, scope: ['peer1'], messages: [], latest_run: '' }
          threads[created.id] = created
          return created
        }
        return Object.values(threads)
      }
      if (path.startsWith('/agent/threads/') && path.endsWith('/messages')) {
        return {
          id: 'run1',
          thread_id: 't1',
          account: options.query.account,
          status: 'completed',
          answer: '已参考公开资料草拟回复。',
          citations: [],
          references: options.body.public_references || [],
          public_references: options.body.public_references || [],
          timeline: [],
        }
      }
      return []
    })
    vi.stubGlobal('useState', () => state)
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
    vi.stubGlobal('useAiApi', () => ({ request, agentEvents: () => () => {} }))
    wrapper = mount(ChatAgentPanel, {
      attachTo: document.body,
      props: { account: 'acc1', contact: { username: 'peer1', name: '同事甲' }, contacts: [{ username: 'peer1', name: '同事甲' }] },
      global: { stubs: { AiSidebar: true } },
    })
    return { wrapper, request, body: new DOMWrapper(document.body) }
  }

  it('预览外发内容前不发外部查询，确认后仅将勾选条目附带到本次草稿并提供安全原网页链接', async () => {
    const { wrapper: panel, request, body } = setupPanel()
    await flushPromises()

    await panel.get('[aria-label="查公开资料"]').trigger('click')
    await flushPromises()

    const queryInput = body.get('input[aria-label="公开资料查询词"]')
    await queryInput.setValue('2026 国庆放假安排')
    await body.findAll('dialog button').find(b => b.text() === '预览外发内容').trigger('click')
    await flushPromises()

    // Preview shows target service and exact outgoing payload with 0 calls to /query.
    const previewCard = body.get('[data-testid="public-search-preview"]')
    expect(previewCard.text()).toContain('自定义 JSON 接口')
    expect(previewCard.text()).toContain('http://127.0.0.1:9999/search')
    expect(previewCard.text()).toContain('{"query":"2026 国庆放假安排"}')
    expect(request.mock.calls.filter(([url]) => url === '/agent/public-search/query')).toHaveLength(0)

    // Confirm and run query.
    await previewCard.findAll('button').find(b => b.text() === '确认并查询').trigger('click')
    await flushPromises()
    const queryCalls = request.mock.calls.filter(([url]) => url === '/agent/public-search/query')
    expect(queryCalls).toHaveLength(1)
    expect(queryCalls[0][1].body).toEqual({
      query: '2026 国庆放假安排',
      confirmed: true,
      preview_digest: 'd'.repeat(64),
    })

    // Unsafe javascript: URL is filtered out; only 2 valid http/https results render with safe rel links.
    const checkboxes = body.findAll('.ps-result-item input[type="checkbox"]')
    expect(checkboxes).toHaveLength(2)
    const links = body.findAll('.ps-origin-link')
    expect(links).toHaveLength(2)
    expect(links[0].attributes('href')).toBe(itemA.url)
    expect(links[0].attributes('rel')).toBe('noopener noreferrer')

    // Check ONLY itemA and attach to current draft.
    await checkboxes[0].setValue(true)
    await body.findAll('dialog footer button').find(b => b.text().includes('引用到本次草稿')).trigger('click')
    await flushPromises()

    // Draft reference bar shows ONLY itemA.
    const draftRefs = panel.get('.agent-draft-public-refs')
    expect(draftRefs.text()).toContain(itemA.title)
    expect(draftRefs.text()).not.toContain(itemB.title)
    expect(draftRefs.get('a').attributes('href')).toBe(itemA.url)
    expect(draftRefs.get('a').attributes('rel')).toBe('noopener noreferrer')

    // Send turn: POST /messages receives ONLY checked itemA in public_references.
    await panel.get('textarea').setValue('请根据通知帮我草拟一段提醒')
    await panel.get('.agent-send').trigger('click')
    await flushPromises()

    const msgCalls = request.mock.calls.filter(([url]) => url.endsWith('/messages'))
    expect(msgCalls).toHaveLength(1)
    expect(msgCalls[0][1].body.public_references).toHaveLength(1)
    expect(msgCalls[0][1].body.public_references[0].id).toBe(itemA.id)

    // Rendered turn shows ONLY itemA with clickable rel="noopener noreferrer" original link.
    const turnRefs = panel.get('.agent-public-refs')
    expect(turnRefs.text()).toContain(itemA.title)
    expect(turnRefs.text()).not.toContain(itemB.title)
    expect(turnRefs.get('a').attributes('href')).toBe(itemA.url)
    expect(turnRefs.get('a').attributes('rel')).toBe('noopener noreferrer')
  })

  it('分别展示无来源、超时、服务异常与取消状态，取消或切号后的迟到响应不修改草稿', async () => {
    const slow = deferred()
    let mode = 'empty'
    const { wrapper: panel, request, body } = setupPanel({
      handler: async (path, options) => {
        if (path !== '/agent/public-search/query') return undefined
        if (mode === 'empty') return { outcome: 'empty', query: options.body.query, items: [], message: '未找到公开来源' }
        if (mode === 'timeout') { const err = new Error('查询超时'); err.status = 504; throw err }
        if (mode === 'error') { const err = new Error('上游服务 502'); err.status = 502; throw err }
        if (mode === 'slow') return slow.promise
      },
    })
    await flushPromises()
    await panel.get('textarea').setValue('保留原草稿')
    await panel.get('[aria-label="查公开资料"]').trigger('click')
    await flushPromises()

    const runOne = async q => {
      await body.get('input[aria-label="公开资料查询词"]').setValue(q)
      await body.findAll('dialog button').find(b => b.text() === '预览外发内容').trigger('click')
      await flushPromises()
      await body.get('[data-testid="public-search-preview"]').findAll('button').find(b => b.text() === '确认并查询').trigger('click')
      await flushPromises()
    }

    mode = 'empty'
    await runOne('冷门词')
    expect(body.get('[data-outcome="empty"]').text()).toContain('未找到')

    mode = 'timeout'
    await runOne('超时词')
    expect(body.get('[data-outcome="timeout"]').text()).toContain('超时')

    mode = 'error'
    await runOne('异常词')
    expect(body.get('[data-outcome="error"]').text()).toContain('502')

    // Start slow request, cancel it, then resolve late response -> must be ignored.
    mode = 'slow'
    await body.get('input[aria-label="公开资料查询词"]').setValue('慢查询')
    await body.findAll('dialog button').find(b => b.text() === '预览外发内容').trigger('click')
    await flushPromises()
    await body.get('[data-testid="public-search-preview"]').findAll('button').find(b => b.text() === '确认并查询').trigger('click')
    await flushPromises()
    const slowCall = request.mock.calls.filter(([url]) => url === '/agent/public-search/query').at(-1)
    await body.get('.ps-cancel-btn').trigger('click')
    await flushPromises()
    expect(slowCall[1].signal.aborted).toBe(true)
    expect(body.get('[data-outcome="cancelled"]').text()).toContain('已取消')

    slow.resolve({ outcome: 'ok', query: '慢查询', items: [itemA] })
    await flushPromises()
    expect(body.findAll('.ps-result-item')).toHaveLength(0)
    expect(panel.find('.agent-draft-public-refs').exists()).toBe(false)
    expect(panel.get('textarea').element.value).toBe('保留原草稿')

    // Switch account during an in-flight search -> dialog closes, signal aborts, new account draft stays untouched.
    const slow2 = deferred()
    request.mockImplementationOnce(async path => path === '/agent/public-search/preview' ? {
      provider: 'custom_json', target_service: '自定义 JSON 接口', target_host: '127.0.0.1:9999',
      target_url: 'http://127.0.0.1:9999/search', http_method: 'POST', outgoing_payload: { query: '切号测试' },
      privacy_notice: '仅外发查询词', boundary: '边界', preview_digest: 'e'.repeat(64),
    } : [])
    request.mockImplementationOnce(() => slow2.promise)
    await body.get('input[aria-label="公开资料查询词"]').setValue('切号测试')
    await body.findAll('dialog button').find(b => b.text() === '预览外发内容').trigger('click')
    await flushPromises()
    await body.get('[data-testid="public-search-preview"]').findAll('button').find(b => b.text() === '确认并查询').trigger('click')
    await flushPromises()
    const switchCall = request.mock.calls.filter(([url]) => url === '/agent/public-search/query').at(-1)

    await panel.setProps({ account: 'acc2' })
    await flushPromises()
    expect(switchCall[1].signal.aborted).toBe(true)
    expect(document.querySelector('dialog.public-search-dialog')).toBeNull()
    slow2.resolve({ outcome: 'ok', query: '切号测试', items: [itemA] })
    await flushPromises()
    expect(panel.find('.agent-draft-public-refs').exists()).toBe(false)
  })

  it('新查询失败/超时清空旧结果，已附加条目重开可见且可取消，切走后新对话公网引用同样清空', async () => {
    const itemC = {
      id: '4'.repeat(24),
      kind: 'public_web',
      title: '第二轮独立资料',
      source: 'docs.example',
      url: 'https://docs.example/second',
      published_date: '2026-02-01',
      snippet: '第二轮摘录',
      unverified: true,
    }
    const postDelay = deferred()
    let searchStep = 1
    let holdMessage = false
    const { wrapper: panel, body } = setupPanel({
      handler: async (path, options) => {
        if (path === '/agent/public-search/query') {
          if (searchStep === 1) return { outcome: 'ok', query: options.body.query, items: [itemA] }
          if (searchStep === 2) { const err = new Error('第二次超时'); err.status = 504; throw err }
          return { outcome: 'ok', query: options.body.query, items: [itemC] }
        }
        if (holdMessage && path.startsWith('/agent/threads/') && path.endsWith('/messages')) {
          return postDelay.promise
        }
        return undefined
      },
    })
    await flushPromises()

    const queryFor = async q => {
      await body.get('input[aria-label="公开资料查询词"]').setValue(q)
      await body.findAll('dialog button').find(b => b.text() === '预览外发内容').trigger('click')
      await flushPromises()
      await body.get('[data-testid="public-search-preview"]').findAll('button').find(b => b.text() === '确认并查询').trigger('click')
      await flushPromises()
    }

    // 1) First query returns itemA; second query times out -> stale itemA MUST be cleared from results.
    await panel.get('[aria-label="查公开资料"]').trigger('click')
    await flushPromises()
    await queryFor('第一轮')
    expect(body.findAll('.ps-result-item')).toHaveLength(1)

    searchStep = 2
    await queryFor('第二轮超时')
    expect(body.get('[data-outcome="timeout"]').text()).toContain('超时')
    expect(body.findAll('.ps-result-item')).toHaveLength(0)

    // 2) Attach itemA, reopen dialog, run a different query returning itemC -> itemA stays visible & toggleable.
    searchStep = 1
    await queryFor('重新查甲')
    await body.get('.ps-result-item input[type="checkbox"]').setValue(true)
    await body.findAll('dialog footer button').find(b => b.text().includes('引用到本次草稿')).trigger('click')
    await flushPromises()
    expect(panel.get('.agent-draft-public-refs').text()).toContain(itemA.title)

    await panel.get('[aria-label="查公开资料"]').trigger('click')
    await flushPromises()
    searchStep = 3
    await queryFor('查丙')
    expect(body.get('.ps-attached-results').text()).toContain(itemA.title)
    expect(body.get('.ps-selected-count').text()).toContain('已勾选 1 条')
    // Uncheck previously attached itemA and check itemC -> only itemC remains attached.
    await body.get('.ps-attached-results input[type="checkbox"]').setValue(false)
    await body.findAll('.ps-results:not(.ps-attached-results) input[type="checkbox"]')[0].setValue(true)
    await body.findAll('dialog footer button').find(b => b.text().includes('引用到本次草稿')).trigger('click')
    await flushPromises()
    expect(panel.get('.agent-draft-public-refs').text()).toContain(itemC.title)
    expect(panel.get('.agent-draft-public-refs').text()).not.toContain(itemA.title)

    // 3) Send on a brand-new thread, switch away before POST resolves -> returning shows clean draft refs.
    holdMessage = true
    await panel.get('textarea').setValue('请起草')
    await panel.get('.agent-send').trigger('click')
    await flushPromises()

    await panel.setProps({ contact: { username: 'peer2', name: '同事乙' } })
    await flushPromises()
    postDelay.resolve({
      id: 'run-new',
      thread_id: 't1',
      account: 'acc1',
      status: 'completed',
      answer: '完成',
      citations: [],
      references: [itemC],
      public_references: [itemC],
      timeline: [],
    })
    await flushPromises()

    await panel.setProps({ contact: { username: 'peer1', name: '同事甲' } })
    await flushPromises()
    expect(panel.find('.agent-draft-public-refs').exists()).toBe(false)
  })
})

describe('引用绑定结构化视觉卡片（Item 36 / F12）', () => {
  const srcA = { source: 'a'.repeat(24), username: 'group_proj', anchor: 'msg_a', name: '项目群', sender: '林舟', time: 1700000001, text: '项目群确认最新报价 12800 元' }
  const srcB = { source: 'b'.repeat(24), username: 'vendor_1', anchor: 'msg_b', name: '供应商甲', sender: '陈青', time: 1700000002, text: '供应商甲承诺周五前交付' }
  const srcC = { source: 'c'.repeat(24), username: 'group_fin', anchor: 'msg_c', name: '财务群', sender: '周敏', time: 1700000003, text: '财务群已核对付款节点' }
  const bogusId = 'f'.repeat(24)
  const cardCitations = [srcA, srcB, srcC]
  const cardBlock = (payload, tag = 'xwechat-card') =>
    `\`\`\`${tag}\n${typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2)}\n\`\`\``

  const allFourCardsText = [
    `总体结论见下表 [[source:${srcA.source}]]：`,
    cardBlock({
      type: 'metrics',
      title: '核心商务指标',
      subtitle: '近 7 天核对结果',
      items: [
        { label: '最新报价', value: '12,800', unit: '元', delta: '-5%', trend: 'down', note: '含税价', sources: [`[[source:${srcA.source}]]`] },
        { label: '承诺交期', value: '周五前', sources: [`[[source:${srcB.source}]]`] },
      ],
      conclusions: [
        { text: '报价与交期均已有聊天原文依据', sources: [`[[source:${srcA.source}]]`, `[[source:${srcB.source}]]`] },
      ],
    }),
    cardBlock({
      type: 'comparison_table',
      title: '多会话报价对比',
      columns: ['会话', '报价', '交付状态'],
      rows: [
        { cells: ['项目群', '12,800 元', '待签约'], sources: [`[[source:${srcA.source}]]`] },
        { cells: ['供应商甲', '11,500 元', '周五前交付'], sources: [`[[source:${srcB.source}]]`] },
      ],
    }, 'visual-card'),
    cardBlock({
      type: 'breakdown',
      title: '讨论议题占比',
      unit: '条',
      total_label: '共 10 条核心消息',
      items: [
        { label: '报价核对', value: 6, note: '含两次调价', sources: [`[[source:${srcA.source}]]`] },
        { label: '付款排期', value: 4, sources: [`[[source:${srcC.source}]]`] },
      ],
    }),
    cardBlock({
      type: 'timeline',
      title: '关键节点时间轴',
      events: [
        { time: '2026-03-10 10:00', title: '确认初版报价', actor: '林舟', detail: '项目群发出 12800 元报价', status: 'info', sources: [`[[source:${srcA.source}]]`] },
        { time: '2026-03-11 16:30', title: '锁定付款节点', actor: '周敏', status: 'confirmed', sources: [`[[source:${srcC.source}]]`] },
      ],
    }),
    `最终审批状态以财务群记录为准 [[source:${srcC.source}]]。`,
  ].join('\n\n')

  it('4 类白名单卡片均正常渲染，全局引用编号连续，且每行/每项点击均可跳回绑定原消息', async () => {
    const locate = vi.fn().mockResolvedValue(true)
    const request = vi.fn()
    vi.stubGlobal('useAiApi', () => ({ request }))
    wrapper = mount(AgentAnswer, {
      attachTo: document.body,
      props: { text: allFourCardsText, citations: cardCitations },
      global: { provide: { agentSourceNavigation: { locate } } },
    })

    const cards = wrapper.findAll('.agent-visual-card')
    expect(cards).toHaveLength(4)
    expect(cards.map(c => c.attributes('data-card-type'))).toEqual([
      'metrics', 'comparison_table', 'breakdown', 'timeline',
    ])

    // Metrics assertions
    expect(cards[0].text()).toContain('核心商务指标')
    expect(cards[0].text()).toContain('12,800')
    expect(cards[0].text()).toContain('报价与交期均已有聊天原文依据')
    // Comparison table assertions
    expect(cards[1].findAll('tbody tr')).toHaveLength(2)
    expect(cards[1].text()).toContain('供应商甲')
    // Breakdown computed bar widths (60% / 40%)
    const bars = cards[2].findAll('.agent-vc-bar-fill')
    expect(bars).toHaveLength(2)
    expect(bars[0].attributes('style')).toContain('width: 60%')
    expect(bars[1].attributes('style')).toContain('width: 40%')
    // Timeline assertions
    expect(cards[3].findAll('.agent-vc-timeline-item')).toHaveLength(2)
    expect(cards[3].text()).toContain('已确认')

    // Global sequential numbering across markdown + cards: srcA -> 1, srcB -> 2, srcC -> 3
    const bySource = id => wrapper.findAll(`button.agent-card-ref[data-source="${id}"]`)
    expect(bySource(srcA.source).length).toBeGreaterThanOrEqual(4)
    expect(bySource(srcB.source).length).toBeGreaterThanOrEqual(3)
    expect(bySource(srcC.source).length).toBeGreaterThanOrEqual(2)
    expect(bySource(srcA.source)[0].text().trim()).toBe('1')
    expect(bySource(srcB.source)[0].text().trim()).toBe('2')
    expect(bySource(srcC.source)[0].text().trim()).toBe('3')

    // Every single data item in every card has at least one clickable citation button that jumps back to its bound original message
    const cardItems = wrapper.findAll('.agent-visual-card [data-card-item]')
    expect(cardItems).toHaveLength(9) // 2 metrics + 1 conclusion + 2 table rows + 2 breakdown + 2 timeline
    for (const item of cardItems) {
      const chips = item.findAll('button.agent-card-ref[data-source]')
      expect(chips.length).toBeGreaterThanOrEqual(1)
      const firstChip = chips[0]
      const expectedId = firstChip.attributes('data-source')
      const expectedSource = cardCitations.find(c => c.source === expectedId)
      firstChip.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 })
      await firstChip.trigger('click')
      await flushPromises()
      const preview = wrapper.find('.agent-citation-preview')
      expect(preview.exists()).toBe(true)
      expect(preview.text()).toContain(expectedSource.text)
      await preview.find('.agent-citation-locate').trigger('click')
      await flushPromises()
      expect(locate).toHaveBeenLastCalledWith(expectedSource)
      await preview.find('button[aria-label="关闭来源预览"]').trigger('click')
      await flushPromises()
    }
    expect(request).not.toHaveBeenCalled()

    // copyAgentText turns visual cards into readable plain text with resolved source labels instead of raw JSON
    const copied = copyAgentText(allFourCardsText, cardCitations)
    expect(copied).toContain('核心商务指标')
    expect(copied).toContain('〔项目群 · 林舟〕')
    expect(copied).toContain('〔供应商甲 · 陈青〕')
    expect(copied).not.toContain('```xwechat-card')
  })

  it('注入 XSS/脚本、畸形 JSON、越界字段、未知类型或未核验引用时零脚本执行且无损降级为可点击 Markdown，0 额外模型调用', async () => {
    delete window.__genuiXss
    const locate = vi.fn().mockResolvedValue(true)
    const request = vi.fn()
    vi.stubGlobal('useAiApi', () => ({ request }))

    const adversarialAnswer = [
      // 1) XSS in card title + valid citation
      cardBlock({
        type: 'metrics',
        title: '<script>window.__genuiXss=1</script>财务汇总',
        items: [{ label: '<img src=x onerror="window.__genuiXss=2">报销', value: '500', sources: [`[[source:${srcA.source}]]`] }],
      }),
      // 2) SVG / javascript: protocol injection + valid citation
      cardBlock({
        type: 'timeline',
        title: '进展',
        events: [{ time: '今天', title: '<svg onload="window.__genuiXss=3">javascript:alert(1)', sources: [`[[source:${srcB.source}]]`] }],
      }),
      // 3) Malformed JSON with raw script tag + valid & bogus citations
      cardBlock(`{ "type": "metrics", "title": "<script>window.__genuiXss=4</script>损坏" [[source:${srcA.source}]] [[source:${bogusId}]]`),
      // 4) Unverified bogus source citation mixed with valid citation
      cardBlock({
        type: 'metrics',
        title: '混合伪造引用',
        items: [{ label: '核对项', value: '1', sources: [`[[source:${srcB.source}]]`, `[[source:${bogusId}]]`] }],
      }),
      // 5) Missing citation on one row
      cardBlock({
        type: 'comparison_table',
        title: '漏引表',
        columns: ['会话', '内容'],
        rows: [
          { cells: ['项目群', '有引用'], sources: [`[[source:${srcA.source}]]`] },
          { cells: ['供应商甲', '缺少引用'] },
        ],
      }),
      // 6) Breakdown out of range (> 100%)
      cardBlock({
        type: 'breakdown',
        title: '越界占比',
        items: [{ label: '异常项', percent: 150, sources: [`[[source:${srcC.source}]]`] }],
      }),
      // 7) Unknown card type + prototype pollution attempt
      cardBlock(`{"__proto__":{"polluted":true},"type":"custom_html","html":"<iframe src=javascript:alert(1)></iframe>","note":"保留引用","sources":["[[source:${srcC.source}]]"]}`),
    ].join('\n\n')

    wrapper = mount(AgentAnswer, {
      attachTo: document.body,
      props: { text: adversarialAnswer, citations: cardCitations },
      global: { provide: { agentSourceNavigation: { locate } } },
    })

    // Zero whitelisted visual cards rendered; zero script/iframe/svg/img/a DOM elements; zero prototype pollution
    expect(wrapper.findAll('.agent-visual-card')).toHaveLength(0)
    expect(wrapper.findAll('.agent-card-fallback').length).toBeGreaterThanOrEqual(7)
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.find('iframe').exists()).toBe(false)
    expect(wrapper.find('svg').exists()).toBe(false)
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('a').exists()).toBe(false)
    expect(window.__genuiXss).toBeUndefined()
    expect(({}).polluted).toBeUndefined()

    // Bogus IDs degrade to [来源待核实] without exposing internal 24-hex IDs
    expect(wrapper.text()).toContain('[来源待核实]')
    expect(wrapper.text()).not.toContain(bogusId)

    // All valid citations (srcA, srcB, srcC) survived fallback as clickable buttons that jump back to original messages
    for (const src of cardCitations) {
      const btn = wrapper.find(`button.agent-ref[data-source="${src.source}"]`)
      expect(btn.exists(), src.source).toBe(true)
      btn.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 })
      await btn.trigger('click')
      await flushPromises()
      expect(wrapper.find('.agent-citation-preview').text()).toContain(src.text)
      await wrapper.find('.agent-citation-locate').trigger('click')
      await flushPromises()
      expect(locate).toHaveBeenLastCalledWith(src)
      await wrapper.find('button[aria-label="关闭来源预览"]').trigger('click')
      await flushPromises()
    }
    expect(request).not.toHaveBeenCalled()
  })

  it('流式未闭合卡片隐藏原始 JSON，闭合后即时渲染，中断未闭合则安全降级；隐私模式与锁屏切号均生效', async () => {
    const privacy = usePrivacyStore()
    const partial = `分析中 [[source:${srcA.source}]]\n\n\`\`\`xwechat-card\n{"type":"metrics","title":"流式指标","items":[{"label":"报价","value":"12800","sources":["[[source:${srcA.source}]]"]}]`
    wrapper = mount(AgentAnswer, {
      attachTo: document.body,
      props: { text: partial, citations: cardCitations, streaming: true },
    })

    // While streaming and unclosed: neutral placeholder, no raw JSON or internal source ID leaked
    expect(wrapper.find('.agent-visual-card-pending').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('"type":"metrics"')
    expect(wrapper.text()).not.toContain(srcA.source)

    // Stream ends before closing fence -> degrades cleanly to Markdown with clickable citation
    await wrapper.setProps({ streaming: false })
    expect(wrapper.find('.agent-visual-card-pending').exists()).toBe(false)
    expect(wrapper.find('.agent-visual-card').exists()).toBe(false)
    expect(wrapper.findAll(`button.agent-ref[data-source="${srcA.source}"]`).length).toBeGreaterThanOrEqual(2)

    // Fence closes -> renders structured visual card
    await wrapper.setProps({ text: `${partial}\n}\n\`\`\``, streaming: false })
    expect(wrapper.find('.agent-visual-card[data-card-type="metrics"]').exists()).toBe(true)

    // Privacy mode blurs sensitive card text while keeping citation buttons unblurred and clickable
    privacy.set(true)
    await flushPromises()
    expect(wrapper.find('.agent-vc-title').element.closest('.privacy-blur')).not.toBeNull()
    expect(wrapper.find('.agent-vc-metric-value').element.closest('.privacy-blur')).not.toBeNull()
    const cardChip = wrapper.find('button.agent-card-ref')
    expect(cardChip.element.closest('.privacy-blur')).toBeNull()
    cardChip.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 })
    await cardChip.trigger('click')
    await flushPromises()
    expect(wrapper.find('.agent-citation-preview').exists()).toBe(true)

    // Lock screen (suspended) immediately closes preview and blocks reopening
    await wrapper.setProps({ suspended: true })
    await flushPromises()
    expect(wrapper.find('.agent-citation-preview').exists()).toBe(false)
    await cardChip.trigger('click')
    await flushPromises()
    expect(wrapper.find('.agent-citation-preview').exists()).toBe(false)
    privacy.set(false)
  })

  it('ChatAgentPanel 回答区渲染视觉卡片、支持点击跳回原消息，且锁屏/切号立即收起预览与出处栏', async () => {
    const locateSource = vi.fn().mockResolvedValue(true)
    let emitLock = null
    window.wechatDesktop = {
      onAppLockChanged: cb => { emitLock = cb; return () => { emitLock = null } },
      onBackendChanging: () => () => {},
    }
    const runData = {
      id: 'run-genui-1',
      thread_id: 'thread-genui-1',
      account: 'acc1',
      status: 'completed',
      answer: allFourCardsText,
      citations: cardCitations,
      references: [],
      timeline: [],
      updated_at: 200,
    }
    const threadData = {
      id: 'thread-genui-1',
      account: 'acc1',
      username: 'group_proj',
      title: '可视化卡片复盘',
      scope: ['group_proj'],
      latest_run: runData.id,
      messages: [
        { id: 'u1', role: 'user', text: '汇总报价和节点', run_id: runData.id },
        { id: 'a1', role: 'assistant', text: runData.answer, run_id: runData.id, citations: cardCitations, references: [] },
      ],
    }
    const state = ref({ selected: { 'acc1:group_proj': threadData.id }, drafts: {}, pinned: {} })
    const request = vi.fn(async (path, options = {}) => {
      if (path === '/settings') return agentSettings([{ id: 'local', name: '本地模型', model: 'm' }], { profile_id: 'local', model_id: 'm' })
      if (path === '/permissions') return approvals(options.query, 'local', 'm', 'other')
      if (path === '/agent/threads') return options.query?.account === 'acc1' ? [{ ...threadData, latest_run_status: 'completed' }] : []
      if (path === `/agent/threads/${threadData.id}`) return { ...threadData }
      if (path === `/agent/runs/${runData.id}`) return { ...runData }
      return []
    })
    vi.stubGlobal('useState', () => state)
    vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
    vi.stubGlobal('useAiApi', () => ({ request, agentEvents: () => () => {} }))

    try {
      wrapper = mount(ChatAgentPanel, {
        attachTo: document.body,
        props: {
          account: 'acc1',
          contact: { username: 'group_proj', name: '项目群' },
          contacts: [{ username: 'group_proj', name: '项目群' }],
          locateSource,
          privacyMode: true,
        },
        global: { stubs: { AiSidebar: true, Teleport: true } },
      })
      await flushPromises()
      request.mockClear()

      expect(wrapper.findAll('.agent-visual-card')).toHaveLength(4)
      // Privacy mode prop from ChatAgentPanel propagates into AgentRun -> AgentAnswer -> AgentVisualCard
      expect(wrapper.find('.agent-vc-title').element.closest('.privacy-blur')).not.toBeNull()

      const chip = wrapper.find('.agent-visual-card[data-card-type="timeline"] button.agent-card-ref[data-source="' + srcC.source + '"]')
      wrapper.find('.agent-conversation').element.getBoundingClientRect = () => ({ top: 0, bottom: 700, left: 0, right: 700 })
      chip.element.getBoundingClientRect = () => ({ top: 100, bottom: 124, left: 100, right: 124 })
      await chip.trigger('click')
      await flushPromises()
      expect(wrapper.find('.agent-citation-preview').text()).toContain(srcC.text)

      // Locate jumps back to original message with 0 extra model calls
      await wrapper.find('.agent-citation-locate').trigger('click')
      await flushPromises()
      expect(locateSource).toHaveBeenCalledWith(srcC)
      expect(request).not.toHaveBeenCalled()

      // App lock immediately closes any open preview inside ChatAgentPanel
      emitLock(true)
      await flushPromises()
      expect(wrapper.find('.agent-citation-preview').exists()).toBe(false)
      emitLock(false)
      await flushPromises()

      // Reopen preview then switch account -> preview closes immediately and old cards are cleared
      await chip.trigger('click')
      await flushPromises()
      expect(wrapper.find('.agent-citation-preview').exists()).toBe(true)
      await wrapper.setProps({ account: 'acc2' })
      await flushPromises()
      expect(wrapper.find('.agent-citation-preview').exists()).toBe(false)
      expect(wrapper.findAll('.agent-visual-card')).toHaveLength(0)
    } finally {
      delete window.wechatDesktop
    }
  })

  it('AgentVisualCard 严格不使用 v-html 或动态危险标签，且普通代码块不被误解析为视觉卡片', async () => {
    const fs = await import('node:fs')
    const path = await import('node:path')
    const sourceCode = fs.readFileSync(path.resolve('components/chat/AgentVisualCard.vue'), 'utf8')
    expect(sourceCode).not.toContain('v-html')
    expect(sourceCode).not.toContain('innerHTML')
    expect(sourceCode).not.toMatch(/<component\b/i)

    const codeOnly = [
      '```json',
      JSON.stringify({ type: 'metrics', title: '普通代码示例', items: [{ label: 'a', value: '1', sources: [`[[source:${srcA.source}]]`] }] }),
      '```',
      '',
      '````markdown',
      '```xwechat-card',
      JSON.stringify({ type: 'metrics', title: '嵌套示例', items: [{ label: 'a', value: '1', sources: [`[[source:${srcA.source}]]`] }] }),
      '```',
      '````',
    ].join('\n')
    wrapper = mount(AgentAnswer, { props: { text: codeOnly, citations: cardCitations } })
    expect(wrapper.findAll('.agent-visual-card')).toHaveLength(0)
    expect(wrapper.findAll('pre code').length).toBeGreaterThanOrEqual(2)
  })

  it('卡片底部 conclusions 引入新来源时遵循自上而下的编号顺序，且重复 JSON 键与后端一致降级保留全部标记', async () => {
    delete window.__genuiXss
    // 1) Card items cite srcA/srcB while footer conclusions introduces brand-new srcC -> visual order must be [1], [2], then [3]
    const orderedCard = cardBlock({
      type: 'metrics',
      title: '编号顺序核对',
      items: [
        { label: '报价', value: '12800', sources: [`[[source:${srcA.source}]]`] },
        { label: '交期', value: '周五前', sources: [`[[source:${srcB.source}]]`] },
      ],
      conclusions: [
        { text: '财务群已最终确认付款安排', sources: [`[[source:${srcC.source}]]`] },
      ],
    })
    wrapper = mount(AgentAnswer, { props: { text: orderedCard, citations: cardCitations } })
    const metricChips = wrapper.findAll('[data-card-item="metric"] button.agent-card-ref')
    const conclusionChips = wrapper.findAll('[data-card-item="conclusion"] button.agent-card-ref')
    expect(metricChips.map(b => b.text().trim())).toEqual(['1', '2'])
    expect(conclusionChips.map(b => b.text().trim())).toEqual(['3'])
    wrapper.unmount()

    // 2) Duplicate JSON keys (shadowed bogus source or shadowed XSS title) MUST be rejected on frontend matching backend 1-to-1
    const duplicateKeyCards = [
      cardBlock(`{"type":"metrics","title":"重复来源键","items":[{"label":"报价","value":"12800","sources":["[[source:${bogusId}]]"],"sources":["[[source:${srcA.source}]]"]}]}`),
      cardBlock(`{"type":"metrics","title":"<script>window.__genuiXss=9</script>","\\u0074itle":"覆盖标题","items":[{"label":"交期","value":"周五前","sources":["[[source:${srcB.source}]]"]}]}`),
    ].join('\n\n')
    wrapper = mount(AgentAnswer, { props: { text: duplicateKeyCards, citations: cardCitations } })
    expect(wrapper.findAll('.agent-visual-card')).toHaveLength(0)
    expect(wrapper.find('script').exists()).toBe(false)
    expect(window.__genuiXss).toBeUndefined()
    // Shadowed bogus source is NOT hidden; valid sources remain clickable
    expect(wrapper.text()).toContain('[来源待核实]')
    expect(wrapper.text()).not.toContain(bogusId)
    expect(wrapper.find(`button.agent-ref[data-source="${srcA.source}"]`).exists()).toBe(true)
    expect(wrapper.find(`button.agent-ref[data-source="${srcB.source}"]`).exists()).toBe(true)
  })
})
