import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const read = file => readFileSync(new URL(file, import.meta.url), 'utf8')
const page = read('../pages/chat/%5B%5Busername%5D%5D.vue')
const search = read('../composables/chat/useChatSearch.js')
const ref = value => ({ value })

test('detail entry selects its intended chat, applies filters and forces conversation-only search', async () => {
  assert.match(page, /<SessionDetailDrawer\s+v-if="sessionDetailDrawerOpen"/)
  const calls = []
  const peer = { username: 'peer' }
  let contactChanged
  let finishNavigation
  const scope = {
    ref, watch(source, callback) { if (typeof source === 'function') contactChanged = callback },
    chatPageActive: ref(true), snapshotRefreshReady: ref(true),
    selectedAccount: ref('a'), selectedContact: ref({ username: 'initial' }), contacts: ref([peer]),
    isPopoutMode: ref(false), chatAccounts: {}, lookup: ref({ q: 'previous' }),
    searchState: {
      messageSearchOpen: ref(false),
      toggleMessageSearch() { calls.push('search') },
      closeMessageSearch() {}, closeTimeSidebar() {},
      messageSearchScope: ref('global'),
      senderFilterUsername: ref(''),
      clearSenderFilter() { this.senderFilterUsername.value = '' },
      jumpToConversationFirst() { calls.push('first') },
      locateByAnchorId({ targetUsername, anchorId, kind, label }) { calls.push([targetUsername, anchorId, kind, label]) },
    },
    insightsPanelOpen: ref(true), aiSidebarOpen: ref(true), groupMembersSidebarOpen: ref(true),
    closeVoiceSidebar() {}, messageState: { closeResourceSidebar() {} },
    showErrorAlert: assert.fail,
    messageTypeFilter: ref('all'),
    messageTypeFilterOptions: [{ value: 'all' }, { value: 'image' }],
    searchContext: ref({ active: false }),
    clearActiveSenderFilter() { scope.searchState.clearSenderFilter(); calls.push('clear-sender') },
    async exitSearchContext() { scope.searchContext.value = { active: false } },
    async selectContact(contact, options) {
      calls.push([contact.username, options.expectedAccount])
      scope.selectedContact.value = contact
      contactChanged(contact.username)
    },
  }
  const start = page.indexOf('const sessionDetailDrawerOpen =')
  const end = page.indexOf('const toggleGroupMembersSidebar =', start)
  vm.createContext(scope)
  vm.runInContext(page.slice(start, end), scope)
  vm.runInContext(page.slice(page.indexOf('const toggleChatMessageSearch ='), page.indexOf('const openChatMessageSearch =')), scope)
  await scope.openSessionDetailForContact(peer)
  assert.equal(scope.lookup.value, null)
  assert.deepEqual(calls, [['peer', 'a']])
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), true)
  assert.equal(scope.insightsPanelOpen.value, false)
  assert.equal(scope.groupMembersSidebarOpen.value, false)
  scope.filterSessionDetailKind('image')
  assert.equal(scope.messageTypeFilter.value, 'image')
  scope.filterSessionDetailKind('image')
  assert.equal(scope.messageTypeFilter.value, 'all')
  scope.messageTypeFilter.value = 'image'
  scope.searchState.senderFilterUsername.value = 'peer'
  await scope.openAllSessionDetailMessages()
  assert.equal(scope.messageTypeFilter.value, 'all')
  assert.equal(scope.searchState.senderFilterUsername.value, '')
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), false)
  await vm.runInContext('toggleChatMessageSearch()', scope)
  assert.equal(scope.searchState.messageSearchScope.value, 'conversation')
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), false)
  await scope.openSessionDetailForContact(peer)
  scope.jumpToSessionDetailFirst()
  assert.deepEqual(calls, [['peer', 'a'], 'search', 'first'])
  await scope.openSessionDetailForContact(peer)
  scope.jumpToSessionDetailShard('message_1:Msg_abc:7', 'message_1.db')
  assert.deepEqual(calls.at(-1), ['peer', 'message_1:Msg_abc:7', 'shard', 'message_1.db'])
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), false)
  scope.isPopoutMode.value = true
  scope.chatAccounts.sessionTarget = { account: 'a', username: 'peer' }
  await scope.openSessionDetailForContact({ username: 'other' })
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), false)

  scope.isPopoutMode.value = false
  scope.selectedContact.value = { username: 'initial' }
  const select = scope.selectContact
  scope.selectContact = async (...args) => {
    await select(...args)
    await new Promise(resolve => { finishNavigation = resolve })
  }
  const pendingOpen = scope.openSessionDetailForContact(peer)
  await Promise.resolve()
  scope.selectedContact.value = { username: 'other' }
  contactChanged('other')
  scope.selectedContact.value = peer
  contactChanged(peer.username)
  finishNavigation()
  await pendingOpen
  assert.equal(vm.runInContext('sessionDetailDrawerOpen.value', scope), false)

  await scope.openSessionDetailForContact(peer)
  scope.searchContext.value = { active: true }
  let finishExit
  scope.exitSearchContext = () => new Promise(resolve => { finishExit = resolve })
  const pendingAll = scope.openAllSessionDetailMessages()
  scope.selectedAccount.value = 'b'
  scope.messageTypeFilter.value = 'image'
  scope.searchState.senderFilterUsername.value = 'new-account-sender'
  finishExit()
  await pendingAll
  assert.equal(scope.messageTypeFilter.value, 'image')
  assert.equal(scope.searchState.senderFilterUsername.value, 'new-account-sender')
})

test('the first-message anchor from an old account cannot target an identically named new chat', async () => {
  const start = search.indexOf('let firstJumpController =')
  const end = search.indexOf('const onTimeSidebarDayClick =', start)
  let resolve
  let handler
  const calls = []
  const scope = {
    AbortController, watch: (_sources, handlerFn) => { handler = handlerFn },
    process: { client: true }, onUnmounted() {}, onDeactivated() {},
    anchorNavigationVersion: 0, DEFAULT_CHAT_SOURCE: 'auto',
    selectedAccount: ref('a'), selectedContact: ref({ username: 'peer' }), isJumpingToFirst: ref(false),
    showErrorAlert: assert.fail, appAlert: assert.fail, window: { alert: assert.fail },
    api: { getChatMessageAnchor: args => {
      calls.push(args)
      return new Promise(done => { resolve = done })
    } },
    _dateStrFromEpochSeconds: () => '',
    locateByAnchorId: () => { calls.push('locate') },
  }
  vm.createContext(scope)
  const pending = vm.runInContext(search.slice(start, end) + '\njumpToConversationFirst()', scope)
  scope.selectedAccount.value = 'b'
  handler()
  resolve({ status: 'success', anchorId: 'old' })
  await pending
  assert.equal(calls[0].account, 'a')
  assert.equal(calls[0].signal.aborted, true)
  assert.equal(calls.length, 1)
  assert.equal(scope.isJumpingToFirst.value, false)
})
