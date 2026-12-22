import { approveModels } from '~/lib/ai-routing'
import { reportServerError } from '~/lib/server-error-logging'
import { aiDiagnostics, aiTrace } from '~/utils/aiDiagnostics'
import { isImmediateSyncConfirmation } from '~/utils/sendReceipt'
import {
  getLatestResourceTiming,
  isChatPerfLoggingEnabled,
  logPerfChannel,
  nowPerfMs,
  resolveResourceTimingUrl
} from '~/lib/chat/perf-logger'

const chatContactsListCache = new Map()
const CHAT_CONTACTS_LIST_CACHE_TTL_MS = 3000
const setupPaths = new Set([
  '/wechat/discover', '/wechat-detection', '/current-account', '/system/platform', '/system/pick_directory',
  '/decrypt', '/keys', '/media/keys', '/get_keys', '/get_image_key', '/get_image_key_memory',
])

const validateSnapshotMessages = (response) => {
  if (typeof response?.snapshotGeneration !== 'string' || !/^(legacy|generation-[a-f0-9]{32})$/.test(response.snapshotGeneration)) {
    throw new Error('聊天消息响应缺少有效的 snapshotGeneration；已停止读取，请检查后端接口版本和快照状态')
  }
  return response
}

const isAbortRequestError = (error) => {
  return !!(
    error?.name === 'AbortError'
    || error?.cause?.name === 'AbortError'
    || error?.message === 'This operation was aborted'
  )
}

