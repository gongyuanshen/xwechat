import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { aiDiagnostics, createDiagnosticQueue, safeDiagnostic } from '../utils/aiDiagnostics'
import { useAiApi } from '../composables/useAiApi'
import AiSettings from '../components/AiSettings.vue'

vi.mock('~/stores/applicationAccounts', () => ({
  useApplicationAccountsStore: () => ({ accounts: [], selectedAccount: '', ensureLoaded: async () => true }),
}))

afterEach(() => { window.dispatchEvent(new Event('pagehide')); vi.useRealTimers(); vi.unstubAllGlobals() })

it('仅保留固定事件和白名单字段', () => {
  const value = safeDiagnostic('request.failed', { trace_id: 'a'.repeat(32), http_status: 500, message: 'SECRET', query: 'SECRET', reason_code: 'SECRET', origin: 'frontend' })
  expect(value.metadata).toEqual({ trace_id: 'a'.repeat(32), http_status: 500, origin: 'frontend' })
  expect(safeDiagnostic('SECRET', {})).toBeNull()
})

it('队列有界、按批发送，并明确上报溢出数量', async () => {
  vi.useFakeTimers()
  const send = vi.fn(async () => {})
  const queue = createDiagnosticQueue({ send })
  for (let i = 0; i < 600; i++) queue.record('request.failed', { http_status: 500 })
  expect(queue.size()).toBe(500)
  await queue.flush()
  expect(send.mock.calls[0][0]).toHaveLength(50)
  expect(send.mock.calls[0][0][0]).toMatchObject({ event: 'transport.dropped', metadata: { dropped_count: 101 } })
  expect(new TextEncoder().encode(JSON.stringify({ events: send.mock.calls[0][0] })).length).toBeLessThan(65536)
  queue.stop()
})

it('后端离线有限重试，桌面只接收脱敏兜底，不递归上报', async () => {
  vi.useFakeTimers()
  const send = vi.fn(async () => { throw new Error('SECRET_NETWORK') }), fallback = vi.fn()
  const queue = createDiagnosticQueue({ send, fallback })
  queue.record('request.failed', { http_status: 500, message: 'SECRET' })
  for (let i = 0; i < 5; i++) await queue.flush()
  expect(send).toHaveBeenCalledTimes(4)
  expect(queue.size()).toBe(0)
  expect(JSON.stringify(fallback.mock.calls)).not.toContain('SECRET')
  queue.stop()
})

it('应用锁暂停上报，解锁后仅发送锁定前未发送的事件', async () => {
  vi.useFakeTimers()
  let lockChanged
  const unsubscribe = vi.fn(), fallback = vi.fn(), fetch = vi.fn().mockResolvedValue({ ok: true })
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged(callback) { lockChanged = callback; return unsubscribe },
    aiDiagnosticFallback: fallback,
  })
  vi.stubGlobal('fetch', fetch)
  const queue = aiDiagnostics('/api')
  queue.record('request.failed', { http_status: 500 })
  lockChanged(true)
  queue.record('request.failed', { http_status: 423 })
  await vi.advanceTimersByTimeAsync(8000)
  expect(fetch).not.toHaveBeenCalled()
  expect(fallback).not.toHaveBeenCalled()

  lockChanged(false)
  await vi.advanceTimersByTimeAsync(1000)
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(fetch.mock.calls[0][0]).toBe('/api/ai/diagnostics/events')
  expect(JSON.parse(fetch.mock.calls[0][1].body).events.map(event => event.metadata.http_status)).toEqual([500])
  window.dispatchEvent(new Event('pagehide'))
  expect(unsubscribe).toHaveBeenCalledOnce()
})

