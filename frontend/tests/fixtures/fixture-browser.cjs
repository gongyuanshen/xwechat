// No shared Chrome profile or fixed debug port. Playwright is optional.
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const path = require('node:path')
const { setTimeout: pause } = require('node:timers/promises')

async function nativeSession(values, output, result) {
  const profile = await fs.mkdtemp(path.join(output, 'isolated-profile-'))
  const child = spawn(values.browser, ['--headless', '--disable-gpu', '--no-first-run',
    '--disable-background-networking', '--disable-extensions', '--user-data-dir=' + profile, '--remote-debugging-port=0', 'about:blank'],
    { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] })
  result.browser_pid = child.pid
  child.stderr.on('data', data => { result.browser_stderr = ((result.browser_stderr || '') + data).slice(-8192) })
  let startupError, socket, id = 0
  child.on('error', error => { startupError = error })
  child.on('exit', (code, signal) => { result.browser_exit = { code, signal } })
  const close = async () => {
    socket?.close()
    if (!child.pid || result.browser_exit) return
    const stopped = once(child, 'exit', { signal: AbortSignal.timeout(5000) })
    child.kill()
    await stopped
  }
  try {
    // Only connect to the ephemeral browser endpoint written by this child.
    const deadline = Date.now() + 30000
    const portFile = path.join(profile, 'DevToolsActivePort')
    while (!(await fs.readdir(profile)).includes('DevToolsActivePort')) {
      if (startupError) throw startupError
      if (result.browser_exit || Date.now() >= deadline) throw new Error('No DevToolsActivePort in isolated profile: ' + profile)
      await pause(100)
    }
    const [port, browserPath] = (await fs.readFile(portFile, 'utf8')).trim().split(/\r?\n/)
    const host = '127.0.0.1:' + port
    const json = async name => {
      const response = await fetch('http://' + host + '/json/' + name, { redirect: 'error', signal: AbortSignal.timeout(5000) })
      if (!response.ok) throw new Error('Chrome discovery: ' + response.status)
      return response.json()
    }
    if ((await json('version')).webSocketDebuggerUrl !== 'ws://' + host + browserPath) throw new Error('Wrong browser endpoint')
    const page = (await json('list')).find(p => p.type === 'page' && p.url === 'about:blank')
    if (!page?.webSocketDebuggerUrl.startsWith('ws://' + host + '/devtools/page/')) throw new Error('Isolated page unavailable')
    socket = new WebSocket(page.webSocketDebuggerUrl)
    await once(socket, 'open', { signal: AbortSignal.timeout(5000) })
    const pending = new Map(), listeners = new Map()
    socket.onclose = event => {
      for (const { reject, timer, method } of pending.values()) {
        clearTimeout(timer)
        reject(new Error('Isolated browser disconnected during ' + method + ' (WebSocket ' + event.code + ')'))
      }
      pending.clear()
    }
    socket.onmessage = event => {
      const data = JSON.parse(event.data)
      if (!data.id) return listeners.get(data.method)?.(data.params)
      const waiter = pending.get(data.id)
      if (!waiter) return
      pending.delete(data.id)
      clearTimeout(waiter.timer)
      if (data.error) waiter.reject(new Error(JSON.stringify(data.error)))
      else waiter.resolve(data.result)
    }
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      if (socket.readyState !== WebSocket.OPEN) return reject(new Error('Browser closed before ' + method))
      const key = ++id
      const timer = setTimeout(() => { pending.delete(key); reject(new Error('CDP timeout: ' + method)) }, 15000)
      pending.set(key, { resolve, reject, timer, method })
      socket.send(JSON.stringify({ id: key, method, params }))
    })
    return { send, on: (event, listener) => listeners.set(event, listener), close: async () => {
      // A dead renderer cannot acknowledge Browser.close; keep the original failed operation.
      try {
        if (!result.browser_exit && socket.readyState === WebSocket.OPEN) await send('Browser.close')
      } finally { await close() }
    } }
  } catch (error) {
    await close()
    throw error
  }
}

module.exports = async function launch(values, output, result, confirm) {
  const fixture = new URL(values.fixture)
  if (fixture.protocol !== 'http:' || !['localhost', '127.0.0.1', '[::1]'].includes(fixture.hostname)) throw new Error('A local fixture URL is required')
  result.blocked_requests = []
  const block = href => {
    const url = new URL(href)
    if (url.origin === fixture.origin && !url.pathname.startsWith('/api/')) return false
    result.blocked_requests.push(href)
    return true
  }
  let session, close
  try {
    if (values.playwright) {
      const { chromium } = require(values.playwright)
      const browser = await chromium.launch({ headless: true, executablePath: values.browser })
      close = () => browser.close()
      const page = await browser.newPage({ serviceWorkers: 'block' })
      await page.route(/^https?:/, route => block(route.request().url()) ? route.abort() : route.continue())
      if (confirm) page.on('dialog', dialog => confirm(dialog.message()) ? dialog.accept() : dialog.dismiss())
      session = await page.context().newCDPSession(page)
    } else {
      session = await nativeSession(values, output, result)
      close = session.close
    }
    const send = session.send.bind(session)
    const on = session.on.bind(session)
    on('Runtime.exceptionThrown', ({ exceptionDetails }) => result.errors.push(exceptionDetails.exception?.description || exceptionDetails.text))
    await send('Page.enable')
    await send('Runtime.enable')
    if (!values.playwright) {
      if (confirm) on('Page.javascriptDialogOpening', ({ message }) => {
        send('Page.handleJavaScriptDialog', { accept: confirm(message) }).catch(error => result.errors.push(error.message))
      })
      on('Fetch.requestPaused', ({ request, requestId }) => {
        const blocked = block(request.url)
        void send(blocked ? 'Fetch.failRequest' : 'Fetch.continueRequest', { requestId, ...(blocked ? { errorReason: 'BlockedByClient' } : {}) })
          .catch(error => result.errors.push(error.message))
      })
      await send('Fetch.enable', { patterns: [{ urlPattern: 'http*', requestStage: 'Request' }] })
    }
    const evaluate = async expression => {
      const data = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
      if (data.exceptionDetails) throw new Error(JSON.stringify(data.exceptionDetails))
      return data.result.value
    }
    const wait = async expression => {
      for (let i = 0; i < 100; i++) { if (await evaluate(expression)) return; await pause(100) }
      throw new Error('Condition failed: ' + expression)
    }
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()')
    return { send, on, close, evaluate, wait, click }
  } catch (error) {
    await close?.()
    throw error
  }
}
