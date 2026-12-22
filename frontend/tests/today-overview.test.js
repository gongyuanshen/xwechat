import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, KeepAlive, nextTick, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'
import TodayOverviewPopover from '~/components/chat/TodayOverviewPopover.vue'

const mocks = vi.hoisted(() => ({
  reviewChatMessages: vi.fn(),
  scheduledCalendar: vi.fn(),
  aiRequest: vi.fn(),
  mattersList: vi.fn(),
}))

vi.mock('~/composables/useApi', () => ({
  useApi: () => ({
    reviewChatMessages: mocks.reviewChatMessages,
    scheduledCalendar: mocks.scheduledCalendar,
    listGeneralSearchRecords: vi.fn(async ({ account }) => ({ status: 'success', account, items: [] })),
  }),
}))

vi.mock('~/composables/useAiApi', () => ({
  useAiApi: () => ({
    request: mocks.aiRequest,
  }),
}))

vi.mock('~/composables/useMattersApi', () => ({
  useMattersApi: () => ({
    list: mocks.mattersList,
  }),
}))

vi.mock('~/composables/usePrivacyText', () => ({
  usePrivacyText: () => ({
    isContactWhitelisted: () => false,
    privacyMode: ref(false),
  }),
}))

let wrapper
let states
let navigateToMock

function createPanelState(overrides = {}) {
  return {
    selectedAccount: ref('acc-a'),
    availableAccounts: ref(['acc-a', 'acc-b']),
    showSearchAccountSwitcher: ref(false),
    contacts: ref([]),
    filteredContacts: ref([]),
    selectedContact: ref(null),
    isLoadingContacts: ref(false),
    contactsError: ref(''),
    searchQuery: ref(''),
    privacyMode: ref(false),
    sessionListWidth: ref(240),
    sessionListResizing: ref(false),
    canOpenSessionPopout: ref(true),
    canOpenSessionDetailForContact: () => true,
    openSessionDetailForContact: vi.fn(),
    openSessionPopout: vi.fn(),
    selectContact: vi.fn(),
    onSessionListResizerPointerDown: vi.fn(),
    resetSessionListWidth: vi.fn(),
    onAvatarError: vi.fn(),
    parseTextWithEmoji: vi.fn(text => [{ type: 'text', content: text }]),
    ...overrides,
  }
}

function desktopSession() {
  const listeners = {}
  const subscribe = key => callback => {
    listeners[key] = callback
    return () => { delete listeners[key] }
  }
  vi.stubGlobal('wechatDesktop', {
    __brand: 'xwechat',
    platform: 'win32',
    onAppLockChanged: subscribe('locked'),
    onBackendChanging: subscribe('switching'),
  })
  return listeners
}

