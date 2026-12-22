import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createEchoWorld } from '~/lib/wrapped-echo-world'
import EchoWorld from '~/components/wrapped/echo/EchoWorld.vue'
import AgentChatScopePicker from '~/components/chat/AgentChatScopePicker.vue'
import AgentThreadList from '~/components/chat/AgentThreadList.vue'
import ChatAgentPanel from '~/components/chat/ChatAgentPanel.vue'
import TimeMachineMessage from '~/components/TimeMachineMessage.vue'
import { renderAgentMarkdown } from '~/utils/agentMarkdown'
import {
  PRIVACY_BLUR_WHITELIST_KEY,
  PRIVACY_WHITELIST_EVENT,
  reloadPrivacyWhitelist,
  resetPrivacyWhitelistTestCache,
  usePrivacyWhitelist,
} from '~/utils/privacyWhitelist'

const gpu = vi.hoisted(() => ({ renders: 0, finishes: 0, labelDraws: 0 }))

vi.mock('three', async importOriginal => {
  const actual = await importOriginal()
  return {
    ...actual,
    WebGLRenderer: class {
      constructor() {
        this.debug = {}
        this.info = { autoReset: false, reset() {}, render: { calls: 1, triangles: 1 } }
      }
      setPixelRatio() {}
      setSize() {}
      dispose() {}
      getContext() {
        return {
          finish() {
            gpu.finishes += 1
          },
        }
      }
    },
    TextureLoader: class {
      load(_url, success) {
        const tex = new actual.Texture()
        queueMicrotask(() => success?.(tex))
        return tex
      }
    },
  }
})
vi.mock('three/addons/postprocessing/EffectComposer.js', () => ({
  EffectComposer: class {
    addPass() {}
    setSize() {}
    dispose() {}
    render() {
      gpu.renders += 1
    }
  },
}))
vi.mock('three/addons/postprocessing/UnrealBloomPass.js', () => ({
  UnrealBloomPass: class { dispose() {} },
}))
vi.mock('three/addons/postprocessing/OutputPass.js', () => ({
  OutputPass: class { dispose() {} },
}))

const read = rel => readFileSync(resolve(__dirname, '..', rel), 'utf8')

const emptyEchoData = () => ({ months: [], hours: [], contacts: [], phrases: [], emojis: [] })
const richEchoData = () => ({
  months: [{ month: 2, days: 29, counts: Array.from({ length: 29 }, (_, i) => (i === 28 ? 5 : 0)) }],
  hours: Array.from({ length: 24 }, (_, i) => i),
  contacts: [{ displayName: '林舟' }],
  phrases: [{ word: '周末见', count: 4 }],
  emojis: [{ label: '微笑', emoji: '😊', count: 3 }],
})