// API请求组合式函数
export const useApi = () => {
  const baseURL = useApiBase()

  const responseDetailMessage = (response, fallback = '') => {
    const detail = response?._data?.detail
    if (typeof detail === 'string') return detail.trim() || fallback
    if (detail && typeof detail === 'object') {
      return String(detail.message || detail.detail || detail.code || '').trim() || fallback
    }
    if (response?._data?.message) {
      return String(response._data.message).trim() || fallback
    }
    return fallback
  }

  const responseError = (response, message) => {
    const error = new Error(message)
    const detail = response?._data?.detail
    error.status = Number(response?.status || 0)
    error.statusCode = error.status
    error.data = response?._data
    error.detail = detail
    if (detail && typeof detail === 'object' && detail.code) {
      error.code = String(detail.code).trim()
    } else if (response?._data?.code) {
      error.code = String(response._data.code).trim()
    }
    return error
  }
  
  // 基础请求函数
  const request = async (url, options = {}) => {
    const fetchOptions = { ...options }
    const logPath = url.split('?', 1)[0].replace(/^\/chat\/sessions\/[^/]+\//, '/chat/sessions/:username/')
      .replace(/^\/chat\/scheduled-sends\/[^/]+/, '/chat/scheduled-sends/:job')
    const privateRequest = logPath.startsWith('/chat/') || logPath.startsWith('/sns/') ||
      logPath.startsWith('/biz/') || logPath.startsWith('/decrypt/') || setupPaths.has(logPath)
    const aiScoped = !!fetchOptions.aiDiagnostic || /(?:retrieval_mode|retrievalMode)=hybrid/.test(url)
    delete fetchOptions.aiDiagnostic
    const aiTraceId = aiScoped ? aiTrace() : ''
    if (aiScoped) {
      const headers = new Headers(fetchOptions.headers || undefined)
      headers.set('X-WCDA-AI-Trace', aiTraceId)
      fetchOptions.headers = headers
    }
    const perfTraceId = String(fetchOptions.perfTraceId || '').trim()
    delete fetchOptions.perfTraceId
    const perfEnabled = !aiScoped && !!perfTraceId && isChatPerfLoggingEnabled()
    const resourceUrl = perfEnabled ? resolveResourceTimingUrl(baseURL, url) : ''
    const sentEpochMs = perfEnabled ? Date.now() : 0
    const requestStartedAt = perfEnabled ? nowPerfMs() : 0
    let requestFailed = false

    if (perfEnabled) {
      try { performance.setResourceTimingBufferSize?.(5000) } catch {}
      const headers = new Headers(fetchOptions.headers || undefined)
      headers.set('X-WCDA-Perf-Trace', perfTraceId)
      headers.set('X-WCDA-Perf-Sent-Ms', String(sentEpochMs))
      fetchOptions.headers = headers
      logPerfChannel('chat-api', 'request:dispatch', {
        traceId: perfTraceId,
        sentEpochMs,
        requestStartedAtMs: Number(requestStartedAt.toFixed(1))
      })
    }

    try {
      const response = await $fetch(url, {
        baseURL,
        ...fetchOptions,
        async onResponseError({ response }) {
          if (aiScoped) {
            const error = new Error('AI 资料请求失败')
            error.status = error.statusCode = response.status
            error.diagnostic_id = response.headers?.get?.('X-WCDA-AI-Diagnostic')
            throw error
          }
          if (response.status >= 400 && response.status < 500) {
            const fallback = response.status === 400
              ? '请求参数错误'
              : `请求失败 (${response.status})`
            throw responseError(response, responseDetailMessage(response, fallback))
          } else if (response.status >= 500) {
            const backendDetail = responseDetailMessage(response)
            const message = backendDetail || '服务器错误，请稍后重试'
            await reportServerError({
              status: response.status,
              method: options?.method || 'GET',
              // Both the URL and the exception can repeat account IDs or local paths.
              requestUrl: privateRequest ? logPath : url,
              ...(!privateRequest && { message, backendDetail }),
              source: 'useApi',
              apiBase: baseURL,
            })
            throw responseError(response, message)
          }
        }
      })
      return response
    } catch (error) {
      if (aiScoped) {
        aiDiagnostics(baseURL).record('request.failed', { origin: 'frontend', trace_id: aiTraceId, diagnostic_id: error?.diagnostic_id,
          http_status: error?.status || error?.statusCode, component: 'source', method: options.method || 'GET' })
        const safe = new Error('AI 资料请求失败')
        safe.status = safe.statusCode = error?.status || error?.statusCode
        safe.trace_id = aiTraceId; safe.diagnostic_id = error?.diagnostic_id
        throw safe
      }
      requestFailed = true
      if (!isAbortRequestError(error)) {
        console.error('API请求错误:', privateRequest ? { path: logPath, status: error?.status } : error)
      }
      throw error
    } finally {
      if (perfEnabled) {
        const timing = getLatestResourceTiming(resourceUrl, { startedAfter: requestStartedAt })
        logPerfChannel('chat-api', requestFailed ? 'request:error' : 'request:complete', {
          traceId: perfTraceId,
          sentEpochMs,
          elapsedMs: Number((nowPerfMs() - requestStartedAt).toFixed(1)),
          resourceTimingFound: Object.keys(timing).length > 0,
          ...timing
        })
      }
    }
  }
  
  // 微信检测API
  const detectWechat = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.data_root_path) {
      query.set('data_root_path', params.data_root_path)
    }
    const url = '/wechat-detection' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal, retry: 0 } : {})
  }

  // 实时句柄自动发现运行中的微信账号与 db_storage 目录 (B5)
  const discoverWechat = async (params = {}) => {
    return await request('/wechat/discover', {
      retry: 0,
      timeout: 15000,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }
  
  // 检测当前登录账号API
  const detectCurrentAccount = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.data_root_path) {
      query.set('data_root_path', params.data_root_path)
    }
    const url = '/current-account' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }
  
  // 数据库解密API
  const decryptDatabase = async (data) => {
    return await request('/decrypt', {
      method: 'POST',
      body: data
    })
  }

  // 导入预览API
  const importDecryptedPreview = async (data) => {
    return await request('/import_decrypted/preview', {
      method: 'POST',
      body: data
    })
  }

  // 导入已解密目录API
  const importDecrypted = async (data) => {
    return await request('/import_decrypted', {
      method: 'POST',
      body: data
    })
  }
  
  const getHealth = async (options = {}) => {
    return await request('/health', options)
  }

  const getSnapshotRefreshStatus = async ({ account, signal }) => {
    return await request(`/decrypt/snapshot-refresh/status?${new URLSearchParams({ account })}`, { signal, retry: 0 })
  }

  const checkSavedDatabaseKey = async ({ account, signal }) => {
    return await request(`/decrypt/snapshot-refresh/key-check?${new URLSearchParams({ account })}`, { signal, retry: 0 })
  }

  const subscribeSnapshotRefresh = ({ account, onChange, onError, onOpen }) => {
    const stream = new EventSource(`${baseURL}/decrypt/snapshot-refresh/events?${new URLSearchParams({ account })}`)
    const fail = (error) => {
      stream.close()
      onError(error)
    }
    if (typeof onOpen === 'function') {
      stream.addEventListener('open', () => onOpen())
    }
    stream.addEventListener('snapshot_changed', (event) => {
      let payload
      try {
        payload = JSON.parse(event.data)
        if (payload.account !== account || !Number.isSafeInteger(payload.sequence) || payload.sequence < 0) {
          throw new Error('同步推送返回的账号或序号无效')
        }
      } catch (error) {
        fail(error)
        return
      }
      onChange(payload)
    })
    stream.onerror = () => fail(new Error('同步推送连接已断开，请点击“重试同步”'))
    return stream
  }

  const startSnapshotRefresh = async ({ account, interval_seconds, signal, resume }) => {
    return await request('/decrypt/snapshot-refresh/start', {
      method: 'POST', signal, retry: 0, body: { account, interval_seconds, ...(resume === undefined ? {} : { resume }) }
    })
  }

  const stopSnapshotRefresh = async ({ account, signal }) => {
    return await request('/decrypt/snapshot-refresh/stop', { method: 'POST', signal, retry: 0, body: { account } })
  }

  const refreshSnapshotOnce = async ({ account, signal }) => {
    return await request('/decrypt/snapshot-refresh/once', { method: 'POST', signal, retry: 0, body: { account } })
  }

  const getPlatformCapabilities = async () => {
    return await request('/system/platform')
  }

  const listChatAccounts = async () => {
    return await request('/chat/accounts', { timeout: 15_000, retry: 0 })
  }

  const getChatAccountInfo = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    const url = '/chat/account_info' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal, retry: 0 } : {})
  }

  const deleteChatAccount = async (params = {}) => {
    const account = String(params?.account || '').trim()
    if (!account) throw new Error('Missing account')
    const query = new URLSearchParams()
    query.set('account', account)
    const url = '/chat/account' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { method: 'DELETE' })
  }

  const listChatSessions = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.include_hidden != null) query.set('include_hidden', String(!!params.include_hidden))
    if (params && params.include_official != null) query.set('include_official', String(!!params.include_official))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/sessions' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { signal: params.signal, retry: 0 })
  }

  const listChatMessages = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.order) query.set('order', params.order)
    if (params && params.render_types) query.set('render_types', params.render_types)
    if (params && params.filter_mode) query.set('filter_mode', params.filter_mode)
    if (params && params.scan_offset != null) query.set('scan_offset', String(params.scan_offset))
    if (params && params.scan_limit != null) query.set('scan_limit', String(params.scan_limit))
    if (params && params.sender_username) query.set('sender_username', String(params.sender_username))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/messages' + (query.toString() ? `?${query.toString()}` : '')
    return validateSnapshotMessages(await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {}),
      ...(params?.perfTraceId ? { perfTraceId: params.perfTraceId } : {})
    }))
  }

  const getChatMessageRaw = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.message_id) query.set('message_id', params.message_id)
    const url = '/chat/messages/raw' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const sendChatMessage = async (data = {}) => {
    const body = {
      account: data.account,
      username: data.username,
      display_name: data.display_name ?? null,
      content: data.content
    }
    if (data.intent_id !== undefined && data.intent_id !== null) body.intent_id = data.intent_id
    if (data.quote !== undefined && data.quote !== null) body.quote = data.quote
    if (data.mentions !== undefined && data.mentions !== null) body.mentions = data.mentions
    const receipt = await request('/chat/send', {
      method: 'POST',
      retry: 0,
      ...(data.signal ? { signal: data.signal } : {}),
      body
    })
    if (!isImmediateSyncConfirmation(receipt) || receipt.session !== body.username
        || (receipt.account !== undefined && receipt.account !== body.account)
        || typeof receipt.operation_id !== 'string' || !receipt.operation_id.trim()
        || typeof receipt.intent_id !== 'string' || !receipt.intent_id.trim()
        || (body.intent_id !== undefined && receipt.intent_id !== body.intent_id)) {
      throw Object.assign(new Error('发送回执与本次请求不一致，请先核实发送结果'), {
        code: 'WECHAT_SEND_UNCONFIRMED', needs_review: true
      })
    }
    return receipt
  }

  const sendChatImage = async (data = {}) => {
    return await request('/chat/send/image', {
      method: 'POST',
      retry: 0,
      body: {
        account: data.account,
        username: data.username,
        display_name: data.display_name ?? null,
        image_path: data.image_path
      }
    })
  }

  const sendChatFile = async (data = {}) => {
    return await request('/chat/send/file', {
      method: 'POST',
      retry: 0,
      body: {
        account: data.account,
        username: data.username,
        display_name: data.display_name ?? null,
        file_path: data.file_path
      }
    })
  }

  const getAiSuggestedReply = async (data, current = () => true) => {
    const ai = (path, options) => request('/ai' + path, options)
    const { routing } = await ai('/settings')
    const choice = routing.effective.draft
    if (!choice) throw new Error(routing.errors.draft)
    if (!await approveModels(ai, data.account, 'draft', [choice], current)) return null
    return await request('/chat/suggest_reply', {
      method: 'POST',
      body: {
        account: data.account,
        username: data.username,
        display_name: data.display_name ?? null,
        count: data.count ?? 10,
        selected_model: choice
      }
    })
  }

  const getChatSendStatus = async (params = {}) => {
    const account = typeof params === 'string'
      ? params.trim()
      : String(params?.account || '').trim()
    const query = new URLSearchParams()
    if (account) query.set('account', account)
    const url = '/chat/send/status' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...(params?.signal ? { signal: params.signal } : {}) })
  }

  const probeNativeSend = async (data = {}) => {
    const account = typeof data === 'string'
      ? data.trim()
      : String(data?.account || '').trim()
    return await request('/chat/send/native/probe', {
      method: 'POST',
      retry: 0,
      ...(data?.signal ? { signal: data.signal } : {}),
      body: account ? { account } : {}
    })
  }

  const listChatSendOperations = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', String(params.account).trim())
    if (params && params.username) query.set('username', String(params.username).trim())
    if (params && params.intent_id) query.set('intent_id', String(params.intent_id).trim())
    if (params && typeof params.needs_review === 'boolean') query.set('needs_review', String(params.needs_review))
    if (params && params.status) {
      const statusText = Array.isArray(params.status) ? params.status.filter(Boolean).join(',') : String(params.status).trim()
      if (statusText) query.set('status', statusText)
    }
    if (params && params.limit != null) query.set('limit', String(params.limit))
    const url = '/chat/send/operations' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }

  const reviewChatSendOperation = async (operationId, data = {}) => {
    const opId = String(operationId || '').trim()
    if (!opId) throw new Error('缺少待核销操作 ID')
    const resolution = String(data?.resolution || '').trim()
    if (resolution !== 'observed_sent' && resolution !== 'confirmed_not_sent') {
      throw new Error('人工核销结论无效，仅支持 observed_sent 或 confirmed_not_sent')
    }
    const body = { resolution }
    if (typeof data?.note === 'string' && data.note.trim()) {
      body.note = data.note.trim()
    }
    return await request(`/chat/send/operations/${encodeURIComponent(opId)}/review`, {
      method: 'POST',
      retry: 0,
      body
    })
  }

  const scheduleRequest = async (path, options) => {
    // A remote API override must never receive the draft, even if it rejects the operation.
    const base = new URL(baseURL, window.location.href)
    if (!['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) ||
        !['http:', 'https:'].includes(base.protocol) || base.pathname !== '/api' || base.search || base.hash) {
      throw new Error('定时与连发仅支持本机服务，请检查 API 地址')
    }
    return request('/chat/scheduled-sends' + path, { ...options, redirect: 'error', retry: 0 })
  }
  const listScheduledSends = ({ account, username, limit, offset, focusJobId, signal }) =>
    scheduleRequest('', { query: { account, username, limit, offset, focus_job_id: focusJobId }, signal })
  const scheduledCalendar = (account, year, month, signal) =>
    scheduleRequest('/calendar', { query: { account, year, month }, signal })
  const previewScheduledSend = (body, signal) => scheduleRequest('/preview', { method: 'POST', body, signal })
  const createScheduledSend = body => scheduleRequest('', { method: 'POST', body })
  const scheduledAction = action => (jobId, body) =>
    scheduleRequest(`/${encodeURIComponent(jobId)}/${action}`, { method: 'POST', body })
  const deleteScheduledSend = (jobId, body) =>
    scheduleRequest(`/${encodeURIComponent(jobId)}`, { method: 'DELETE', body })

  const reviewChatMessages = ({ account, view, days, cursor, signal }) =>
    request('/chat/review', { query: { account, view, days, cursor }, signal, retry: 0 })

  const searchChatMessages = async (params = {}) => {
    const query = new URLSearchParams()
    if (params.retrieval_mode) query.set('retrieval_mode', params.retrieval_mode)
    if (params.search_ticket) query.set('search_ticket', params.search_ticket)
    if (params && params.account) query.set('account', params.account)
    if (params?.q != null) query.set('q', params.q)
    if (params && params.username) query.set('username', params.username)
    if (params && params.sender) query.set('sender', params.sender)
    if (params && params.session_type) query.set('session_type', params.session_type)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.start_time != null) query.set('start_time', String(params.start_time))
    if (params && params.end_time != null) query.set('end_time', String(params.end_time))
    if (params && params.render_types) query.set('render_types', params.render_types)
    if (params && params.include_hidden != null) query.set('include_hidden', String(!!params.include_hidden))
    if (params && params.include_official != null) query.set('include_official', String(!!params.include_official))
    if (params && params.session_limit != null) query.set('session_limit', String(params.session_limit))
    if (params && params.per_chat_scan != null) query.set('per_chat_scan', String(params.per_chat_scan))
    if (params && params.scan_limit != null) query.set('scan_limit', String(params.scan_limit))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/search' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const listChatSearchSenders = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.session_type) query.set('session_type', params.session_type)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.q) query.set('q', params.q)
    if (params && params.message_q) query.set('message_q', params.message_q)
    if (params && params.start_time != null) query.set('start_time', String(params.start_time))
    if (params && params.end_time != null) query.set('end_time', String(params.end_time))
    if (params && params.render_types) query.set('render_types', params.render_types)
    if (params && params.include_hidden != null) query.set('include_hidden', String(!!params.include_hidden))
    if (params && params.include_official != null) query.set('include_official', String(!!params.include_official))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/search-index/senders' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const getChatSearchIndexStatus = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/search-index/status' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const buildChatSearchIndex = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.rebuild != null) query.set('rebuild', String(!!params.rebuild))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/search-index/build' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { method: 'POST', signal: params.signal })
  }


  const getGroupPins = async ({ account, username, signal }) =>
    validateSnapshotMessages(await request('/chat/group-pins', { query: { account, username }, signal, retry: 0 }))
  const listCallHistory = async ({ signal, ...query }) =>
    validateSnapshotMessages(await request('/chat/calls', { query, signal, retry: 0 }))

  const getChatMessagesAround = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.anchor_id) query.set('anchor_id', params.anchor_id)
    if (params.pinServerId != null) query.set('pin_server_id', params.pinServerId)
    if (params.pinGeneration != null) query.set('pin_generation', params.pinGeneration)
    if (params && params.before != null) query.set('before', String(params.before))
    if (params && params.after != null) query.set('after', String(params.after))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/messages/around' + (query.toString() ? `?${query.toString()}` : '')
    return validateSnapshotMessages(await request(url, { aiDiagnostic: !!params.ai_diagnostic, signal: params.signal, retry: 0 }))
  }

  // 聊天记录日历热力图：某月每日消息数
  const getChatMessageDailyCounts = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.year != null) query.set('year', String(params.year))
    if (params && params.month != null) query.set('month', String(params.month))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/messages/daily_counts' + (query.toString() ? `?${query.toString()}` : '')
    // 外部 signal 存在时也必须生效；部分 fetch 包装器会跳过自身的 timeout。
    const controller = new AbortController()
    const abort = () => controller.abort(params.signal?.reason)
    let rejectAbort
    const aborted = new Promise((_, reject) => { rejectAbort = reject })
    const onAbort = () => rejectAbort(controller.signal.reason || new DOMException('请求已取消', 'AbortError'))
    controller.signal.addEventListener('abort', onAbort, { once: true })
    params.signal?.addEventListener('abort', abort, { once: true })
    if (params.signal?.aborted) abort()
    const timer = setTimeout(() => {
      controller.abort(new DOMException('加载日历超时，请重试', 'TimeoutError'))
    }, 20_000)
    try {
      if (controller.signal.aborted) return await aborted
      return await Promise.race([
        aborted,
        request(url, { signal: controller.signal, timeout: 20_000, retry: 0 })
      ])
    } catch (error) {
      if (controller.signal.reason?.name === 'TimeoutError') {
        throw new Error('加载日历超时，请重试')
      }
      if (controller.signal.aborted) throw controller.signal.reason || error
      // 保留后端的中文错误，网络错误使用可读的中文提示。
      if (error?.status || error?.statusCode) throw error
      throw new Error('加载日历失败，请检查连接后重试')
    } finally {
      clearTimeout(timer)
      params.signal?.removeEventListener('abort', abort)
      controller.signal.removeEventListener('abort', onAbort)
    }
  }

  // 聊天记录定位锚点：某日第一条 / 会话最早一条
  const getChatMessageAnchor = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.kind) query.set('kind', String(params.kind))
    if (params && params.date) query.set('date', String(params.date))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/messages/anchor' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal, retry: 0 } : {})
  }

  // 解析嵌套合并转发聊天记录（通过 server_id）
  const resolveNestedChatHistory = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.server_id != null) query.set('server_id', String(params.server_id))
    const url = '/chat/chat_history/resolve' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  // 解析卡片/小程序等 App 消息（通过 server_id）
  const resolveAppMsg = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.server_id != null) query.set('server_id', String(params.server_id))
    const url = '/chat/appmsg/resolve' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  // 朋友圈时间线
  const listSnsTimeline = (params = {}) => readSnsPosts('/sns/timeline', params)
  const listSnsCalendar = params => readSnsPosts('/sns/calendar', params)
  const listSnsInteractions = params => readSnsPosts('/sns/interactions', params)
  const readSnsPosts = async (path, params) => {
    const query = new URLSearchParams()
    if (params.kind) query.set('kind', params.kind)
    if (params.cursor) query.set('cursor', params.cursor)
    if (params.post_id != null) query.set('post_id', params.post_id)
    if (params && params.account) query.set('account', params.account)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.usernames && Array.isArray(params.usernames) && params.usernames.length > 0) {
      query.set('usernames', params.usernames.join(','))
    } else if (params && params.usernames && typeof params.usernames === 'string') {
      query.set('usernames', params.usernames)
    }
    if (params && params.keyword) query.set('keyword', params.keyword)
    if (params && params.start_time != null) query.set('start_time', String(params.start_time))
    if (params && params.end_time != null) query.set('end_time', String(params.end_time))
    if (params && params.source) query.set('source', params.source)
    if (params.year != null) query.set('year', String(params.year))
    if (params.month != null) query.set('month', String(params.month))
    if (params.snapshot_version != null) query.set('snapshot_version', params.snapshot_version)
    if (params && params.retained_only) query.set('retained_only', 'true')
    const url = path + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal, retry: 0 } : {})
  }

  // 朋友圈联系人列表（按发圈数统计）
  const listSnsUsers = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.keyword) query.set('keyword', String(params.keyword))
    if (params && params.limit != null) query.set('limit', String(params.limit))
    const url = '/sns/users' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const getSnsSnapshotStatus = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    const url = '/sns/snapshot/status' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const getSnsRetention = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    const url = '/sns/retention' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal, retry: 0 } : { retry: 0 })
  }

  const updateSnsRetention = async ({ account, enabled, signal } = {}) => {
    return await request('/sns/retention', {
      method: 'PUT',
      body: {
        account: account || null,
        enabled: Boolean(enabled),
      },
      ...(signal ? { signal } : {}),
      retry: 0,
    })
  }

  const clearSnsRetention = async ({ account, signal } = {}) => {
    const query = new URLSearchParams()
    if (account) query.set('account', account)
    const url = '/sns/retention' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      method: 'DELETE',
      ...(signal ? { signal } : {}),
      retry: 0,
    })
  }

  const openChatMediaFolder = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.kind) query.set('kind', params.kind)
    if (params && params.md5) query.set('md5', params.md5)
    if (params && params.file_id) query.set('file_id', params.file_id)
    if (params && params.server_id != null) query.set('server_id', String(params.server_id))
    const url = '/chat/media/open_folder' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { method: 'POST' })
  }

  const downloadChatEmoji = async (data = {}) => {
    return await request('/chat/media/emoji/download', {
      method: 'POST',
      body: {
        account: data.account || null,
        md5: data.md5 || '',
        emoji_url: data.emoji_url || '',
        force: !!data.force
      }
    })
  }

  const generateChatVideoPreview = async (query, { signal } = {}) => {
    return await request(`/chat/media/video/preview${query}`, {
      method: 'POST', signal, retry: 0
    })
  }

  // 保存图片解密密钥
  const saveMediaKeys = async (params = {}) => {
    return await request('/media/keys', {
      method: 'POST',
      body: {
        account: params.account || null,
        xor_key: params.xor_key || '',
        aes_key: params.aes_key || null
      }
    })
  }

  // 获取已保存的密钥（数据库密钥 + 图片密钥）
  const getSavedKeys = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.db_storage_path) query.set('db_storage_path', params.db_storage_path)
    const url = '/keys' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  // 批量解密所有图片
  const decryptAllMedia = async (params = {}) => {
    return await request('/media/decrypt_all', {
      method: 'POST',
      body: {
        account: params.account || null,
        xor_key: params.xor_key || null,
        aes_key: params.aes_key || null
      }
    })
  }

  const getVoiceTranscriptionStatus = async () => {
    return await request('/chat/media/voice/transcription/status')
  }

  const setVoiceTranscriptionSettings = async (data = {}) => {
    const body = {}
    if (data.device != null) body.device = String(data.device || '').trim().toLowerCase()
    if (data.model != null) body.model = String(data.model || '').trim()
    return await request('/chat/media/voice/transcription/settings', {
      method: 'PUT',
      body
    })
  }

  const setVoiceTranscriptionDevice = async (device) => {
    return await setVoiceTranscriptionSettings({ device })
  }

  const setVoiceTranscriptionModel = async (model) => {
    return await setVoiceTranscriptionSettings({ model })
  }

  const downloadVoiceTranscriptionModel = async (model) => {
    const modelId = encodeURIComponent(String(model || '').trim())
    return await request(`/chat/media/voice/transcription/models/${modelId}/download`, {
      method: 'POST'
    })
  }

  const getVoiceTranscriptionModelDownload = async (jobId) => {
    const id = encodeURIComponent(String(jobId || '').trim())
    return await request(`/chat/media/voice/transcription/models/downloads/${id}`)
  }

  const deleteVoiceTranscriptionModel = async (model) => {
    const modelId = encodeURIComponent(String(model || '').trim())
    return await request(`/chat/media/voice/transcription/models/${modelId}`, {
      method: 'DELETE'
    })
  }

  const transcribeChatVoice = async (data = {}) => {
    return await request('/chat/media/voice/transcription', {
      method: 'POST',
      body: {
        account: data.account || null,
        // svr_id 是 19 位大整数，超出 JS Number 安全范围，必须以字符串原样传输，
        // 避免精度丢失导致后端查不到语音数据（后端 pydantic 会将精确字符串解析为 int）。
        server_id: String(data.server_id ?? '').trim(),
        force: !!data.force
      }
    })
  }

  // 批量读取语音转写缓存（仅恢复展示，不触发识别；serverIdStr 精确字符串数组）
  const lookupChatVoiceTranscriptionCache = async (data = {}) => {
    return await request('/chat/media/voice/transcription/cache_lookup', {
      method: 'POST',
      body: {
        account: data.account || null,
        server_ids: Array.isArray(data.server_ids)
          ? data.server_ids.map((v) => String(v ?? '').trim()).filter(Boolean)
          : []
      }
    })
  }

  const deleteAllVoiceTranscriptionCache = async () => {
    return await request('/chat/media/voice/transcription/cache/all', {
      method: 'DELETE'
    })
  }

  const startVoiceTranscriptionBatch = async (data = {}) => {
    const requestedConcurrency = data.concurrency
    const concurrency = requestedConcurrency === null || requestedConcurrency === undefined || requestedConcurrency === ''
      ? 0
      : requestedConcurrency
    if (typeof concurrency !== 'number' || !Number.isInteger(concurrency) || concurrency < 0) {
      throw new RangeError('并发线程数必须是非负整数（0 表示自动）')
    }
    const body = {
      account: data.account || null,
      force: !!data.force,
      concurrency
    }
    return await request('/chat/media/voice/transcription/batch', {
      method: 'POST',
      body
    })
  }

  const getLatestVoiceTranscriptionBatch = async (account = '') => {
    const query = new URLSearchParams()
    if (account) query.set('account', String(account))
    return await request(`/chat/media/voice/transcription/batch${query.toString() ? `?${query.toString()}` : ''}`)
  }

  const getVoiceTranscriptionBatch = async (jobId) => {
    return await request(`/chat/media/voice/transcription/batch/${encodeURIComponent(String(jobId || '').trim())}`)
  }

  const cancelVoiceTranscriptionBatch = async (jobId) => {
    return await request(`/chat/media/voice/transcription/batch/${encodeURIComponent(String(jobId || '').trim())}`, {
      method: 'DELETE'
    })
  }

  // 聊天记录导出（ZIP 全量或增量目录）
  const createChatExport = async (data = {}) => {
    return await request('/chat/exports', {
      method: 'POST',
      retry: 0,
      body: {
        account: data.account || null,
        source: data.source || 'auto',
        scope: data.scope || 'selected',
        usernames: Array.isArray(data.usernames) ? data.usernames : [],
        format: data.format || 'json',
        start_time: data.start_time != null ? Number(data.start_time) : null,
        end_time: data.end_time != null ? Number(data.end_time) : null,
        include_hidden: !!data.include_hidden,
        include_official: !!data.include_official,
        message_types: Array.isArray(data.message_types) ? data.message_types : [],
        include_media: data.include_media == null ? true : !!data.include_media,
        media_kinds: Array.isArray(data.media_kinds) ? data.media_kinds : ['image', 'emoji', 'video', 'video_thumb', 'voice', 'file'],
        output_dir: data.output_dir == null ? null : String(data.output_dir || '').trim(),
        allow_process_key_extract: !!data.allow_process_key_extract,
        download_remote_media: !!data.download_remote_media,
        html_page_size: data.html_page_size != null ? Number(data.html_page_size) : 1000,
        privacy_mode: !!data.privacy_mode,
        file_name: data.file_name || null,
        transcribe_voice: !!data.transcribe_voice,
        ...(data.background ? { background: true } : {}),
        output_mode: data.output_mode === 'folder' ? 'folder' : 'zip',
        ...(Object.hasOwn(data, 'directory_layout') ? { directory_layout: data.directory_layout } : {}),
        folder_name: data.folder_name || null,
        baseline: data.baseline && typeof data.baseline === 'object' ? data.baseline : null,
        ...(data.background && data.output_mode === 'folder' && Object.hasOwn(data, 'baseline_sha256')
          ? { baseline_sha256: data.baseline_sha256 } : {}),
        missing_files: Array.isArray(data.missing_files) ? data.missing_files : [],
        reset_baseline: !!data.reset_baseline,
        repair_usernames: Array.isArray(data.repair_usernames) ? data.repair_usernames : [],
        recheck_media: !!data.recheck_media,
        ...(data.label_id != null && String(data.label_id).trim() !== ''
          ? {
              label_id: String(data.label_id).trim(),
              label_preview_version: data.label_preview_version != null ? String(data.label_preview_version).trim() : null,
              label_selection_mode: data.label_selection_mode === 'add' ? 'add' : 'replace',
              ...(data.label_filter_query != null ? { label_filter_query: String(data.label_filter_query) } : {}),
              ...(data.label_chat_type ? { label_chat_type: String(data.label_chat_type) } : {}),
              ...(typeof data.label_preview_complete === 'boolean' ? { label_preview_complete: data.label_preview_complete } : {}),
            }
          : (typeof data.label_preview_complete === 'boolean' && !data.label_preview_complete
              ? { label_preview_complete: false }
              : {}))
      }
    })
  }

  const chatExportMissing = (exportId, { account, reason, offset, index, writeFileId, signal }) => {
    const query = new URLSearchParams({ account })
    if (writeFileId) query.set('write_file_id', writeFileId)
    if (index == null) {
      query.set('reason', reason)
      query.set('offset', String(offset))
    }
    const path = '/chat/exports/' + encodeURIComponent(exportId) + '/missing' + (index == null ? '' : '/' + index)
    return request(path + '?' + query, { signal, retry: 0 })
  }

  const getChatExport = async (exportId, { signal } = {}) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/chat/exports/${encodeURIComponent(String(exportId))}`, { signal, retry: 0 })
  }

  const listChatExports = async ({ account, background, signal } = {}) => {
    return await request('/chat/exports', {
      query: { account, background },
      signal,
      retry: 0
    })
  }

  const setChatExportConcurrency = async (concurrency, { signal } = {}) => {
    return await request('/chat/exports/queue', { method: 'PATCH', body: { concurrency }, signal, retry: 0 })
  }

  const setChatExportPaused = async (exportId, paused, { account, signal }) => {
    if (!exportId || !account) throw new Error('缺少后台导出任务或账号')
    return await request(`/chat/exports/${encodeURIComponent(String(exportId))}/${paused ? 'pause' : 'resume'}`, {
      method: 'POST', query: { account }, signal, retry: 0
    })
  }

  const chatExportDownloadUrl = (exportId, account) => {
    if (!exportId || !account) throw new Error('缺少后台导出任务或账号')
    const query = new URLSearchParams({ account })
    return `${baseURL}/chat/exports/${encodeURIComponent(String(exportId))}/download?${query}`
  }

  const getChatExportTargets = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.include_hidden != null) query.set('include_hidden', String(!!params.include_hidden))
    if (params && params.include_official != null) query.set('include_official', String(!!params.include_official))
    if (params && params.source) query.set('source', params.source)
    const url = '/chat/exports/targets' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  const cancelChatExport = async (exportId, { account, signal } = {}) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/chat/exports/${encodeURIComponent(String(exportId))}`, {
      method: 'DELETE', query: { account }, signal, retry: 0
    })
  }

  const listChatExportSchedules = async ({ account, signal } = {}) => {
    return await request('/chat/exports/schedules', {
      query: { account },
      signal,
      retry: 0
    })
  }

  const createChatExportSchedule = async (body, { signal } = {}) => {
    return await request('/chat/exports/schedules', {
      method: 'POST',
      body,
      signal,
      retry: 0
    })
  }

  const updateChatExportSchedule = async (planId, body, { signal } = {}) => {
    if (!planId) throw new Error('Missing planId')
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}`, {
      method: 'PUT',
      body,
      signal,
      retry: 0
    })
  }

  const pauseChatExportSchedule = async (planId, { account, signal } = {}) => {
    if (!planId || !account) throw new Error('缺少定时计划或账号')
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}/pause`, {
      method: 'POST',
      query: { account },
      signal,
      retry: 0
    })
  }

  const resumeChatExportSchedule = async (planId, { account, signal } = {}) => {
    if (!planId || !account) throw new Error('缺少定时计划或账号')
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}/resume`, {
      method: 'POST',
      query: { account },
      signal,
      retry: 0
    })
  }

  const deleteChatExportSchedule = async (planId, { account, signal } = {}) => {
    if (!planId || !account) throw new Error('缺少定时计划或账号')
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}`, {
      method: 'DELETE',
      query: { account },
      signal,
      retry: 0
    })
  }

  const listChatExportScheduleRuns = async (planId, { account, limit, offset, signal } = {}) => {
    if (!planId || !account) throw new Error('缺少定时计划或账号')
    const query = { account }
    if (limit != null) query.limit = String(limit)
    if (offset != null) query.offset = String(offset)
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}/runs`, {
      query,
      signal,
      retry: 0
    })
  }

  const resolveChatExportScheduleRun = async (planId, runId, body, { signal } = {}) => {
    if (!planId || !runId) throw new Error('缺少定时计划或运行记录 ID')
    return await request(
      `/chat/exports/schedules/${encodeURIComponent(String(planId))}/runs/${encodeURIComponent(String(runId))}/resolve`,
      {
        method: 'POST',
        body,
        signal,
        retry: 0
      }
    )
  }

  const reconcileChatExportSchedule = async (planId, body, { signal } = {}) => {
    if (!planId) throw new Error('缺少定时计划 ID')
    return await request(`/chat/exports/schedules/${encodeURIComponent(String(planId))}/reconcile`, {
      method: 'POST',
      body,
      signal,
      retry: 0
    })
  }

  // 朋友圈导出（离线 ZIP，支持 HTML / JSON / TXT）
  const createSnsExport = async (data = {}) => {
    return await request('/sns/exports', {
      method: 'POST',
      body: {
        account: data.account || null,
        scope: data.scope || 'selected',
        usernames: Array.isArray(data.usernames) ? data.usernames : [],
        format: data.format || 'html',
        use_cache: data.use_cache == null ? true : !!data.use_cache,
        output_dir: data.output_dir == null ? null : String(data.output_dir || '').trim(),
        file_name: data.file_name || null,
        output_mode: data.output_mode === 'folder' ? 'folder' : 'zip',
        folder_name: data.folder_name || null,
        baseline: data.baseline && typeof data.baseline === 'object' ? data.baseline : null,
        missing_files: Array.isArray(data.missing_files) ? data.missing_files : [],
        reset_baseline: !!data.reset_baseline
      }
    })
  }

  const getSnsExport = async (exportId) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/sns/exports/${encodeURIComponent(String(exportId))}`)
  }

  const cancelSnsExport = async (exportId) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/sns/exports/${encodeURIComponent(String(exportId))}`, { method: 'DELETE' })
  }

  // 联系人
  const listChatContacts = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.source) query.set('source', params.source)
    if (params && params.keyword) query.set('keyword', params.keyword)
    if (params && params.include_friends != null) query.set('include_friends', String(!!params.include_friends))
    if (params && params.include_groups != null) query.set('include_groups', String(!!params.include_groups))
    if (params && params.include_enterprise_friends != null) query.set('include_enterprise_friends', String(!!params.include_enterprise_friends))
    if (params && params.include_enterprise_groups != null) query.set('include_enterprise_groups', String(!!params.include_enterprise_groups))
    if (params && params.include_officials != null) query.set('include_officials', String(!!params.include_officials))
    if (params && params.include_official_subscriptions != null) query.set('include_official_subscriptions', String(!!params.include_official_subscriptions))
    if (params && params.include_official_services != null) query.set('include_official_services', String(!!params.include_official_services))
    if (params && params.include_former_friends != null) query.set('include_former_friends', String(!!params.include_former_friends))
    if (params && params.include_blocked != null) query.set('include_blocked', String(!!params.include_blocked))
    const url = '/chat/contacts' + (query.toString() ? `?${query.toString()}` : '')
    const cacheKey = `${baseURL}::${url}`
    const now = Date.now()
    const cached = chatContactsListCache.get(cacheKey)
    if (!params?.refresh && cached && now - cached.updatedAt < CHAT_CONTACTS_LIST_CACHE_TTL_MS) {
      if (cached.data !== undefined) return cached.data
      if (cached.promise && !params?.signal) return await cached.promise
    }
    const reqOptions = params?.signal ? { signal: params.signal } : {}
    const promise = request(url, reqOptions)
    if (!params?.signal) {
      chatContactsListCache.set(cacheKey, { updatedAt: now, promise })
    }
    let data
    try {
      data = await promise
    } catch (error) {
      if (!params?.signal) chatContactsListCache.delete(cacheKey)
      throw error
    }
    chatContactsListCache.set(cacheKey, { updatedAt: Date.now(), data })
    if (chatContactsListCache.size > 24) {
      const firstKey = chatContactsListCache.keys().next().value
      if (firstKey) chatContactsListCache.delete(firstKey)
    }
    return data
  }

  const getChatContactProfile = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.source) query.set('source', params.source)
    if (params && params.username) query.set('username', params.username)
    const url = '/chat/contacts/profile' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal } : {})
  }

  const getChatGroupMembers = async (params) => {
    const query = new URLSearchParams({
      account: params.account,
      username: params.username,
      limit: String(params.limit ?? 40),
      offset: String(params.offset ?? 0),
      source: params.source || 'auto'
    })
    if (params && typeof params.keyword === 'string' && params.keyword.trim()) {
      query.set('keyword', params.keyword.trim())
    }
    if (params && typeof params.include_stats === 'boolean') {
      query.set('include_stats', String(params.include_stats))
    }
    return await request(`/chat/contacts/group_members?${query}`, params?.signal ? { signal: params.signal } : {})
  }

  const previewGroupMembersExport = async (payload = {}, signal) => {
    return await request('/chat/contacts/group_members/export/preview', {
      method: 'POST',
      body: {
        account: payload.account,
        username: payload.username,
        source: payload.source || 'auto',
        include_stats: payload.include_stats == null ? true : !!payload.include_stats,
        privacy_mode: !!payload.privacy_mode,
        ...(Array.isArray(payload.fields) ? { fields: payload.fields } : {}),
        ...(payload.include_plaintext_fields ? { include_plaintext_fields: true } : {}),
      },
      signal: signal || payload?.signal,
      retry: 0,
    })
  }

  const exportGroupMembers = async (payload = {}, signal) => {
    return await request('/chat/contacts/group_members/export', {
      method: 'POST',
      body: {
        account: payload.account,
        username: payload.username,
        format: payload.format || 'csv',
        source: payload.source || 'auto',
        include_stats: payload.include_stats == null ? true : !!payload.include_stats,
        privacy_mode: !!payload.privacy_mode,
        ...(payload.preview_id ? { preview_id: payload.preview_id } : {}),
        ...(payload.output_dir ? { output_dir: payload.output_dir } : {}),
        ...(Array.isArray(payload.fields) ? { fields: payload.fields } : {}),
        ...(payload.include_plaintext_fields ? { include_plaintext_fields: true } : {}),
      },
      signal: signal || payload?.signal,
      retry: 0,
    })
  }

  const getChatSessionDetailFast = async (params = {}) => {
    const account = String(params.account || '').trim()
    const username = String(params?.username || '').trim()
    if (!account || !username) throw new Error('缺少会话账号或用户名')
    const query = new URLSearchParams({ account })
    if (params && params.source) query.set('source', String(params.source).trim())
    const url = `/chat/sessions/${encodeURIComponent(username)}/detail-fast` + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }

  const getChatSessionDetailExtra = async (params = {}) => {
    const account = String(params.account || '').trim()
    const username = String(params?.username || '').trim()
    if (!account || !username) throw new Error('缺少会话账号或用户名')
    const query = new URLSearchParams({ account })
    if (params && params.source) query.set('source', String(params.source).trim())
    if (params && typeof params.refresh === 'boolean') query.set('refresh', String(params.refresh))
    const url = `/chat/sessions/${encodeURIComponent(username)}/detail-extra` + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }

  const contactVcards = (body, signal) => request('/chat/contacts/export/vcf', {
    method: 'POST', body, signal, retry: 0,
  })

  const exportChatContacts = async (payload = {}) => {
    return await request('/chat/contacts/export', {
      method: 'POST',
      body: {
        account: payload.account || null,
        source: payload.source || 'auto',
        output_dir: payload.output_dir || '',
        format: payload.format || 'json',
        selected_usernames: payload.selected_usernames,
        preview_id: payload.preview_id,
        include_avatar_link: payload.include_avatar_link == null ? true : !!payload.include_avatar_link,
        keyword: payload.keyword || null,
        contact_types: {
          friends: payload?.contact_types?.friends == null ? true : !!payload.contact_types.friends,
          groups: payload?.contact_types?.groups == null ? true : !!payload.contact_types.groups,
          enterprise_friends: payload?.contact_types?.enterprise_friends == null ? null : !!payload.contact_types.enterprise_friends,
          enterprise_groups: payload?.contact_types?.enterprise_groups == null ? null : !!payload.contact_types.enterprise_groups,
          officials: payload?.contact_types?.officials == null ? true : !!payload.contact_types.officials,
          official_subscriptions: payload?.contact_types?.official_subscriptions == null ? null : !!payload.contact_types.official_subscriptions,
          official_services: payload?.contact_types?.official_services == null ? null : !!payload.contact_types.official_services,
          former_friends: payload?.contact_types?.former_friends == null ? false : !!payload.contact_types.former_friends,
          blocked: payload?.contact_types?.blocked == null ? false : !!payload.contact_types.blocked,
        }
      }
    })
  }

  // Account archive export (databases + resource files)
  const createAccountArchiveExport = async (payload = {}) => {
    return await request('/account/archive_export', {
      method: 'POST',
      body: {
        account: payload.account || null,
        output_dir: payload.output_dir == null ? null : String(payload.output_dir || '').trim(),
        include_databases: payload.include_databases == null ? true : !!payload.include_databases,
        include_resources: payload.include_resources == null ? true : !!payload.include_resources,
        file_name: payload.file_name || null
      }
    })
  }

  const getAccountArchiveExport = async (exportId) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/account/archive_export/${encodeURIComponent(String(exportId))}`)
  }

  const cancelAccountArchiveExport = async (exportId) => {
    if (!exportId) throw new Error('Missing exportId')
    return await request(`/account/archive_export/${encodeURIComponent(String(exportId))}`, { method: 'DELETE' })
  }

  const getWrappedExclusions = ({ account, choices = false, signal }) =>
    request(`/wrapped/annual/exclusions?${new URLSearchParams({ account, choices: String(choices) })}`,
      { retry: 0, signal })
  const saveWrappedExclusions = ({ account, version, usernames }) =>
    request(`/wrapped/annual/exclusions?${new URLSearchParams({ account })}`,
      { method: 'POST', body: { version, usernames }, retry: 0 })
  const getWrappedScopeSessions = ({ account, signal }) =>
    request(`/wrapped/annual/sessions?${new URLSearchParams({ account })}`,
      { retry: 0, signal })

  const appendWrappedScopeQuery = (query, params = {}) => {
    if (params && params.startDate) query.set('start_date', String(params.startDate))
    if (params && params.endDate) query.set('end_date', String(params.endDate))
    if (params && params.username) query.set('username', String(params.username))
  }

  // xwechat 年度总结
  const getWrappedAnnual = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.year != null) query.set('year', String(params.year))
    if (params && params.account) query.set('account', String(params.account))
    appendWrappedScopeQuery(query, params)
    if (params && params.exclusionVersion) query.set('exclusion_version', String(params.exclusionVersion))
    if (params && params.refresh != null) query.set('refresh', String(!!params.refresh))
    const url = '/wrapped/annual' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...(params.signal ? { signal: params.signal } : {}) })
  }

  // xwechat 年度总结 - 目录/元信息（轻量，用于按页懒加载）
  const getWrappedAnnualMeta = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.year != null) query.set('year', String(params.year))
    if (params && params.account) query.set('account', String(params.account))
    appendWrappedScopeQuery(query, params)
    if (params && params.exclusionVersion) query.set('exclusion_version', String(params.exclusionVersion))
    if (params && params.refresh != null) query.set('refresh', String(!!params.refresh))
    const url = '/wrapped/annual/meta' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...(params.signal ? { signal: params.signal } : {}) })
  }

  // xwechat 年度总结 - 单张卡片（按页加载）
  const getWrappedAnnualCard = async (cardId, params = {}) => {
    if (cardId == null) throw new Error('Missing cardId')
    const query = new URLSearchParams()
    if (params && params.year != null) query.set('year', String(params.year))
    if (params && params.account) query.set('account', String(params.account))
    appendWrappedScopeQuery(query, params)
    if (params && params.refresh != null) query.set('refresh', String(!!params.refresh))
    const safeId = encodeURIComponent(String(cardId))
    if (params.exclusionVersion) query.set('exclusion_version', params.exclusionVersion)
    const url = `/wrapped/annual/cards/${safeId}` + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...(params.signal ? { signal: params.signal } : {}) })
  }

  const getWrappedAnnualDetail = async (params) => {
    const query = new URLSearchParams()
    for (const key of ['account', 'year', 'kind', 'value', 'period', 'month', 'offset', 'limit', 'refresh']) {
      if (params[key] != null) query.set(key, String(params[key]))
    }
    appendWrappedScopeQuery(query, params)
    if (params.exclusionVersion) query.set('exclusion_version', params.exclusionVersion)
    return await request(`/wrapped/annual/detail?${query}`, { retry: 0, ...(params.signal ? { signal: params.signal } : {}) })
  }

  // 获取数据库密钥
  const getKeys = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.wechat_install_path) query.set('wechat_install_path', params.wechat_install_path)
    if (params && params.db_storage_path) query.set('db_storage_path', params.db_storage_path)
    if (params && params.key_mode) query.set('key_mode', params.key_mode)
    const url = '/get_keys' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, params?.signal ? { signal: params.signal } : {})
  }

  // 获取图片密钥
  const getImageKey = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.db_storage_path) query.set('db_storage_path', params.db_storage_path)
    if (params && params.wxid_dir) query.set('wxid_dir', params.wxid_dir)
    const url = '/get_image_key' + (query.toString() ? `?${query.toString()}` : '')

    return await request(url)
  }

  // 扫描微信进程内存并通过本地 V2 图片校验密钥
  const getImageKeyMemory = async (params = {}) => {
    return await request('/get_image_key_memory', {
      method: 'POST',
      body: {
        account: params.account || null,
        db_storage_path: params.db_storage_path || null,
        wxid_dir: params.wxid_dir || null
      }
    })
  }

  // 枚举服务号信息
  const listBizAccounts = async (params = {}, options = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.source) query.set('source', params.source)
    const url = '/biz/list' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...options })
  }

  // 跨公众号/服务号文章及服务卡片只读检索
  const searchBizMessages = async (params = {}, options = {}) => {
    const query = new URLSearchParams()
    if (params && params.q) query.set('q', params.q)
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.item_kind) query.set('item_kind', params.item_kind)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.start_time != null) query.set('start_time', String(params.start_time))
    if (params && params.end_time != null) query.set('end_time', String(params.end_time))
    if (params && params.source) query.set('source', params.source)
    const url = '/biz/search' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...options })
  }

  // 获取普通服务号消息
  const listBizMessages = async (params = {}, options = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.username) query.set('username', params.username)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.target_local_id != null) query.set('target_local_id', String(params.target_local_id))
    if (params && params.target_db_stem) query.set('target_db_stem', params.target_db_stem)
    if (params && params.source) query.set('source', params.source)
    const url = '/biz/messages' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...options })
  }

  // 获取微信支付记录
  const listBizPayRecords = async (params = {}, options = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    if (params && params.target_local_id != null) query.set('target_local_id', String(params.target_local_id))
    if (params && params.target_db_stem) query.set('target_db_stem', params.target_db_stem)
    if (params && params.source) query.set('source', params.source)
    const url = '/biz/pay_records' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, { retry: 0, ...options })
  }

  const buildGeneralUrl = (path, params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', params.account)
    if (params && params.q) query.set('q', params.q)
    if (params && params.kind) query.set('kind', params.kind)
    if (params && params.status) query.set('status', params.status)
    query.set('source', 'decrypted')
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    return `/general/${path}` + (query.toString() ? `?${query.toString()}` : '')
  }

  const listGeneralOverview = async (params = {}) => {
    return await request(buildGeneralUrl('overview', params))
  }

  const listFriendVerifications = async (params = {}) => {
    return await request(
      buildGeneralUrl('friend-verifications', params),
      params?.signal ? { signal: params.signal } : {}
    )
  }

  const probeFriendAccept = async (data = {}) => {
    const account = typeof data === 'string'
      ? data.trim()
      : String(data?.account || '').trim()
    return await request('/general/friend-verifications/probe', {
      method: 'POST',
      retry: 0,
      body: account ? { account } : {}
    })
  }

  const listContactLabels = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', String(params.account).trim())
    if (params && params.source) query.set('source', String(params.source).trim())
    const url = '/general/contact-labels' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }

  const listContactLabelMembers = async (params = {}) => {
    const labelId = String(params?.labelId ?? params?.label_id ?? '').trim()
    if (!labelId) throw new Error('缺少联系人标签 ID')
    const query = new URLSearchParams()
    if (params && params.account) query.set('account', String(params.account).trim())
    if (params && params.source) query.set('source', String(params.source).trim())
    if (params && params.include_hidden != null) query.set('include_hidden', String(!!params.include_hidden))
    if (params && params.include_official != null) query.set('include_official', String(!!params.include_official))
    if (params && params.q != null && String(params.q).trim() !== '') query.set('q', String(params.q).trim())
    if (params && params.chat_type) query.set('chat_type', String(params.chat_type).trim())
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    const url = `/general/contact-labels/${encodeURIComponent(labelId)}/members` + (query.toString() ? `?${query.toString()}` : '')
    return await request(url, {
      retry: 0,
      ...(params?.signal ? { signal: params.signal } : {})
    })
  }

  const acceptFriendVerification = async (data = {}) => {
    const body = {
      account: String(data?.account || '').trim(),
      request_id: String(data?.request_id || '').trim(),
      fingerprint: String(data?.fingerprint || '').trim(),
    }
    if (data?.operation_id !== undefined && data?.operation_id !== null && String(data.operation_id).trim()) {
      body.operation_id = String(data.operation_id).trim()
    }
    if (typeof data?.remark === 'string') {
      const trimmedRemark = data.remark.trim()
      if (trimmedRemark) body.remark = trimmedRemark
    }
    if (Array.isArray(data?.labels)) {
      const seenLabels = new Set()
      const cleanedLabels = []
      for (const raw of data.labels) {
        const label = String(raw ?? '').trim()
        if (!label || seenLabels.has(label)) continue
        seenLabels.add(label)
        cleanedLabels.push(label)
      }
      if (cleanedLabels.length > 0) body.labels = cleanedLabels
    }
    return await request('/general/friend-verifications/accept', {
      method: 'POST',
      retry: 0,
      body
    })
  }

  const listMiniPrograms = async (params = {}) => {
    return await request(
      buildGeneralUrl('mini-programs', params),
      params?.signal ? { signal: params.signal } : {}
    )
  }

  const listFinderRecords = async (params = {}) => {
    return await request(
      buildGeneralUrl('finder', params),
      params?.signal ? { signal: params.signal } : {}
    )
  }

  const listPaymentRecords = async (params = {}) => {
    return await request(
      buildGeneralUrl('payments', params),
      params?.signal ? { signal: params.signal } : {}
    )
  }

  const listRevokeRecords = async (params = {}) => {
    return await request(
      buildGeneralUrl('revokes', params),
      params?.signal ? { signal: params.signal } : {}
    )
  }

  const listGeneralSearchRecords = async (params = {}) => {
    return await request(buildGeneralUrl('search-records', params))
  }

  const listFavorites = async (params = {}) => {
    const query = new URLSearchParams()
    if (params.target) {
      query.set('target_local_id', String(params.target.localId))
      query.set('target_server_id', params.target.serverId)
    }
    if (params && params.account) query.set('account', params.account)
    if (params && params.q) query.set('q', params.q)
    if (params && params.kind) query.set('kind', params.kind)
    if (params && params.tagId) query.set('tag_id', String(params.tagId))
    query.set('source', 'decrypted')
    if (params && params.limit != null) query.set('limit', String(params.limit))
    if (params && params.offset != null) query.set('offset', String(params.offset))
    return await request('/favorites' + (query.toString() ? `?${query.toString()}` : ''), params.signal ? { signal: params.signal, retry: 0 } : {})
  }

  const exportRecords = async (payload = {}) => {
    return await request('/records/export', {
      method: 'POST',
      body: {
        account: payload.account || null,
        dataset: payload.dataset || '',
        username: payload.username || '',
        subject_name: payload.subject_name || '',
        format: payload.format || 'html',
        types: Array.isArray(payload.types) ? payload.types : [],
        query: payload.query || '',
        output_dir: payload.output_dir || '',
        file_name: payload.file_name || '',
      },
    })
  }

  const getBizProxyImageUrl = (url) => {
    if (!url) return ''
    if (url.startsWith('data:')) return url // 如果已经是 base64，不处理
    const query = new URLSearchParams()
    query.set('url', url)
    const base = baseURL ? baseURL.replace(/\/$/, '') : ''
    return `${base}/biz/proxy_image?${query.toString()}`
  }

  const pickSystemDirectory = async (params = {}) => {
    const query = new URLSearchParams()
    if (params && params.title) query.set('title', params.title)
    if (params && params.initial_dir) query.set('initial_dir', params.initial_dir)
    const url = '/system/pick_directory' + (query.toString() ? `?${query.toString()}` : '')
    return await request(url)
  }

  return {
    pickSystemDirectory,
    detectWechat,
    discoverWechat,
    detectCurrentAccount,
    decryptDatabase,
    importDecryptedPreview,
    importDecrypted,
    getHealth,
    getSnapshotRefreshStatus,
    checkSavedDatabaseKey,
    subscribeSnapshotRefresh,
    startSnapshotRefresh,
    stopSnapshotRefresh,
    refreshSnapshotOnce,
    getPlatformCapabilities,
    listChatAccounts,
    getChatAccountInfo,
    deleteChatAccount,
    listChatSessions,
    listChatMessages,
    getChatMessageRaw,
    sendChatMessage,
    sendChatImage,
    sendChatFile,
    getAiSuggestedReply,
    getChatSendStatus,
    probeNativeSend,
    listChatSendOperations,
    reviewChatSendOperation,
    listScheduledSends,
    scheduledCalendar,
    previewScheduledSend,
    createScheduledSend,
    pauseScheduledSend: scheduledAction('pause'),
    resumeScheduledSend: scheduledAction('resume'),
    runScheduledSendNow: scheduledAction('run-now'),
    reviewScheduledSend: scheduledAction('review'),
    cancelScheduledSend: scheduledAction('cancel'),
    deleteScheduledSend,
    searchChatMessages,
    reviewChatMessages,
    getChatSearchIndexStatus,
    buildChatSearchIndex,
    listChatSearchSenders,
    getChatMessagesAround,
    getGroupPins,
    listCallHistory,
    getChatMessageDailyCounts,
    getChatMessageAnchor,
    resolveNestedChatHistory,
    resolveAppMsg,
    listSnsTimeline,
    listSnsCalendar,
    listSnsInteractions,
    listSnsUsers,
    getSnsSnapshotStatus,
    getSnsRetention,
    updateSnsRetention,
    clearSnsRetention,
    openChatMediaFolder,
    downloadChatEmoji,
    generateChatVideoPreview,
    saveMediaKeys,
    getSavedKeys,
    decryptAllMedia,
    getVoiceTranscriptionStatus,
    setVoiceTranscriptionSettings,
    setVoiceTranscriptionDevice,
    setVoiceTranscriptionModel,
    downloadVoiceTranscriptionModel,
    getVoiceTranscriptionModelDownload,
    deleteVoiceTranscriptionModel,
    transcribeChatVoice,
    lookupChatVoiceTranscriptionCache,
    deleteAllVoiceTranscriptionCache,
    startVoiceTranscriptionBatch,
    getLatestVoiceTranscriptionBatch,
    getVoiceTranscriptionBatch,
    cancelVoiceTranscriptionBatch,
    createChatExport,
    getChatExport,
    chatExportMissing,
    listChatExports,
    setChatExportConcurrency,
    setChatExportPaused,
    chatExportDownloadUrl,
    getChatExportTargets,
    cancelChatExport,
    listChatExportSchedules,
    createChatExportSchedule,
    updateChatExportSchedule,
    pauseChatExportSchedule,
    resumeChatExportSchedule,
    deleteChatExportSchedule,
    listChatExportScheduleRuns,
    resolveChatExportScheduleRun,
    reconcileChatExportSchedule,
    createSnsExport,
    getSnsExport,
    cancelSnsExport,
    listChatContacts,
    getChatContactProfile,
    getChatGroupMembers,
    previewGroupMembersExport,
    exportGroupMembers,
    getChatSessionDetailFast,
    getChatSessionDetailExtra,
    contactVcards,
    exportChatContacts,
    createAccountArchiveExport,
    getAccountArchiveExport,
    cancelAccountArchiveExport,
    getWrappedAnnual,
    getWrappedExclusions,
    saveWrappedExclusions,
    getWrappedScopeSessions,
    getWrappedAnnualMeta,
    getWrappedAnnualCard,
    getWrappedAnnualDetail,
    getKeys,
    getImageKey,
    getImageKeyMemory,
    listBizAccounts,
    searchBizMessages,
    listBizMessages,
    listBizPayRecords,
    listGeneralOverview,
    listFriendVerifications,
    listContactLabels,
    listContactLabelMembers,
    probeFriendAccept,
    acceptFriendVerification,
    listMiniPrograms,
    listFinderRecords,
    listPaymentRecords,
    listRevokeRecords,
    listGeneralSearchRecords,
    listFavorites,
    exportRecords,
    getBizProxyImageUrl,
  }
}
