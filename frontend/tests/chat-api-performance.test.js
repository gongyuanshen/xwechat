import { mount } from '@vue/test-utils'
import { defineComponent, h, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useChatMessages } from '~/composables/chat/useChatMessages'
import { useApi } from '~/composables/useApi'
import { createPerfTrace } from '~/lib/chat/perf-logger'
import { reportServerError } from '~/lib/server-error-logging'

vi.mock('~/lib/server-error-logging', () => ({ reportServerError: vi.fn() }))

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('chat API performance probe', () => {
  it.each([
    ['searchChatMessages', '/chat/search', 'q'],
    ['listChatSearchSenders', '/chat/search-index/senders', 'message_q'],
    ['getChatGroupMembers', '/chat/contacts/group_members', 'keyword'],
    ['listChatMessages', '/chat/messages', 'sender_username'],
    ['getChatMessagesAround', '/chat/messages/around', 'anchor_id'],
    ['listSnsInteractions', '/sns/interactions', 'cursor'],
    ['listSnsTimeline', '/sns/timeline', 'post_id'],
    ['getChatSessionDetailFast', '/chat/sessions/:username/detail-fast', 'username'],
    ['getChatSessionDetailExtra', '/chat/sessions/:username/detail-extra', 'username'],
    ['getSnapshotRefreshStatus', '/decrypt/snapshot-refresh/status', 'account'],
    ['checkSavedDatabaseKey', '/decrypt/snapshot-refresh/key-check', 'account'],
    ['detectWechat', '/wechat-detection', 'data_root_path'],
    ['getSavedKeys', '/keys', 'db_storage_path'],
    ['getPlatformCapabilities', '/system/platform', null],
    ['discoverWechat', '/wechat/discover', null]
  ])('keeps %s private fields out of console and server error logs', async (method, path, key) => {
    vi.stubGlobal('useApiBase', () => '/api')
    const term = 'private-search-marker'
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    reportServerError.mockClear()
    vi.stubGlobal('$fetch', async (url, options) => {
      const request = new URL(url, 'http://127.0.0.1')
      if (key === 'username') expect(request.pathname).toContain('/' + term + '/')
      else if (key) expect(request.searchParams.get(key)).toBe(term)
      await options.onResponseError({ response: { status: 500, _data: { detail: 'query failed: ' + term } } })
    })
    await expect(useApi()[method]({ account: 'test', username: 'test-room', [key]: term })).rejects.toThrow('query failed: ' + term)
    expect(reportServerError).toHaveBeenCalledWith(expect.objectContaining({ status: 500, requestUrl: path }))
    expect(JSON.stringify(reportServerError.mock.calls)).not.toContain(term)
    expect(logged).toHaveBeenCalled()
    expect(logged.mock.calls.flat().map(String).join(' ')).not.toContain(term)
    expect(JSON.stringify(logged.mock.calls)).not.toContain(term)
  })

  it('keeps the current chat and query out of the actual server report body', async () => {
    const { reportServerError: report } = await vi.importActual('~/lib/server-error-logging')
    const fetch = vi.fn(async () => new Response(''))
    vi.stubGlobal('fetch', fetch)
    const client = process.client
    const previous = location.href
    try {
      process.client = true
      history.replaceState({}, '', '/chat/private-room?account=private-account#private-hit')
      expect(await report({ status: 500, requestUrl: '/chat/messages', apiBase: '/api' })).toBe(true)
      const body = JSON.parse(fetch.mock.calls[0][1].body)
      expect(body.page_url).toContain('/chat')
      expect(JSON.stringify(body)).not.toContain('private-')
    } finally {
      history.replaceState({}, '', previous)
      process.client = client
    }
  })

  it('sends timings, not media metadata, to the renderer and desktop logs', () => {
    localStorage.setItem('debug.chat.performance', '1')
    const info = vi.spyOn(console, 'info').mockImplementation(() => {})
    const logDebug = vi.fn()
    vi.stubGlobal('wechatDesktop', { __brand: 'desktop', logDebug })
    const trace = createPerfTrace('chat-media-ui', {
      kind: 'message-avatar', src: '/chat/avatar?username=private-peer', serverId: 123456789,
      conversation: 'private-room', senderUsername: 'private-sender', messageId: 'private-id'
    })
    trace.log('resource:error', { currentSrc: 'private-url', naturalHeight: 80, error: 'private-error' })
    const logged = info.mock.calls[0][1]
    expect(logged).toMatchObject({ traceId: trace.id, kind: 'message-avatar', naturalHeight: 80, elapsedMs: expect.any(Number) })
    expect(logDebug).toHaveBeenCalledWith('chat-media-ui', 'resource:error', logged)
    expect(JSON.stringify([info.mock.calls, logDebug.mock.calls])).not.toMatch(/private-|123456789/)
  })

  it('keeps the explicit empty query for type-only chat browsing', async () => {
    vi.stubGlobal('useApiBase', () => '/api')
    const fetch = vi.fn(async () => ({ hits: [], total: 0 }))
    vi.stubGlobal('$fetch', fetch)
    await useApi().searchChatMessages({ account: 'account-a', retrieval_mode: 'keyword', render_types: 'text', q: '' })
    const [url] = fetch.mock.calls[0]
    const query = new URL(url, 'http://127.0.0.1').searchParams
    expect(query.has('q')).toBe(true)
    expect(query.get('q')).toBe('')
    expect(query.get('render_types')).toBe('text')
  })

  it('reuses the message-load trace id for the API request', async () => {
    localStorage.setItem('debug.chat.performance', '1')
    const info = vi.spyOn(console, 'info').mockImplementation(() => {})
    const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
    const api = {
      listChatMessages: vi.fn(async () => ({ messages: [], total: 0, hasMore: false })),
      getVoiceTranscriptionStatus: vi.fn(async () => ({ available: false, reason: '本地模型尚未下载' }))
    }
    let state
    const wrapper = mount(defineComponent({
      setup() {
        state = useChatMessages({
          api,
          apiBase: '/api',
          selectedAccount: ref('account-a'),
          selectedContact: ref({ username: '44372432598@chatroom' }),
          privacyMode: ref(false),
          searchContext: ref({ active: false })
        })
        return () => h('div')
      }
    }))

    await state.loadMessages({ username: '44372432598@chatroom', reset: true })

    expect(api.listChatMessages).toHaveBeenCalledWith(expect.objectContaining({
      perfTraceId: expect.stringMatching(/^chat-messages-/)
    }))
    api.listChatMessages.mockRejectedValueOnce(new Error('private-failure'))
    await state.loadMessages({ username: '44372432598@chatroom', reset: true })
    expect(state.messagesError.value).toBe('private-failure')
    expect(JSON.stringify([info.mock.calls, errors.mock.calls])).not.toMatch(/account-a|44372432598|private-failure/)
    wrapper.unmount()
  })

  it('sends trace timestamps and logs only this request resource timing', async () => {
    localStorage.setItem('debug.chat.performance', '1')
    const getEntriesByName = vi.fn(() => [
      { startTime: 20, fetchStart: 20, requestStart: 22, responseStart: 30, responseEnd: 35, duration: 15 },
      {
        startTime: 105,
        fetchStart: 110,
        requestStart: 120,
        responseStart: 150,
        responseEnd: 175,
        duration: 70,
        transferSize: 123,
        encodedBodySize: 100,
        decodedBodySize: 200,
        initiatorType: 'fetch'
      }
    ])
    vi.stubGlobal('performance', {
      now: vi.fn().mockReturnValueOnce(100).mockReturnValueOnce(200),
      getEntriesByName,
      setResourceTimingBufferSize: vi.fn()
    })
    vi.stubGlobal('useApiBase', () => '/api')
    const fetch = vi.fn(async () => ({ messages: [], total: 0, hasMore: false, snapshotGeneration: 'legacy' }))
    vi.stubGlobal('$fetch', fetch)
    const info = vi.spyOn(console, 'info').mockImplementation(() => {})

    const api = useApi()
    await api.listChatMessages({
      account: 'account-a',
      username: '44372432598@chatroom',
      limit: 50,
      perfTraceId: 'chat-messages-test'
    })

    const [, options] = fetch.mock.calls[0]
    expect(options.headers.get('X-WCDA-Perf-Trace')).toBe('chat-messages-test')
    expect(Number(options.headers.get('X-WCDA-Perf-Sent-Ms'))).toBeGreaterThan(0)
    expect(performance.setResourceTimingBufferSize).toHaveBeenCalledWith(5000)
    const completion = info.mock.calls.find(([message]) => message === '[chat-api] request:complete')
    expect(completion?.[1]).toMatchObject({
      traceId: 'chat-messages-test',
      resourceTimingFound: true,
      resourceStartMs: 105,
      fetchStartMs: 110,
      requestStartMs: 120,
      responseStartMs: 150,
      responseEndMs: 175,
      queueMs: 10,
      ttfbMs: 30,
      downloadMs: 25
    })
    expect(getEntriesByName).toHaveBeenCalledWith(expect.stringContaining('/api/chat/messages?'))
    expect(JSON.stringify(info.mock.calls)).not.toMatch(/account-a|44372432598/)
  })
})
