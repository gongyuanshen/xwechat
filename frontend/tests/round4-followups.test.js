import { DOMWrapper, flushPromises, mount, shallowMount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import {
  computed,
  defineComponent,
  h,
  KeepAlive,
  nextTick,
  onBeforeUnmount,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AiSettings from '~/components/AiSettings.vue'
import GlobalExportDialog from '~/components/GlobalExportDialog.vue'
import GuideDialog from '~/components/GuideDialog.vue'
import LocalSearchSettings from '~/components/LocalSearchSettings.vue'
import RecordExportDialog from '~/components/RecordExportDialog.vue'
import SettingsDialog from '~/components/SettingsDialog.vue'
import SidebarRail from '~/components/SidebarRail.vue'
import UiSelect from '~/components/UiSelect.vue'
import ChatAgentPanel from '~/components/chat/ChatAgentPanel.vue'
import MatterSaveDialog from '~/components/chat/MatterSaveDialog.vue'
import MessageInfoDialog from '~/components/chat/MessageInfoDialog.vue'
import MessageInputWorkspace from '~/components/chat/MessageInputWorkspace.vue'
import QuickSwitcher from '~/components/chat/QuickSwitcher.vue'
import LibrarySaveDialog from '~/components/library/LibrarySaveDialog.vue'
import GlobalSearchDialog from '~/components/search/GlobalSearchDialog.vue'
import { useChatInsights } from '~/composables/chat/useChatInsights'
import ContactsPage from '~/pages/contacts.vue'
import FavoritesPage from '~/pages/favorites.vue'
import PaymentsPage from '~/pages/payments.vue'
import RevokesPage from '~/pages/revokes.vue'
import { useChatAccountsStore } from '~/stores/chatAccounts'

vi.mock('~/lib/server-error-logging', () => ({
  reportServerError: vi.fn(),
  reportServerErrorFromError: vi.fn(),
  reportServerErrorFromResponse: vi.fn(),
}))

vi.mock('~/components/chat/AutoReplyControl.vue', () => ({ default: { render: () => null } }))

const createDeferred = () => {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const dispatchEsc = (target = document.body, init = {}) => {
  const event = new KeyboardEvent('keydown', {
    key: 'Escape',
    bubbles: true,
    cancelable: true,
    ...init,
  })
  target.dispatchEvent(event)
  return event
}

describe('Round 4 deep-check follow-ups & complete modal/page verification', () => {
  const mounted = []
  let originalClient

  const track = (w) => {
    mounted.push(w)
    return w
  }

  beforeEach(() => {
    originalClient = process.client
    setActivePinia(createPinia())
    localStorage.clear()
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
      openDialog: vi.fn(),
      closeDialog: vi.fn(),
    }))
  })

  afterEach(() => {
    for (const w of mounted.splice(0).reverse()) w.unmount()
    document.querySelectorAll('.ui-select-menu, .test-overlay-probe').forEach((el) => el.remove())
    process.client = originalClient
    localStorage.clear()
    delete window.wechatDesktop
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('UiSelect handles document-level Escape outside trigger/searchInput without closing underlying SettingsDialog, and guards IME in onKeydown/onActionKeydown/onSearchKeydown', async () => {
    vi.stubGlobal('useApi', () => ({
      listChatSessions: vi.fn(async () => ({ status: 'success', account: '', sessions: [] })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      getSavedKeys: vi.fn(async () => ({ keys: {} })),
    }))
    vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: [], default_account: '' })))

    // Mount SettingsDialog (underlying modal) + real teleported UiSelect
    const emptyStub = defineComponent({ render: () => h('div') })
    const settings = track(shallowMount(SettingsDialog, {
      props: { open: true, focusTarget: '' },
      attachTo: document.body,
      global: {
        stubs: {
          ErrorNotice: emptyStub,
          AiSettings: emptyStub,
          LocalAccelerationSettings: emptyStub,
          StorageSettings: emptyStub,
          ApplicationBackupSettings: emptyStub,
          NotificationSettings: emptyStub,
          DiagnosticsPanel: emptyStub,
          McpClientScopes: emptyStub,
        },
      },
    }))
    const select = track(mount(UiSelect, {
      attachTo: document.body,
      props: {
        label: '测试下拉',
        modelValue: [],
        multiple: true,
        searchable: true,
        options: [
          { value: 'a', label: 'Alpha' },
          { value: 'b', label: 'Beta' },
        ],
      },
    }))
    await flushPromises()

    const trigger = select.get('.ui-select-trigger')
    await trigger.trigger('click')
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()

    // Focus moves outside trigger/searchInput (e.g. body)
    document.body.focus()

    // IME Escape must NOT close either UiSelect or SettingsDialog
    const imeEsc = dispatchEsc(document.body, { isComposing: true })
    await nextTick()
    expect(imeEsc.defaultPrevented).toBe(false)
    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(settings.emitted('close')).toBeUndefined()

    // First real Escape closes ONLY UiSelect and restores focus to trigger; SettingsDialog stays open!
    const firstEsc = dispatchEsc(document.body)
    await nextTick()
    expect(firstEsc.defaultPrevented).toBe(true)
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.querySelector('.ui-select-menu')).toBeNull()
    expect(document.activeElement).toBe(trigger.element)
    expect(settings.emitted('close')).toBeUndefined()

    // Second real Escape now closes SettingsDialog
    const secondEsc = dispatchEsc(document.body)
    await nextTick()
    expect(secondEsc.defaultPrevented).toBe(true)
    expect(settings.emitted('close')).toHaveLength(1)
    settings.unmount()

    // Verify IME guard on onKeydown (trigger) and onActionKeydown (batch buttons)
    await trigger.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(trigger.attributes('aria-expanded')).toBe('false')
    await trigger.trigger('keydown', { key: 'a', keyCode: 229 })
    expect(trigger.attributes('aria-expanded')).toBe('false')

    await trigger.trigger('click')
    await nextTick()
    const menu = new DOMWrapper(document.querySelector('.ui-select-menu'))
    const actionBtn = menu.get('.ui-select-actions button')
    const actionImeEsc = dispatchEsc(actionBtn.element, { keyCode: 229 })
    await nextTick()
    expect(actionImeEsc.defaultPrevented).toBe(false)
    expect(trigger.attributes('aria-expanded')).toBe('true')

    // External top-layer <dialog open> (not containing trigger) takes Escape priority over UiSelect
    const nativeDialog = document.createElement('dialog')
    nativeDialog.className = 'test-overlay-probe'
    nativeDialog.setAttribute('open', '')
    document.body.appendChild(nativeDialog)
    try {
      const yieldedEsc = dispatchEsc(document.body)
      await nextTick()
      expect(yieldedEsc.defaultPrevented).toBe(false)
      expect(trigger.attributes('aria-expanded')).toBe('true')
    } finally {
      nativeDialog.remove()
    }
  })

  it('AiSettings and LocalSearchSettings yield Escape to open UiSelect/dialog[open], ignore IME, and close on unfocused document Escape', async () => {
    const aiRequest = vi.fn(async (path) => {
      if (path === '/chatgpt') return { accounts: [] }
      if (path === '/settings') return {
        profiles: [],
        presets: [{ provider: 'openai', name: 'OpenAI', protocol: 'openai', base_url: 'https://api.openai.com/v1', models: ['gpt-4o'] }],
        routing: { version: 1, bindings: {}, errors: {}, features: {}, effective: {} },
      }
      if (path === '/models') return { models: ['gpt-4o'], model_details: [{ id: 'gpt-4o', vision: true }] }
      if (path.startsWith('/local-search/status')) return {
        config: { enabled: false, model: null, usernames: [], days: 90, start: null, end: null, device: 'auto', auto_update: true, read_batch_size: 0 },
        models: [{ id: 'bge-small-zh', name: '内置检索模型', description: '适合中文', repo: 'Xenova/bge-small-zh-v1.5', revision: 'a'.repeat(40), license: 'MIT', size: 95000000, downloaded: false, recommended: true }],
        jobs: [],
        device: {},
      }
      return []
    })
    vi.stubGlobal('useAiApi', () => ({ request: aiRequest, localSearchEvents: () => () => {} }))

    // 1. AiSettings sub-dialog with real teleported UiSelect inside
    const ai = track(mount(AiSettings, {
      attachTo: document.body,
      global: { stubs: { AiRouting: true, LocalSearchSettings: true, AutoReplySettings: true, ChatGptPlanCard: true } },
    }))
    await flushPromises()
    await ai.get('.ais-add').trigger('click')
    await nextTick()
    const providerOverlay = new DOMWrapper(document.querySelector('.ais-dialog-overlay'))
    await providerOverlay.get('.ais-provider-choice').trigger('click')
    await flushPromises()
    expect(document.querySelector('.ais-dialog-overlay')).not.toBeNull()

    // Open UiSelect inside AiSettings dialog, blur to body, press Escape -> closes ONLY UiSelect!
    const protocolTrigger = new DOMWrapper(document.querySelector('.ais-dialog-overlay')).get('.ui-select-trigger')
    await protocolTrigger.trigger('click')
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).not.toBeNull()

    document.body.focus()
    dispatchEsc(document.body)
    await nextTick()
    expect(document.querySelector('.ui-select-menu')).toBeNull()
    expect(document.querySelector('.ais-dialog-overlay')).not.toBeNull()

    // IME Escape does NOT close AiSettings dialog
    dispatchEsc(document.body, { isComposing: true })
    await nextTick()
    expect(document.querySelector('.ais-dialog-overlay')).not.toBeNull()

    // Normal Escape on document.body closes AiSettings dialog
    const aiEsc = dispatchEsc(document.body)
    await nextTick()
    expect(aiEsc.defaultPrevented).toBe(true)
    expect(document.querySelector('.ais-dialog-overlay')).toBeNull()
    ai.unmount()

    // 2. LocalSearchSettings sub-dialog
    const accounts = useChatAccountsStore()
    accounts.accounts = ['acc']
    accounts.selectedAccount = 'acc'
    accounts.loaded = true
    const lss = track(mount(LocalSearchSettings, {
      attachTo: document.body,
      global: { stubs: { teleport: true } },
    }))
    await flushPromises()
    const pickModelBtn = lss.findAll('button').find((b) => b.text().includes('选择模型') || b.text().includes('更换模型') || b.text().includes('模型'))
    expect(pickModelBtn).toBeTruthy()
    await pickModelBtn.trigger('click')
    await nextTick()
    expect(lss.find('.lss-overlay').exists()).toBe(true)

    // Yields to .ui-select-menu
    const probeMenu = document.createElement('div')
    probeMenu.className = 'ui-select-menu test-overlay-probe'
    document.body.appendChild(probeMenu)
    try {
      dispatchEsc(document.body)
      await nextTick()
      expect(lss.find('.lss-overlay').exists()).toBe(true)
    } finally {
      probeMenu.remove()
    }

    // Ignores IME Escape
    dispatchEsc(document.body, { keyCode: 229 })
    await nextTick()
    expect(lss.find('.lss-overlay').exists()).toBe(true)

    // Closes on unfocused document Escape
    const lssEsc = dispatchEsc(document.body)
    await nextTick()
    expect(lssEsc.defaultPrevented).toBe(true)
    expect(lss.find('.lss-overlay').exists()).toBe(false)
  })

  it('GlobalExportDialog, GuideDialog, RecordExportDialog, GlobalSearchDialog, and MatterSaveDialog respect IME, top-priority modals, and unfocused Escape', async () => {
    vi.stubGlobal('useApi', () => ({
      exportRecords: vi.fn(async () => ({ status: 'success' })),
      pickSystemDirectory: vi.fn(async () => ({ path: '' })),
      createAccountArchiveExport: vi.fn(async () => ({})),
      getAccountArchiveExport: vi.fn(async () => ({})),
      cancelAccountArchiveExport: vi.fn(async () => ({})),
      listChatMessages: vi.fn(async () => ({ messages: [] })),
    }))
    vi.stubGlobal('$fetch', vi.fn(async () => ({ accounts: ['acc'], default_account: 'acc' })))
    vi.stubGlobal('useUnifiedSearchApi', () => ({ search: vi.fn(async () => ({ groups: {} })) }))
    vi.stubGlobal('useMattersApi', () => ({
      list: vi.fn(async () => []),
      create: vi.fn(async () => ({ id: 'm1' })),
      attach: vi.fn(async () => ({ id: 'm1' })),
    }))
    vi.stubGlobal('useLibraryApi', () => ({ listFolders: vi.fn(async () => []) }))

    const assertStandardDialogEscape = async (w, triggerTargets = [document.body]) => {
      const targets = Array.isArray(triggerTargets) ? triggerTargets : [triggerTargets]
      // 1. IME Escape does not close (both isComposing and keyCode/which 229)
      for (const target of targets) {
        dispatchEsc(target, { isComposing: true })
        dispatchEsc(target, { keyCode: 229, which: 229 })
      }
      await nextTick()
      expect(w.emitted('close')).toBeUndefined()

      // 2. Yields when .ui-select-menu or .settings-dialog is active — BOTH on document.body AND inside dialog elements!
      for (const cls of ['ui-select-menu', 'settings-dialog']) {
        const blocker = document.createElement('div')
        blocker.className = `${cls} test-overlay-probe`
        document.body.appendChild(blocker)
        try {
          for (const target of targets) {
            dispatchEsc(target)
          }
          dispatchEsc(document.body)
          await nextTick()
          expect(w.emitted('close')).toBeUndefined()
        } finally {
          blocker.remove()
        }
      }

      // 3. Normal Escape closes and sets defaultPrevented
      const esc = dispatchEsc(document.body)
      await nextTick()
      expect(esc.defaultPrevented).toBe(true)
      expect(w.emitted('close')).toHaveLength(1)
    }

    // 1. GlobalExportDialog
    const globalExport = track(shallowMount(GlobalExportDialog, {
      props: { open: true, mode: 'archive' },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true } },
    }))
    await flushPromises()
    await assertStandardDialogEscape(globalExport)
    globalExport.unmount()

    // 2. GuideDialog
    const guide = track(mount(GuideDialog, {
      props: { open: true, title: '操作指引', description: '说明内容' },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: defineComponent({ render: () => h('div') }) } },
    }))
    await nextTick()
    await assertStandardDialogEscape(guide)
    guide.unmount()

    // 3. RecordExportDialog (tests both document Escape AND element-level @keydown.esc on .app-export-backdrop)
    const recordExport = track(mount(RecordExportDialog, {
      props: {
        open: true,
        dataset: 'favorites',
        title: '收藏',
        account: 'acc',
        query: '',
        typeOptions: [{ value: 'text', label: '文本' }],
      },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true } },
    }))
    await flushPromises()
    const recordBackdrop = document.querySelector('.app-export-backdrop')
    expect(recordBackdrop).not.toBeNull()
    await assertStandardDialogEscape(recordExport, [recordBackdrop])
    recordExport.unmount()

    // 4. GlobalSearchDialog (tests dialog keydown, search input keydown, AND document keydown)
    const globalSearch = track(shallowMount(GlobalSearchDialog, {
      props: { open: true },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, Teleport: true } },
    }))
    await flushPromises()
    const searchDialogEl = globalSearch.find('[role="dialog"]').element
    const searchInputEl = globalSearch.find('input').element
    await assertStandardDialogEscape(globalSearch, [searchDialogEl, searchInputEl])
    globalSearch.unmount()

    // 5. MatterSaveDialog (tests element-level @keydown.esc on <form> AND document keydown)
    const matterSave = track(mount(MatterSaveDialog, {
      props: {
        account: 'acc',
        source: { username: 'friend', anchor: 'message_0:Msg_1:10' },
        title: '待办测试',
      },
      attachTo: document.body,
    }))
    await flushPromises()
    await assertStandardDialogEscape(matterSave, [matterSave.get('form').element])
    matterSave.unmount()

    // 6. LibrarySaveDialog (tests element-level @keydown.esc on <form> AND document keydown)
    const librarySave = track(mount(LibrarySaveDialog, {
      props: {
        open: true,
        account: 'acc',
        item: { kind: 'message', title: '测试资料', content: '正文' },
      },
      attachTo: document.body,
    }))
    await flushPromises()
    await assertStandardDialogEscape(librarySave, [librarySave.get('form').element])
    librarySave.unmount()

    // 7. QuickSwitcher (tests search input keydown AND document keydown)
    const quickSwitcher = track(mount(QuickSwitcher, {
      props: {
        open: true,
        contacts: [{ username: 'friend', displayName: '好友' }],
      },
      attachTo: document.body,
    }))
    await flushPromises()
    const quickSwitcherInput = document.querySelector('[data-testid="quick-switcher-input"]')
    expect(quickSwitcherInput).not.toBeNull()
    await assertStandardDialogEscape(quickSwitcher, [quickSwitcherInput])
    quickSwitcher.unmount()

    // 8. MessageInfoDialog (must NOT hijack Escape in window capture phase when higher modal or IME is active)
    vi.stubGlobal('useAttachmentsApi', () => ({ localPath: vi.fn(async () => null) }))
    const msgInfo = track(mount(MessageInfoDialog, {
      props: {
        open: true,
        account: 'acc',
        conversationUsername: 'friend',
        message: { id: 'm1', type: 1, renderType: 'text', content: 'hello', createTime: 1700000000 },
      },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true } },
    }))
    await flushPromises()
    await assertStandardDialogEscape(msgInfo, [msgInfo.get('[data-testid="message-info-dialog"]').element])
    msgInfo.unmount()
  })

  it('ChatAgentPanel (expanded mode) and MessageInputWorkspace (mention & emoji popovers) handle Escape/IME cleanly without leaking', async () => {
    // 1. ChatAgentPanel expanded Escape
    const aiRequest = vi.fn(async (path) => {
      if (path === '/settings') return {
        profiles: [{ id: 'p1', name: '模型', model: 'm1' }],
        presets: [],
        routing: { version: 1, bindings: {}, errors: {}, features: {}, effective: { agent: { profile_id: 'p1', model_id: 'm1' } } },
      }
      if (path === '/conversations') return [{ username: 'friend', name: '测试好友' }]
      return []
    })
    vi.stubGlobal('useAiApi', () => ({
      request: aiRequest,
      events: () => () => {},
      agentEvents: () => () => {},
    }))
    const agent = track(mount(ChatAgentPanel, {
      attachTo: document.body,
      props: {
        account: 'acc',
        contact: { username: 'friend', name: '测试好友' },
        contacts: [{ username: 'friend', name: '测试好友' }],
      },
      global: { stubs: { AiSidebar: true, Teleport: true } },
    }))
    await flushPromises()
    await agent.get('[aria-label="展开大视图"]').trigger('click')
    await nextTick()
    expect(agent.find('[aria-label="收起大视图"]').exists()).toBe(true)

    // Yields to higher overlays (including .ui-select-menu, .library-shade, .global-search-backdrop) and ignores IME Escape
    for (const cls of ['ui-select-menu', 'library-shade', 'global-search-backdrop']) {
      const probe = document.createElement('div')
      probe.className = `${cls} test-overlay-probe`
      document.body.appendChild(probe)
      try {
        dispatchEsc(document.body)
        dispatchEsc(agent.element)
        await nextTick()
        expect(agent.find('[aria-label="收起大视图"]').exists()).toBe(true)
      } finally {
        probe.remove()
      }
    }
    dispatchEsc(document.body, { isComposing: true })
    await nextTick()
    expect(agent.find('[aria-label="收起大视图"]').exists()).toBe(true)

    const agentEsc = dispatchEsc(document.body)
    await nextTick()
    expect(agentEsc.defaultPrevented).toBe(true)
    expect(agent.find('[aria-label="收起大视图"]').exists()).toBe(false)
    agent.unmount()

    // 2. MessageInputWorkspace mention picker & emoji picker Escape + IME guard
    vi.stubGlobal('useApi', () => ({
      getChatSendStatus: vi.fn(async () => ({ running: true, pid: 1, window_found: true, hwnd: 1, locked: false })),
      getChatGroupMembers: vi.fn(async () => ({
        members: [{ username: 'u_alice', displayName: 'Alice', nickname: 'Alice' }],
      })),
    }))
    const parentEscSpy = vi.fn()
    document.addEventListener('keydown', parentEscSpy)
    try {
      const workspace = track(mount(MessageInputWorkspace, {
        attachTo: document.body,
        props: {
          state: reactive({
            selectedAccount: 'acc',
            selectedContact: { username: 'team@chatroom', name: '测试群', isGroup: true },
            messages: [],
            groupMembers: [{ username: 'u_alice', displayName: 'Alice', nickname: 'Alice' }],
          }),
        },
        global: {
          stubs: {
            ScheduleSendPopover: true,
            WechatEmojiPicker: defineComponent({ render: () => h('div', { 'data-testid': 'emoji-stub' }) }),
          },
        },
      }))
      await flushPromises()

      // Open @ mention picker by typing "@" in textarea
      const textarea = workspace.get('textarea')
      textarea.element.value = '@'
      textarea.element.selectionStart = 1
      textarea.element.selectionEnd = 1
      await textarea.trigger('input')
      await flushPromises()
      expect(workspace.find('[data-testid="mention-picker"]').exists() || workspace.text().includes('Alice')).toBe(true)

      // IME Escape does NOT dismiss mention picker
      const imeMentionEsc = dispatchEsc(textarea.element, { isComposing: true })
      await nextTick()
      expect(imeMentionEsc.defaultPrevented).toBe(false)
      expect(workspace.text()).toContain('Alice')

      // Real Escape dismisses mention picker AND stops propagation before reaching document
      parentEscSpy.mockClear()
      const mentionEsc = dispatchEsc(textarea.element)
      await nextTick()
      expect(mentionEsc.defaultPrevented).toBe(true)
      expect(parentEscSpy).not.toHaveBeenCalled()

      // Open emoji picker via toolbar button
      const emojiBtn = workspace.findAll('button').find((b) => (b.attributes('title') || b.attributes('aria-label') || '').includes('表情'))
      expect(emojiBtn).toBeTruthy()
      await emojiBtn.trigger('click')
      await nextTick()
      expect(workspace.find('[data-testid="emoji-stub"]').exists()).toBe(true)

      // IME Escape does NOT close emoji picker
      const imeEmojiEsc = dispatchEsc(textarea.element, { keyCode: 229 })
      await nextTick()
      expect(imeEmojiEsc.defaultPrevented).toBe(false)
      expect(workspace.find('[data-testid="emoji-stub"]').exists()).toBe(true)

      // Normal Escape closes emoji picker AND stops propagation
      parentEscSpy.mockClear()
      const emojiEsc = dispatchEsc(textarea.element)
      await nextTick()
      expect(emojiEsc.defaultPrevented).toBe(true)
      expect(parentEscSpy).not.toHaveBeenCalled()
      expect(workspace.find('[data-testid="emoji-stub"]').exists()).toBe(false)
    } finally {
      document.removeEventListener('keydown', parentEscSpy)
    }
  })

  it('SidebarRail does not leak keydown/resize listeners when unmounted before ensureLoaded resolves and yields Escape to .ui-select-menu', async () => {
    const accounts = useChatAccountsStore()
    const pendingAccounts = createDeferred()
    vi.spyOn(accounts, 'ensureLoaded').mockImplementation(() => pendingAccounts.promise)
    vi.stubGlobal('useApi', () => ({ getChatAccountInfo: vi.fn(), deleteChatAccount: vi.fn() }))
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })

    const addDocSpy = vi.spyOn(document, 'addEventListener')
    const remDocSpy = vi.spyOn(document, 'removeEventListener')
    const addWinSpy = vi.spyOn(window, 'addEventListener')
    const remWinSpy = vi.spyOn(window, 'removeEventListener')

    const rail = mount(SidebarRail, {
      global: { stubs: { GlobalExportDialog: true, ErrorNotice: true } },
    })
    await nextTick()
    // Unmount BEFORE ensureLoaded resolves
    rail.unmount()
    pendingAccounts.resolve()
    await flushPromises()

    const addedKeydown = addDocSpy.mock.calls.filter(([evt]) => evt === 'keydown').map(([, fn]) => fn)
    const removedKeydown = remDocSpy.mock.calls.filter(([evt]) => evt === 'keydown').map(([, fn]) => fn)
    expect(addedKeydown.length).toBeGreaterThanOrEqual(1)
    for (const fn of addedKeydown) expect(removedKeydown).toContain(fn)

    const addedResize = addWinSpy.mock.calls.filter(([evt]) => evt === 'resize').map(([, fn]) => fn)
    const removedResize = remWinSpy.mock.calls.filter(([evt]) => evt === 'resize').map(([, fn]) => fn)
    expect(addedResize.length).toBeGreaterThanOrEqual(1)
    for (const fn of addedResize) expect(removedResize).toContain(fn)

    // Mounted SidebarRail account dialog ignores IME Escape, yields to .ui-select-menu, and closes on normal Escape
    setActivePinia(createPinia())
    const accounts2 = useChatAccountsStore()
    accounts2.accounts = ['acc']
    accounts2.selectedAccount = 'acc'
    accounts2.loaded = true
    vi.spyOn(accounts2, 'ensureLoaded').mockResolvedValue()
    vi.stubGlobal('useApi', () => ({
      getChatAccountInfo: vi.fn(async () => ({ wxid: 'acc', nickname: '自己' })),
      deleteChatAccount: vi.fn(),
    }))
    const mountedRail = track(mount(SidebarRail, {
      attachTo: document.body,
      global: { stubs: { GlobalExportDialog: true, ErrorNotice: true } },
    }))
    await flushPromises()
    await mountedRail.get('.sidebar-account-button').trigger('click')
    await flushPromises()
    expect(document.querySelector('.account-info-dialog')).not.toBeNull()

    dispatchEsc(document.body, { isComposing: true })
    await nextTick()
    expect(document.querySelector('.account-info-dialog')).not.toBeNull()

    const selectProbe = document.createElement('div')
    selectProbe.className = 'ui-select-menu test-overlay-probe'
    document.body.appendChild(selectProbe)
    try {
      dispatchEsc(document.body)
      await nextTick()
      expect(document.querySelector('.account-info-dialog')).not.toBeNull()
    } finally {
      selectProbe.remove()
    }

    const railEsc = dispatchEsc(document.body)
    await nextTick()
    expect(railEsc.defaultPrevented).toBe(true)
    expect(document.querySelector('.account-info-dialog')).toBeNull()
  })

  it('Secondary pages (favorites, payments, revokes) abort post-unmount loads when ensureLoaded resolves after unmount', async () => {
    const listFavorites = vi.fn(async () => ({ account: 'acc', items: [], total: 0, hasMore: false }))
    const listPaymentRecords = vi.fn(async () => ({ account: 'acc', items: [], total: 0, hasMore: false }))
    const listRevokeRecords = vi.fn(async () => ({ account: 'acc', items: [], total: 0, hasMore: false }))
    vi.stubGlobal('useApi', () => ({
      listFavorites,
      listPaymentRecords,
      listRevokeRecords,
      getSnapshotRefreshStatus: vi.fn(async () => ({ account: 'acc', generation: 'g1' })),
    }))

    for (const [PageComp, spy] of [
      [FavoritesPage, listFavorites],
      [PaymentsPage, listPaymentRecords],
      [RevokesPage, listRevokeRecords],
    ]) {
      setActivePinia(createPinia())
      const store = useChatAccountsStore()
      store.selectedAccount = 'acc'
      const deferred = createDeferred()
      vi.spyOn(store, 'ensureLoaded').mockImplementation(() => deferred.promise)

      const w = shallowMount(PageComp, {
        global: {
          stubs: {
            ErrorNotice: true,
            RecordExportDialog: defineComponent({
              props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions', 'defaultTypes'],
              render: () => h('div'),
            }),
            MatterSaveDialog: true,
            LibrarySaveDialog: true,
            ChatHistoryFloatingWindows: true,
            MessageContent: true,
          },
        },
      })
      await nextTick()
      w.unmount()
      deferred.resolve()
      await flushPromises()
      expect(spy).not.toHaveBeenCalled()
    }
  })

  it('contacts.vue guards unmount across sequential awaits and suspends/clears sensitive data on desktop app lock', async () => {
    // 1. Unmount while ensureLoaded is pending -> zero contacts/verifications requests
    const listChatContacts = vi.fn(async () => ({
      status: 'success',
      account: 'acc',
      contacts: [{ username: 'wxid_secret', displayName: '机密好友', nickname: '机密好友', type: 'friend' }],
      counts: { friends: 1, total: 1 },
    }))
    const listFriendVerifications = vi.fn(async () => ({
      status: 'success',
      account: 'acc',
      items: [{ userName: 'wxid_req', timestamp: 1700000000, content: '机密验证消息', contact: { username: 'wxid_req', displayName: '申请人' } }],
      total: 1,
      hasMore: false,
    }))
    vi.stubGlobal('useApi', () => ({ listChatContacts, listFriendVerifications }))

    const store1 = useChatAccountsStore()
    store1.selectedAccount = 'acc'
    const deferredEnsure = createDeferred()
    vi.spyOn(store1, 'ensureLoaded').mockImplementation(() => deferredEnsure.promise)
    const contactsStubs = {
      ErrorNotice: true,
      RecordExportDialog: defineComponent({
        props: ['open', 'dataset', 'title', 'account', 'query', 'typeOptions'],
        render: () => h('div'),
      }),
      ContactCardSelection: true,
      ContactLabelFilterBar: true,
      ContactSnapshotChanges: true,
      ReferralPanel: true,
    }
    const w1 = shallowMount(ContactsPage, { global: { stubs: contactsStubs } })
    await nextTick()
    w1.unmount()
    deferredEnsure.resolve()
    await flushPromises()
    expect(listChatContacts).not.toHaveBeenCalled()
    expect(listFriendVerifications).not.toHaveBeenCalled()

    // 2. Unmount while listChatContacts is pending -> listFriendVerifications never fires & signal aborts
    setActivePinia(createPinia())
    const store2 = useChatAccountsStore()
    store2.selectedAccount = 'acc'
    vi.spyOn(store2, 'ensureLoaded').mockResolvedValue()
    const pendingContacts = createDeferred()
    listChatContacts.mockReturnValueOnce(pendingContacts.promise)
    const w2 = shallowMount(ContactsPage, { global: { stubs: contactsStubs } })
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    const unmountSignal = listChatContacts.mock.calls[0][0].signal
    expect(unmountSignal.aborted).toBe(false)
    w2.unmount()
    expect(unmountSignal.aborted).toBe(true)
    pendingContacts.resolve({ status: 'success', account: 'acc', contacts: [], counts: { total: 0 } })
    await flushPromises()
    expect(listFriendVerifications).not.toHaveBeenCalled()

    // 3. App lock suspension via useDesktopSuspended clears DOM contacts/verifications and reloads cleanly on unlock
    setActivePinia(createPinia())
    const store3 = useChatAccountsStore()
    store3.selectedAccount = 'acc'
    vi.spyOn(store3, 'ensureLoaded').mockResolvedValue()
    const lockListeners = []
    window.wechatDesktop = {
      onAppLockChanged: (cb) => {
        lockListeners.push(cb)
        return () => {
          const i = lockListeners.indexOf(cb)
          if (i >= 0) lockListeners.splice(i, 1)
        }
      },
      onBackendChanging: () => () => {},
    }
    const emitLock = (locked) => { for (const cb of [...lockListeners]) cb(locked) }

    listChatContacts.mockClear()
    listFriendVerifications.mockClear()
    const w3 = track(shallowMount(ContactsPage, { global: { stubs: contactsStubs } }))
    await flushPromises()
    expect(w3.text()).toContain('机密好友')
    expect(w3.text()).toContain('机密验证消息')

    emitLock(true)
    await nextTick()
    expect(w3.text()).not.toContain('机密好友')
    expect(w3.text()).not.toContain('机密验证消息')

    emitLock(false)
    await flushPromises()
    expect(listChatContacts).toHaveBeenCalledTimes(2)
    expect(listFriendVerifications).toHaveBeenCalledTimes(2)
    expect(w3.text()).toContain('机密好友')
    w3.unmount()

    // 4. Mounting while desktop is ALREADY locked (selectedAccount='') then unlocking reloads accounts, contacts, and verifications
    setActivePinia(createPinia())
    const store4 = useChatAccountsStore()
    store4.selectedAccount = ''
    let lockedInitially = true
    const lockListeners4 = []
    window.wechatDesktop = {
      onAppLockChanged: (cb) => {
        lockListeners4.push(cb)
        if (lockedInitially) cb(true)
        return () => {
          const i = lockListeners4.indexOf(cb)
          if (i >= 0) lockListeners4.splice(i, 1)
        }
      },
      onBackendChanging: () => () => {},
    }
    const ensureLoaded4 = vi.spyOn(store4, 'ensureLoaded').mockImplementation(async () => {
      if (!lockedInitially) {
        store4.accounts = ['acc']
        store4.selectedAccount = 'acc'
        store4.loaded = true
      }
    })
    listChatContacts.mockClear()
    listFriendVerifications.mockClear()
    const w4 = track(shallowMount(ContactsPage, { global: { stubs: contactsStubs } }))
    await flushPromises()
    expect(listChatContacts).not.toHaveBeenCalled()
    expect(listFriendVerifications).not.toHaveBeenCalled()

    lockedInitially = false
    for (const cb of [...lockListeners4]) cb(false)
    await flushPromises()
    expect(ensureLoaded4).toHaveBeenCalledTimes(2)
    expect(listChatContacts).toHaveBeenCalledTimes(1)
    expect(listFriendVerifications).toHaveBeenCalledTimes(1)
    expect(w4.text()).toContain('机密好友')
    expect(w4.text()).toContain('机密验证消息')
  })

  it('useChatInsights creates zero timers while closed, starts one timer when open, clears on close/deactivate, and never duplicates timers', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const account = ref('acc')
    const contact = ref({ username: 'friend' })
    const open = ref(false)
    const visible = ref(true)
    const request = vi.fn(async (path) => {
      if (path === '/settings') return { routing: { effective: {}, errors: {} }, profiles: [] }
      return []
    })

    const inner = defineComponent({
      setup() {
        useChatInsights({ account, contact, open, api: { request, events: () => () => {} } })
        return () => null
      },
    })
    const wrapper = track(mount(defineComponent({
      setup: () => () => h(KeepAlive, null, () => (visible.value ? h(inner) : null)),
    })))
    await flushPromises()

    // Closed panel on mount -> ZERO timers!
    expect(vi.getTimerCount()).toBe(0)

    // Deactivate & reactivate while closed -> still ZERO timers!
    visible.value = false
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)
    visible.value = true
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)

    // Opening starts exactly 1 timer; closing stops it back to 0
    open.value = true
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)

    open.value = false
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)

    // Re-open -> deactivate -> reactivate -> still exactly 1 timer (no duplicate timer leak)
    open.value = true
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)
    visible.value = false
    await flushPromises()
    expect(vi.getTimerCount()).toBe(0)
    visible.value = true
    await flushPromises()
    expect(vi.getTimerCount()).toBe(1)

    // Unmount cleans up timer
    wrapper.unmount()
    expect(vi.getTimerCount()).toBe(0)
  })
})
