import { createApp, computed, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { useChatAccountsStore } from '../../stores/chatAccounts'
import Preview from './AutoReplyPreview.vue'
import { useApplicationAccountsStore } from '../../stores/applicationAccounts'
import '../../assets/css/tailwind.css'
import '../../assets/css/chat.css'
import '../../assets/css/ai.css'

const account = '演示数据账号'
const states = new Map()
const focusTarget = ref('auto-reply')
Object.assign(globalThis, { ref, computed, process: { client: false }, useApiBase: () => '/unused',
  useState: (key, init) => { if (!states.has(key)) states.set(key, ref(init())); return states.get(key) },
  useSettingsDialog: () => ({ focusTarget, openDialog: target => { focusTarget.value = target } }),
})
const configuration = { account, version: 3, profile_id: 'fixture-local', profile_revision: 1, model_id: 'fixture-text', system_prompt: '用一两句话回复，保持自然。没有把握的信息请明确说明。',
  sessions: [{ session_id: 'friend', target_name: '林悦', enabled: true, group_trigger: 'mentions' }, { session_id: 'group@chatroom', target_name: '产品测试群', enabled: true, group_trigger: 'mentions' }] }
if (new URLSearchParams(location.search).has('unselected')) {
  configuration.profile_id = ''; configuration.model_id = ''
}
const status = { account, state: 'off', run_id: '', error: null, sessions: [{ session_id: 'friend', status: 'off', error: null }, { session_id: 'group@chatroom', status: 'needs_review', error: { code: 'WECHAT_SEND_UNCONFIRMED', detail: '客户端确认超时，请核对实际消息。' } }] }
const items = [{ id: 'fixture-attempt', account, session_id: 'group@chatroom', target_name: '产品测试群', draft: '收到，明天会前我会把材料准备好。', status: 'needs_review', model: { profile_id: 'fixture-local', model_id: 'fixture-text' }, messages: [{ content: '明天会前请准备材料。' }], created_at: 1791511200, submission_count: 1, evidence: null, error: { code: 'WECHAT_SEND_UNCONFIRMED', detail: '已进入提交阶段，但未取得明确客户端证据。' } }]
items[0].segments = [{ confirmation: 'server_accepted', server_message_id: 'fixture-private-segment-server-id' },
  { confirmation: 'local_outgoing_observed', local_id: 500 }]
if (new URLSearchParams(location.search).has('running')) {
  status.state = 'running'
  status.sessions = configuration.sessions.map(session => ({ session_id: session.session_id, status: 'running', error: null }))
  items.length = 0
}
if (new URLSearchParams(location.search).has('history')) {
  for (let index = 1; index <= 5; index++) items.push({ id: `fixture-completed-${index}`, account, session_id: 'friend', target_name: `演示联系人 ${index}`, draft: `这是第 ${index} 条虚构回复记录。`, status: 'completed', messages: [], created_at: 1791511200 - index, submission_count: 1, submission_phase: 'client_displayed', evidence: { status: 'client_displayed' } })
}
const requests = []
let failHistoryOnce = false, loseReviewReceipt = false
const conversations = [{ username: 'friend', name: '林悦' }, { username: 'group@chatroom', name: '产品测试群' }, { username: 'other', name: '周宁' }, { username: 'new@chatroom', name: '项目协作群' }]
const assistance = new URLSearchParams(location.search).has('assist')
if (assistance) {
  const example = { account, session_id: 'friend', target_name: '林悦', assisted: true, messages: [{ text: '合同可以签吗？' }],
    created_at: 1791511200, draft: '我明天就签。', status: 'awaiting_approval', submission_count: 0,
    draft_digest: 'd'.repeat(64), draft_review: { issues: ['commitment', 'fact'] } }
  items.unshift({ ...example, id: 'fixture-approval' }, { ...example, id: 'fixture-feedback', submission_count: 1,
    status: 'completed', messages: [{ text: '周六喝什么茶？' }], draft: '乌龙就好，不加糖。', feedback: ['太正式'],
    draft_review: { issues: [] }, evidence: { status: 'server_accepted' } })
  globalThis.$fetch = async path => {
    if (!path.startsWith('/chat/sessions/friend/detail-extra?')) throw new Error('Unexpected fixture path: ' + path)
    return { status: 'success', account, username: 'friend', selfUsername: 'self', isGroup: false,
      commonGroups: [{ username: 'group@chatroom', displayName: '产品测试群' }] }
  }
}
if (new URLSearchParams(location.search).has('many')) {
  for (let i = 1; i <= 45; i++) conversations.push({ username: `fixture${i}@chatroom`, name: `演示群聊 ${i}` })
  for (let i = 1; i <= 8; i++) conversations.push({ username: `fixture-peer${i}`, name: `演示联系人 ${i}` })
}
globalThis.useApi = () => ({
  getChatSendStatus: async () => ({
    running: false, locked: false, window_found: false,
    native: { ready: false, account_matched: null, quarantined: false, detail: '隔离环境未连接微信',
      can_quote: false, can_mention_members: false, can_send_group: false, can_accept_friend: false },
  }),
  probeNativeSend: () => { throw new Error('隔离验收禁止连接微信') },
})
const routing = {
  version: 1, bindings: {}, effective: {}, features: {
    agent: { label: 'Agent 对话', disclosure: '合成对话' },
    auto_reply: { label: '自动回复', disclosure: '合成来信', review: true },
  }, errors: { agent: '请选择模型', auto_reply: '请选择模型' },
}
globalThis.useAiApi = () => ({ request: async (path, options = {}) => {
  requests.push({ path, method: options.method || 'GET', retry: options.retry })
  // Only fixtures can mutate here; all real transports are replaced at the boundary.
  if (path === '/chatgpt') return { accounts: [] }
  if (path === '/waiting') return []
  if (path === '/permissions') return { ...options.query, grants: [], targets: ['fixture-local', 'fixture-review'].map(profile_id => ({ id: profile_id, name: profile_id, profile_id, revision: 1, recipient: profile_id, granted: true })) }
  if (assistance && path === '/settings') return { profiles: [
    { id: 'fixture-local', name: '本机草稿', model: 'fixture-text', revision: 1 },
    { id: 'fixture-review', name: '本机审查', model: 'fixture-small', revision: 1 }
  ], presets: [], routing }
  if (path === '/settings') return { profiles: [{ id: 'fixture-local', name: '本地模型服务', provider: 'ollama', revision: 1, model: 'fixture-text', model_metadata: { name: '示例文字模型', reasoning_controls: { efforts: [], toggle: false } } }], presets: [], routing }
  if (path === '/usage') return { calls: 0 }
  if (path.startsWith('/usage/records')) return []
  if (path.includes('/model-capabilities')) return { metadata: { reasoning_controls: { efforts: [], toggle: false } } }
  if (path.startsWith('/conversations?')) return structuredClone(conversations)
  if (path === '/auto-reply/config/preview') return { proof: 'reviewed', impacts: [] }
  if (path.startsWith('/auto-reply/config?')) return structuredClone(configuration)
  if (path.startsWith('/auto-reply/status?')) return structuredClone(status)
  if (path.startsWith('/auto-reply/history?') && options.method === 'DELETE' && new URLSearchParams(location.search).has('history')) {
    const query = new URL(path, 'http://fixture').searchParams
    if (query.get('account') !== account || [...query.keys()].length !== 1 || options.retry !== 0) throw new Error('Fixture bulk deletion requires only the current account and no retry')
    let deleted_count = 0
    for (let index = items.length - 1; index >= 0; index--) {
      if (items[index].account === account && ['completed', 'cancelled', 'failed', 'interrupted'].includes(items[index].status)) {
        items.splice(index, 1); deleted_count++
      }
    }
    return { account, deleted_count }
  }
  if (path.startsWith('/auto-reply/history?') && (!options.method || options.method === 'GET')) {
    if (failHistoryOnce) { failHistoryOnce = false; throw new Error('合成历史读取故障') }
    const query = new URL(path, 'http://fixture').searchParams, page = Number(query.get('page')), size = Number(query.get('page_size'))
    const filtered = items.filter(item => item.account === query.get('account') && (!query.get('session_id') || item.session_id === query.get('session_id')) && (!query.get('status') || item.status === query.get('status')))
    return { items: structuredClone(filtered.slice((page - 1) * size, page * size)), total: filtered.length, page, page_size: size }
  }
  if (path.startsWith('/auto-reply/history/') && options.method === 'DELETE' && new URLSearchParams(location.search).has('history')) {
    const url = new URL(path, 'http://fixture'), id = decodeURIComponent(url.pathname.slice('/auto-reply/history/'.length))
    const index = items.findIndex(item => item.id === id && item.account === url.searchParams.get('account') && item.status === 'completed')
    if (index < 0) throw new Error('Fixture record cannot be deleted')
    items.splice(index, 1)
    return { id, account, deleted: true }
  }
  if (path === '/auto-reply/review' && loseReviewReceipt) {
    const item = items.find(row => row.id === 'fixture-attempt' && row.status === 'needs_review')
    if (!item || options.method !== 'POST' || options.retry !== 0 || options.body?.account !== account ||
        options.body?.attempt_id !== item.id || options.body?.conclusion !== 'sent') throw new Error('Unexpected synthetic review request')
    loseReviewReceipt = false
    item.status = 'completed'; item.review = { conclusion: 'sent' }
    status.sessions.find(session => session.session_id === item.session_id).status = 'paused'
    throw new Error('合成核对已保存但响应丢失')
  }
  if (path === '/auto-reply/windows') return { windows: [{ pid: 1234, process_created_at: 100, hwnd: 5678 }] }
  throw new Error(`Fixture does not authorize ${options.method || 'GET'} ${path}`)
} })
window.autoReplyAcceptance = { requests, synthetic_only: true, model_calls: 0, wechat_sends: 0,
  failNextHistory: () => { failHistoryOnce = true }, loseNextReviewReceipt: () => { loseReviewReceipt = true } }
const pinia = createPinia(); setActivePinia(pinia)
const accounts = useChatAccountsStore(); accounts.accounts = [account]; accounts.accountInfos = [{ account, displayName: '演示数据账号' }]; accounts.selectedAccount = account
useApplicationAccountsStore().$patch({ loaded: true, accounts: [account], chatAccounts: [account], selectedAccount: account })
createApp(Preview).use(pinia).mount('#app')
