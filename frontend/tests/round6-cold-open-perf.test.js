import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import {
  computed,
  defineComponent,
  h,
  nextTick,
  onBeforeUnmount,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SettingsDialog from '~/components/SettingsDialog.vue'
import RecordExportDialog from '~/components/RecordExportDialog.vue'
import SidebarRail from '~/components/SidebarRail.vue'
import QuickSwitcher from '~/components/chat/QuickSwitcher.vue'
import ChatAgentPanel from '~/components/chat/ChatAgentPanel.vue'
import ContactsPage from '~/pages/contacts.vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'
import { defineAsyncModuleComponent, defineNamedAsyncComponent } from '~/utils/asyncComponent'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const readFrontendFile = (relPath) => fs.readFileSync(path.join(__dirname, '..', relPath), 'utf8')

vi.mock('~/lib/server-error-logging', () => ({
  reportServerError: vi.fn(),
  reportServerErrorFromError: vi.fn(),
  reportServerErrorFromResponse: vi.fn(),
}))

const mockPrefetchSettingsDialog = vi.fn()
const mockOpenSettingsDialog = vi.fn()
vi.mock('~/composables/useSettingsDialog', () => ({
  loadSettingsDialog: vi.fn(async () => ({ default: defineComponent({ render: () => h('div') }) })),
  prefetchSettingsDialog: (...args) => mockPrefetchSettingsDialog(...args),
  useSettingsDialog: () => ({
    open: ref(false),
    focusTarget: ref(''),
    replyTarget: ref(null),
    openDialog: (...args) => mockOpenSettingsDialog(...args),
    closeDialog: vi.fn(),
  }),
}))

describe('Round 6 cold-open & chunk-splitting performance regressions', () => {
  const mounted = []
  let originalClient

  const track = (wrapper) => {
    mounted.push(wrapper)
    return wrapper
  }

  beforeEach(() => {
    originalClient = process.client
    setActivePinia(createPinia())
    localStorage.clear()
    mockPrefetchSettingsDialog.mockReset()
    mockOpenSettingsDialog.mockReset()

    vi.stubGlobal('process', { ...process, client: true })
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('reactive', reactive)
    vi.stubGlobal('watch', watch)
    vi.stubGlobal('nextTick', nextTick)
    vi.stubGlobal('onMounted', onMounted)
    vi.stubGlobal('onBeforeUnmount', onBeforeUnmount)
    vi.stubGlobal('onUnmounted', onUnmounted)
    vi.stubGlobal('useHead', vi.fn())
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('useState', (_key, init) => ref(typeof init === 'function' ? init() : null))
    vi.stubGlobal('useRoute', () => reactive({ path: '/chat', query: {}, params: {} }))
    vi.stubGlobal('useRouter', () => ({
      currentRoute: ref({ path: '/chat', query: {}, params: {} }),
      push: vi.fn(async () => {}),
    }))
    vi.stubGlobal('navigateTo', vi.fn(async () => {}))
    vi.stubGlobal('useSettingsDialog', () => ({
      open: ref(false),
      focusTarget: ref(''),
      replyTarget: ref(null),
      openDialog: (...args) => mockOpenSettingsDialog(...args),
      closeDialog: vi.fn(),
    }))
  })

  afterEach(() => {
    for (const w of mounted.splice(0).reverse()) w.unmount()
    process.client = originalClient
    localStorage.clear()
    delete window.wechatDesktop
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  describe('SettingsDialog progressive below-the-fold deferral', () => {
    const createTrackingStub = (name, counts) => defineComponent({
      name,
      props: ['open', 'active', 'privacyMode', 'isDesktopEnv', 'mcpEndpoint', 'localMcpEndpoint', 'fetchAdmin', 'listSessions'],
      setup() {
        counts[name] = (counts[name] || 0) + 1
        return () => h('div', { 'data-mounted-stub': name })
      },
    })

    const installViewportMock = () => {
      const observers = []
      class MockIntersectionObserver {
        constructor(callback, options) {
          this.callback = callback
          this.options = options
          this.observed = new Set()
          this.disconnected = false
          observers.push(this)
        }
        observe(el) {
          this.observed.add(el)
        }
        unobserve(el) {
          this.observed.delete(el)
        }
        disconnect() {
          this.disconnected = true
          this.observed.clear()
        }
        trigger(el, isIntersecting = true) {
          this.callback([{ target: el, isIntersecting }])
        }
      }

      vi.stubGlobal('IntersectionObserver', MockIntersectionObserver)
      vi.spyOn(document.documentElement, 'getBoundingClientRect').mockReturnValue({
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        right: 1280,
        bottom: 900,
        width: 1280,
        height: 900,
      })
      const originalClientHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientHeight')
      Object.defineProperty(HTMLElement.prototype, 'clientHeight', {
        configurable: true,
        get() {
          return this.classList?.contains('settings-scroll-body') ? 600 : 0
        },
      })
      return {
        observers,
        restoreClientHeight: () => {
          if (originalClientHeight) Object.defineProperty(HTMLElement.prototype, 'clientHeight', originalClientHeight)
          else delete HTMLElement.prototype.clientHeight
        },
      }
    }

    const createSettingsMocks = () => {
      const api = {
        getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [], device_preference: 'cpu', active_device: 'cpu' })),
        getSavedKeys: vi.fn(async () => ({ keys: {} })),
        listChatSessions: vi.fn(async () => ({ status: 'success', account: 'acc_1', sessions: [] })),
        getBackendLogFileInfo: vi.fn(async () => ({ path: 'backend.log', exists: true, size_bytes: 128 })),
      }
      const fetchMock = vi.fn(async (url) => {
        if (String(url).includes('/admin/mcp-token')) return { token: 'tok', legacy_token_active: true }
        if (String(url).includes('/admin/mcp-skill-bundle')) return { skill_prompt: 'prompt', skill_markdown: '# skill' }
        return { accounts: ['acc_1'], default_account: 'acc_1' }
      })
      const desktop = {
        getBackendPort: vi.fn(async () => ({ port: 10392, defaultPort: 10392 })),
        getAutoLaunch: vi.fn(async () => ({ enabled: false })),
        getSilentStart: vi.fn(async () => ({ enabled: false })),
        getPreventSleepDuringActiveTasks: vi.fn(async () => ({ enabled: false, active: false })),
        getCloseBehavior: vi.fn(async () => ({ behavior: 'ask' })),
        getOutputDirInfo: vi.fn(async () => ({ path: 'G:\\out', defaultPath: 'G:\\out', isDefault: true, canChange: true })),
        getLogFileInfo: vi.fn(async () => ({ path: 'desktop.log', exists: true })),
        getMcpLanAccess: vi.fn(async () => ({ enabled: false, host: '127.0.0.1' })),
        getAppLockStatus: vi.fn(async () => ({ enabled: false, locked: false })),
        getWindowMaterialStatus: vi.fn(async () => ({ supported: false, baseSurface: 'clear' })),
        getGlobalHotkey: vi.fn(async () => ({ accelerator: '' })),
        onOutputDirChangeProgress: vi.fn(() => () => {}),
        onSettingsChanged: vi.fn(() => () => {}),
        onPowerSaveStatusChanged: vi.fn(() => () => {}),
      }
      vi.stubGlobal('useApi', () => api)
      vi.stubGlobal('$fetch', fetchMock)
      vi.spyOn(window.navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Electron/34.0.0')
      window.wechatDesktop = desktop
      return { api, fetchMock, desktop }
    }

    it('defers below-the-fold heavy children and expensive APIs on cold open, activates on scroll/click, deduplicates, and resets on reopen', async () => {
      const { observers, restoreClientHeight } = installViewportMock()
      try {
        const { api, fetchMock, desktop } = createSettingsMocks()
        const counts = {}
        const stubs = {
          ErrorNotice: true,
          LocalAccelerationSummaryRow: true,
          StorageSettings: createTrackingStub('StorageSettings', counts),
          NotificationSettings: createTrackingStub('NotificationSettings', counts),
          ApplicationBackupSettings: createTrackingStub('ApplicationBackupSettings', counts),
          AiSettings: createTrackingStub('AiSettings', counts),
          McpClientScopes: createTrackingStub('McpClientScopes', counts),
          DiagnosticsPanel: createTrackingStub('DiagnosticsPanel', counts),
        }

        const wrapper = track(mount(SettingsDialog, {
          props: { open: true, focusTarget: '' },
          global: { stubs },
        }))
        await flushPromises()

        // Below-the-fold heavy subtrees must NOT mount on cold open at top
        expect(counts.StorageSettings || 0).toBe(0)
        expect(counts.NotificationSettings || 0).toBe(0)
        expect(counts.ApplicationBackupSettings || 0).toBe(0)
        expect(counts.AiSettings || 0).toBe(0)
        expect(counts.McpClientScopes || 0).toBe(0)
        expect(counts.DiagnosticsPanel || 0).toBe(0)
        expect(wrapper.find('[data-testid="voice-transcript-global-delete"]').exists()).toBe(false)

        // Expensive below-the-fold APIs must NOT fire on cold open
        expect(api.getVoiceTranscriptionStatus).not.toHaveBeenCalled()
        expect(api.getSavedKeys).not.toHaveBeenCalled()
        expect(api.listChatSessions).not.toHaveBeenCalled()
        expect(desktop.getMcpLanAccess).not.toHaveBeenCalled()
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/mcp-token'))).toBe(false)
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/mcp-skill-bundle'))).toBe(false)

        // Above-the-fold eager data still loads immediately
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/log-file'))).toBe(true)
        expect(desktop.getBackendPort).toHaveBeenCalledTimes(1)
        expect(desktop.getOutputDirInfo).toHaveBeenCalledTimes(1)
        expect(observers).toHaveLength(1)
        expect(observers[0].options?.rootMargin).toBe('120px 0px')
        expect(observers[0].observed.size).toBeGreaterThan(0)

        // IntersectionObserver reveals only the scrolled-into-view section
        const aiSection = [...observers[0].observed].find((el) => el.textContent?.includes('AI 服务'))
        expect(aiSection).toBeTruthy()
        observers[0].trigger(aiSection, true)
        await flushPromises()
        expect(counts.AiSettings).toBe(1)
        expect(counts.McpClientScopes || 0).toBe(0)
        expect(api.getVoiceTranscriptionStatus).not.toHaveBeenCalled()

        // Sidebar click activates voice section immediately and deduplicates repeat clicks
        const voiceBtn = wrapper.findAll('.settings-nav-item').find((b) => b.text().includes('语音转文字'))
        expect(voiceBtn).toBeTruthy()
        await voiceBtn.trigger('click')
        await flushPromises()
        expect(api.getVoiceTranscriptionStatus).toHaveBeenCalledTimes(1)
        await voiceBtn.trigger('click')
        await flushPromises()
        expect(api.getVoiceTranscriptionStatus).toHaveBeenCalledTimes(1)

        // Sidebar click activates MCP section + token/skill-bundle fetches
        const mcpBtn = wrapper.findAll('.settings-nav-item').find((b) => b.text().includes('MCP 接入'))
        await mcpBtn.trigger('click')
        await flushPromises()
        expect(counts.McpClientScopes).toBe(1)
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/mcp-token'))).toBe(true)
        expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/mcp-skill-bundle'))).toBe(true)

        // Close resets observer and deferral; reopening at top starts clean again
        const firstObserver = observers[0]
        await wrapper.setProps({ open: false })
        await flushPromises()
        expect(firstObserver.disconnected).toBe(true)

        api.getVoiceTranscriptionStatus.mockClear()
        fetchMock.mockClear()
        await wrapper.setProps({ open: true, focusTarget: '' })
        await flushPromises()
        expect(counts.AiSettings).toBe(1) // did NOT remount on reopen at top
        expect(counts.McpClientScopes).toBe(1)
        expect(api.getVoiceTranscriptionStatus).not.toHaveBeenCalled()
        expect(observers.length).toBeGreaterThanOrEqual(2)
      } finally {
        restoreClientHeight()
      }
    })

    it('immediately activates the target section when opened with an explicit focusTarget', async () => {
      const { restoreClientHeight } = installViewportMock()
      try {
        const { api } = createSettingsMocks()
        const counts = {}
        const stubs = {
          ErrorNotice: true,
          LocalAccelerationSummaryRow: true,
          StorageSettings: createTrackingStub('StorageSettings', counts),
          NotificationSettings: createTrackingStub('NotificationSettings', counts),
          ApplicationBackupSettings: createTrackingStub('ApplicationBackupSettings', counts),
          AiSettings: createTrackingStub('AiSettings', counts),
          McpClientScopes: createTrackingStub('McpClientScopes', counts),
          DiagnosticsPanel: createTrackingStub('DiagnosticsPanel', counts),
        }

        // Direct deep link to voice activates voice immediately while keeping AI/MCP deferred
        const voiceDialog = track(mount(SettingsDialog, {
          props: { open: true, focusTarget: 'voice' },
          global: { stubs },
        }))
        await flushPromises()
        expect(api.getVoiceTranscriptionStatus).toHaveBeenCalledTimes(1)
        expect(counts.AiSettings || 0).toBe(0)
        expect(counts.McpClientScopes || 0).toBe(0)
        voiceDialog.unmount()

        // Network-diagnostics alias maps to AI section, highlights AI nav, mounts AiSettings, and scrolls
        const scrollToCalls = []
        const originalScrollTo = HTMLElement.prototype.scrollTo
        HTMLElement.prototype.scrollTo = function (opts) {
          scrollToCalls.push({ el: this, opts })
        }
        try {
          const netDiagStub = defineComponent({
            name: 'AiSettings',
            setup() {
              counts.AiSettings = (counts.AiSettings || 0) + 1
              return () => h('div', [h('section', { 'data-testid': 'ai-network-diagnostics' }, 'net-diag')])
            },
          })
          const netDiagDialog = track(mount(SettingsDialog, {
            props: { open: true, focusTarget: 'network-diagnostics' },
            global: { stubs: { ...stubs, AiSettings: netDiagStub } },
          }))
          await flushPromises()
          expect(counts.AiSettings).toBe(1)
          expect(counts.McpClientScopes || 0).toBe(0)
          expect(netDiagDialog.get('.settings-nav-item--active').text()).toContain('AI 服务')
          expect(scrollToCalls.length).toBeGreaterThan(0)
          netDiagDialog.unmount()

          // auto-reply + replyTarget scrolls to aiSectionRef immediately even before async [data-reply-notice] mounts,
          // then refines alignment once [data-reply-notice] enters the DOM.
          scrollToCalls.length = 0
          const replyNoticeReady = ref(false)
          const AsyncAutoReplyStub = defineComponent({
            name: 'AiSettings',
            setup() {
              return () => h('div', replyNoticeReady.value ? [h('div', { 'data-reply-notice': '' }, 'reply-notice')] : ['loading'])
            },
          })
          const autoReplyDialog = track(mount(SettingsDialog, {
            props: { open: true, focusTarget: 'auto-reply', replyTarget: { id: 'attempt-1' } },
            global: { stubs: { ...stubs, AiSettings: AsyncAutoReplyStub } },
          }))
          await flushPromises()
          expect(autoReplyDialog.get('.settings-nav-item--active').text()).toContain('AI 服务')
          const initialScrollCount = scrollToCalls.length
          expect(initialScrollCount).toBeGreaterThan(0)

          replyNoticeReady.value = true
          await nextTick()
          await flushPromises()
          expect(scrollToCalls.length).toBeGreaterThan(initialScrollCount)
          expect(autoReplyDialog.find('[data-reply-notice]').exists()).toBe(true)
          autoReplyDialog.unmount()
        } finally {
          HTMLElement.prototype.scrollTo = originalScrollTo
        }
      } finally {
        restoreClientHeight()
      }
    })
  })

  describe('SidebarRail cold-open prefetch & lazy GlobalExportDialog', () => {
    it('prefetches SettingsDialog on pointerenter/focus of the Settings button and omits GlobalExportDialog when closed', async () => {
      const accounts = useChatAccountsStore()
      accounts.accounts = ['acc_1']
      accounts.selectedAccount = 'acc_1'
      accounts.loaded = true
      vi.spyOn(accounts, 'ensureLoaded').mockResolvedValue()
      vi.stubGlobal('useApi', () => ({ getChatAccountInfo: vi.fn(), deleteChatAccount: vi.fn() }))
      vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })

      let exportDialogMounted = 0
      const GlobalExportDialogStub = defineComponent({
        name: 'GlobalExportDialog',
        setup() {
          exportDialogMounted += 1
          return () => h('div', { 'data-testid': 'global-export-stub' })
        },
      })

      const wrapper = track(mount(SidebarRail, {
        global: {
          stubs: {
            GlobalExportDialog: GlobalExportDialogStub,
            ErrorNotice: true,
          },
        },
      }))
      await flushPromises()

      // GlobalExportDialog must NOT mount until an export mode is explicitly requested
      expect(exportDialogMounted).toBe(0)

      const settingsBtn = wrapper.get('button[aria-label="设置"]')
      await settingsBtn.trigger('pointerenter')
      await settingsBtn.trigger('focus')
      expect(mockPrefetchSettingsDialog).toHaveBeenCalledTimes(2)

      await settingsBtn.trigger('click')
      expect(mockOpenSettingsDialog).toHaveBeenCalledTimes(1)
    })
  })

  describe('QuickSwitcher zero closed-state recomputation', () => {
    it('returns empty results while closed even when contacts refresh, and filters immediately once opened', async () => {
      const contacts = Array.from({ length: 80 }, (_, i) => ({
        username: `wxid_user_${i}`,
        name: i === 5 ? '项目经理' : `联系人 ${i}`,
        remark: i === 5 ? '项目经理' : '',
        lastMessageTime: 1700000000 + i,
      }))

      const wrapper = track(mount(QuickSwitcher, {
        props: {
          open: false,
          contacts,
          selectedUsername: 'wxid_user_1',
          account: 'acc_1',
        },
        global: { stubs: { Teleport: true } },
      }))
      await flushPromises()

      expect(wrapper.findAll('[role="option"]')).toHaveLength(0)

      // Update contacts while closed -> still renders nothing
      await wrapper.setProps({ contacts: [...contacts, { username: 'wxid_new', displayName: '新联系人' }] })
      await nextTick()
      expect(wrapper.findAll('[role="option"]')).toHaveLength(0)

      // Open -> populates up to limit=60 immediately and filters query
      await wrapper.setProps({ open: true })
      await flushPromises()
      expect(wrapper.findAll('[role="option"]').length).toBe(60)

      await wrapper.get('[data-testid="quick-switcher-input"]').setValue('项目经理')
      await nextTick()
      expect(wrapper.findAll('[role="option"]')).toHaveLength(1)
      expect(wrapper.get('[role="option"]').text()).toContain('项目经理')
    })
  })

  describe('ChatAgentPanel lazy AiSidebar mount gate', () => {
    it('does not mount AiSidebar in default agent mode, mounts once when switching to tools, and mounts eagerly when focusTaskId is set', async () => {
      const aiRequest = vi.fn(async (reqPath) => {
        if (reqPath === '/settings') {
          return {
            profiles: [{ id: 'p1', name: '模型', model: 'm1' }],
            presets: [],
            routing: { version: 1, bindings: {}, errors: {}, features: {}, effective: { agent: { profile_id: 'p1', model_id: 'm1' } } },
          }
        }
        if (reqPath === '/conversations') return [{ username: 'friend', name: '好友' }]
        return []
      })
      vi.stubGlobal('useAiApi', () => ({
        request: aiRequest,
        events: () => () => {},
        agentEvents: () => () => {},
      }))

      let sidebarMounts = 0
      const AiSidebarStub = defineComponent({
        name: 'AiSidebar',
        setup() {
          sidebarMounts += 1
          return () => h('div', { 'data-testid': 'ai-sidebar-stub' })
        },
      })

      const wrapper = track(mount(ChatAgentPanel, {
        props: {
          account: 'acc_1',
          contact: { username: 'friend', name: '好友' },
          contacts: [{ username: 'friend', name: '好友' }],
        },
        global: { stubs: { AiSidebar: AiSidebarStub, Teleport: true } },
      }))
      await flushPromises()

      // Default agent mode -> AiSidebar is NOT mounted at all
      expect(sidebarMounts).toBe(0)
      expect(wrapper.find('[data-testid="ai-sidebar-stub"]').exists()).toBe(false)

      // Open "更多 AI 功能" menu and switch to "工具与任务"
      await wrapper.get('button[aria-label="更多 AI 功能"]').trigger('click')
      const toolsBtn = wrapper.findAll('#agent-more-menu button').find((b) => b.text().includes('工具与任务'))
      expect(toolsBtn).toBeTruthy()
      await toolsBtn.trigger('click')
      await nextTick()
      expect(sidebarMounts).toBe(1)
      expect(wrapper.find('[data-testid="ai-sidebar-stub"]').exists()).toBe(true)

      // Returning to agent keeps AiSidebar alive (v-show) without remounting on revisit
      const backBtn = wrapper.findAll('button').find((b) => b.text().includes('返回对话'))
      await backBtn.trigger('click')
      await nextTick()
      expect(sidebarMounts).toBe(1)

      // Mounting directly with focusTaskId mounts AiSidebar immediately
      const focused = track(mount(ChatAgentPanel, {
        props: {
          account: 'acc_1',
          contact: { username: 'friend', name: '好友' },
          contacts: [{ username: 'friend', name: '好友' }],
          focusTaskId: 'task-42',
        },
        global: { stubs: { AiSidebar: AiSidebarStub, Teleport: true } },
      }))
      await flushPromises()
      expect(sidebarMounts).toBe(2)
      expect(focused.find('[data-testid="ai-sidebar-stub"]').exists()).toBe(true)
    })
  })

  describe('Contacts page lazy ContactSnapshotChanges mount gate', () => {
    it('defers ContactSnapshotChanges until the user opens the changes tab', async () => {
      const accounts = useChatAccountsStore()
      accounts.accounts = ['acc_1']
      accounts.selectedAccount = 'acc_1'
      accounts.loaded = true
      vi.spyOn(accounts, 'ensureLoaded').mockResolvedValue()
      vi.stubGlobal('useApi', () => ({
        listChatContacts: vi.fn(async () => ({ status: 'success', account: 'acc_1', contacts: [], counts: { total: 0 } })),
        listFriendVerifications: vi.fn(async () => ({ items: [], total: 0, hasMore: false })),
      }))

      let changesMounts = 0
      const ChangesStub = defineComponent({
        name: 'ContactSnapshotChanges',
        props: ['account', 'active', 'privacyMode'],
        setup() {
          changesMounts += 1
          return () => h('div', { 'data-testid': 'changes-stub' })
        },
      })

      const wrapper = track(mount(ContactsPage, {
        global: {
          stubs: {
            ErrorNotice: true,
            RecordExportDialog: {
              name: 'RecordExportDialog',
              props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'],
              template: '<div />',
            },
            ContactSnapshotChanges: ChangesStub,
            ContactCardSelection: true,
            ContactLabelFilterBar: true,
            ReferralPanel: true,
          },
        },
      }))
      await flushPromises()

      expect(changesMounts).toBe(0)
      expect(wrapper.find('[data-testid="changes-stub"]').exists()).toBe(false)

      const changesTab = wrapper.findAll('.contacts-view-switcher button').find((b) => b.text().trim() === '变更')
      expect(changesTab).toBeTruthy()
      await changesTab.trigger('click')
      await nextTick()
      expect(changesMounts).toBe(1)
      expect(wrapper.find('[data-testid="changes-stub"]').exists()).toBe(true)

      // Switching away and back does not remount
      const profileTab = wrapper.findAll('.contacts-view-switcher button').find((b) => b.text().trim() === '好友资料')
      await profileTab.trigger('click')
      await nextTick()
      await changesTab.trigger('click')
      await nextTick()
      expect(changesMounts).toBe(1)
    })
  })

  describe('defineNamedAsyncComponent & defineAsyncModuleComponent contracts', () => {
    it('preserves name, unwraps strict Proxy module mocks, forwards attrs/slots/expose, and never invokes loader when stubbed', async () => {
      const innerPing = vi.fn(() => 'pong')
      const InnerComp = defineComponent({
        name: 'SampleAsyncInner',
        props: ['label'],
        emits: ['fired'],
        setup(props, { emit, expose, slots }) {
          expose({ ping: innerPing })
          return () => h('button', { 'data-testid': 'async-inner-btn', onClick: () => emit('fired', props.label) }, [
            props.label,
            slots.default?.(),
          ])
        },
      })

      // Strict proxy mock without __esModule or Symbol.toStringTag (mirrors Vitest vi.mock proxy)
      const strictModuleProxy = new Proxy({ default: InnerComp }, {
        get(target, prop) {
          if (prop in target) return target[prop]
          if (prop === 'then') return undefined
          throw new Error(`Unexpected strict mock access: ${String(prop)}`)
        },
      })

      const loader = vi.fn(async () => strictModuleProxy)
      const AsyncComp = defineNamedAsyncComponent('SampleAsyncTarget', loader)
      expect(AsyncComp.name).toBe('SampleAsyncTarget')

      // 1. When stubbed by name in VTU, loader must NEVER be invoked
      const ParentWithStub = defineComponent({
        render: () => h(AsyncComp, { label: 'stubbed' }),
      })
      track(mount(ParentWithStub, {
        global: { stubs: { SampleAsyncTarget: true } },
      }))
      await flushPromises()
      expect(loader).not.toHaveBeenCalled()

      // 2. When mounted unstubbed, resolves strict proxy, forwards props, slots, events, and expose
      const onFired = vi.fn()
      let childRef = null
      const Host = defineComponent({
        render: () => h(AsyncComp, {
          label: 'hello',
          onFired,
          ref: (el) => { childRef = el },
        }, { default: () => h('span', ' slot-body') }),
      })
      const wrapper = track(mount(Host))
      await flushPromises()
      expect(loader).toHaveBeenCalledTimes(1)
      const btn = wrapper.get('[data-testid="async-inner-btn"]')
      expect(btn.text()).toBe('hello slot-body')
      await btn.trigger('click')
      expect(onFired).toHaveBeenCalledWith('hello')
      expect(childRef.ping()).toBe('pong')

      // 3. defineAsyncModuleComponent also safely unwraps strict mock proxies
      const unwrappedLoader = vi.fn(async () => strictModuleProxy)
      const UnwrappedComp = defineAsyncModuleComponent(unwrappedLoader)
      const unwrappedWrapper = track(mount(defineComponent({
        render: () => h(UnwrappedComp, { label: 'direct' }),
      })))
      await flushPromises()
      expect(unwrappedWrapper.get('[data-testid="async-inner-btn"]').text()).toBe('direct')
    })

    it('never unmounts or remounts a cached async component on first reactive prop update (real non-mock loader)', async () => {
      let mountCount = 0
      let unmountCount = 0
      let loaderCalls = 0
      const StatefulInner = defineComponent({
        name: 'StatefulAsyncInner',
        props: ['label'],
        setup(props) {
          const localDraft = ref('user-typed-text')
          onMounted(() => { mountCount += 1 })
          onUnmounted(() => { unmountCount += 1 })
          return () => h('div', { 'data-testid': 'stateful-inner', 'data-draft': localDraft.value }, `${props.label}:${localDraft.value}`)
        },
      })

      // Use a real non-spy function so resolvedComponentCache is exercised (mirrors production import())
      const realLoader = () => {
        loaderCalls += 1
        return Promise.resolve({ default: StatefulInner })
      }
      const CachedAsync = defineNamedAsyncComponent('CachedStatefulTarget', realLoader)

      const label = ref('first')
      const Host = defineComponent({
        setup() {
          return () => h(CachedAsync, { label: label.value })
        },
      })

      const wrapper1 = track(mount(Host))
      await flushPromises()
      expect(loaderCalls).toBe(1)
      expect(mountCount).toBe(1)
      expect(unmountCount).toBe(0)
      const domNodeBefore = wrapper1.get('[data-testid="stateful-inner"]').element
      expect(domNodeBefore.textContent).toBe('first:user-typed-text')

      // Trigger reactive prop update after cache is populated: must patch in place, NOT unmount/remount!
      label.value = 'second'
      await nextTick()
      await flushPromises()
      expect(mountCount).toBe(1)
      expect(unmountCount).toBe(0)
      expect(wrapper1.get('[data-testid="stateful-inner"]').element).toBe(domNodeBefore)
      expect(wrapper1.get('[data-testid="stateful-inner"]').text()).toBe('second:user-typed-text')

      // Subsequent mount resolves synchronously from cache without calling loader again
      const wrapper2 = track(mount(defineComponent({
        render: () => h(CachedAsync, { label: 'cached-reopen' }),
      })))
      expect(loaderCalls).toBe(1)
      expect(mountCount).toBe(2)
      expect(wrapper2.get('[data-testid="stateful-inner"]').text()).toBe('cached-reopen:user-typed-text')
    })
  })

  describe('Static cold-open & paint/dev-warmup invariants', () => {
    it('enforces content-visibility, backdrop-filter suppression, idle warmup, and Vite clientFiles warmup', () => {
      const settingsSrc = readFrontendFile('components/SettingsDialog.vue')
      expect(settingsSrc).toMatch(/\.settings-scroll-body\s*>\s*section\s*\{[\s\S]*?content-visibility:\s*auto/)
      expect(settingsSrc).toMatch(/defineNamedAsyncComponent\('AiSettings'/)
      expect(settingsSrc).toMatch(/defineNamedAsyncComponent\('McpClientScopes'/)
      expect(settingsSrc).toMatch(/defineNamedAsyncComponent\('NotificationSettings'/)
      expect(settingsSrc).toMatch(/defineNamedAsyncComponent\('DiagnosticsPanel'/)

      const appSrc = readFrontendFile('app.vue')
      expect(appSrc).toContain('loadSettingsDialog')
      expect(appSrc).toContain('prefetchSettingsDialog')
      expect(appSrc).toContain('registerSettingsDialogPreloadResolver')
      expect(appSrc).toContain('SettingsDialogLoadingShell')

      const snsSrc = readFrontendFile('pages/sns.vue')
      expect(snsSrc).toMatch(/\.sns-user-row\s*\{[\s\S]*?content-visibility:\s*auto/)

      const searchSrc = readFrontendFile('components/search/GlobalSearchDialog.vue')
      expect(searchSrc).toMatch(/\.global-search-item\s*\{[\s\S]*?content-visibility:\s*auto/)

      const switcherSrc = readFrontendFile('components/chat/QuickSwitcher.vue')
      expect(switcherSrc).toMatch(/\.quick-switcher-list\s+\.key-glass\s*\{[\s\S]*?backdrop-filter:\s*none/)

      const nuxtConfigSrc = readFrontendFile('nuxt.config.ts')
      expect(nuxtConfigSrc).toContain('warmup:')
      expect(nuxtConfigSrc).toContain('./components/SettingsDialog.vue')
      expect(nuxtConfigSrc).toContain('./pages/contacts.vue')
      expect(nuxtConfigSrc).toContain('optimizeDeps:')

      const tailwindSrc = readFrontendFile('assets/css/tailwind.css')
      const chatCssSrc = readFrontendFile('assets/css/chat.css')
      expect(tailwindSrc).not.toMatch(/\.privacy-blur\s*\{[^}]*transition:\s*filter/)
      expect(chatCssSrc).not.toMatch(/\.privacy-blur\s*\{[^}]*transition:\s*filter/)

      expect(appSrc).toContain("include: ['ChatPage', 'ContactsPage'], max: 2")
    })
  })

  describe('RecordExportDialog immediate open initialization', () => {
    it('initializes selectedTypes and enables export when mounted directly with open: true (all types & defaultTypes)', async () => {
      const pickSystemDirectory = vi.fn(async () => ({ path: 'C:/exports/records' }))
      const exportRecords = vi.fn(async () => ({ count: 2, outputPath: 'C:/exports/records/out.html' }))
      vi.stubGlobal('useApi', () => ({ pickSystemDirectory, exportRecords }))

      // 1) Mount directly with open: true and no defaultTypes -> all typeOptions selected immediately
      const wrapperAll = track(mount(RecordExportDialog, {
        props: {
          open: true,
          dataset: 'finder',
          title: '视频号直播',
          account: 'wxid_test',
          query: '',
          typeOptions: [
            { value: 'live', label: '直播' },
            { value: 'feed', label: '动态' },
          ],
        },
        global: { stubs: { Teleport: true, ErrorNotice: true } },
      }))
      await flushPromises()

      const allCheckboxes = wrapperAll.findAll('input[type="checkbox"]')
      expect(allCheckboxes).toHaveLength(2)
      expect(allCheckboxes.every((cb) => cb.element.checked)).toBe(true)
      expect(wrapperAll.text()).toContain('内容 2 类')

      await wrapperAll.findAll('button').find((b) => b.text().includes('选择目录')).trigger('click')
      await flushPromises()
      const startBtnAll = wrapperAll.findAll('button').find((b) => b.text().includes('开始导出'))
      expect(startBtnAll.element.disabled).toBe(false)
      await startBtnAll.trigger('click')
      await flushPromises()
      expect(exportRecords).toHaveBeenCalledWith(expect.objectContaining({
        account: 'wxid_test',
        dataset: 'finder',
        types: ['live', 'feed'],
        output_dir: 'C:/exports/records',
      }))

      // 2) Mount directly with open: true and defaultTypes -> only matching defaultTypes selected
      const wrapperDefaults = track(mount(RecordExportDialog, {
        props: {
          open: true,
          dataset: 'payments',
          title: '转账与红包',
          account: 'wxid_test',
          query: '',
          typeOptions: [
            { value: 'transfer', label: '转账' },
            { value: 'redPacket', label: '红包' },
          ],
          defaultTypes: ['redPacket'],
        },
        global: { stubs: { Teleport: true, ErrorNotice: true } },
      }))
      await flushPromises()

      const defCheckboxes = wrapperDefaults.findAll('input[type="checkbox"]')
      expect(defCheckboxes).toHaveLength(2)
      expect(defCheckboxes[0].element.checked).toBe(false)
      expect(defCheckboxes[1].element.checked).toBe(true)
      expect(wrapperDefaults.text()).toContain('内容 1 类')
    })
  })
})
