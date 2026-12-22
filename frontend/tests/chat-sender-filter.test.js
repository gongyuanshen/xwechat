import { mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createEmptySearchContext, useChatSearch } from '~/composables/chat/useChatSearch'

vi.mock('~/composables/useAiApi', () => ({
  useAiApi: () => ({ request: vi.fn() }),
}))

let wrapper

const setupSearch = ({ externalSenderFilter = undefined } = {}) => {
  vi.stubGlobal('useSettingsDialog', () => ({ openDialog: vi.fn() }))
  vi.spyOn(console, 'info').mockImplementation(() => {})
  const selectedAccount = ref('acc-a')
  const selectedContact = ref({ username: '10001@chatroom', name: '项目群', isGroup: true })
  const searchContext = ref(createEmptySearchContext())
  const highlightMessageId = ref('')
  let state
  wrapper = mount(defineComponent({
    setup() {
      state = useChatSearch({
        api: {
          searchChatMessages: vi.fn(),
          listChatSearchSenders: vi.fn(),
        },
        selectedAccount,
        selectedContact,
        contacts: ref([selectedContact.value]),
        searchContext,
        senderFilter: externalSenderFilter,
        highlightMessageId,
        messagesMeta: ref({}),
        allMessages: ref({}),
        selectContact: vi.fn(),
      })
      return () => null
    },
  }))
  return { state, selectedAccount, selectedContact }
}

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('useChatSearch 会话内按发送者筛选状态', () => {
  it('支持设置、切换与清除发送者筛选，并与外部共享 ref 同步', () => {
    const shared = ref(null)
    const { state } = setupSearch({ externalSenderFilter: shared })

    expect(state.senderFilterActive.value).toBe(false)
    expect(state.senderFilterUsername.value).toBe('')
    expect(state.senderFilterDisplayName.value).toBe('')

    const applied = state.setSenderFilter({
      username: '  wxid_alice  ',
      displayName: '  Alice  ',
      avatar: ' /avatar/alice.png ',
    })
    expect(applied).toEqual({
      username: 'wxid_alice',
      displayName: 'Alice',
      avatar: '/avatar/alice.png',
    })
    expect(shared.value).toEqual(applied)
    expect(state.senderFilterActive.value).toBe(true)
    expect(state.senderFilterUsername.value).toBe('wxid_alice')
    expect(state.senderFilterDisplayName.value).toBe('Alice')
    expect(state.senderFilterAvatar.value).toBe('/avatar/alice.png')

    // 再次 toggle 同一发送者会清除筛选
    expect(state.toggleSenderFilter({ username: 'wxid_alice', displayName: 'Alice' })).toBeNull()
    expect(shared.value).toBeNull()
    expect(state.senderFilterActive.value).toBe(false)

    // toggle 另一发送者会启用筛选
    expect(state.toggleSenderFilter({ memberId: 'wxid_bob', displayName: '' })).toEqual({
      username: 'wxid_bob',
      displayName: 'wxid_bob',
      avatar: '',
    })
    expect(state.senderFilterUsername.value).toBe('wxid_bob')
    expect(state.senderFilterDisplayName.value).toBe('wxid_bob')

    state.clearSenderFilter()
    expect(shared.value).toBeNull()
    expect(state.senderFilterActive.value).toBe(false)
  })

  it('在切换会话、切换账号或调用 resetSearchState 时立即清除发送者筛选', () => {
    const { state, selectedAccount, selectedContact } = setupSearch()

    state.setSenderFilter({ username: 'wxid_alice', displayName: 'Alice' })
    expect(state.senderFilterActive.value).toBe(true)

    selectedContact.value = { username: '10002@chatroom', name: '二群', isGroup: true }
    expect(state.senderFilter.value).toBeNull()
    expect(state.senderFilterActive.value).toBe(false)

    state.setSenderFilter({ username: 'wxid_bob', displayName: 'Bob' })
    selectedAccount.value = 'acc-b'
    expect(state.senderFilter.value).toBeNull()

    state.setSenderFilter({ username: 'wxid_carol', displayName: 'Carol' })
    state.resetSearchState()
    expect(state.senderFilter.value).toBeNull()
  })

  it('忽略空字符串或无效载荷并清空筛选', () => {
    const { state } = setupSearch()
    state.setSenderFilter('wxid_alice')
    expect(state.senderFilterUsername.value).toBe('wxid_alice')

    expect(state.setSenderFilter({ username: '   ' })).toBeNull()
    expect(state.senderFilter.value).toBeNull()

    expect(state.setSenderFilter(null)).toBeNull()
    expect(state.senderFilter.value).toBeNull()
  })
})
