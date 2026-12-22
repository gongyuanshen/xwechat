import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { nextTick, reactive, ref } from 'vue'
import MessageInputWorkspace from '../components/chat/MessageInputWorkspace.vue'
import { useApi } from '../composables/useApi'
import { createAiNavigationConsumer } from '../utils/createAiNavigationConsumer'

vi.mock('../components/chat/AutoReplyControl.vue', () => ({ default: { template: '<span />' } }))
const account = 'wxid_owner', username = 'wxid_peer'
let wrapper
beforeEach(() => vi.stubGlobal('useState', () => ref({ selected: {}, drafts: {}, pinned: {} })))
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.unstubAllGlobals(); vi.restoreAllMocks() })

const jobFor = payload => ({
  ...payload, job_id: 'sched-0123456789abcdef', status: 'pending', needs_review: false,
  total_segments: payload.segments.length, run_count: 0, updated_at: 1800000000,
  last_sent_count: 0, segment_results: [], has_failed_run_receipts: false
})

function workspace(extra = {}) {
  const state = reactive({
    selectedAccount: account, selectedContact: { username, name: 'Peer' }, privacyMode: true, ...extra
  })
  const api = {
    listScheduledSends: vi.fn(async () => ({ jobs: [], total: 0 })),
    createScheduledSend: vi.fn(async payload => ({ job: jobFor(payload) })),
    sendChatMessage: vi.fn()
  }
  wrapper = mount(MessageInputWorkspace, { props: { state, api }, attachTo: document.body })
  return { state, api }
}

async function open(text) {
  await wrapper.get('.chat-input-textarea').setValue(text)
  await wrapper.get('[data-testid="chat-input-btn-schedule"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('dialog').element.open).toBe(true)
}

it('creates an ordered weekly schedule without invoking immediate chat send or clearing attachments', async () => {
  const { api } = workspace()
  wrapper.vm.selectedAttachments = [{ account, username, id: 'file', name: 'file', kind: 'file', size: 5 }]
  await open('Synthetic initial')
  await wrapper.get('[data-testid="multi-send-add-btn"]').trigger('click')
  await wrapper.findAll('[data-testid="multi-send-textarea"]')[1].setValue('Moved before')
  await wrapper.findAll('[data-testid="multi-send-move-up"]')[1].trigger('click')
  await wrapper.get('[data-testid="schedule-recurrence-select"]').setValue('weekly')
  await wrapper.get('[data-testid="schedule-submit-btn"]').trigger('click')
  await flushPromises()
  expect(api.createScheduledSend.mock.calls).toHaveLength(1)
  const [payload] = api.createScheduledSend.mock.calls[0]
  expect(payload).toMatchObject({ account, username, schedule_type: 'weekly', weekdays: [expect.any(Number)] })
  expect(payload.segments.map(item => item.content)).toEqual(['Moved before', 'Synthetic initial'])
  expect(api.sendChatMessage).not.toHaveBeenCalled()
  expect(wrapper.vm.draftText).toBe('')
  expect(wrapper.vm.selectedAttachments[0].id).toBe('file')
  expect(wrapper.get('[data-testid="schedule-jobs-panel"]').exists()).toBe(true)
})

it('strips mention avatars and never consumes a seed whose metadata was changed', async () => {
  const { api } = workspace({ selectedContact: { username: 'room@chatroom', name: 'Group' } })
  wrapper.vm.pendingMentions = [{ member_id: 'member', display_name: 'Alice', avatar: 'private-marker' }]
  await open('@Alice\u2005Hello')
  expect(wrapper.get('[data-testid="multi-send-textarea"]').classes()).toContain('privacy-blur')
  wrapper.vm.pendingMentions = []
  await nextTick()
  await wrapper.get('[data-testid="schedule-submit-btn"]').trigger('click')
  await flushPromises()
  const [body] = api.createScheduledSend.mock.calls[0]
  expect(body.segments[0].mentions).toEqual([{ member_id: 'member', display_name: 'Alice' }])
  expect(wrapper.vm.draftText).toBe('@Alice\u2005Hello')
})

it('will not schedule a message still awaiting review and closes immediately when the contact changes', async () => {
  const { api, state } = workspace({ activeSessionNeedsReviewOperations: [{ content: 'uncertain', intentId: 'old' }] })
  await open('uncertain')
  await wrapper.get('[data-testid="schedule-submit-btn"]').trigger('click')
  expect(wrapper.get('[data-testid="schedule-form-error"]').text()).toContain('尚未核实')
  expect(api.createScheduledSend).not.toHaveBeenCalled()
  state.selectedContact = { username: 'other' }
  await nextTick()
  expect(wrapper.find('dialog').exists()).toBe(false)
})

it('invalidates a pending create at lock, preserving the draft on unlock without replay', async () => {
  let lock, finish
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged: fn => { lock = fn; return () => {} }, onBackendChanging: () => () => {}
  })
  const { api } = workspace()
  api.createScheduledSend.mockImplementation(body => new Promise(resolve => { finish = () => resolve({ job: jobFor(body) }) }))
  await open('Pending submission')
  await wrapper.get('[data-testid="schedule-submit-btn"]').trigger('click')
  lock(true)
  await nextTick()
  finish()
  await flushPromises()
  expect(wrapper.find('dialog').exists()).toBe(false)
  expect(wrapper.vm.draftText).toBe('Pending submission')
  expect(api.createScheduledSend).toHaveBeenCalledTimes(1)
})

