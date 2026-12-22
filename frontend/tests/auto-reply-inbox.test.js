import { flushPromises, mount } from '@vue/test-utils'
import { appDialog } from '~/composables/useAppDialog'
import { nextTick, ref } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AutoReplyInbox from '~/components/chat/AutoReplyInbox.vue'
import ReplySources from '~/components/chat/ReplySources.vue'
import { useSettingsDialog } from '~/composables/useSettingsDialog'

const request = vi.hoisted(() => vi.fn())
vi.mock('~/composables/useAiApi', () => ({ useAiApi: () => ({ request }) }))
const digest = 'a'.repeat(64)
const counts = { awaiting_approval: 6, needs_review: 1, paused: 2 }
const source = { kind: 'memory', id: '1', label: '喜好', state: 'used', available: true }
const draft = { account: 'a', session_id: 'p', id: '1', draft_digest: digest }
const result = { ...draft, detail: null, rows: [source, { ...source, id: '2', label: '称呼' },
  { ...source, id: '3', label: '所在地', state: 'unused' }, { ...source, id: '4', label: '待审', state: 'pending', available: false }] }
let view
const click = async text => {
  await view.findAll('button').find(b => b.text().includes(text)).trigger('click')
  await flushPromises()
}
beforeEach(() => {
  vi.useFakeTimers()
  const states = {}
  vi.stubGlobal('useState', (key, init) => states[key] ??= ref(init()))
  request.mockReset().mockImplementation(async (_, { query: { account, status, page } }) => {
    if (!status) return { account, counts }
    const items = Array.from({ length: Math.min(counts[status] - (page - 1) * 5, 5) }, (_, index) => ({
      id: 'attempt' + (index + 5 * (page - 1)), session_id: 'p', target_name: account + '-person-' + index,
      created_at: 100, draft_digest: digest, reason: { detail: '已暂停' },
    }))
    return { account, status, counts, page, page_size: 5, items }
  })
})
afterEach(() => {
  view?.unmount()
  delete window.wechatDesktop
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('requests counts only for the badge and navigates all three queues without a write', async () => {
  view = mount(AutoReplyInbox, { props: { account: 'a' } })
  await flushPromises()
  expect(view.get('.badge').text()).toBe('7')
  expect(request.mock.calls[0][1].query).toEqual({ account: 'a' })
  await click('收件箱')
  expect(view.findAll('li')).toHaveLength(5)
  await click('下一页')
  expect(view.findAll('li')).toHaveLength(1)
  await click('查看草稿')
  expect(view.emitted().select[0][0]).toMatchObject({ inbox: true, reply_stage: 'approval', reply_id: 'attempt5', draft_digest: digest })
  await click('收件箱')
  await click('发送待核对')
  await click('核对回执')
  await click('收件箱')
  await click('暂停会话')
  expect(view.findAll('li')).toHaveLength(2)
  await click('会话设置')
  expect(view.emitted().select.map(([v]) => v.reply_stage)).toEqual(['approval', 'needs_review', 'paused'])
  expect(request.mock.calls.every(([path, opts]) => path === '/auto-reply/inbox' && !opts.method)).toBe(true)
})

it('aborts same-account stale pages on A to B to A and exposes count failures', async () => {
  view = mount(AutoReplyInbox, { props: { account: 'a' } })
  await flushPromises()
  let finish
  request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await click('收件箱')
  const { signal } = request.mock.calls.at(-1)[1]
  await view.setProps({ account: 'b' })
  expect(signal.aborted).toBe(true)
  request.mockRejectedValueOnce(new Error('收件箱读取失败'))
  await view.setProps({ account: 'a' })
  finish({ account: 'a', counts, status: 'awaiting_approval', page: 1, page_size: 5,
    items: [{ session_id: 'p', id: 'old', draft_digest: digest, target_name: '旧资料' }] })
  await flushPromises()
  expect(view.text()).not.toContain('旧资料')
  expect(view.get('.badge').text()).toBe('!')
})

it('separates approved, unused and unresolved sources, asks again on access and disables only the selected memory', async () => {
  request.mockResolvedValueOnce(result).mockResolvedValueOnce({ ...result, detail: { ...source, text: '原记忆' } })
    .mockResolvedValueOnce({ ...draft, disabled: '1' })
  view = mount(ReplySources, { props: { draft, api: { request } } })
  expect(request).not.toHaveBeenCalled()
  await click('查看依据')
  for (const title of ['本次使用 · 2', '已允许但未使用 · 1', '待核实 · 1']) expect(view.text()).toContain(title)
  expect(view.text()).not.toContain('原记忆')
  expect(view.findAll('button').some(b => b.text().includes('待审'))).toBe(false)
  await click('喜好')
  expect(view.text()).toContain('原记忆')
  vi.spyOn(appDialog, 'confirm').mockResolvedValueOnce(false).mockResolvedValueOnce(true)
  await click('停用这条记忆')
  expect(request).toHaveBeenCalledTimes(2)
  await click('停用这条记忆')
  expect(request.mock.calls[2][1]).toMatchObject({ retry: 0, method: 'POST', body: {
    account: 'a', session_id: 'p', attempt_id: '1', draft_digest: digest, kind: 'memory', source_id: '1', disable: true,
  } })
  expect(view.emitted().disabled).toHaveLength(1)
  expect(view.text()).not.toContain('原记忆')
})

it('discards a source detail when the draft version changes', async () => {
  let finish
  request.mockResolvedValueOnce(result).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  view = mount(ReplySources, { props: { draft, api: { request } } })
  await click('查看依据')
  await click('喜好')
  await view.setProps({ draft: { ...draft, draft_digest: 'b'.repeat(64) } })
  finish({ ...result, detail: { ...source, text: '旧资料' } })
  await flushPromises()
  expect(view.text()).not.toContain('旧资料')
  expect(request.mock.calls[1][1].signal.aborted).toBe(true)
})

it('refreshes the inbox badge immediately when Settings closes and respects suspension guards', async () => {
  const lockListeners = []
  const setLocked = value => { for (const cb of [...lockListeners]) cb(value) }
  window.wechatDesktop = {
    onAppLockChanged: cb => {
      lockListeners.push(cb)
      return () => {
        const idx = lockListeners.indexOf(cb)
        if (idx >= 0) lockListeners.splice(idx, 1)
      }
    },
    onBackendChanging: () => vi.fn(),
  }
  const settings = useSettingsDialog()
  view = mount(AutoReplyInbox, { props: { account: 'a' } })
  await flushPromises()
  expect(view.get('.badge').text()).toBe('7')
  expect(request).toHaveBeenCalledTimes(1)

  settings.openDialog('auto-reply')
  await nextTick()
  expect(request).toHaveBeenCalledTimes(1)

  request.mockResolvedValueOnce({ account: 'a', counts: { awaiting_approval: 1, needs_review: 0, paused: 2 } })
  settings.closeDialog()
  await flushPromises()
  expect(request).toHaveBeenCalledTimes(2)
  expect(view.get('.badge').text()).toBe('1')

  // When locked, closing Settings must not trigger a fetch and stale counts are cleared.
  setLocked(true)
  await nextTick()
  expect(view.find('.badge').exists()).toBe(false)
  settings.openDialog('auto-reply')
  await nextTick()
  settings.closeDialog()
  await flushPromises()
  expect(request).toHaveBeenCalledTimes(2)
})

it('pauses AutoReplyInbox badge polling while hidden and refreshes once on returning visible', async () => {
  let state = 'visible'
  const descriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
  const setVisibility = next => {
    state = next
    document.dispatchEvent(new Event('visibilitychange'))
  }
  const lockListeners = []
  const setLocked = value => { for (const cb of [...lockListeners]) cb(value) }
  window.wechatDesktop = {
    onAppLockChanged: cb => {
      lockListeners.push(cb)
      return () => {
        const idx = lockListeners.indexOf(cb)
        if (idx >= 0) lockListeners.splice(idx, 1)
      }
    },
    onBackendChanging: () => vi.fn(),
  }
  try {
    view = mount(AutoReplyInbox, { props: { account: 'a' } })
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(1)

    setVisibility('hidden')
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(1)

    setVisibility('visible')
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(2)

    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(3)

    // Locked state must not refresh when visibility toggles back to visible
    setLocked(true)
    await nextTick()
    setVisibility('hidden')
    setVisibility('visible')
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(3)

    // Unmount detaches visibility listener
    setLocked(false)
    await flushPromises()
    const beforeUnmount = request.mock.calls.length
    view.unmount()
    view = null
    setVisibility('hidden')
    setVisibility('visible')
    await vi.advanceTimersByTimeAsync(30_000)
    await flushPromises()
    expect(request).toHaveBeenCalledTimes(beforeUnmount)
  } finally {
    if (descriptor) Object.defineProperty(document, 'visibilityState', descriptor)
    else delete document.visibilityState
  }
})

it('opens MatterSaveDialog from awaiting_approval (source_anchor) and paused (latest session message) and saves with exact source binding', async () => {
  const listChatMessages = vi.fn().mockResolvedValue({
    account: 'a',
    username: 'p-paused',
    snapshotGeneration: 'legacy',
    messages: [{ id: 'message_0:Msg_paused:99', content: '请人工跟进一下' }],
  })
  const mattersFetch = vi.fn(async (url, opts = {}) => {
    if (url === '/api/matters/source') {
      return {
        username: opts.body.username,
        anchor: opts.body.anchor,
        text: opts.body.username === 'p-approval' ? '帮我确认报价单' : '请人工跟进一下',
        sender: opts.body.username,
        create_time: 1712312000,
        render_type: 'text',
      }
    }
    if (url === '/api/matters' && (!opts.method || opts.method === 'GET')) {
      return []
    }
    if (url === '/api/matters' && opts.method === 'POST') {
      return {
        id: 'matter-saved-' + opts.body.source.username,
        account: opts.query.account,
        title: opts.body.title,
        source: opts.body.source,
        status: 'todo',
        due_at: opts.body.due_at,
        reminder_enabled: opts.body.reminder_enabled,
        revision: 1,
        reminder_revision: 1,
        notified_revision: null,
        history: [{ kind: 'created', at: 100, due_at: opts.body.due_at }],
      }
    }
    throw new Error('Unexpected matters fetch: ' + url)
  })
  vi.stubGlobal('useApi', () => ({ listChatMessages }))
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('$fetch', mattersFetch)

  request.mockImplementation(async (_, { query: { account, status, page } }) => {
    if (!status) return { account, counts: { awaiting_approval: 1, needs_review: 0, paused: 1 } }
    if (status === 'awaiting_approval') {
      return {
        account, status, page, page_size: 5,
        counts: { awaiting_approval: 1, needs_review: 0, paused: 1 },
        items: [{
          id: 'att-approval',
          session_id: 'p-approval',
          target_name: '客户甲',
          created_at: 100,
          draft_digest: digest,
          source_anchor: 'message_0:Msg_approval:42',
        }],
      }
    }
    return {
      account, status, page, page_size: 5,
      counts: { awaiting_approval: 1, needs_review: 0, paused: 1 },
      items: [{
        session_id: 'p-paused',
        target_name: '客户乙',
        reason: { code: 'PAUSED', detail: '需要人工核对' },
      }],
    }
  })

  const changed = []
  const onChanged = event => changed.push(event.detail)
  window.addEventListener('xwechat:matters-changed', onChanged)
  try {
    view = mount(AutoReplyInbox, { props: { account: 'a' } })
    await flushPromises()
    await click('收件箱')
    await click('存为事项')

    // Fast path uses item.source_anchor without needing listChatMessages.
    expect(listChatMessages).not.toHaveBeenCalled()
    expect(view.get('[data-testid="matter-save-context"]').text()).toContain('待审批')
    expect(view.get('blockquote').text()).toBe('帮我确认报价单')
    await view.get('form').trigger('submit')
    await flushPromises()

    const approvalCreate = mattersFetch.mock.calls.find(([url, opts]) => url === '/api/matters' && opts?.method === 'POST')
    expect(approvalCreate[1].body.source).toMatchObject({ username: 'p-approval', anchor: 'message_0:Msg_approval:42' })
    expect(approvalCreate[1].body.title).toContain('客户甲')
    expect(view.find('form.matter-dialog').exists()).toBe(false)
    expect(view.get('[data-testid="inbox-matter-notice"]').text()).toContain('已保存事项')
    expect(changed[0]).toMatchObject({ account: 'a', username: 'p-approval' })

    // Paused item falls back to listChatMessages to resolve latest session anchor.
    await click('暂停会话')
    await click('存为事项')
    expect(listChatMessages).toHaveBeenCalledWith({
      account: 'a', username: 'p-paused', limit: 5, order: 'desc', signal: expect.any(AbortSignal),
    })
    expect(view.get('blockquote').text()).toBe('请人工跟进一下')
    await view.get('form').trigger('submit')
    await flushPromises()
    expect(changed[1]).toMatchObject({ account: 'a', username: 'p-paused' })
  } finally {
    window.removeEventListener('xwechat:matters-changed', onChanged)
  }
})

it('shows explicit error when paused session has no bindable message and closes MatterSaveDialog on lock, privacyMode or account switch', async () => {
  let resolveLookup
  const listChatMessages = vi.fn()
    .mockResolvedValueOnce({ account: 'a', username: 'p-empty', snapshotGeneration: 'legacy', messages: [] })
    .mockImplementationOnce(() => new Promise(resolve => { resolveLookup = resolve }))
  vi.stubGlobal('useApi', () => ({ listChatMessages }))
  vi.stubGlobal('useApiBase', () => '/api')
  vi.stubGlobal('$fetch', vi.fn(async (url, opts = {}) => {
    if (url === '/api/matters/source') {
      return { username: opts.body.username, anchor: opts.body.anchor, text: '核对回执原消息', sender: 'p1', create_time: 100, render_type: 'text' }
    }
    return []
  }))

  const lockListeners = []
  const setLocked = value => { for (const cb of [...lockListeners]) cb(value) }
  window.wechatDesktop = {
    onAppLockChanged: cb => {
      lockListeners.push(cb)
      return () => {
        const idx = lockListeners.indexOf(cb)
        if (idx >= 0) lockListeners.splice(idx, 1)
      }
    },
    onBackendChanging: () => vi.fn(),
  }

  request.mockImplementation(async (_, { query: { account, status, page } }) => {
    const c = { awaiting_approval: 1, needs_review: 1, paused: 1 }
    if (!status) return { account, counts: c }
    if (status === 'paused') {
      return { account, status, page, page_size: 5, counts: c, items: [{ session_id: 'p-empty', target_name: '空会话', reason: { detail: '已暂停' } }] }
    }
    return {
      account, status, page, page_size: 5, counts: c,
      items: [{ id: 'att1', session_id: 'p1', target_name: '客户1', created_at: 100, draft_digest: digest, source_anchor: 'message_0:Msg_p1:8' }],
    }
  })

  view = mount(AutoReplyInbox, { props: { account: 'a' } })
  await flushPromises()
  await click('收件箱')
  await click('暂停会话')
  await click('存为事项')
  expect(view.get('[data-testid="inbox-matter-error"]').text()).toContain('暂无可绑定的聊天原消息')
  expect(view.find('form.matter-dialog').exists()).toBe(false)

  // Pending lookup is aborted on account switch and late response does not open dialog.
  await click('存为事项')
  const lookupSignal = listChatMessages.mock.calls[1][0].signal
  await view.setProps({ account: 'b' })
  await nextTick()
  expect(lookupSignal.aborted).toBe(true)
  resolveLookup({ account: 'a', username: 'p-empty', snapshotGeneration: 'legacy', messages: [{ id: 'message_0:Msg_p:1' }] })
  await flushPromises()
  expect(view.find('form.matter-dialog').exists()).toBe(false)

  // Open MatterSaveDialog on needs_review, then lock -> closes dialog safely.
  await click('收件箱')
  await click('发送待核对')
  await click('存为事项')
  expect(view.find('form.matter-dialog').exists()).toBe(true)
  setLocked(true)
  await nextTick()
  expect(view.find('form.matter-dialog').exists()).toBe(false)

  // Unlock, reopen MatterSaveDialog, then enable privacyMode -> closes dialog safely.
  setLocked(false)
  await flushPromises()
  await click('收件箱')
  await click('存为事项')
  expect(view.find('form.matter-dialog').exists()).toBe(true)
  const { usePrivacyStore } = await import('~/stores/privacy')
  usePrivacyStore().privacyMode = true
  await nextTick()
  expect(view.find('form.matter-dialog').exists()).toBe(false)

  // HTTP 423 from MatterSaveDialog source verification also immediately closes dialog and clears inbox.
  usePrivacyStore().privacyMode = false
  await flushPromises()
  vi.stubGlobal('$fetch', vi.fn().mockRejectedValue(Object.assign(new Error('应用已锁定'), { status: 423 })))
  await click('收件箱')
  await click('存为事项')
  await flushPromises()
  expect(view.find('form.matter-dialog').exists()).toBe(false)
  expect(view.find('.badge').exists()).toBe(false)
})
