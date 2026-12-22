import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { usePrivacyStore } from '~/stores/privacy'
import { usePrivacyText } from '~/composables/usePrivacyText'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'
import SettingsDialog from '~/components/SettingsDialog.vue'
import MessageItem from '~/components/chat/MessageItem.vue'
import { SOLITAIRE_THRESHOLD_STORAGE_KEY, reloadSolitaireThreshold } from '~/utils/solitaire'
import ContentSearchResults from '~/components/search/ContentSearchResults.vue'
import {
  PRIVACY_BLUR_WHITELIST_KEY,
  reloadPrivacyWhitelist,
  resetPrivacyWhitelistTestCache,
} from '~/utils/privacyWhitelist'
import {
  QUOTE_LAYOUT_BODY_TOP,
  QUOTE_LAYOUT_QUOTE_TOP,
  QUOTE_LAYOUT_STORAGE_KEY,
  reloadQuoteLayout,
  resetQuoteLayoutTestCache,
} from '~/utils/quoteLayout'

let wrapper

beforeEach(() => {
  vi.stubGlobal('process', { ...process, client: true })
  localStorage.clear()
  reloadSolitaireThreshold()
  resetPrivacyWhitelistTestCache()
  resetQuoteLayoutTestCache()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  localStorage.clear()
  resetPrivacyWhitelistTestCache()
  resetQuoteLayoutTestCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('privacy blur whitelist composable & storage validation', () => {
  it('defaults cleanly when missing, persists per account, and exempts whitelisted contacts', () => {
    const store = usePrivacyStore()
    store.set(true)

    const privacy = usePrivacyText()
    expect(privacy.whitelistCorrupt.value).toBe(false)
    expect(privacy.whitelistError.value).toBe('')
    expect(privacy.shouldBlurContact('wxid_alice', 'acc1')).toBe(true)

    privacy.addWhitelistContact({ username: 'wxid_alice', displayName: 'Alice' }, 'acc1')
    expect(privacy.isContactWhitelisted('wxid_alice', 'acc1')).toBe(true)
    expect(privacy.shouldBlurContact('wxid_alice', 'acc1')).toBe(false)
    // Strict account isolation
    expect(privacy.isContactWhitelisted('wxid_alice', 'acc2')).toBe(false)
    expect(privacy.shouldBlurContact('wxid_alice', 'acc2')).toBe(true)

    // Privacy text helpers honor whitelist exemption when contact/account context is provided
    expect(privacy.star('敏感文本', { username: 'wxid_alice', account: 'acc1' })).toBe('敏感文本')
    expect(privacy.star('敏感文本', { username: 'wxid_bob', account: 'acc1' })).toBe('****')
    expect(privacy.starName('Alice', '', { username: 'wxid_alice', account: 'acc1' })).toBe('Alice')
    expect(privacy.starName('Bob', '', { username: 'wxid_bob', account: 'acc1' })).toBe('***')

    // Reload from localStorage preserves persisted data
    resetPrivacyWhitelistTestCache()
    reloadPrivacyWhitelist()
    expect(usePrivacyText().getWhitelistEntries('acc1')).toEqual([
      { username: 'wxid_alice', displayName: 'Alice' },
    ])

    privacy.removeWhitelistContact('wxid_alice', 'acc1')
    expect(privacy.isContactWhitelisted('wxid_alice', 'acc1')).toBe(false)
    expect(privacy.shouldBlurContact('wxid_alice', 'acc1')).toBe(true)
  })

  it('surfaces explicit error on corrupt storage, fails closed, and never silently wipes data', () => {
    localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, '{corrupt-json')
    reloadPrivacyWhitelist()

    const store = usePrivacyStore()
    store.set(true)
    const privacy = usePrivacyText()

    expect(privacy.whitelistCorrupt.value).toBe(true)
    expect(privacy.whitelistError.value).toContain('已损坏')
    expect(privacy.isContactWhitelisted('wxid_alice', 'acc1')).toBe(false)
    expect(privacy.shouldBlurContact('wxid_alice', 'acc1')).toBe(true)
    // Raw corrupt value is preserved until explicit user reset
    expect(localStorage.getItem(PRIVACY_BLUR_WHITELIST_KEY)).toBe('{corrupt-json')
    expect(() => privacy.addWhitelistContact('wxid_alice', 'acc1')).toThrow(/损坏/)

    // Explicit reset recovers cleanly
    privacy.resetCorruptWhitelist()
    expect(privacy.whitelistCorrupt.value).toBe(false)
    expect(privacy.whitelistError.value).toBe('')
    privacy.addWhitelistContact('wxid_alice', 'acc1')
    expect(privacy.isContactWhitelisted('wxid_alice', 'acc1')).toBe(true)
  })

  it('rejects invalid schema versions and malformed entries as corrupt', () => {
    localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, JSON.stringify({ version: 99, byAccount: {} }))
    reloadPrivacyWhitelist()
    expect(usePrivacyText().whitelistCorrupt.value).toBe(true)

    localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, JSON.stringify({ version: 1, byAccount: { acc1: 'not-array' } }))
    reloadPrivacyWhitelist()
    expect(usePrivacyText().whitelistCorrupt.value).toBe(true)
  })
})