it('opens the queue, not AI or a send, on a matching scheduled notification', async () => {
  const { state, api } = workspace()
  const target = { account, username, scheduled_job_id: 'sched-0123456789abcdef' }
  const navigation = ref(target)
  const openTask = vi.fn()
  const consume = createAiNavigationConsumer({
    navigation, account: ref(account), isActive: () => true, ensureLoaded: vi.fn(), waitForAccount: vi.fn(),
    openScheduled: value => { state.pendingScheduleCommand = value }, openTask, diagnostic: vi.fn(), showError: vi.fn()
  })
  await consume()
  await flushPromises()
  expect(navigation.value).toBeNull()
  expect(wrapper.get('[data-testid="schedule-jobs-panel"]').exists()).toBe(true)
  expect(api.listScheduledSends.mock.lastCall[0]).toMatchObject({ account, username, focusJobId: target.scheduled_job_id })
  expect(wrapper.text()).toContain('已找不到这条通知对应的任务')
  expect(openTask).not.toHaveBeenCalled()
  expect(api.createScheduledSend).not.toHaveBeenCalled()
  expect(api.sendChatMessage).not.toHaveBeenCalled()
})

it('uses local chat routes with no implicit retries, and only reads carry an abort signal', async () => {
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn(async () => ({}))
  vi.stubGlobal('$fetch', fetch)
  const api = useApi()
  const { signal } = new AbortController()
  const body = { account, username, status: 'paused', run_count: 0, updated_at: 123 }
  const focusJobId = 'sched-0123456789abcdef'
  await api.listScheduledSends({ account, username, signal, limit: 100, offset: 100, focusJobId })
  await api.previewScheduledSend(body, signal)
  await api.createScheduledSend(body)
  for (const method of ['pauseScheduledSend', 'resumeScheduledSend', 'runScheduledSendNow',
    'reviewScheduledSend', 'cancelScheduledSend', 'deleteScheduledSend']) await api[method]('jid', body)
  const base = '/chat/scheduled-sends'
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([base, base + '/preview', base, ...['/pause', '/resume', '/run-now', '/review',
    '/cancel', ''].map(path => base + '/jid' + path)])
  expect(fetch.mock.calls[0][1]).toMatchObject({
    signal, retry: 0, query: { account, username, limit: 100, offset: 100, focus_job_id: focusJobId }
  })
  expect(fetch.mock.calls[1][1]).toMatchObject({ signal, retry: 0, body, redirect: 'error' })
  for (const [, options] of fetch.mock.calls.slice(2)) {
    expect(options).toMatchObject({ body, retry: 0, redirect: 'error' })
    expect(options.signal).toBeUndefined()
  }
  expect(fetch.mock.lastCall[1].method).toBe('DELETE')
})

it('does not transmit a draft or account metadata to a remote API override', async () => {
  vi.stubGlobal('useApiBase', () => 'https://other.invalid/api')
  const fetch = vi.fn()
  vi.stubGlobal('$fetch', fetch)
  const api = useApi()
  await expect(api.createScheduledSend({ account, username, segments: [{ content: 'secret' }] })).rejects.toThrow('本机')
  await expect(api.listScheduledSends({ account, username })).rejects.toThrow('本机')
  await expect(api.previewScheduledSend({ account, username })).rejects.toThrow('本机')
  expect(fetch).not.toHaveBeenCalled()
})
