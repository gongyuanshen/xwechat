import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { usePrivacyStore } from '~/stores/privacy'
import AutoReplySettings from '../components/AutoReplySettings.vue'
import AutoReplyControl from '../components/chat/AutoReplyControl.vue'

vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({
  accounts: ['fixture-account'], selectedAccount: 'fixture-account',
  accountInfoByName: { 'fixture-account': { displayName: 'Fixture owner' } }, setSelectedAccount: vi.fn(),
}) }))

const session = { session_id: 'fixture-peer', target_name: 'Fixture friend', enabled: true, group_trigger: 'mentions' }
const configuration = { account: 'fixture-account', version: 1, profile_id: 'fixture-local', model_id: 'fixture-text', system_prompt: 'Fixture private instruction', sessions: [session] }
const failure = { code: 'FIXTURE_ERROR', detail: 'Fixture private error' }
const status = { account: 'fixture-account', state: 'off', sessions: [{ session_id: session.session_id, status: 'paused', error: failure }], error: failure }
const attempt = { id: 'fixture-attempt', account: 'fixture-account', session_id: session.session_id, target_name: session.target_name,
  draft: 'Fixture private reply', messages: [{ sender: 'Fixture sender', content: 'Fixture private trigger' }],
  evidence: { text: 'Fixture private receipt' }, error: failure, model: { profile_id: 'fixture-local' },
  segments: [{ confirmation: 'server_accepted', server_message_id: 'fixture-private-server-id' }],
  status: 'needs_review', created_at: 100, submission_count: 1 }
let wrapper, request, privacy
const masked = node => !!node.element.closest('.privacy-blur')
beforeEach(() => {
  vi.useFakeTimers()
  privacy = usePrivacyStore()
  privacy.set(true)
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  request = vi.fn(async path => {
    if (path === '/settings') return { profiles: [] }
    if (path.startsWith('/conversations?')) return [{ username: session.session_id, name: session.target_name }]
    if (path.startsWith('/auto-reply/config?')) return structuredClone(configuration)
    if (path.startsWith('/auto-reply/status?')) return structuredClone(status)
    if (path.startsWith('/auto-reply/history?')) return { items: [structuredClone(attempt)], total: 1, page: 1, page_size: 5 }
    throw new Error(`Unexpected fixture request: ${path}`)
  })
})
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.useRealTimers(); vi.unstubAllGlobals(); document.body.innerHTML = '' })

it('protects reply records and account confirmation while keeping status and actions readable', async () => {
  wrapper = mount(AutoReplySettings, { props: { account: 'fixture-account', api: { request } }, global: { stubs: { AgentModelPicker: true } } })
  await flushPromises()
  for (const selector of ['.ar-account p', '.ar-consent strong', '.ar-configuration textarea', '.ar-record-heading strong', '.ar-draft', '.ar-records .ar-warning', '.ar-records pre', '[data-testid="auto-reply-batch-evidence"]']) {
    expect(wrapper.find(selector).exists(), selector).toBe(true)
    expect(masked(wrapper.find(selector)), selector).toBe(true)
  }
  expect(masked(wrapper.find('[data-testid=auto-reply-state]'))).toBe(false)
  expect(wrapper.findAll('button').every(node => !masked(node))).toBe(true)
  expect(masked(wrapper.find('.ar-records dd'))).toBe(false)
  expect(masked(wrapper.get('[data-testid="auto-reply-segment-evidence"]'))).toBe(false)
  expect(wrapper.get('[data-testid="auto-reply-segment-evidence"]').text()).toContain('服务端已受理')
  expect(wrapper.html()).not.toContain('fixture-private-server-id')
  privacy.set(false)
  await flushPromises()
  expect(wrapper.findAll('.privacy-blur')).toHaveLength(0)
  expect(wrapper.find('.ar-draft').text()).toBe(attempt.draft)
  expect(request.mock.calls.every(([, options]) => !options?.method)).toBe(true)
})

it('removes the approval preview and trigger text from the DOM in privacy mode', async () => {
  const original = request.getMockImplementation()
  const pending = { ...attempt, status: 'awaiting_approval', submission_count: 0, assisted: true,
    messages: [{ text: 'Private approval input' }], draft_digest: 'd'.repeat(64), draft_review: { issues: ['fact'] } }
  request.mockImplementation(async path => path.startsWith('/auto-reply/history?')
    ? { items: [pending], total: 1, page: 1, page_size: 5 } : original(path))
  privacy.set(false)
  wrapper = mount(AutoReplySettings, { props: { api: { request } }, global: { stubs: { AgentModelPicker: true } } })
  await flushPromises()
  expect(wrapper.text()).toContain(pending.draft)
  privacy.set(true)
  await flushPromises()
  expect(wrapper.html()).not.toContain(pending.draft)
  expect(wrapper.html()).not.toContain(pending.messages[0].text)
  expect(wrapper.find('.ar-review button').element.disabled).toBe(true)
})

