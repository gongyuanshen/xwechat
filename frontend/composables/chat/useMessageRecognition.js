import { computed, nextTick, onActivated, onDeactivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { approveModels } from '../../lib/ai-routing'

const active = value => ['queued', 'running'].includes(value?.status)
const keyOf = value => `${value.identity}:${value.time}:${value.fingerprint}`
const identityOf = message => message.serverIdStr && message.serverIdStr !== '0' ? `s:${message.serverIdStr}` : String(message.id).split(':').length === 3 ? `l:${message.id}:${message.createTime}` : String(message.id)
const isEligibleMessage = m => Boolean(m && !m.isSent && (m.renderType === 'text' || m.renderType === 'quote') && typeof m.content === 'string' && m.content.trim().length > 0 && !(m.renderType === 'quote' && m.content === '[引用消息]'))
const describeError = err => `${err.code ? `${err.code}：` : ''}${err.message}${err.diagnostic_id ? ` · 诊断 ${err.diagnostic_id}` : ''}`

export function useMessageRecognition({ account, contact, messages, modelChoice, api }) {
  const enabled = ref(false), ready = ref(false), loading = ref(false), saving = ref(false), error = ref('')
  const records = ref({}), batch = ref(null), mood = ref(null), pending = ref(0)
  const scopeId = ref('')
  const scope = computed(() => ({ account: account.value, username: contact.value?.username, selected_model: { ...modelChoice.value } }))
  const scopeKey = computed(() => JSON.stringify(scope.value))
  const isGroup = computed(() => Boolean(contact.value?.isGroup || contact.value?.username?.endsWith('@chatroom')))
  const validScope = computed(() => Boolean(account.value && contact.value?.username && modelChoice.value.profile_id))
  const labels = computed(() => enabled.value ? records.value : {})
  const header = computed(() => {
    if (!enabled.value) return null
    const group = isGroup.value
    const currentMood = mood.value?.kind === (group ? 'group' : 'person') ? mood.value : null
    return { title: group ? '群聊氛围（其他成员近20条）' : '对方最新情绪', label: currentMood?.label || '证据不足',
      detail: currentMood ? `已分析 ${currentMood.sample_count} 条 · 有效情绪 ${currentMood.known_count} 条` : '尚无已分析消息' }
  })
  let generation = 0, settingVersion = 0, disposed = false, suspended = false, syncing = false, syncAgain = false, syncForceAgain = false, submitting = false, refreshing = false, refreshAgain = false
  let closeEvents, queue = [], refs = [], known = new Set(), hashes = new Map(), retryNext = false
  const current = ticket => !disposed && ticket === generation
  const fail = (err, ticket) => { if (current(ticket)) error.value = describeError(err) }
  const adoptScope = id => {
    if (scopeId.value && scopeId.value !== id) {
      records.value = {}; batch.value = null; mood.value = null; queue = []; known.clear(); error.value = ''; ready.value = false
      syncAgain = true
    }
    scopeId.value = id
  }
  const mergeItems = items => {
    const next = { ...records.value }
    for (const item of items) {
      const reference = refs.find(r => r.identity === item.identity)
      if (reference && keyOf(reference) === keyOf(item)) next[item.identity] = item
    }
    records.value = next
    queue = queue.filter(r => !next[r.identity] || keyOf(next[r.identity]) !== keyOf(r))
    pending.value = queue.length
  }
  const adoptMood = value => { if (value && (!mood.value || value.revision >= mood.value.revision)) mood.value = value }
  const adoptBatch = (value, force = false) => {
    if (!value || value.scope_id !== scopeId.value) return
    mergeItems(value.items)
    adoptMood(value.mood)
    if (!force && batch.value && batch.value.id !== value.id) return
    if (batch.value?.id === value.id && !active(batch.value) && active(value)) return
    batch.value = batch.value?.id === value.id
      ? { ...value, progress: { ...value.progress, analyzed: Math.max(batch.value.progress.analyzed, value.progress.analyzed) } }
      : value
    if (value.status === 'waiting_confirmation') error.value = '旧任务等待确认，请在设置 → AI 服务中处理。'
    if (value.status === 'failed') error.value = describeError(value.error)
  }
  const refresh = async () => {
    if (suspended) return
    if (refreshing) { refreshAgain = true; return }
    const selectedBatch = batch.value, ticket = generation
    if (!selectedBatch || !enabled.value) return
    refreshing = true
    try {
      const value = await api.request(`/insights/live/batches/${encodeURIComponent(selectedBatch.id)}`, { query: { account: account.value }, retry: 0 })
      if (!current(ticket) || batch.value?.id !== selectedBatch.id) return
      adoptBatch(value)
    } catch (err) { fail(err, ticket) }
    finally {
      if (current(ticket)) {
        refreshing = false
        if (refreshAgain) { refreshAgain = false; void refresh() }
        else void dispatch()
      }
    }
  }
  const connect = () => {
    closeEvents?.(); closeEvents = undefined
    if (suspended || !enabled.value || !scopeId.value) return
    const ticket = generation
    closeEvents = api.events(account.value, event => {
      if (suspended || !current(ticket) || !enabled.value || event.kind !== 'insight_live' || event.body.scope_id !== scopeId.value) return
      const body = event.body
      if (body.label) mergeItems([body.label])
      if (body.mood) adoptMood(body.mood)
      if (body.batch_id === batch.value?.id) {
        // 逐条先呈现；终态由 GET 取齐已持久化结果，再派下一批。
        if (body.progress) batch.value = { ...batch.value, progress: { ...body.progress, analyzed: Math.max(batch.value.progress.analyzed, body.progress.analyzed) } }
        if (body.status === 'failed' && body.error) error.value = describeError(body.error)
        if (!['queued', 'running'].includes(body.status)) void refresh()
      }
    })
  }
  const dispatch = async () => {
    if (suspended || !enabled.value || !ready.value || saving.value || syncing || submitting || refreshing || active(batch.value) || error.value || !queue.length) return
    const ticket = generation, operation = settingVersion, selectedScope = { ...scope.value }
    // 历史页追加队尾时保留 FIFO；遇时间回退拆批，避免把未来消息作为旧消息的前文。
    let count = Math.min(20, queue.length)
    for (let i = 1; i < count; i++) if (queue[i].time < queue[i - 1].time) { count = i; break }
    const items = queue.slice(0, count)
    const first = refs.findIndex(r => keyOf(r) === keyOf(items[0]))
    const context = refs.slice(Math.max(0, first - 3), first)
    submitting = true
    try {
      const value = await api.request('/insights/live/batches', { method: 'POST', retry: 0, body: { ...selectedScope, messages: items, context, retry: retryNext } })
      if (!current(ticket) || operation !== settingVersion) return
      retryNext = false; adoptBatch(value, true)
    } catch (err) { fail(err, ticket) }
    finally { if (current(ticket)) { submitting = false; if (!active(batch.value) && !error.value) void dispatch() } }
  }
  const updateDisabledPending = () => {
    let count = 0
    const list = messages.value
    const existing = records.value
    for (let i = 0; i < list.length; i++) {
      const m = list[i]
      if (isEligibleMessage(m) && !existing[identityOf(m)]) count += 1
    }
    pending.value = count
  }
  const sync = async (force = false) => {
    if (suspended) return
    if (syncing) { syncAgain = true; syncForceAgain ||= force; return }
    if (!validScope.value) return
    if (ready.value && !enabled.value && !force) {
      updateDisabledPending()
      return
    }
    const ticket = generation, operation = settingVersion, selectedScope = { ...scope.value }
    syncing = true; loading.value = true
    try {
      await nextTick()
      if (suspended || !current(ticket)) return
      const raw = messages.value.filter(isEligibleMessage)
      const material = await Promise.all(raw.map(async m => {
        const identity = identityOf(m), cache = hashes.get(identity)
        const fingerprint = cache?.text === m.content ? cache.fingerprint : Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(m.content))), n => n.toString(16).padStart(2, '0')).join('')
        if (current(ticket)) hashes.set(identity, { text: m.content, fingerprint })
        return { identity, time: m.createTime, fingerprint }
      }))
      if (suspended || !current(ticket)) return
      refs = material
      const valid = new Set(refs.map(keyOf))
      known = new Set([...known].filter(key => valid.has(key)))
      queue = queue.filter(r => valid.has(keyOf(r)))
      records.value = Object.fromEntries(Object.entries(records.value).filter(([, r]) => valid.has(keyOf(r))))
      const missing = force ? refs : refs.filter(r => !known.has(keyOf(r)))
      for (let offset = 0; offset < missing.length || (!ready.value && offset === 0); offset += 200) {
        if (suspended) return
        const chunk = missing.slice(offset, offset + 200)
        const beforeRequest = records.value
        const value = await api.request('/insights/live/state', { method: 'POST', retry: 0, body: { ...selectedScope, messages: chunk } })
        if (!current(ticket)) return
        adoptScope(value.scope_id)
        if (operation === settingVersion) enabled.value = value.enabled
        chunk.forEach(r => known.add(keyOf(r)))
        const requested = new Set(chunk.map(r => r.identity))
        // 该状态快照发出之后收到的逐条结果不能被较早的空快照抹除。
        records.value = Object.fromEntries(Object.entries(records.value).filter(([id, item]) => !requested.has(id) || item !== beforeRequest[id]))
        mergeItems(value.items); adoptMood(value.mood); adoptBatch(value.batch)
        ready.value = true
      }
      const queued = new Set(queue.map(keyOf))
      for (const r of refs) if ((!records.value[r.identity] || keyOf(records.value[r.identity]) !== keyOf(r)) && !queued.has(keyOf(r))) { queue.push(r); queued.add(keyOf(r)) }
      pending.value = queue.length
      connect()
    } catch (err) { fail(err, ticket) }
    finally {
      if (current(ticket)) {
        syncing = false; loading.value = false
        if (syncAgain) { const forceNext = syncForceAgain; syncAgain = false; syncForceAgain = false; void sync(forceNext) }
        else void dispatch()
      }
    }
  }
  const setEnabled = async value => {
    if (saving.value) return
    if (!validScope.value) { error.value = '请先在设置 → AI 服务选择识别模型'; return }
    const ticket = generation, operation = ++settingVersion
    let succeeded = false
    saving.value = true
    if (!value) { enabled.value = false; connect() }
    try {
      if (value && !await approveModels(api.request, account.value, 'recognition', [modelChoice.value],
        () => current(ticket) && operation === settingVersion)) return
      const result = await api.request('/insights/live/settings', { method: 'POST', retry: 0, body: { ...scope.value, enabled: value } })
      if (!current(ticket) || operation !== settingVersion) return
      adoptScope(result.scope_id); enabled.value = result.enabled; ready.value = true
      adoptBatch(result.batch); adoptMood(result.mood); connect()
      succeeded = true
    } catch (err) { fail(err, ticket) }
    finally {
      if (current(ticket)) {
        saving.value = false
        if (succeeded && !enabled.value) updateDisabledPending()
        else void sync(true)
      }
    }
  }
  const retry = async () => {
    if (saving.value || submitting) return
    error.value = ''; retryNext = true
    // 先读持久化状态：上次 POST 回包丢失时，不能直接创建重复模型调用。
    batch.value = null
    await sync(true)
    if (batch.value?.status === 'failed') { error.value = ''; void dispatch() }
  }
  watch(scopeKey, () => {
    generation++; settingVersion++; closeEvents?.(); closeEvents = undefined
    enabled.value = false; ready.value = false; loading.value = false; saving.value = false; error.value = ''; records.value = {}; batch.value = null; mood.value = null; scopeId.value = ''; pending.value = 0
    queue = []; refs = []; known = new Set(); hashes = new Map(); retryNext = false; syncing = false; syncAgain = false; syncForceAgain = false; submitting = false; refreshing = false; refreshAgain = false
    void sync()
  }, { immediate: true, flush: 'sync' })
  watch(
    () => {
      const list = messages.value
      if (ready.value && !enabled.value) return list.length
      let sig = `${list.length}:`
      for (let i = 0; i < list.length; i++) {
        const m = list[i]
        if (m && !m.isSent && (m.renderType === 'text' || m.renderType === 'quote')) {
          sig += `${m.id}|${m.serverIdStr || ''}|${m.createTime}|${m.renderType}|${typeof m.content === 'string' ? m.content : ''}\n`
        }
      }
      return sig
    },
    (next, prev) => {
      if (ready.value && !enabled.value) {
        if (typeof next === 'number' && typeof prev !== 'number') return
        if (!suspended) updateDisabledPending()
        return
      }
      void sync()
    }
  )
  let timer = null
  const stopPolling = () => {
    if (timer !== null) { clearInterval(timer); timer = null }
  }
  const shouldPoll = computed(() => Boolean(enabled.value && active(batch.value) && !error.value))
  const syncPolling = () => {
    if (!suspended && !disposed && shouldPoll.value) {
      if (timer === null) {
        timer = setInterval(() => { if (enabled.value && active(batch.value) && !error.value) void refresh() }, 3000)
      }
    } else {
      stopPolling()
    }
  }
  watch(shouldPoll, syncPolling)
  onMounted(syncPolling)
  onDeactivated(() => { suspended = true; closeEvents?.(); closeEvents = undefined; stopPolling() })
  onActivated(() => {
    if (!suspended) return
    suspended = false; syncPolling()
    if (ready.value && !enabled.value) updateDisabledPending()
    else void sync(true)
  })
  onUnmounted(() => { disposed = true; generation++; closeEvents?.(); stopPolling() })
  return { enabled, ready, loading, saving, error, labels, batch, mood, header, pending, validScope, modelChoice, setEnabled, retry, refresh }
}
