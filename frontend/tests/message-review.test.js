import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import MessageReview from '~/components/chat/MessageReview.vue'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'
import { useSearchVisit } from '~/composables/useSearchVisit'

const requests = []
let wrapper, state
vi.mock('~/composables/useApi', () => ({ useApi: () => ({
  reviewChatMessages: input => new Promise((resolve, reject) => requests.push({ input, resolve, reject }))
}) }))
vi.mock('~/stores/chatAccounts', () => ({ useChatAccountsStore: () => ({ selectedAccount: 'A' }) }))
vi.mock('~/composables/usePrivacyText', () => ({ usePrivacyText: () => ({
  starName: value => value, shouldBlurContact: () => false, privacyMode: ref(false)
}) }))

function deliver(index, name, extra = {}) {
  const { input: { account, view, days }, resolve } = requests[index]
  resolve({ account, view, days, status: 'success', snapshotGeneration: 'snap1', version: 'v1', coverage: { examined: 2, unknown: 1 },
    items: [{ anchor: name, id: name, username: 'room', conversation_name: name, timestamp: 100, sender_name: 'Alex', snippet: 'hello' }],
    nextCursor: 'v1:1', ...extra })
  return flushPromises()
}

function render() {
  wrapper = mount(MessageReview, { props: { account: 'A', revision: 0 }, global: { stubs: {
    MatterSaveDialog: { props: ['source', 'account'], template: '<div role="dialog">{{ account }}:{{ source.anchor }}</div>' }
  } } })
}
beforeEach(() => {
  requests.length = 0
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  state = useSearchVisit()
  render()
})
afterEach(() => { wrapper.unmount(); vi.unstubAllGlobals() })

it('cancels A to B to A and lock, and rejects late errors as well as late rows', async () => {
  await wrapper.setProps({ account: 'B' })
  await wrapper.setProps({ account: 'A' })
  expect(requests.map(r => r.input.signal.aborted)).toEqual([true, true, false])
  await deliver(2, 'current')
  await deliver(0, 'stale')
  requests[1].reject(new Error('stale error'))
  await flushPromises()
  expect(wrapper.text()).toContain('current')
  expect(wrapper.text()).not.toContain('stale')
  await wrapper.get('.more').trigger('click')
  state.suspended.value = true
  await deliver(3, 'secret')
  expect(requests[3].input.signal.aborted).toBe(true)
  expect(wrapper.find('article').exists()).toBe(false)
  expect(wrapper.get('[role=status]').text()).toContain('资料已锁定')
  expect(wrapper.get('header button').element.disabled).toBe(true)
  state.suspended.value = false
  await nextTick()
  expect(requests).toHaveLength(5)
  await deliver(4, 'unlocked')
  expect(wrapper.text()).toContain('unlocked')
  expect(wrapper.text()).not.toContain('资料已锁定')
})

it('keeps filters and scroll identity for a trip to the exact anchor and only opens the matter on demand', async () => {
  await wrapper.findAll('.review-filters button')[1].trigger('click')
  await wrapper.findAll('.review-filters button')[3].trigger('click')
  expect(requests[2].input).toMatchObject({ view: 'mentions', days: 7 })
  await deliver(2, 'message_0:Msg_ab:9')
  expect(wrapper.text()).toContain('提及对象')
  expect(wrapper.find('[role=dialog]').exists()).toBe(false)
  await wrapper.get('.review-save').trigger('click')
  await wrapper.setProps({ generation: 'snap1' })
  expect(wrapper.get('[role=dialog]').text()).toBe('A:message_0:Msg_ab:9')
  await wrapper.get('[data-search-open]').trigger('click')
  expect(state.visit.value.target).toMatchObject({ account: 'A', username: 'room', anchor: 'message_0:Msg_ab:9', snapshotGeneration: 'snap1' })
  state.visit.value.returning = true
  wrapper.unmount()
  render()
  await flushPromises()
  expect(requests).toHaveLength(3)
  expect(wrapper.get('.returned').attributes('data-search-key')).toBe('message_0:Msg_ab:9')
  expect(wrapper.findAll('[aria-pressed=true]').map(b => b.text())).toEqual(['群里直接 @ 我', '近 7 天'])
  expect(state.visit.value).toBeNull()
})

it('shows failures and never mixes pages with a replacement index', async () => {
  await deliver(0, 'first')
  await wrapper.get('.more').trigger('click')
  expect(requests[1].input.cursor).toBe('v1:1')
  await deliver(1, 'second', { status: 'changed', message: '索引已更新' })
  expect(wrapper.get('[role=alert]').text()).toContain('索引已更新')
  expect(wrapper.findAll('article')).toHaveLength(0)
  await wrapper.get('header button').trigger('click')
  requests[2].reject(new Error('读取失败'))
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toBe('读取失败')
})

it('groups inbox slot and message-review button in a single right-aligned flex container on SessionListPanel', () => {
  const panel = mount(SessionListPanel, {
    props: {
      state: {
        selectedAccount: ref('A'),
        availableAccounts: ref(['A']),
        showSearchAccountSwitcher: ref(false),
        contacts: ref([]),
        filteredContacts: ref([]),
        selectedContact: ref(null),
        isLoadingContacts: ref(false),
        contactsError: ref(''),
        searchQuery: ref(''),
        privacyMode: ref(false),
        sessionListWidth: ref(300),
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
      },
    },
    slots: { inbox: '<button type="button" data-testid="mock-inbox">收件箱</button>' },
    global: { stubs: { ErrorNotice: true, SnapshotRefreshControl: true } },
  })
  try {
    const actions = panel.get('[data-testid="session-list-header-actions"]')
    expect(actions.classes()).toEqual(expect.arrayContaining(['ml-auto', 'flex', 'items-center', 'gap-1']))
    expect(actions.find('[data-testid="mock-inbox"]').exists()).toBe(true)
    expect(actions.text()).toContain('消息回顾')
  } finally {
    panel.unmount()
  }
})