it('应用锁中止已发起的诊断请求，立即解锁也不重发或转给桌面', async () => {
  vi.useFakeTimers()
  let lockChanged
  const fallback = vi.fn()
  const fetch = vi.fn()
    .mockImplementationOnce((_url, { signal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    }))
    .mockResolvedValue({ ok: true })
  vi.stubGlobal('wechatDesktop', {
    onAppLockChanged(callback) { lockChanged = callback; return vi.fn() },
    aiDiagnosticFallback: fallback,
  })
  vi.stubGlobal('fetch', fetch)
  const queue = aiDiagnostics('/api')
  queue.record('request.failed', { http_status: 500 })
  const pending = queue.flush()
  queue.record('request.failed', { http_status: 429 })
  lockChanged(true)
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
  lockChanged(false)
  await pending
  await vi.advanceTimersByTimeAsync(10000)
  expect(fallback).not.toHaveBeenCalled()
  expect(fetch.mock.calls.map(([_url, { body }]) => JSON.parse(body).events.map(event => event.metadata.http_status))).toEqual([[500], [429]])
})

it('发送中的批次计入 500 条内存上限', async () => {
  vi.useFakeTimers()
  let finish
  const queue = createDiagnosticQueue({ send: () => new Promise(resolve => { finish = resolve }) })
  for (let i = 0; i < 500; i++) queue.record('request.failed', {})
  const pending = queue.flush()
  for (let i = 0; i < 500; i++) queue.record('request.failed', {})
  expect(queue.size()).toBe(500)
  finish(); await pending; queue.stop()
})

it('保留 HTTP 状态及诊断编号，给每次业务请求单独的 trace', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn(async () => { const error = new Error('SECRET'); error.statusCode = 429; error.data = { detail: '服务限流', diagnostic_id: 'b'.repeat(32) }; throw error })
  vi.stubGlobal('$fetch', fetch)
  const api = useAiApi()
  await expect(api.request('/tasks', { method: 'POST', body: { question: 'SECRET' } })).rejects.toMatchObject({ status: 429, diagnostic_id: 'b'.repeat(32) })
  const headers = fetch.mock.calls[0][1].headers
  expect(headers['X-WCDA-AI-Trace']).toMatch(/^[a-f0-9]{32}$/)
  expect(fetch.mock.calls[0][1]).not.toHaveProperty('cache')
})

it('overlapping private AI reads bypass the HTTP cache and keep independent request identities', async () => {
  vi.stubGlobal('useApiBase', () => '/api')
  const fetch = vi.fn().mockResolvedValue({})
  vi.stubGlobal('$fetch', fetch)
  const api = useAiApi(), path = '/auto-reply/status?account=test'
  const signal = new AbortController().signal
  await Promise.all([api.request(path), api.request(path, { method: 'GET', signal })])
  const [first, second] = fetch.mock.calls.map(([, options]) => options)
  expect(first.cache).toBe('no-store')
  expect(second.cache).toBe('no-store')
  expect(second.signal).toBe(signal)
  expect(first.headers['X-WCDA-AI-Trace']).not.toBe(second.headers['X-WCDA-AI-Trace'])
})

it('SSE 只记录断线状态变化、恢复和解析失败', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('useApiBase', () => '/api')
  const streams = [], sent = []
  vi.stubGlobal('fetch', vi.fn(async (url, options) => { sent.push(...JSON.parse(options.body).events); return { ok: true } }))
  vi.stubGlobal('EventSource', class { constructor() { streams.push(this) } close() {} })
  const ready = vi.fn(), disconnected = vi.fn()
  const stop = useAiApi().agentEvents('account', () => {}, ready, disconnected)
  streams[0].onopen(); streams[0].onerror(); streams[0].onerror(); streams[0].onopen()
  streams[0].onmessage({ data: 'SECRET_BAD_JSON' })
  await vi.advanceTimersByTimeAsync(1000)
  expect(sent.map(x => x.event)).toEqual(['sse.open', 'sse.disconnected', 'sse.recovered', 'sse.invalid'])
  expect(JSON.stringify(sent)).not.toContain('SECRET')
  expect(ready).toHaveBeenCalledTimes(2)
  expect(disconnected).toHaveBeenCalledTimes(1)
  stop()
  streams[0].onopen(); streams[0].onerror()
  expect(ready).toHaveBeenCalledTimes(2)
  expect(disconnected).toHaveBeenCalledTimes(1)
})