describe('Agent + 更多 + 隐私 cold-open & interaction performance regressions', () => {
  describe('Wrapped EchoWorld avoids redundant scene rebuilds and interactive gl.finish stalls', () => {
    let world
    let wrapper
    beforeEach(() => {
      gpu.renders = 0
      gpu.finishes = 0
      gpu.labelDraws = 0
      Object.defineProperty(document, 'fonts', { configurable: true, get: () => ({ status: 'loaded', ready: Promise.resolve() }) })
      vi.stubGlobal('requestAnimationFrame', () => 1)
      vi.stubGlobal('cancelAnimationFrame', () => {})
      vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
      vi.spyOn(window, 'matchMedia').mockImplementation(() => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
      vi.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect').mockReturnValue({
        width: 1000, height: 600, left: 0, top: 0, right: 1000, bottom: 600,
      })
      const ctx = new Proxy(
        {
          fillText: vi.fn(() => { gpu.labelDraws += 1 }),
          measureText: text => ({ width: String(text).length * 20 }),
        },
        { get: (target, key) => (key in target ? target[key] : () => {}) },
      )
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx)
    })
    afterEach(() => {
      wrapper?.unmount()
      wrapper = null
      world?.dispose()
      world = null
      vi.restoreAllMocks()
      vi.unstubAllGlobals()
      delete document.fonts
    })

    it('skips rebuilding Scene 0 when background cards populate unrelated data, while still validating inputs', () => {
      world = createEchoWorld(document.createElement('canvas'), {
        year: 2024,
        data: emptyEchoData(),
        motion: false,
        initialScene: 0,
      })
      expect(gpu.renders).toBe(1)
      const genBefore = world.getState().generation

      // Background cards arrive for months, hours, contacts, phrases, emojis — Scene 0 only displays year.
      const rebuilt = world.setData({ year: 2024, data: richEchoData(), privacy: false }, 0)
      expect(rebuilt).toBe(false)
      expect(world.getState().generation).toBe(genBefore)
      expect(gpu.renders).toBe(1)

      // Validation still runs at boundary even when active scene does not read that collection.
      expect(() => world.setData({
        year: 2024,
        data: { ...emptyEchoData(), hours: [1, 2] },
        privacy: false,
      }, 0)).toThrow(/24/)

      // Year change DOES rebuild Scene 0.
      const rebuiltYear = world.setData({ year: 2025, data: emptyEchoData(), privacy: false }, 0)
      expect(rebuiltYear).toBe(true)
      expect(world.getState().generation).toBeGreaterThan(genBefore)
      expect(gpu.renders).toBe(2)
    })

    it('mounts EchoWorld with a single render and zero gl.finish(), reserving gl.finish() for prepareCapture()', async () => {
      wrapper = mount(EchoWorld, {
        props: { year: 2024, data: emptyEchoData(), scene: 2, motion: false },
      })
      await flushPromises()
      expect(wrapper.emitted('ready')).toHaveLength(1)
      expect(gpu.renders).toBe(1)
      expect(gpu.finishes).toBe(0)

      // Unrelated card updates on Scene 2 (only uses contacts) do not trigger rebuild or extra render.
      await wrapper.setProps({
        data: { ...emptyEchoData(), hours: Array(24).fill(1), phrases: [{ word: '你好', count: 2 }] },
      })
      await flushPromises()
      expect(gpu.renders).toBe(1)

      // Contacts update on Scene 2 DOES rebuild.
      await wrapper.setProps({
        data: { ...emptyEchoData(), contacts: [{ displayName: '陈晨' }] },
      })
      await flushPromises()
      expect(gpu.renders).toBe(2)
      expect(gpu.finishes).toBe(0)

      // Explicit screenshot capture performs single render + gl.finish().
      await wrapper.vm.prepareCapture()
      expect(gpu.renders).toBe(3)
      expect(gpu.finishes).toBe(1)
    })

    it('skips redundant renders on irrelevant setSelection keys and keeps point-light count constant across scenes', () => {
      world = createEchoWorld(document.createElement('canvas'), {
        year: 2024,
        data: richEchoData(),
        motion: false,
        initialScene: 0,
      })
      expect(gpu.renders).toBe(1)

      // Hour/contact/phrase selection updates do not affect Scene 0 and must not re-render.
      world.setSelection({ month: 2, hour: 15, contact: 0, phrase: 0, emoji: 0, metric: 'voice', gather: true })
      expect(gpu.renders).toBe(1)

      // Switching to Scene 2 applies stored selection and renders once.
      world.setScene(2)
      expect(gpu.renders).toBe(2)

      // Re-sending identical contact selection on Scene 2 does not trigger a duplicate render.
      world.setSelection({ month: 2, hour: 15, contact: 0, phrase: 0, emoji: 0, metric: 'voice', gather: true })
      expect(gpu.renders).toBe(2)

      // Changing contact selection on Scene 2 DOES render.
      world.setSelection({ month: 2, hour: 15, contact: 1, phrase: 0, emoji: 0, metric: 'voice', gather: true })
      expect(gpu.renders).toBe(3)
    })
  })

  describe('Privacy whitelist O(1) index stays consistent across mutations and corruption recovery', () => {
    beforeEach(() => {
      localStorage.clear()
      resetPrivacyWhitelistTestCache()
    })
    afterEach(() => {
      localStorage.clear()
      resetPrivacyWhitelistTestCache()
    })

    it('maintains O(1) lookup consistency across add, case-insensitive hit, remove, clear, reload, and corrupt reset', () => {
      const wl = usePrivacyWhitelist()
      for (let i = 0; i < 60; i += 1) {
        wl.addWhitelistContact({ username: `wxid_user_${i}`, displayName: `用户 ${i}` }, 'acc_a')
      }
      expect(wl.isContactWhitelisted('WXID_USER_42', 'acc_a')).toBe(true)
      expect(wl.isContactWhitelisted({ id: 'wxid_user_59' }, 'acc_a')).toBe(true)
      expect(wl.isContactWhitelisted('wxid_user_42', 'acc_b')).toBe(false)
      expect(wl.isContactWhitelisted('wxid_missing', 'acc_a')).toBe(false)

      wl.removeWhitelistContact('wxid_user_42', 'acc_a')
      expect(wl.isContactWhitelisted('wxid_user_42', 'acc_a')).toBe(false)
      expect(wl.isContactWhitelisted('wxid_user_41', 'acc_a')).toBe(true)

      wl.clearWhitelist('acc_a')
      expect(wl.isContactWhitelisted('wxid_user_41', 'acc_a')).toBe(false)

      // Corrupt storage fails closed immediately.
      localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, '{bad-json')
      reloadPrivacyWhitelist()
      expect(wl.whitelistCorrupt.value).toBe(true)
      expect(wl.isContactWhitelisted('wxid_user_0', 'acc_a')).toBe(false)

      // Recovery re-enables indexed lookups.
      wl.resetCorruptWhitelist()
      wl.addWhitelistContact('wxid_recovered', 'acc_a')
      expect(wl.isContactWhitelisted('wxid_recovered', 'acc_a')).toBe(true)
    })

    it('avoids duplicate localStorage re-reads on self-dispatched whitelist commits while still honoring external events', () => {
      const wl = usePrivacyWhitelist()
      const getItemSpy = vi.spyOn(localStorage, 'getItem')
      getItemSpy.mockClear()

      wl.addWhitelistContact({ username: 'wxid_self_1', displayName: '自写' }, 'acc_self')
      expect(getItemSpy).not.toHaveBeenCalled()
      expect(wl.isContactWhitelisted('wxid_self_1', 'acc_self')).toBe(true)

      // External update + custom event DOES reload from storage.
      const externalPayload = {
        version: 1,
        byAccount: { acc_self: [{ username: 'wxid_ext_2', displayName: '外部' }] },
      }
      localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, JSON.stringify(externalPayload))
      window.dispatchEvent(new CustomEvent(PRIVACY_WHITELIST_EVENT))
      expect(getItemSpy).toHaveBeenCalledTimes(1)
      expect(wl.isContactWhitelisted('wxid_ext_2', 'acc_self')).toBe(true)
      expect(wl.isContactWhitelisted('wxid_self_1', 'acc_self')).toBe(false)
      getItemSpy.mockRestore()
    })
  })

  describe('Agent scope picker, thread list progressive rendering & O(1) markdown citation lookup', () => {
    let wrapper
    afterEach(() => {
      wrapper?.unmount()
      wrapper = null
      vi.unstubAllGlobals()
      vi.restoreAllMocks()
    })

    it('AgentChatScopePicker renders 80 options initially for 200 chats, searches across all 200, and expands on demand', async () => {
      const conversations = Array.from({ length: 200 }, (_, i) => ({
        username: i % 5 === 0 ? `group_${i}@chatroom` : `wxid_chat_${i}`,
        name: `会话 ${i}`,
      }))
      vi.stubGlobal('useAiApi', () => ({
        request: vi.fn(async path => (path === '/conversations' ? conversations : [])),
      }))

      wrapper = mount(AgentChatScopePicker, {
        attachTo: document.body,
        props: { account: 'acc', modelValue: null },
        global: { stubs: { SavedChatSetsBar: true } },
      })
      await wrapper.get('[aria-label="选择聊天范围"]').trigger('click')
      await flushPromises()

      expect(wrapper.findAll('.agent-chat-scope-options label')).toHaveLength(80)
      expect(wrapper.find('.agent-chat-scope-more').exists()).toBe(true)

      // Searching finds item #185 immediately without expanding.
      await wrapper.get('[aria-label="搜索聊天范围"]').setValue('会话 185')
      expect(wrapper.findAll('.agent-chat-scope-options label')).toHaveLength(1)
      expect(wrapper.get('.agent-chat-scope-options input').attributes('value')).toBe('group_185@chatroom')

      // Clearing search resets progressive cap; clicking load-more renders next 80.
      await wrapper.get('[aria-label="搜索聊天范围"]').setValue('')
      expect(wrapper.findAll('.agent-chat-scope-options label')).toHaveLength(80)
      await wrapper.get('.agent-chat-scope-more').trigger('click')
      expect(wrapper.findAll('.agent-chat-scope-options label')).toHaveLength(160)
    })

    it('AgentThreadList renders 60 threads initially for 120 items and searches across all 120', async () => {
      const items = Array.from({ length: 120 }, (_, i) => ({
        id: `t_${i}`,
        title: `对话主题 ${i}`,
        username: `u_${i}`,
      }))
      wrapper = mount(AgentThreadList, {
        props: { items, current: 't_0', runningIds: ['t_1', 't_115'] },
      })
      expect(wrapper.findAll('.agent-thread-item')).toHaveLength(60)
      expect(wrapper.findAll('.agent-thread-item')[1].classes()).toContain('is-running')
      expect(wrapper.find('.agent-thread-load-more').exists()).toBe(true)

      await wrapper.get('[aria-label="搜索 AI 会话"]').setValue('对话主题 115')
      expect(wrapper.findAll('.agent-thread-item')).toHaveLength(1)
      expect(wrapper.find('.agent-thread-item').classes()).toContain('is-running')
    })

    it('renderAgentMarkdown assigns deterministic citation numbers with O(1) maps', () => {
      const idA = 'a'.repeat(24)
      const idB = 'b'.repeat(24)
      const idMissing = 'c'.repeat(24)
      const citations = [
        { source: idA, username: 'u1', sender: '甲', text: '内容A' },
        { source: idB, username: 'u2', sender: '乙', text: '内容B' },
      ]
      const sharedIds = []
      const html = renderAgentMarkdown(
        `第一段 [[${idA}]]，合并 [[${idA}], [${idB}]]，缺失 [[${idMissing}]]`,
        citations,
        false,
        [],
        '/api',
        sharedIds,
      )
      expect(sharedIds).toEqual([idA, idB])
      expect(html).toContain(`data-source="${idA}"`)
      expect(html).toContain(`data-source="${idB}"`)
      expect(html).toContain('[来源待核实]')
    })
  })

  describe('Static CSS & lazy-mount invariants across Agent + 更多', () => {
    it('suppresses backdrop-filter inside BizMessages scrollable cards and gates RecordExportDialog', () => {
      const biz = read('components/BizMessages.vue')
      expect(biz).toContain('.biz-card .key-glass')
      expect(biz).toContain('backdrop-filter: none')
      expect(biz).toContain('v-if="exportDialogOpen && !suspended"')
      expect(biz).toContain("defineNamedAsyncComponent('RecordExportDialog'")
      expect(biz).toContain('.biz-workspace :deep(.privacy-blur)')
    })

    it('removes universal .records-page * selector and suppresses .privacy-blur transition in record-pages.css', () => {
      const css = read('assets/css/record-pages.css')
      expect(css).not.toMatch(/\.records-page\s*\*\s*\{/)
      expect(css).toContain('.records-page .privacy-blur')
      expect(css).toContain('transition: none')
    })

    it('gates RecordExportDialog with v-if and pre-computes displayRows in mini-programs, finder, and payments', () => {
      for (const file of ['pages/mini-programs.vue', 'pages/finder.vue', 'pages/payments.vue']) {
        const src = read(file)
        expect(src).toContain("defineNamedAsyncComponent('RecordExportDialog'")
        expect(src).toContain('const displayRows = computed(')
        expect(src).toMatch(/<RecordExportDialog[\s\S]*?v-if="exportDialogOpen/)
      }
    })

    it('lazy-loads GlobalExportDialog and ChatExportJobs sub-panels', () => {
      const globalExport = read('components/GlobalExportDialog.vue')
      const jobs = read('components/ChatExportJobs.vue')
      expect(globalExport).toContain("defineNamedAsyncComponent('ChatExportJobs'")
      expect(jobs).toContain("defineNamedAsyncComponent('ChatExportSchedulePanel'")
      expect(jobs).toContain("defineNamedAsyncComponent('ChatExportMissing'")
      expect(jobs).toContain('content-visibility: auto')
    })

    it('preserves key-glass-accent background in BizMessages and pre-computes displayRows in revokes.vue', () => {
      const biz = read('components/BizMessages.vue')
      expect(biz).toContain('.biz-account-list .key-glass:not(.key-glass-accent)')
      expect(biz).toContain('const displayMessages = computed(')
      const revokes = read('pages/revokes.vue')
      expect(revokes).toContain('const displayRows = computed(')
      expect(revokes).toContain('.revokes-page .privacy-blur')
      const agentPage = read('pages/agent.vue')
      expect(agentPage).toContain('.agent-account-toolbar .privacy-blur')
    })
  })

  describe('Review-round regression tests for prior-attempt bugs', () => {
    let wrapper
    afterEach(() => {
      wrapper?.unmount()
      wrapper = null
      vi.unstubAllGlobals()
      vi.restoreAllMocks()
    })

    it('TimeMachineMessage reuses module-level Intl.DateTimeFormat instead of constructing per instance', () => {
      const ctorSpy = vi.spyOn(Intl, 'DateTimeFormat')
      const wrappers = []
      try {
        for (let i = 0; i < 10; i += 1) {
          wrappers.push(mount(TimeMachineMessage, {
            props: {
              item: {
                id: `m_${i}`,
                username: 'wxid_a',
                conversation_name: '测试会话',
                sender_name: '好友',
                is_sent: false,
                kind: 'text',
                content: `消息 ${i}`,
                create_time: 1765000000 + i * 60,
              },
              imageUrl: '',
              privacy: false,
            },
          }))
        }
        expect(ctorSpy).not.toHaveBeenCalled()
        expect(wrappers[0].find('time').text().length).toBeGreaterThan(0)
      } finally {
        for (const w of wrappers) w.unmount()
      }
    })

    it('ChatAgentPanel does not hang past-run loading when switching A -> B -> A while a stale past-run request is still in flight', async () => {
      const deferred = () => {
        let resolve, reject
        const promise = new Promise((res, rej) => { resolve = res; reject = rej })
        return { promise, resolve, reject }
      }
      const pastCalls = []
      const threads = {
        ta: {
          id: 'ta',
          account: 'acc',
          username: '',
          origin: 'agent',
          title: '会话 A',
          chat_scope: null,
          latest_run: 'ra_latest',
          messages: [
            { id: 'u1', role: 'user', text: '旧问题 A', run_id: 'ra_past' },
            { id: 'a1', role: 'assistant', text: '旧回答 A', run_id: 'ra_past' },
            { id: 'u2', role: 'user', text: '新问题 A', run_id: 'ra_latest' },
            { id: 'a2', role: 'assistant', text: '新回答 A', run_id: 'ra_latest' },
          ],
        },
        tb: {
          id: 'tb',
          account: 'acc',
          username: '',
          origin: 'agent',
          title: '会话 B',
          chat_scope: null,
          latest_run: 'rb_latest',
          messages: [
            { id: 'ub1', role: 'user', text: '问题 B', run_id: 'rb_latest' },
            { id: 'ab1', role: 'assistant', text: '回答 B', run_id: 'rb_latest' },
          ],
        },
      }
      const request = vi.fn(async (path) => {
        if (path === '/settings') return { profiles: [], presets: [], routing: { version: 1, bindings: {}, errors: {}, features: {}, effective: {} } }
        if (path === '/agent/threads') return [threads.ta, threads.tb]
        if (path === '/agent/threads/ta') return threads.ta
        if (path === '/agent/threads/tb') return threads.tb
        if (path === '/agent/runs/ra_latest') return { id: 'ra_latest', thread_id: 'ta', status: 'completed', answer: '新回答 A', timeline: [] }
        if (path === '/agent/runs/rb_latest') return { id: 'rb_latest', thread_id: 'tb', status: 'completed', answer: '回答 B', timeline: [] }
        if (path === '/agent/runs/ra_past') {
          const d = deferred()
          pastCalls.push(d)
          return d.promise
        }
        return []
      })
      const uiState = ref({ selected: {}, drafts: {}, pinned: {}, views: {}, newKeys: {}, chatScopes: {}, libraryScopes: {}, sourceModes: {}, specialists: {}, publicRefs: {} })
      vi.stubGlobal('useState', () => uiState)
      vi.stubGlobal('useApiBase', () => '/api')
      vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
      vi.stubGlobal('useAiApi', () => ({ request, subscribeEvents: () => () => {} }))
      vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })

      wrapper = mount(ChatAgentPanel, {
        props: { account: 'acc', presentation: 'page', canReadChats: true },
        global: { stubs: { AgentModelPicker: true, AgentChatScopePicker: true, AgentContextRing: true } },
      })
      await flushPromises()

      // Open history and click Thread A (triggers first ra_past request, still pending)
      await wrapper.get('[aria-label="AI 对话历史"]').trigger('click')
      await flushPromises()
      await wrapper.findAll('.agent-thread-select')[0].trigger('click')
      await flushPromises()
      expect(pastCalls).toHaveLength(1)
      expect(wrapper.findAll('.agent-run')).toHaveLength(1)

      // Switch to Thread B while ra_past #1 is still in flight
      await wrapper.get('[aria-label="AI 对话历史"]').trigger('click')
      await flushPromises()
      await wrapper.findAll('.agent-thread-select')[1].trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('回答 B')

      // Switch BACK to Thread A BEFORE ra_past #1 resolves -> must issue ra_past #2 under new version!
      await wrapper.get('[aria-label="AI 对话历史"]').trigger('click')
      await flushPromises()
      await wrapper.findAll('.agent-thread-select')[0].trigger('click')
      await flushPromises()
      expect(pastCalls).toHaveLength(2)

      // Stale ra_past #1 resolves with stale payload -> ignored, does not block ra_past #2
      pastCalls[0].resolve({ id: 'ra_past', thread_id: 'ta', status: 'completed', answer: '过期答案', timeline: [{ id: 's0', kind: 'status', status: 'completed', text: '过期步骤', seq: 1 }] })
      await flushPromises()
      expect(wrapper.text()).not.toContain('过期步骤')

      // Fresh ra_past #2 resolves -> renders both AgentRun turns cleanly!
      pastCalls[1].resolve({ id: 'ra_past', thread_id: 'ta', status: 'completed', answer: '最新历史答案 A', timeline: [{ id: 's1', kind: 'status', status: 'completed', text: '最新历史步骤', seq: 1 }] })
      await flushPromises()
      expect(wrapper.findAll('.agent-run')).toHaveLength(2)
      expect(wrapper.text()).toContain('最新历史步骤')
      expect(wrapper.text()).not.toContain('正在加载处理过程…')
    })
  })
})
