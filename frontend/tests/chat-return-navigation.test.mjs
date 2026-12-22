import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { createAiNavigationConsumer } from '../utils/createAiNavigationConsumer.js'

const root = process.env.CHAT_RETURN_SOURCE_ROOT || new URL('../', import.meta.url)
const read = path => readFileSync(new URL(path, typeof root === 'string' ? `file:///${root.replaceAll('\\', '/')}/` : root), 'utf8')
const chat = read('pages/chat/[[username]].vue')
const wrapped = read('pages/wrapped/index.vue')

test('同会话查找等首屏延迟加载和滚到底部结束，再定位原消息', async () => {
  const calls = [], paint = Promise.withResolvers(), ready = Promise.withResolvers()
  const context = {
    createAiNavigationConsumer, aiNavigation: { value: { account: 'a', kind: 'source', origin: 'search', username: 'first', anchor: '42' } },
    chatPageActive: { value: true }, chatAccounts: { ensureLoaded: async () => {} },
    aiDiagnosticApi: { diagnostic() {} }, selectedAccount: { value: 'a' }, selectedContact: { value: null },
    snapshotRefreshReady: { value: true }, accountBootstrapInProgress: false, accountChangeInProgress: false,
    isPopoutMode: { value: false }, lookup: { value: { q: '青杉' } }, searchContext: { value: null },
    nextMessageLoadToken: () => 1, messageLoadSequence: 1, selectionLoad: null, logChatBootstrap() {},
    firstSelectContactLogged: false, firstLoadMessagesLogged: false, savedScrollPositions: [], messages: { value: [] },
    waitForNextPaint: () => paint.promise, loadMessages: async () => calls.push('bottom'),
    nextTick: async () => ready.resolve(), messageState: { closeResourceSidebar() {} },
    aiSidebarOpen: {}, insightsPanelOpen: {}, closeSessionDetailDrawer() {}, closeVoiceSidebar() {},
    groupMembersSidebarOpen: { value: true },
    searchState: {
      closeMessageSearch: () => calls.push('close-search'),
      closeTimeSidebar: () => calls.push('close-calendar'),
      locateByAnchorId: async ({ anchorId }) => { calls.push(anchorId); return true }
    },
    showErrorAlert: assert.fail
  }
  const select = chat.slice(chat.indexOf('const runMessageLoad ='), chat.indexOf('const applyRouteSelection ='))
  const consume = chat.slice(chat.indexOf('const consumeAiNavigation ='), chat.indexOf('watch(aiNavigation,'))
  const actions = vm.runInNewContext(`${select}\n${consume}\n;({ selectContact, consumeAiNavigation })`, context)
  await actions.selectContact({ username: 'first' }, { syncRoute: false, reason: 'initial-route', deferLoadMessages: true })
  assert.equal(context.lookup.value.q, '青杉')
  const pending = actions.consumeAiNavigation()
  await ready.promise
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(calls, [])
  paint.resolve()
  await pending
  assert.deepEqual(calls, ['bottom', 'close-search', 'close-calendar', '42'])
  assert.equal(context.groupMembersSidebarOpen.value, false)
  assert.equal(context.aiNavigation.value, null)
  assert.equal(context.lookup.value, null)
})

test('查找等待账号初始化时切号，晚到目标不能切回原账号', async () => {
  const account = { value: 'a' }
  const navigation = { value: { kind: 'source', origin: 'search', account: 'a', username: 'u', anchor: 'id' } }
  const consume = createAiNavigationConsumer({
    account, navigation, isActive: () => true, ensureLoaded: async () => { account.value = 'b' },
    selectAccount: () => assert.fail('must not change account'), diagnostic: () => {},
  })
  await consume()
  assert.equal(account.value, 'b')
  assert.equal(navigation.value, null)
})

async function selectRoute({ requested = '', selected = 'group@chatroom', active = true, pinned = null } = {}) {
  const selections = [], paths = []
  const contacts = [{ username: 'first' }, { username: 'group@chatroom' }, { username: 'friend' }]
  const source = chat.slice(chat.indexOf('const applyRouteSelection ='), chat.indexOf('const searchState ='))
  const state = { value: contacts.find(contact => contact.username === selected) || null }
  const context = {
    chatPageActive: { value: active },
    routeUsername: { value: pinned || requested },
    isPopoutMode: { value: Boolean(pinned) },
    chatAccounts: { sessionTarget: pinned ? { account: 'a', username: pinned } : null },
    contacts: { value: contacts }, selectedContact: state,
    buildChatPath: username => `/chat/${encodeURIComponent(username)}`,
    navigateTo: async (path, options) => paths.push({ path, options }),
    buildTransientContact: ({ username }) => ({ username }),
    selectContact: async contact => { state.value = contact; selections.push(contact.username) },
  }
  await vm.runInNewContext(`${source}\napplyRouteSelection({ fallbackToFirstWhenMissing: true })`, context)
  return { selected: state.value?.username, selections, paths }
}

test('返回聊天根路径保留当前会话且不重新加载消息', async () => {
  const result = await selectRoute()
  assert.equal(result.selected, 'group@chatroom')
  assert.deepEqual(result.selections, [])
  assert.equal(result.paths[0].path, '/chat/group%40chatroom')
  assert.equal(result.paths[0].options.replace, true)
})

test('首次打开仍选择首个会话，显式会话链接优先', async () => {
  assert.equal((await selectRoute({ selected: '' })).selected, 'first')
  assert.equal((await selectRoute({ requested: 'friend' })).selected, 'friend')
})

test('独立窗口找不到预选会话时不可回落到首个联系人', async () => {
  const result = await selectRoute({ selected: '', pinned: 'not-in-list' })
  assert.equal(result.selected, 'not-in-list')
  assert.deepEqual(result.paths, [])
})