it('protects actual teleported account and session options, searches and selected names', async () => {
  wrapper = mount(AutoReplySettings, { attachTo: document.body, props: { api: { request } }, global: { stubs: { AgentModelPicker: true } } })
  await flushPromises()
  for (const label of ['自动回复数据账号', '自动回复范围', '调整会话', '记录会话筛选']) {
    const trigger = wrapper.find(`[aria-label="${label}"]`)
    await trigger.trigger('click'); await flushPromises()
    const menu = new DOMWrapper(document.body.querySelector('.ui-select-menu'))
    expect(wrapper.element.contains(menu.element)).toBe(false)
    expect(menu.findAll('.ui-select-option-copy').every(masked), label).toBe(true)
    const search = menu.find('input[type=search]')
    if (search.exists()) { await search.setValue('Fixture'); expect(masked(search)).toBe(true) }
    if (label === '自动回复数据账号') {
      expect(masked(trigger.find('span'))).toBe(true)
      expect(trigger.attributes('title')).toBeUndefined()
    }
    expect(menu.findAll('button').every(node => !masked(node))).toBe(true)
    await trigger.trigger('click'); await flushPromises()
  }
  await wrapper.find('[aria-label="调整会话"]').trigger('click'); await flushPromises()
  await new DOMWrapper(document.body.querySelector('[role=option]')).trigger('click'); await flushPromises()
  expect(masked(wrapper.find('.ar-session-top strong'))).toBe(true)
  expect(masked(wrapper.find('.ar-session-fields input'))).toBe(true)
  expect(masked(wrapper.find('.ar-session .ar-warning'))).toBe(true)
  expect(masked(wrapper.find('.ar-session-top .ar-state'))).toBe(false)
  await wrapper.find('[aria-label="自动回复数据账号"]').trigger('click'); await flushPromises()
  privacy.set(false); await flushPromises()
  expect(document.body.querySelectorAll('.privacy-blur')).toHaveLength(0)
  expect(wrapper.find('[aria-label="自动回复数据账号"]').attributes('title')).toBe('Fixture owner')
})

it('protects toolbar error content and its native tooltip without hiding the switch or state', async () => {
  wrapper = mount(AutoReplyControl, { props: { account: 'fixture-account', sessionId: session.session_id, targetName: session.target_name, api: { request } } })
  await flushPromises()
  const error = wrapper.find('[role=alert]')
  expect(masked(error)).toBe(true)
  expect(error.attributes('title')).toBeUndefined()
  expect(masked(wrapper.find('[role=status]'))).toBe(false)
  expect(masked(wrapper.find('[role=switch]'))).toBe(false)
  privacy.set(false); await flushPromises()
  expect(masked(error)).toBe(false)
  expect(error.attributes('title')).toContain(failure.detail)
})

function mockDocumentVisibility(initialState = 'visible') {
  let current = initialState
  const descriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => current,
  })
  return {
    set(nextState, { dispatch = true } = {}) {
      current = nextState
      if (dispatch) document.dispatchEvent(new Event('visibilitychange'))
    },
    restore() {
      if (descriptor) Object.defineProperty(document, 'visibilityState', descriptor)
      else delete document.visibilityState
    },
  }
}

it('pauses AutoReplyControl polling while hidden and refreshes immediately upon becoming visible', async () => {
  const visibility = mockDocumentVisibility('visible')
  let setLocked
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged: cb => { setLocked = cb; return vi.fn() },
    onBackendChanging: () => vi.fn(),
  })
  try {
    wrapper = mount(AutoReplyControl, {
      props: { account: 'fixture-account', sessionId: session.session_id, targetName: session.target_name, api: { request } },
    })
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)

    visibility.set('hidden')
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)

    visibility.set('visible')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(4)

    await vi.advanceTimersByTimeAsync(5_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(6)

    // Locked state must block resume refresh when returning to visible
    setLocked(true)
    visibility.set('hidden')
    await vi.advanceTimersByTimeAsync(15_000)
    visibility.set('visible')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(6)

    // Unmount detaches visibility listener and timers
    setLocked(false)
    await flushPromises()
    const beforeUnmount = request.mock.calls.length
    wrapper.unmount()
    wrapper = null
    visibility.set('hidden')
    visibility.set('visible')
    await vi.advanceTimersByTimeAsync(15_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(beforeUnmount)
  } finally {
    visibility.restore()
  }
})

it('pauses AutoReplySettings polling while hidden and refreshes immediately upon becoming visible', async () => {
  const visibility = mockDocumentVisibility('visible')
  try {
    wrapper = mount(AutoReplySettings, {
      props: { account: 'fixture-account', api: { request } },
      global: { stubs: { AgentModelPicker: true } },
    })
    await flushPromises()
    const afterInitial = request.mock.calls.length

    visibility.set('hidden')
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(afterInitial)

    visibility.set('visible')
    await flushPromises()
    const afterResume = request.mock.calls.length
    expect(afterResume).toBeGreaterThan(afterInitial)
    expect(request.mock.calls.slice(afterInitial).some(([path]) => path.startsWith('/auto-reply/status?'))).toBe(true)

    wrapper.unmount()
    wrapper = null
    visibility.set('hidden')
    visibility.set('visible')
    await vi.advanceTimersByTimeAsync(15_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(afterResume)
  } finally {
    visibility.restore()
  }
})

it('blurs catchup pause error details and disables reset-baseline buttons in privacy mode', async () => {
  const original = request.getMockImplementation()
  request.mockImplementation(async path => path.startsWith('/auto-reply/status?')
    ? {
        account: 'fixture-account',
        state: 'off',
        sessions: [{
          session_id: session.session_id,
          status: 'paused',
          error: failure,
          catchup: { pending: true, start: 123, end: null, confirmed: ['s:1'] },
        }],
        error: null,
      }
    : original(path))
  wrapper = mount(AutoReplySettings, { props: { account: 'fixture-account', api: { request } }, global: { stubs: { AgentModelPicker: true } } })
  await flushPromises()
  const catchupCard = wrapper.find('.ar-history .ar-review')
  expect(masked(catchupCard.find('.ar-warning'))).toBe(true)
  expect(catchupCard.findAll('button').every(node => !masked(node) && node.element.disabled)).toBe(true)
  privacy.set(false)
  await flushPromises()
  expect(masked(catchupCard.find('.ar-warning'))).toBe(false)
  expect(catchupCard.find('[data-testid="catchup-reset-baseline"]').element.disabled).toBe(false)
})