function setupAcceptanceMocks(todayTs) {
  mocks.reviewChatMessages.mockImplementation(async ({ account, view, days }) => ({
    account,
    view,
    days,
    status: 'success',
    snapshotGeneration: 'legacy',
    version: 'v1',
    coverage: { start: 0, end: 1, examined: 1, unknown: 0 },
    items: view === 'direct'
      ? [{ anchor: 'a1', id: 'a1', username: 'friend_1', conversation_name: 'Alice', timestamp: todayTs, sender_name: 'Alice', snippet: '你好' }]
      : [{ anchor: 'a2', id: 'a2', username: 'room@chatroom', conversation_name: '项目群', timestamp: todayTs, sender_name: 'Bob', snippet: '@我 核对一下' }],
    nextCursor: null,
  }))
  mocks.aiRequest.mockImplementation(async (path, options) => {
    expect(path).toBe('/auto-reply/inbox')
    return {
      account: options.query.account,
      counts: { awaiting_approval: 1, needs_review: 0, paused: 2 },
    }
  })
  mocks.mattersList.mockImplementation(async account => ([
    { id: 'm-today', account, title: '今日提交材料', status: 'todo', due_at: todayTs, reminder_enabled: true, revision: 1 },
    { id: 'm-done', account, title: '已完成提醒', status: 'done', due_at: todayTs, reminder_enabled: true, revision: 1 },
    { id: 'm-other-day', account, title: '次日提醒', status: 'todo', due_at: todayTs + 86400 * 2, reminder_enabled: true, revision: 1 },
  ]))
  mocks.scheduledCalendar.mockImplementation(async (account, year, month) => ({
    account,
    year,
    month,
    jobs: [
      { account, username: 'friend_1', job_id: 'sched-0000000000000001', status: 'pending', planned_at: todayTs },
      { account, username: 'friend_2', job_id: 'sched-0000000000000002', status: 'pending', planned_at: todayTs + 86400 * 2 },
    ],
  }))
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 4, 1, 9, 0, 0))
  mocks.reviewChatMessages.mockReset()
  mocks.scheduledCalendar.mockReset()
  mocks.aiRequest.mockReset()
  mocks.mattersList.mockReset()
  states = {}
  navigateToMock = vi.fn(async () => true)
  vi.stubGlobal('useState', (key, init) => (states[key] ??= ref(init())))
  vi.stubGlobal('navigateTo', navigateToMock)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  document.body.innerHTML = ''
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('TodayOverviewPopover & SessionListPanel integration (#24)', () => {
  it('shows independent zero-model counts for 2 reviews, 1 approval, 1 today reminder, 1 scheduled job and navigates directly', async () => {
    const todayTs = new Date(2026, 4, 1, 11, 0, 0).getTime() / 1000
    setupAcceptanceMocks(todayTs)

    const state = createPanelState()
    wrapper = mount(SessionListPanel, {
      props: { state },
      slots: { inbox: '<button type="button" data-testid="mock-inbox">收件箱</button>' },
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, SnapshotRefreshControl: true } },
    })

    // Narrow toolbar preserves Item 14 classes + wraps cleanly with inbox, overview and review buttons.
    const actions = wrapper.get('[data-testid="session-list-header-actions"]')
    expect(actions.classes()).toEqual(expect.arrayContaining(['ml-auto', 'flex', 'items-center', 'gap-1', 'flex-wrap']))
    expect(actions.find('[data-testid="mock-inbox"]').exists()).toBe(true)
    expect(actions.find('[data-testid="today-overview-trigger"]').exists()).toBe(true)
    expect(actions.text()).toContain('消息回顾')

    // Zero network requests before opening popover.
    expect(mocks.reviewChatMessages).not.toHaveBeenCalled()
    expect(mocks.aiRequest).not.toHaveBeenCalled()
    expect(mocks.mattersList).not.toHaveBeenCalled()
    expect(mocks.scheduledCalendar).not.toHaveBeenCalled()

    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    await flushPromises()

    const popover = document.body.querySelector('[data-testid="today-overview-popover"]')
    expect(popover).not.toBeNull()
    expect(popover.textContent).toContain('零模型调用')
    expect(popover.querySelector('[data-testid="overview-review-direct-count"]').textContent).toContain('1 条')
    expect(popover.querySelector('[data-testid="overview-review-mentions-count"]').textContent).toContain('1 条')
    expect(popover.querySelector('[data-testid="overview-review-total"]').textContent).toContain('2 条')
    expect(popover.querySelector('[data-testid="overview-approval-count"]').textContent).toContain('1 项')
    expect(popover.querySelector('[data-testid="overview-needs-review-count"]').textContent).toContain('0 项')
    expect(popover.querySelector('[data-testid="overview-paused-count"]').textContent).toContain('2 个')
    expect(popover.querySelector('[data-testid="overview-reminders-count"]').textContent).toContain('1 项')
    expect(popover.querySelector('[data-testid="overview-scheduled-count"]').textContent).toContain('1 条')
    // Must never merge separate modules into a fake combined total unread badge.
    expect(popover.textContent).not.toMatch(/总未读|全部未读/)

    // Strictly zero LLM calls: only read-only deterministic endpoints were queried.
    expect(mocks.aiRequest).toHaveBeenCalledTimes(1)
    expect(mocks.aiRequest).toHaveBeenCalledWith('/auto-reply/inbox', expect.objectContaining({ query: { account: 'acc-a' }, retry: 0 }))
    expect(mocks.reviewChatMessages).toHaveBeenCalledTimes(2)
    expect(mocks.mattersList).toHaveBeenCalledTimes(1)
    expect(mocks.scheduledCalendar).toHaveBeenCalledTimes(1)

    // Jump 1: review -> emits review and closes popover.
    popover.querySelector('[data-testid="overview-jump-review"]').click()
    await nextTick()
    expect(wrapper.emitted('review')).toHaveLength(1)
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()

    // Jump 2: auto-reply -> opens settings dialog on auto-reply approval filter.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    await flushPromises()
    document.body.querySelector('[data-testid="overview-jump-auto-reply"]').click()
    await nextTick()
    expect(states['settings-dialog-open'].value).toBe(true)
    expect(states['settings-dialog-focus-target'].value).toBe('auto-reply')
    expect(states['settings-dialog-reply-target'].value).toEqual({
      account: 'acc-a',
      reply_stage: 'approval',
      reply_id: '',
    })

    // Jump 3: matters -> navigates directly to /matters.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    await flushPromises()
    document.body.querySelector('[data-testid="overview-jump-matters"]').click()
    await nextTick()
    expect(navigateToMock).toHaveBeenCalledWith('/matters')
  })

  it('isolates single-source failures without masking them as 0 and allows retrying just that category', async () => {
    const todayTs = new Date(2026, 4, 1, 11, 0, 0).getTime() / 1000
    setupAcceptanceMocks(todayTs)
    mocks.aiRequest.mockRejectedValueOnce(new Error('自动回复数据库忙'))
    mocks.reviewChatMessages.mockImplementation(async ({ account, view, days }) => {
      if (view === 'mentions') {
        return { account, view, days, status: 'index_stale', message: '索引过旧，请更新索引' }
      }
      return {
        account, view, days, status: 'success', snapshotGeneration: 'legacy', version: 'v1',
        coverage: { start: 0, end: 1, examined: 1, unknown: 0 },
        items: [{ anchor: 'a1', id: 'a1', username: 'friend_1' }], nextCursor: null,
      }
    })
    mocks.mattersList.mockRejectedValueOnce(new Error('事项读取超时'))

    wrapper = mount(TodayOverviewPopover, {
      props: { account: 'acc-a' },
      attachTo: document.body,
    })
    await flushPromises()

    // Review: direct succeeded (1), mentions failed explicitly (no fake 0, no fake combined subtotal).
    expect(wrapper.get('[data-testid="overview-review-direct-count"]').text()).toContain('1 条')
    expect(wrapper.get('[data-testid="overview-review-mentions-error"]').text()).toContain('索引过旧')
    expect(wrapper.find('[data-testid="overview-review-mentions-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="overview-review-total"]').exists()).toBe(false)

    // Auto-reply: failed explicitly (no fake 0).
    expect(wrapper.get('[data-testid="overview-auto-reply-error"]').text()).toContain('自动回复数据库忙')
    expect(wrapper.find('[data-testid="overview-approval-count"]').exists()).toBe(false)

    // Schedule: reminders failed explicitly (no fake 0), scheduled job count still displayed accurately (1).
    expect(wrapper.get('[data-testid="overview-reminders-error"]').text()).toContain('事项读取超时')
    expect(wrapper.find('[data-testid="overview-reminders-count"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="overview-scheduled-count"]').text()).toContain('1 条')

    // Retry auto-reply independently and verify recovery without disturbing other sections.
    mocks.aiRequest.mockResolvedValueOnce({
      account: 'acc-a',
      counts: { awaiting_approval: 1, needs_review: 1, paused: 0 },
    })
    await wrapper.get('[data-testid="overview-retry-auto-reply"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="overview-auto-reply-error"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="overview-approval-count"]').text()).toContain('1 项')
    expect(wrapper.get('[data-testid="overview-needs-review-count"]').text()).toContain('1 项')
  })

  it('clears immediately and discards late responses on desktop lock, HTTP 423, privacy mode, account switch, and keep-alive leave', async () => {
    const desktop = desktopSession()
    const pending = { review: [], ai: [], matters: [], sched: [] }
    mocks.reviewChatMessages.mockImplementation(input => new Promise((resolve, reject) => pending.review.push({ input, resolve, reject })))
    mocks.aiRequest.mockImplementation((path, options) => new Promise((resolve, reject) => pending.ai.push({ path, options, resolve, reject })))
    mocks.mattersList.mockImplementation((account, options) => new Promise((resolve, reject) => pending.matters.push({ account, options, resolve, reject })))
    mocks.scheduledCalendar.mockImplementation((account, year, month, signal) => new Promise((resolve, reject) => pending.sched.push({ account, signal, resolve, reject })))

    const state = createPanelState()
    const visible = ref(true)
    const Host = defineComponent({
      setup: () => () => h('div', [h(KeepAlive, null, () => visible.value ? h(SessionListPanel, { state }) : null)]),
    })
    wrapper = mount(Host, {
      attachTo: document.body,
      global: { stubs: { ErrorNotice: true, SnapshotRefreshControl: true } },
    })

    // 1) Desktop lock while requests are in flight -> aborts signals, closes popover, discards late responses.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).not.toBeNull()
    desktop.locked(true)
    await nextTick()
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()
    expect(wrapper.get('[data-testid="today-overview-trigger"]').element.disabled).toBe(true)
    expect(pending.review.every(r => r.input.signal.aborted)).toBe(true)
    expect(pending.ai[0].options.signal.aborted).toBe(true)
    expect(pending.matters[0].options.signal.aborted).toBe(true)
    expect(pending.sched[0].signal.aborted).toBe(true)
    desktop.locked(false)
    await nextTick()

    // 2) Privacy mode immediately clears and disables trigger.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).not.toBeNull()
    state.privacyMode.value = true
    await nextTick()
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()
    expect(wrapper.get('[data-testid="today-overview-trigger"]').element.disabled).toBe(true)
    state.privacyMode.value = false
    await nextTick()

    // 3) Account switch immediately closes popover and aborts in-flight requests.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    const aiBeforeSwitch = pending.ai.at(-1)
    state.selectedAccount.value = 'acc-b'
    await nextTick()
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()
    expect(aiBeforeSwitch.options.signal.aborted).toBe(true)

    // 4) KeepAlive leave closes popover cleanly.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).not.toBeNull()
    visible.value = false
    await nextTick()
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()
    visible.value = true
    await nextTick()

    // 5) HTTP 423 from one source aborts remaining sources, wipes all counts, and closes popover.
    await wrapper.get('[data-testid="today-overview-trigger"]').trigger('click')
    const currentAi = pending.ai.at(-1)
    const currentMatters = pending.matters.at(-1)
    const err423 = Object.assign(new Error('应用已锁定，请先解锁'), { status: 423, statusCode: 423, code: 'APP_LOCK_LOCKED' })
    currentAi.reject(err423)
    await flushPromises()
    expect(currentMatters.options.signal.aborted).toBe(true)
    expect(document.body.querySelector('[data-testid="today-overview-popover"]')).toBeNull()
  })

  it('drops stale account A responses on standalone A -> B -> A round trip', async () => {
    const aiPending = []
    const todayTs = new Date(2026, 4, 1, 11, 0, 0).getTime() / 1000
    setupAcceptanceMocks(todayTs)
    mocks.aiRequest.mockImplementation((_path, options) => new Promise(resolve => {
      aiPending.push({ account: options.query.account, signal: options.signal, resolve })
    }))

    wrapper = mount(TodayOverviewPopover, {
      props: { account: 'acc-a' },
      attachTo: document.body,
    })
    await wrapper.setProps({ account: 'acc-b' })
    await wrapper.setProps({ account: 'acc-a' })

    expect(aiPending.map(item => item.signal.aborted)).toEqual([true, true, false])
    aiPending[2].resolve({ account: 'acc-a', counts: { awaiting_approval: 1, needs_review: 0, paused: 0 } })
    aiPending[0].resolve({ account: 'acc-a', counts: { awaiting_approval: 99, needs_review: 99, paused: 99 } })
    await flushPromises()

    expect(wrapper.get('[data-testid="overview-approval-count"]').text()).toBe('1 项')
    expect(wrapper.text()).not.toContain('99')
  })
})