test('缓存的聊天页不处理其他页面的路由变化', async () => {
  const result = await selectRoute({ active: false, requested: 'friend' })
  assert.equal(result.selected, 'group@chatroom')
  assert.deepEqual(result.paths, [])
  assert.deepEqual(result.selections, [])
})

test('年度总结返回实际来源页，直接打开时回聊天', async () => {
  const start = wrapped.indexOf('async function goBack()')
  assert.ok(start >= 0, '年度总结必须保留返回入口')
  const source = wrapped.slice(start, wrapped.indexOf('const detailTitle =', start))
  for (const back of ['/chat/group%40chatroom', '/contacts', null]) {
    const calls = []
    const router = { options: { history: { state: { back } } }, back: () => calls.push('back'), push: async path => calls.push(path) }
    await vm.runInNewContext(`${source}\ngoBack()`, { router })
    assert.deepEqual(calls, [back ? 'back' : '/chat'])
  }
})

test('Nuxt稳定缓存聊天页与联系人页实例，年度总结保持正常卸载', () => {
  assert.match(read('app.vue'), /<NuxtPage\s+v-else\s+:keepalive="\{\s*include:\s*\['ChatPage',\s*'ContactsPage'\],\s*max:\s*2\s*\}"\s*\/>/)
  assert.match(chat, /defineOptions\(\{\s*name:\s*'ChatPage'\s*\}\)/)
  assert.match(read('pages/contacts.vue'), /defineOptions\(\{\s*name:\s*'ContactsPage'\s*\}\)/)
})

test('聊天视图离开时停用全局快捷键，回来恢复滚动且不重复注册监听', async () => {
  const source = chat.slice(chat.indexOf('const attachChatViewListeners ='), chat.indexOf('onMounted(async () =>'))
  const document = new EventTarget(), window = new EventTarget()
  const scroll = { scrollTop: 320 }, calls = []
  const context = {
    document, window, chatPageActive: { value: true }, chatInitialized: true, selectedContact: { value: null },
    savedScrollPositions: [], accountChangeQueued: false, voiceSidebarOpen: { value: false }, lookup: { value: { q: 'test' } },
    chatPageRef: { value: { querySelectorAll: selector => selector === '.overflow-y-auto' ? [scroll] : [{ pause: () => calls.push('pause') }] } },
    onActivated: fn => { context.activate = fn }, onDeactivated: fn => { context.deactivate = fn },
    onBeforeRouteLeave: fn => { context.leave = fn }, nextTick: async () => {},
    onGlobalClick: () => {}, onGlobalKeyDown: () => calls.push('key'),
    onFloatingWindowMouseMove: () => {}, onFloatingWindowMouseUp: () => {},
    onWindowFocus: () => {}, onVisibilityChange: () => {},
    applyRouteSelection: async () => {}, updateJumpToBottomState: () => {}, consumeAiNavigation: () => {},
    stopVoiceBatchPolling: () => {}, stopSessionListResize: () => {},
    closeQuickSwitcher: () => calls.push('switcher-closed'),
    closeSessionDetailDrawer: () => calls.push('detail-closed'),
    closeChatMinutes: () => calls.push('minutes-closed'),
    closeContextMenu: () => {}, clearContactProfileHoverHideTimer: () => {}, closeContactProfileCard: () => {},
    closeImagePreview: () => {}, closeVideoPreview: () => {}, closeGroupAnnouncement: () => {},
  }
  vm.runInNewContext(source, context)
  await context.activate()
  document.dispatchEvent(new Event('keydown'))
  assert.deepEqual(calls, ['key'])
  context.leave()
  context.deactivate()
  assert.equal(context.lookup.value, null)
  assert.equal(context.chatPageActive.value, false)
  document.dispatchEvent(new Event('keydown'))
  assert.deepEqual(calls, ['key', 'minutes-closed', 'pause', 'detail-closed', 'switcher-closed'])
  scroll.scrollTop = 0
  await context.activate()
  assert.equal(scroll.scrollTop, 320)
  await context.activate()
  document.dispatchEvent(new Event('keydown'))
  assert.deepEqual(calls, ['key', 'minutes-closed', 'pause', 'detail-closed', 'switcher-closed', 'key'])
})

test('异步AI导航加载账号期间离开聊天，不在其他页面切换账号', async () => {
  const start = chat.indexOf('const consumeAiNavigation =')
  const source = chat.slice(start, chat.indexOf('watch(aiNavigation,', start))
  let resolveAccounts
  const calls = []
  const context = {
    createAiNavigationConsumer,
    chatPageActive: { value: true }, aiNavigation: { value: { account: 'new-account', task_id: 'task' } },
    aiDiagnosticApi: { diagnostic: (...args) => calls.push(['diagnostic', ...args]) },
    chatAccounts: { ensureLoaded: () => new Promise(resolve => { resolveAccounts = resolve }), setSelectedAccount: value => calls.push(['account', value]) },
    selectedAccount: { value: 'original-account' }, nextTick: async () => {},
    accountBootstrapInProgress: false, accountChangeInProgress: false,
    snapshotRefreshReady: { value: true }, aiSidebarOpen: { value: false },
    aiFocusTaskId: { value: '' }, insightsPanelOpen: { value: false },
    locateAiSource: async () => { calls.push(['locate']); return true },
    showErrorAlert: message => calls.push(['error', message]),
  }
  const pending = vm.runInNewContext(`${source}\nconsumeAiNavigation()`, context)
  context.chatPageActive.value = false
  resolveAccounts()
  await pending
  assert.equal(calls.some(([type]) => type === 'account'), false)
  assert.equal(calls.some(([type]) => type === 'locate' || type === 'error'), false)
  assert.equal(context.aiNavigation.value.task_id, 'task')
})