describe('AiSettings 本地回环与系统代理只读预检面板 (F8)', () => {
  let wrapper
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    delete window.wechatDesktop
  })

  const sampleProfile = {
    id: 'prof_1',
    name: 'DeepSeek',
    provider: 'deepseek',
    protocol: 'openai',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-chat',
    has_key: true,
    vision: false,
    revision: 1,
    saved_models: [],
  }

  const interceptedReport = {
    checked_at: 1700000000,
    read_only: true,
    model_inference_called: false,
    overall_status: 'error',
    summary: '检测到本地回环地址（127.0.0.1）流量会被 HTTP_PROXY（http://***@127.0.0.1:19999）拦截，且经该代理连接失败：无法连接到配置的代理端口。',
    proxy_env: {
      has_active_proxy: true,
      variables: [
        { name: 'HTTP_PROXY', present: true, value: 'http://***@127.0.0.1:19999', credentials_redacted: true },
        { name: 'HTTPS_PROXY', present: false, value: '', credentials_redacted: false },
        { name: 'ALL_PROXY', present: false, value: '', credentials_redacted: false },
        { name: 'NO_PROXY', present: false, value: '', credentials_redacted: false },
      ],
      system_proxies: {},
      system_proxy_error: null,
      no_proxy_covers_loopback: false,
    },
    loopback: {
      url: 'http://127.0.0.1:10392/api/health',
      status: 'proxy_intercepted_unreachable',
      direct_reachable: true,
      direct_probe: { ok: true, reachable: true, http_status: 200, latency_ms: 1.4, error_code: null, summary: '本地后端健康检查响应正常（HTTP 200）。' },
      would_use_proxy: true,
      bypassed_by_no_proxy: false,
      intercepting_proxy: 'http://***@127.0.0.1:19999',
      intercepting_source: 'HTTP_PROXY',
      proxy_probe: { ok: false, reachable: false, http_status: null, latency_ms: 12.1, error_code: 'proxy_unreachable', summary: '无法连接到配置的代理端口（连接被拒绝或代理未运行）。' },
      message: '检测到本地回环地址（127.0.0.1）流量会被 HTTP_PROXY（http://***@127.0.0.1:19999）拦截。',
    },
    tun: {
      tun_detected: true,
      fake_ip_detected: true,
      localhost_hijacked: false,
      interfaces: ['Meta'],
      check_available: true,
      message: '检测到 Fake-IP（198.18.0.0/15）虚拟网段解析，当前可能处于 TUN 代理模式。',
    },
    target: {
      profile_id: 'prof_1',
      profile_name: 'DeepSeek',
      provider: 'deepseek',
      url: 'https://api.deepseek.com/v1',
      is_loopback: false,
      dns_class: 'fake_ip_198_18',
      effective_proxy: null,
      effective_proxy_source: 'direct',
      direct_probe: { ok: true, reachable: true, http_status: 404, latency_ms: 25.0, error_code: null, summary: '网络与协议握手可达（HTTP 404，未发送密钥或发起推理）。' },
      proxy_probe: null,
      status: 'tun_warning',
      message: '目标服务当前经 Fake-IP（198.18.0.0/15）TUN 通道可达（未发起模型推理）。',
    },
    tips: [
      '在系统环境变量或代理软件中将 127.0.0.1,localhost,::1 加入 NO_PROXY / 代理绕过列表，避免本机后端回环被不可达代理拦截。',
    ],
  }

  it('runs strictly read-only pre-check, renders redacted proxy interception & TUN diagnosis without invoking model inference', async () => {
    const request = vi.fn(async (path) => {
      if (path === '/settings') return { profiles: [sampleProfile], unavailable_profiles: [], presets: [], routing: { version: 1 } }
      if (path === '/chatgpt') return { accounts: [] }
      if (path === '/diagnostics/network') return interceptedReport
      return []
    })
    vi.stubGlobal('useAiApi', () => ({ request }))
    vi.stubGlobal('useSettingsDialog', () => ({ focusTarget: ref(''), openDialog: vi.fn() }))

    wrapper = mount(AiSettings, {
      props: { privacyMode: true },
      global: { stubs: { teleport: true, AiRouting: true } },
    })
    await flushPromises()

    // Initial mount does not fire diagnostics or inference calls.
    expect(request.mock.calls.some(([path]) => path === '/diagnostics/network')).toBe(false)

    await wrapper.get('[data-testid="ai-network-diag-target"]').setValue('prof_1')
    await wrapper.get('[data-testid="ai-network-diag-run"]').trigger('click')
    await flushPromises()

    const diagCall = request.mock.calls.find(([path]) => path === '/diagnostics/network')
    expect(diagCall).toBeTruthy()
    expect(diagCall[1]).toMatchObject({ method: 'POST', body: { profile_id: 'prof_1' }, signal: expect.any(AbortSignal) })
    expect(request.mock.calls.some(([path]) => path === '/test' || path === '/test/recognition')).toBe(false)

    const reportText = wrapper.get('[data-testid="ai-network-diag-report"]').text()
    expect(reportText).toContain('检测到代理拦截或连接异常')
    expect(reportText).toContain('被不可达代理拦截')
    expect(reportText).toContain('http://***@127.0.0.1:19999')
    expect(reportText).toContain('凭据已脱敏')
    expect(reportText).toContain('Meta')
    expect(reportText).toContain('NO_PROXY')
    expect(wrapper.get('[data-testid="ai-network-diag-target-result"] dd.privacy-blur').exists()).toBe(true)
  })

  it('cancels in-flight pre-check, discards late responses, and clears results on app lock or HTTP 423', async () => {
    let lockCb = null
    let resolveDiag = null
    let activeSignal = null
    const request = vi.fn(async (path, options = {}) => {
      if (path === '/settings') return { profiles: [sampleProfile], unavailable_profiles: [], presets: [], routing: { version: 1 } }
      if (path === '/chatgpt') return { accounts: [] }
      if (path === '/diagnostics/network') {
        activeSignal = options.signal
        return new Promise((resolve) => { resolveDiag = resolve })
      }
      return []
    })
    window.wechatDesktop = {
      onAppLockChanged: (cb) => { lockCb = cb; cb(false); return vi.fn() },
      onBackendChanging: () => vi.fn(),
    }
    vi.stubGlobal('useAiApi', () => ({ request }))
    vi.stubGlobal('useSettingsDialog', () => ({ focusTarget: ref(''), openDialog: vi.fn() }))

    wrapper = mount(AiSettings, {
      global: { stubs: { teleport: true, AiRouting: true } },
    })
    await flushPromises()

    // 1. User cancels in-flight pre-check -> AbortSignal aborts and stale response is ignored.
    await wrapper.get('[data-testid="ai-network-diag-run"]').trigger('click')
    expect(activeSignal.aborted).toBe(false)
    await wrapper.get('[data-testid="ai-network-diag-cancel"]').trigger('click')
    expect(activeSignal.aborted).toBe(true)
    resolveDiag(interceptedReport)
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-network-diag-report"]').exists()).toBe(false)

    // 2. Successful run then desktop app lock clears previous results & disables run button.
    request.mockImplementation(async (path) => {
      if (path === '/diagnostics/network') return interceptedReport
      if (path === '/settings') return { profiles: [sampleProfile], unavailable_profiles: [], presets: [], routing: { version: 1 } }
      return []
    })
    await wrapper.get('[data-testid="ai-network-diag-run"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-network-diag-report"]').exists()).toBe(true)

    lockCb(true)
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-network-diag-report"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="ai-network-diag-run"]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-testid="ai-network-diag-locked"]').text()).toContain('已锁定')

    // 3. Unlock and verify HTTP 423 surfaces explicit error without keeping stale report.
    lockCb(false)
    await flushPromises()
    request.mockImplementation(async (path) => {
      if (path === '/diagnostics/network') {
        const err = new Error('应用已锁定，请先在桌面端解锁')
        err.status = 423
        throw err
      }
      return []
    })
    await wrapper.get('[data-testid="ai-network-diag-run"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-network-diag-report"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="ai-network-diag-error"]').text()).toContain('应用已锁定')
  })
})