describe('SessionListPanel blur whitelist behavior', () => {
  const mountPanel = () => {
    vi.stubGlobal('useApiBase', () => '/api')
    const privacy = usePrivacyText()
    privacy.addWhitelistContact({ username: 'wxid_clear', displayName: '重要同事' }, 'acc1')

    const state = {
      selectedAccount: ref('acc1'),
      availableAccounts: ref(['acc1']),
      showSearchAccountSwitcher: ref(false),
      chatAccounts: { loading: false, error: '' },
      privacyMode: ref(true),
      searchQuery: ref(''),
      sessionListWidth: ref(280),
      sessionListResizing: ref(false),
      isLoadingContacts: ref(false),
      contactsError: ref(''),
      selectedContact: ref(null),
      contacts: ref([
        { id: 'wxid_clear', username: 'wxid_clear', name: '重要同事', lastMessage: '合同已确认', lastMessageTime: '10:00', unreadCount: 0 },
        { id: 'wxid_blur', username: 'wxid_blur', name: '普通联系人', lastMessage: '机密内容', lastMessageTime: '09:50', unreadCount: 0 },
      ]),
      filteredContacts: ref([
        { id: 'wxid_clear', username: 'wxid_clear', name: '重要同事', lastMessage: '合同已确认', lastMessageTime: '10:00', unreadCount: 0 },
        { id: 'wxid_blur', username: 'wxid_blur', name: '普通联系人', lastMessage: '机密内容', lastMessageTime: '09:50', unreadCount: 0 },
      ]),
      selectContact: vi.fn(),
      onAccountChange: vi.fn(),
      onSessionListResizerPointerDown: vi.fn(),
      resetSessionListWidth: vi.fn(),
      onAvatarError: vi.fn(),
      parseTextWithEmoji: (text) => [{ type: 'text', content: String(text || '') }],
    }

    wrapper = mount(SessionListPanel, {
      props: { state },
      global: { stubs: { ErrorNotice: true, SnapshotRefreshControl: true } },
    })

    return state
  }

  it('keeps whitelisted contact clear while blurring non-whitelisted contacts in privacy mode', async () => {
    const state = mountPanel()
    const rows = wrapper.findAll('.session-list-item')
    const record = { source: '聊天搜索', username: 'wxid_clear' }
    expect(wrapper.vm.isGeneralSearchRecordBlurred(record)).toBe(false)
    expect(wrapper.vm.isGeneralSearchRecordBlurred({ ...record, source: '品牌搜索' })).toBe(true)
    expect(rows).toHaveLength(2)
    expect(rows[0].findAll('.privacy-blur')).toHaveLength(0)
    expect(rows[1].findAll('.privacy-blur').length).toBeGreaterThan(0)

    // Switching account must isolate whitelist
    state.selectedAccount.value = 'acc2'
    await nextTick()
    expect(rows[0].findAll('.privacy-blur').length).toBeGreaterThan(0)
    expect(wrapper.vm.isGeneralSearchRecordBlurred(record)).toBe(true)
  })

  it('discards late history after switching accounts, including a return to the original account', async () => {
    const state = mountPanel()
    const first = Promise.withResolvers()
    const second = Promise.withResolvers()
    const history = (account, keyword) => ({
      account, status: 'success', items: [{ keyword, username: 'wxid_clear', source: '聊天搜索' }],
    })
    vi.stubGlobal('$fetch', vi.fn()
      .mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
      .mockResolvedValueOnce(history('acc1', '当前记录'))
      .mockResolvedValueOnce(history('acc2', '不能显示')))
    await wrapper.get('input').trigger('focus')
    await flushPromises()
    state.selectedAccount.value = 'acc2'
    await flushPromises()
    first.resolve(history('acc1', '旧记录'))
    await flushPromises()
    expect(wrapper.vm.generalSearchLoading).toBe(true)
    expect(wrapper.vm.generalSearchRecords).toEqual([])
    state.selectedAccount.value = 'acc1'
    await flushPromises()
    second.resolve(history('acc2', '其他账号'))
    await flushPromises()
    expect(wrapper.vm.generalSearchRecords[0].keyword).toBe('当前记录')
    await wrapper.vm.loadGeneralSearchRecords({ force: true })
    expect(wrapper.vm.generalSearchError).toContain('搜索记录响应无效')
    expect(wrapper.vm.generalSearchRecords).toEqual([])
  })

  it('keeps only current-account chat snippets clear in unified search', async () => {
    usePrivacyStore().set(true)
    usePrivacyText().addWhitelistContact('peer', 'a')
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('watch', watch)
    vi.stubGlobal('useState', () => ref(null))
    vi.stubGlobal('useApiBase', () => '/api')
    vi.stubGlobal('$fetch', vi.fn(async (_, { query }) => ({
      ...query, status: 'ready', coverage: { available: 1, searched: 1 }, elapsed_ms: 1,
      items: [{ id: '1', username: 'peer', matched_fields: ['content'], snippet: '正文', timestamp: 10 }],
    })))
    wrapper = mount(ContentSearchResults, { props: { account: 'a', q: '正文' } })
    await wrapper.vm.search()
    const hidden = source => !!wrapper.get(`[data-source="${source}"] .search-snippet`).element.closest('.privacy-blur')
    expect(hidden('chat')).toBe(false)
    for (const source of ['documents', 'contacts', 'notes', 'ocr', 'favorites', 'sns']) expect(hidden(source)).toBe(true)
    await wrapper.setProps({ account: 'b' })
    await wrapper.vm.search()
    expect(hidden('chat')).toBe(true)
  })

  it('leaves opened chat text readable while preserving identity and media masks', async () => {
    const message = { id: 1, sender: 'peer', senderDisplayName: '群昵称', isGroup: true, renderType: 'text', content: '打开的正文' }
    const state = { privacyMode: true, highlightServerIdStr: '', highlightMessageId: '', contactProfileCardOpen: false,
      isMentionContactProfileCardForMessage: () => false, parseTextWithEmoji: content => [{ type: 'text', content }],
      isQuotedVoice: () => false, isQuotedLink: () => false, isQuotedImage: () => false,
      onMessageAvatarMouseLeave: vi.fn() }
    wrapper = mount(MessageItem, { props: { state, message }, global: {
      directives: { chatLazySrc: () => {}, chatMediaPerf: () => {} }, stubs: { FileTypeIcon: true, ErrorNotice: true },
    } })
    const hidden = selector => !!wrapper.get(selector).element.closest('.privacy-blur')
    expect(hidden('.message-avatar')).toBe(true)
    expect(hidden('.message-sender-name')).toBe(true)
    expect(hidden('.msg-bubble')).toBe(false)
    await wrapper.setProps({ message: { ...message, renderType: 'quote', quoteTitle: '来源', quoteContent: '引文' } })
    expect(hidden('.msg-bubble')).toBe(false)
    expect(hidden('.wechat-quote-preview')).toBe(true)
    await wrapper.setProps({ message: { ...message, renderType: 'file', title: '附件' } })
    expect(hidden('.wechat-file-name')).toBe(true)
  })
})

