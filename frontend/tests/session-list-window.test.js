import { mount } from '@vue/test-utils'
import { computed, nextTick, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SessionListPanel from '~/components/chat/SessionListPanel.vue'

vi.mock('~/composables/useApi', () => ({ useApi: () => ({}) }))

const contacts = count => Array.from({ length: count }, (_, index) => ({
  id: `id-${index}`,
  username: `user-${index}`,
  name: `会话 ${index}`,
  lastMessage: '最近消息',
  lastMessageTime: '',
  unreadCount: index === 0 || index === 2 ? 2 : 0,
  isGroup: index === 1,
  isEnterpriseGroup: index === 3,
  isTop: index === 1
}))

let view
afterEach(() => view?.unmount())

function setup(count, screenRows = 4) {
  const state = {
    searchQuery: ref(''),
    selectedAccount: ref('a'),
    selectedContact: ref(null),
    contacts: ref(contacts(count)),
    isLoadingContacts: ref(false),
    contactsError: ref(''),
    showSearchAccountSwitcher: ref(false),
    availableAccounts: ref([]),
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
    parseTextWithEmoji: vi.fn(text => [{ type: 'text', content: text }])
  }
  state.filteredContacts = computed(() => state.contacts.value.filter(contact => contact.name.includes(state.searchQuery.value)))
  view = mount(SessionListPanel, { props: { state }, attachTo: document.body,
    global: { stubs: { SnapshotRefreshControl: true, ErrorNotice: true } } })
  const viewport = view.get('.session-list-scroll')
  Object.defineProperty(viewport.element, 'clientHeight', { configurable: true, get: () => screenRows * 68 })
  return { state, viewport }
}

const rows = () => view.findAll('.session-list-item')
const names = () => rows().map(row => row.attributes('aria-label'))
const chip = label => view.findAll('button.session-filter').find(button => button.text() === label)

describe('windowed chat session list', () => {
  it('filters sessions as you type and does not submit an IME confirmation', async () => {
    setup(12)
    const input = view.get('input[aria-label="统一搜索"]')
    await input.setValue('会话 8')
    expect(names()).toEqual(['会话 8'])
    input.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true }))
    expect(view.emitted('lookup')).toBeUndefined()
    await input.trigger('keydown', { key: 'Enter' })
    expect(view.emitted('lookup')).toHaveLength(1)
    await view.get('.lookup-submit').trigger('click')
    expect(view.emitted('lookup')).toHaveLength(2)
  })
  it('reserves the whole list while mounting only visible rows and overscan', async () => {
    const { viewport, state } = setup(400)
    await viewport.trigger('scroll')
    expect(view.get('[role="list"]').element.style.height).toBe('27216px')
    expect(rows()).toHaveLength(8)
    expect(names()[0]).toBe('会话 0')
    expect(state.parseTextWithEmoji.mock.calls.length).toBeLessThan(20)
    expect(view.get('[role="listitem"]').attributes('aria-setsize')).toBe('400')

    viewport.element.scrollTop = 396 * 68
    await viewport.trigger('scroll')
    expect(rows().length).toBeLessThanOrEqual(12)
    expect(names()).not.toContain('会话 0')
    expect(names().at(-1)).toBe('会话 399')
    expect(view.findAll('[role="listitem"]').at(-1).attributes('aria-posinset')).toBe('400')
    await rows().at(-1).trigger('click')
    expect(state.selectContact).toHaveBeenCalledWith(state.contacts.value[399])
  })

  it('composes the existing search with each filter and never changes the active chat', async () => {
    const { viewport, state } = setup(12, 12)
    state.selectedContact.value = state.contacts.value[0]
    await viewport.trigger('scroll')
    expect(chip('全部').attributes('aria-pressed')).toBe('true')
    await chip('群聊').trigger('click')
    expect(names()).toEqual(['会话 1', '会话 3'])
    await chip('未读').trigger('click')
    expect(names()).toEqual(['会话 0', '会话 2'])
    expect(rows()[0].attributes('aria-current')).toBe('true')
    await chip('私聊').trigger('click')
    expect(names()).not.toContain('会话 1')
    expect(names()).not.toContain('会话 3')
    await chip('置顶').trigger('click')
    expect(names()).toEqual(['会话 1'])
    expect(rows()[0].classes()).toContain('session-list-item--top')

    viewport.element.scrollTop = 600
    await view.get('input[aria-label="统一搜索"]').setValue('会话 8')
    expect(viewport.element.scrollTop).toBe(0)
    expect(view.get('[role="status"]').text()).toBe('没有符合筛选条件的会话')
    expect(state.selectedContact.value.id).toBe('id-0')
    expect(state.selectContact).not.toHaveBeenCalled()

    state.searchQuery.value = ''
    state.selectedAccount.value = 'b'
    await nextTick()
    expect(chip('全部').attributes('aria-pressed')).toBe('true')
    expect(names()[0]).toBe('会话 0')
  })

  it('supports keyboard jumps across windows and preserves a row that still has focus', async () => {
    const { viewport, state } = setup(400)
    await viewport.trigger('scroll')
    rows()[0].element.focus()
    viewport.element.scrollTop = 396 * 68
    await viewport.trigger('scroll')
    expect(document.activeElement.getAttribute('aria-label')).toBe('会话 0')
    expect(rows().length).toBeLessThanOrEqual(13)

    await rows()[0].trigger('keydown', { key: 'End' })
    await nextTick()
    expect(document.activeElement.getAttribute('aria-label')).toBe('会话 399')
    expect(rows().filter(row => row.attributes('tabindex') === '0')).toHaveLength(1)
    expect(state.selectContact).not.toHaveBeenCalled()
    await rows().at(-1).trigger('keydown', { key: 'Enter' })
    expect(state.selectContact).toHaveBeenCalledWith(state.contacts.value[399])
    await rows().at(-1).trigger('keydown', { key: 'Home' })
    await nextTick()
    expect(document.activeElement.getAttribute('aria-label')).toBe('会话 0')
  })

  it('keeps the original context actions scoped to the rendered contact', async () => {
    const { viewport, state } = setup(400)
    viewport.element.scrollTop = 190 * 68
    await viewport.trigger('scroll')
    const visible = rows().find(row => row.attributes('aria-label') === '会话 191')
    await visible.trigger('contextmenu', { clientX: 80, clientY: 80 })
    const menu = () => document.querySelector('[data-testid="session-context-menu"]')
    menu().querySelector('[data-testid="session-context-detail"]').click()
    expect(state.openSessionDetailForContact).toHaveBeenCalledWith(state.contacts.value[191])
    await nextTick()
    expect(menu()).toBeNull()

    visible.element.focus()
    await visible.trigger('keydown', { key: 'F10', shiftKey: true })
    await nextTick()
    expect(document.activeElement).toBe(menu().querySelector('[data-testid="session-context-popout"]'))
    document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await nextTick()
    expect(menu()).toBeNull()
    expect(document.activeElement.getAttribute('aria-label')).toBe('会话 191')
  })
})