describe('SettingsDialog privacy whitelist & quote layout controls', () => {
  const mountSettings = async ({ sessions = [], listChatSessionsMock = null, accounts = [], selectedAccount = '' } = {}) => {
    const apiMock = {
      listChatSessions: listChatSessionsMock || vi.fn(async ({ account }) => ({ status: 'success', account, sessions })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ models: [] })),
      getSavedKeys: vi.fn(async () => ({ keys: {} })),
    }
    for (const [name, value] of Object.entries({
      computed,
      nextTick,
      onBeforeUnmount,
      onMounted,
      ref,
      watch,
      useApi: () => apiMock,
      useApiBase: () => '/api',
      $fetch: vi.fn(async () => ({})),
    })) {
      vi.stubGlobal(name, value)
    }

    if (accounts.length || selectedAccount) {
      const { useChatAccountsStore } = await import('~/stores/chatAccounts')
      const accountsStore = useChatAccountsStore()
      accountsStore.loaded = true
      accountsStore.accounts = accounts
      accountsStore.selectedAccount = selectedAccount || accounts[0] || ''
    }

    wrapper = shallowMount(SettingsDialog, {
      props: { open: true },
      global: {
        stubs: {
          ErrorNotice: { props: ['message'], template: '<div role="alert">{{ message }}</div>' },
          AiSettings: true,
          LocalAccelerationSettings: true,
          StorageSettings: true,
          ApplicationBackupSettings: true,
        },
      },
    })
    await flushPromises()
    return { apiMock }
  }

  const selectChat = () => wrapper.findAll('aside button').find(b => b.text() === '聊天与隐私').trigger('click')

  it('aligns the selected section through layout changes until the user scrolls', async () => {
    await mountSettings()
    const section = wrapper.get('[data-testid=settings-chat-display-section]').element
    const host = section.parentElement
    let sectionTop = 1800
    const focus = vi.spyOn(section, 'focus')
    vi.spyOn(section, 'getBoundingClientRect').mockImplementation(() => ({ top: sectionTop - host.scrollTop }))
    const scroll = vi.spyOn(host, 'scrollTo').mockImplementation(({ top }) => { host.scrollTop = top })
    const disconnect = vi.fn()
    let resized
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback) { resized = callback }
      observe = vi.fn()
      disconnect = disconnect
    })

    await selectChat()
    expect(scroll).toHaveBeenCalledWith({ top: 1790, behavior: 'auto' })
    sectionTop += 800
    resized()
    expect(focus).toHaveBeenCalledExactlyOnceWith({ preventScroll: true })
    expect(host.scrollTop).toBe(2590)
    expect(wrapper.get('header h2').text()).toBe('聊天与隐私')
    host.dispatchEvent(new Event('wheel'))
    expect(disconnect).toHaveBeenCalledOnce()
  })

  it('does not jump back to the opening target when settings finish loading after a sidebar click', async () => {
    const { apiMock } = await mountSettings()
    await wrapper.setProps({ open: false })
    const voice = Promise.withResolvers()
    apiMock.getVoiceTranscriptionStatus.mockReturnValueOnce(voice.promise)
    await wrapper.setProps({ open: true, focusTarget: 'voice' })
    await flushPromises()
    expect(wrapper.get('header h2').text()).toBe('语音转文字')
    await selectChat()
    voice.resolve({ models: [] })
    await flushPromises()
    expect(wrapper.get('header h2').text()).toBe('聊天与隐私')
  })

  it('allows adding/removing whitelist contacts and displays corrupt reset UI without wiping', async () => {
    await mountSettings({
      accounts: ['a'], sessions: [{ username: 'wxid_boss', name: '老板' }],
    })

    const manualInput = wrapper.get('[data-testid="privacy-whitelist-manual-input"]')
    await manualInput.setValue('wxid_friend1')
    await wrapper.get('[data-testid="privacy-whitelist-manual-add"]').trigger('click')
    await nextTick()

    expect(wrapper.get('[data-testid="privacy-whitelist-list"]').text()).toContain('wxid_friend1')

    await wrapper.get('[data-testid="privacy-whitelist-remove"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="privacy-whitelist-list"]').exists()).toBe(false)

    // Corrupt storage surfaces explicit error and reset button
    wrapper.unmount()
    localStorage.setItem(PRIVACY_BLUR_WHITELIST_KEY, 'not-valid-json')
    reloadPrivacyWhitelist()
    await mountSettings()

    expect(wrapper.find('[data-testid="privacy-whitelist-corrupt"]').exists()).toBe(true)
    expect(localStorage.getItem(PRIVACY_BLUR_WHITELIST_KEY)).toBe('not-valid-json')

    await wrapper.get('[data-testid="privacy-whitelist-reset"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="privacy-whitelist-corrupt"]').exists()).toBe(false)
  })

  it('isolates manual entries, late responses and removed accounts in the whitelist picker', async () => {
    const pending = Promise.withResolvers()
    const session = (account, name) => ({ status: 'success', account, sessions: [{ username: 'peer', name }] })
    const { apiMock } = await mountSettings({
      accounts: ['a', 'b'],
      listChatSessionsMock: vi.fn().mockResolvedValueOnce(session('a', '旧备注')).mockReturnValueOnce(pending.promise)
        .mockResolvedValueOnce(session('a', '新备注')).mockResolvedValueOnce(session('b', '另一个账号')),
    })
    const manual = wrapper.get('[data-testid=privacy-whitelist-manual-input]')
    const picker = wrapper.get('[aria-label="选择白名单所属账号"]')
    const rows = () => wrapper.findAll('[data-testid=privacy-whitelist-session-item]').map(node => node.text())
    expect(rows()[0]).toContain('旧备注')
    await manual.setValue('abc')
    await picker.setValue('b')
    expect(manual.element.value).toBe('')
    await manual.setValue('peer')
    await wrapper.get('[data-testid=privacy-whitelist-manual-add]').trigger('click')
    expect(usePrivacyText().getWhitelistEntries('b')).toEqual([{ username: 'peer', displayName: 'peer' }])
    await picker.setValue('a')
    expect(apiMock.listChatSessions.mock.calls[1][0].signal.aborted).toBe(true)
    pending.resolve(session('b', '不应出现'))
    await flushPromises()
    expect(rows()[0]).toContain('新备注')
    const { useChatAccountsStore } = await import('~/stores/chatAccounts')
    useChatAccountsStore().accounts = ['b']
    await flushPromises()
    expect(rows()[0]).toContain('另一个账号')
    useChatAccountsStore().accounts = []
    await flushPromises()
    expect(rows()).toEqual([])
    expect(manual.element.disabled).toBe(true)
  })

  it.each([
    { account: 'b', status: 'success', sessions: [] },
    { account: 'a', status: 'success', sessions: [{}] },
    { account: 'a', status: 'success', sessions: null },
  ])('shows invalid session responses as errors instead of empty lists: %j', async response => {
    await mountSettings({ accounts: ['a'], listChatSessionsMock: vi.fn(async () => response) })
    expect(wrapper.get('[data-testid=privacy-whitelist-setting]').text()).toContain('会话列表响应无效')
  })

  it('sets the fold threshold, rejects invalid input and reports failed writes without losing the saved value', async () => {
    await mountSettings()
    const section = wrapper.get('[data-testid=solitaire-threshold-setting]')
    const input = section.get('input')
    expect(input.element.value).toBe('8')
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBeNull()
    input.element.value = '1'
    await input.trigger('input')
    await wrapper.get('[data-testid=privacy-whitelist-search]').setValue('peer')
    expect(input.element.value).toBe('1')
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBeNull()
    await input.setValue('12')
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBe('12')
    for (const invalid of ['', '1', '2.5']) {
      await input.setValue(invalid)
      expect(section.get('[role=alert]').text()).toContain('整数')
      expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBe('12')
    }
    vi.spyOn(window, 'localStorage', 'get').mockReturnValueOnce({ setItem() { throw new Error('配额已满') } })
    await input.setValue('23')
    expect(section.get('[role=alert]').text()).toContain('配额已满')
    expect(localStorage.getItem(SOLITAIRE_THRESHOLD_STORAGE_KEY)).toBe('12')
    await section.get('button').trigger('click')
    expect(section.find('[role=alert]').exists()).toBe(false)
    expect(input.element.value).toBe('8')
    await input.setValue('1')
    await section.get('button').trigger('click')
    expect(input.element.value).toBe('8')
    expect(section.find('[role=alert]').exists()).toBe(false)
  })

  it('switches quote layout with live mini preview and persists selection', async () => {
    await mountSettings()

    const preview = () => wrapper.get('[data-testid="quote-layout-preview"]')
    expect(preview().attributes('data-layout')).toBe(QUOTE_LAYOUT_BODY_TOP)
    expect(preview().text()).toContain('正文在上，引用在下')

    await wrapper.get('[data-testid="quote-layout-quote-top"]').trigger('click')
    await nextTick()

    expect(preview().attributes('data-layout')).toBe(QUOTE_LAYOUT_QUOTE_TOP)
    expect(preview().text()).toContain('引用在上，正文在下')
    expect(localStorage.getItem(QUOTE_LAYOUT_STORAGE_KEY)).toBe(QUOTE_LAYOUT_QUOTE_TOP)

    // Verify DOM order inside preview puts quoted block before body block
    const previewChildren = preview().findAll('[data-testid^="quote-preview-"]')
    expect(previewChildren.map((node) => node.attributes('data-testid'))).toEqual([
      'quote-preview-quoted',
      'quote-preview-body',
    ])

    // Corrupt quote layout surfaces explicit reset without silently overwriting
    wrapper.unmount()
    localStorage.setItem(QUOTE_LAYOUT_STORAGE_KEY, 'broken-value')
    reloadQuoteLayout()
    await mountSettings()
    expect(wrapper.find('[data-testid="quote-layout-reset"]').exists()).toBe(true)
    expect(localStorage.getItem(QUOTE_LAYOUT_STORAGE_KEY)).toBe('broken-value')
  })

  it('surfaces explicit session load failure in whitelist picker without pretending empty', async () => {
    await mountSettings({
      accounts: ['acc1'],
      selectedAccount: 'acc1',
      listChatSessionsMock: vi.fn(async () => { throw new Error('数据库读取失败') }),
    })

    const section = wrapper.get('[data-testid="privacy-whitelist-setting"]')
    expect(section.text()).toContain('数据库读取失败')
  })
})
