// Real Chromium/Electron + Nuxt acceptance on disposable profiles. Snapshot changes
// go through the fixture or watcher, not through injected responses or manual refresh.
const assert = require('node:assert/strict')
const { createWriteStream } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')
const { finished } = require('node:stream/promises')
const { parseArgs } = require('node:util')
const { setTimeout: sleep } = require('node:timers/promises')

const account = 'wxid_c1bench', peer = 'wxid_c1bench_peer', baseline = 'synthetic baseline row'
const marker = /^synthetic live row [1-9]\d*$/
const timeout = 60_000

// Observe the actual text bubble after layout. A DOM insertion in a hidden
// pane or a row outside its scroll viewport is not a visible result. This is
// a browser-side visibility timestamp, not a claim about physical scan-out.
function observeRows() {
  const seen = Object.create(null)
  window.__c1VisibleRows = seen
  let queued = false
  function sample() {
    queued = false
    if (document.visibilityState !== 'visible') return
    for (const bubble of document.querySelectorAll('[data-msg-id] .msg-bubble')) {
      const text = bubble.textContent.trim()
      if (seen[text] || !/^synthetic (?:baseline row|live row [1-9]\d*)$/.test(text)) continue
      const range = document.createRange()
      range.selectNodeContents(bubble)
      for (const rect of range.getClientRects()) {
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2
        if (!rect.width || !rect.height || x < 0 || x >= innerWidth || y < 0 || y >= innerHeight) continue
        const hit = document.elementFromPoint(x, y)
        if (!hit || !bubble.contains(hit)) continue
        const id = bubble.closest('[data-msg-id]').getAttribute('data-msg-id')
        if (id) seen[text] = { id, epoch_ms: performance.timeOrigin + performance.now() }
        break
      }
    }
  }
  function schedule() {
    if (!queued) { queued = true; requestAnimationFrame(sample) }
  }
  new MutationObserver(schedule).observe(document, { childList: true, subtree: true, characterData: true, attributes: true })
  addEventListener('scroll', schedule, true)
  addEventListener('resize', schedule)
  document.addEventListener('visibilitychange', schedule)
}

async function desktopFixture(values, count) {
  const repo = path.resolve(__dirname, '..')
  const packaged = Boolean(values['packaged-fixture'])
  const executable = await fs.realpath(values['packaged-fixture'] || values.electron)
  if (packaged) {
    const tmp = await fs.realpath(path.join(repo, 'tmp'))
    const relative = path.relative(tmp, executable).split(path.sep)
    assert.ok(relative.length === 4 && relative[0].startsWith('b6-packaged-') &&
      relative.slice(1).join('/') === 'electron/win-unpacked/xwechat.exe', 'Use a staged B6 fixture, not the installed app')
    const { createRequire } = require('node:module')
    const asar = createRequire(path.join(repo, 'desktop/package.json'))('@electron/asar')
    const archive = path.join(path.dirname(executable), 'resources', 'app.asar')
    const entry = 'packaged_lock_fixture_entry.cjs'
    assert.equal(JSON.parse(asar.extractFile(archive, 'package.json')).main, entry, 'The ASAR must use the disposable-profile entry')
    assert.deepEqual(asar.extractFile(archive, entry), await fs.readFile(path.join(__dirname, entry)))
  } else {
    assert.equal(executable, await fs.realpath(path.join(repo, 'desktop/node_modules/electron/dist/electron.exe')),
      'Use the checkout’s Electron, not the installed app')
  }
  const manifest = await fs.realpath(values['desktop-fixture'])
  const root = path.dirname(manifest)
  assert.ok(path.basename(root).startsWith('xwechat-c1-chat-') && path.basename(manifest) === 'desktop-fixture.json')
  const fixture = JSON.parse(await fs.readFile(manifest, 'utf8'))
  assert.equal(fixture.wal, `${account}/db_storage/message/message_0.db-wal`)
  assert.deepEqual(fixture.commits, Array.from({ length: count }, (_, i) => `committed-${i + 1}.wal`))
  if (!values.notifications) {
    for (const file of fixture.commits) assert.ok((await fs.lstat(path.join(root, file))).isFile())
  }
  const wal = path.join(root, fixture.wal)
  assert.equal(await fs.realpath(path.dirname(wal)), path.dirname(wal))
  assert.equal(Boolean(fixture.secondary), Boolean(values.popouts))
  if (fixture.secondary) {
    const { secondary } = fixture
    assert.equal(secondary.account, `${account}second`)
    assert.equal(secondary.wal, `secondary/${secondary.account}/db_storage/message/message_0.db-wal`)
    assert.equal(secondary.commit, 'secondary-committed.wal')
    secondary.wal = path.join(root, secondary.wal)
    secondary.commit = path.join(root, secondary.commit)
    assert.equal(await fs.realpath(path.dirname(secondary.wal)), path.dirname(secondary.wal))
    assert.ok((await fs.lstat(secondary.commit)).isFile())
  }
  return { ...fixture, repo, root, executable, packaged, wal }
}

async function launchDesktop(electron, fixture, port, notifications, wrappedGpu) {
  const { repo, root, ui, executable, packaged } = fixture
  const data = path.join(root, 'data'), output = path.join(root, 'output')
  const appData = path.join(root, 'electron-app-data')
  const profile = path.join(appData, packaged ? 'xwechat' : 'wechat-data-analysis-desktop')
  await fs.mkdir(appData)
  await fs.mkdir(profile)
  const settings = notifications ? { enabled: true, style: 'popup', popupPosition: 'top-right', popupDurationMs: 30000,
    hideBodyInBlurMode: true } : { enabled: false }
  if (notifications || fixture.secondary) Object.assign(settings, { mode: 'blacklist', blacklist: [`${fixture.peer}_decoy`] })
  await fs.writeFile(path.join(profile, 'desktop-settings.json'), JSON.stringify({ notifications: settings }), { flag: 'wx' })
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !name.toUpperCase().startsWith('WECHAT_TOOL_') &&
    !['ELECTRON_START_URL', 'ELECTRON_RUN_AS_NODE', 'WECHAT_DESKTOP_DEBUG', 'NODE_OPTIONS'].includes(name.toUpperCase())))
  Object.assign(env, { WECHAT_TOOL_PORT: port, WECHAT_TOOL_HOST: '127.0.0.1', WECHAT_TOOL_DATA_DIR: data,
    WECHAT_TOOL_OUTPUT_DIR: output, WECHAT_TOOL_ENV_FILE: path.join(root, 'backend.env') })
  const args = [`--user-data-dir=${profile}`]
  const cache = path.join(root, 'electron-cache')
  if (packaged) {
    const temp = path.join(root, 'electron-temp')
    await fs.mkdir(data, { recursive: true })
    await fs.mkdir(cache)
    await fs.mkdir(temp)
    for (const name of Object.keys(env)) if (['TEMP', 'TMP'].includes(name.toUpperCase())) delete env[name]
    Object.assign(env, { WECHAT_TOOL_ACCEPTANCE_ROOT: root, TEMP: temp, TMP: temp })
  } else {
    // main.cjs derives userData and sessionData from appData before taking its instance lock.
    const wrapper = path.join(root, 'launch-electron.cjs')
    const captureProbe = wrappedGpu ? require('./verify_wrapped_gpu.cjs').mainProcessProbe : ''
    // Keep this synthetic input exercise away from the operator's keyboard.
    const isolatedInput = fixture.unified ? `require('electron').app.on('browser-window-created', (_, win) => {
      win.setFocusable(false)
      win.webContents.setBackgroundThrottling(false)
      win.once('show', () => win.setPosition(-12000, -12000))
    });\n` : ''
    await fs.writeFile(wrapper, `require('electron').app.setPath('appData', ${JSON.stringify(appData)});\n` + isolatedInput + captureProbe +
      `require(${JSON.stringify(path.join(repo, 'desktop/src/main.cjs'))});\n`, { flag: 'wx' })
    args.push(wrapper)
    Object.assign(env, { WECHAT_TOOL_STATIC_UI: '1', WECHAT_TOOL_UI_DIR: ui, WECHAT_TOOL_BACKEND_STARTUP_TIMEOUT_MS: '90000',
      UV_NO_SYNC: '1', UV_OFFLINE: '1', UV_NO_ENV_FILE: '1', UV_PROJECT_ENVIRONMENT: path.join(repo, '.venv'),
      PYTHONDONTWRITEBYTECODE: '1' })
    if (wrappedGpu) {
      for (const name of Object.keys(env)) {
        if (['ELECTRON_ENABLE_GPU', 'ELECTRON_DISABLE_GPU'].includes(name.toUpperCase())) delete env[name]
      }
      if (wrappedGpu === 'enabled') env.ELECTRON_ENABLE_GPU = '1'
    }
  }
  const startupTimeout = packaged ? 195_000 : 90_000
  const options = { executablePath: executable, cwd: packaged ? path.dirname(executable) : path.join(repo, 'desktop'),
    args, env, timeout: startupTimeout }
  const application = await electron.launch(options)
  return { application, profile, output, options, cache, startupTimeout }
}

async function main() {
  const { values } = parseArgs({ options: {
    app: { type: 'string' }, output: { type: 'string' }, playwright: { type: 'string' },
    browser: { type: 'string' }, electron: { type: 'string' }, 'packaged-fixture': { type: 'string' }, 'desktop-fixture': { type: 'string' },
    revisions: { type: 'string', default: '1' }, notifications: { type: 'boolean' }, popouts: { type: 'boolean' },
    details: { type: 'boolean' }, matters: { type: 'boolean' }, interactions: { type: 'boolean' },
    diagnostics: { type: 'boolean' }, 'folder-export': { type: 'boolean' },
    'windows-lock-policy': { type: 'boolean' },
    'app-lock': { type: 'boolean' }, 'connection-key': { type: 'boolean' }, 'shell-hotkey': { type: 'boolean' }, 'minutes-search': { type: 'boolean' },
    'wrapped-gpu': { type: 'string' }, 'source-contention': { type: 'boolean' }, 'move-output': { type: 'boolean' },
  } })
  assert.ok(values.app && values.output, 'Specify --app http://127.0.0.1:<port> and --output <new-directory>')
  const app = new URL(values.app)
  assert.ok(app.protocol === 'http:' && app.hostname === '127.0.0.1' && app.port &&
    !app.username && !app.password && app.pathname === '/' && !app.search && !app.hash, 'Expected a loopback fixture origin with a port')
  const count = Number(values.revisions)
  assert.ok(Number.isSafeInteger(count) && count > 0, '--revisions must be a positive integer')
  const output = path.resolve(values.output)
  const packaged = Boolean(values['packaged-fixture']), isDesktop = Boolean(values.electron || packaged)
  assert.ok(!(packaged && values.electron) && isDesktop === Boolean(values['desktop-fixture']) && !(values.browser && isDesktop),
    'Electron requires its isolated fixture manifest and cannot be combined with --browser')
  const twoCommits = ['notifications', 'popouts', 'details', 'diagnostics']
  const oneCommit = ['connection-key', 'shell-hotkey', 'minutes-search', 'wrapped-gpu', 'source-contention', 'move-output']
  const modes = [...twoCommits, ...oneCommit, 'app-lock', 'folder-export', 'matters', 'interactions'].filter(name => values[name] !== undefined)
  assert.ok(modes.length <= 1, 'Use a separate fixture for each acceptance mode')
  const [selected] = modes
  assert.ok(!packaged || ['app-lock', 'notifications', 'popouts'].includes(selected), 'The wrapped package only supports B1, B2 or B6')
  if (twoCommits.includes(selected)) assert.ok(isDesktop && count === 2, '--' + selected + ' requires Electron and two commits')
  if (oneCommit.includes(selected)) assert.ok(values.electron && count === 1, '--' + selected + ' requires source Electron and one commit')
  if (selected === 'wrapped-gpu') assert.ok(['default', 'enabled'].includes(values[selected]), 'Invalid GPU mode')
  if (selected === 'folder-export') assert.ok(values.electron, 'C2 folder export requires source Electron')
  if (selected === 'app-lock') assert.ok(isDesktop && count === 1, 'B6 requires Electron and one commit')
  if (values['windows-lock-policy']) assert.ok(selected === 'app-lock' && values.electron, 'Windows policy requires B6 source Electron')
  if (selected === 'matters') assert.ok(values.browser, 'B4 is browser-only')
  if (selected === 'interactions') assert.ok(values.browser && count === 1, 'A1/A4/A5 require --browser and --revisions 1')
  async function control(name, method) {
    const response = await fetch(new URL(name, app), { method, redirect: 'error', signal: AbortSignal.timeout(timeout) })
    assert.ok(response.ok, `Fixture ${method} ${name} returned HTTP ${response.status}`)
    return response.json()
  }
  async function downloadZip(id) {
    const url = new URL('/api/chat/exports/' + id + '/download?account=' + account, app)
    const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(timeout) })
    assert.equal(response.status, 200)
    return Buffer.from(await response.arrayBuffer())
  }
  console.log('Checking synthetic fixture identity')
  const fixture = isDesktop ? await desktopFixture(values, count) : await control('/__c1_fixture', 'GET')
  assert.ok(fixture.account === account && fixture.peer === peer, 'Not the isolated C1 fixture')
  await fs.mkdir(output, { recursive: false })
  const runtime = packaged ? 'wrapped_package' : 'source_electron'
  const mode = values.interactions ? 'real_chromium_a_interactions'
    : values.matters ? 'real_chromium_b4_matters' : values.notifications ? `${runtime}_b1_popup` : values.popouts ? `${runtime}_b2_popout`
    : values.details ? 'source_electron_b3_details' : values.diagnostics ? 'source_electron_b5_diagnostics'
    : values['folder-export'] ? 'source_electron_c2_folder_export'
    : values['windows-lock-policy'] ? 'source_electron_b6_windows_lock_policy'
    : values['app-lock'] ? `${runtime}_b6_app_lock`
    : values['connection-key'] ? 'source_electron_b5_connection_key'
    : values['shell-hotkey'] ? 'source_electron_b2_windows_global_shortcut'
    : values['minutes-search'] ? 'source_electron_c2_type_only_minutes'
    : values['wrapped-gpu'] ? `source_electron_c2_wrapped_gpu_${values['wrapped-gpu']}`
    : values['source-contention'] ? 'source_electron_c1_source_contention'
    : values['move-output'] ? 'source_electron_c1_c2_output_migration'
    : values.electron ? 'source_electron_nuxt_synthetic_wal' : 'real_chromium_nuxt_synthetic_wal'
  const report = { mode,
    app: app.origin, account, peer, source_bytes: fixture.source_bytes,
    status: 'failed', sse: [], statusReads: [], messageReads: [], manualRefreshRequests: 0,
    pageErrors: [], protocolErrors: [], consoleErrors: [], httpErrors: [], failedRequests: [], samples: [] }
  let browser, desktop, desktopLog, desktopLogDone, page, closing = false
  function clean() {
    assert.equal(report.pageErrors.length, 0, report.pageErrors.join('; '))
    assert.equal(report.protocolErrors.length, 0, report.protocolErrors.join('; '))
    assert.equal(report.manualRefreshRequests, 0, 'The app requested a manual snapshot check')
    // The fixture has no portraits; the live UI renders its standard placeholder.
    assert.deepEqual(report.httpErrors.filter(row => row.path !== '/api/chat/avatar' || row.status !== 404),
      report.unified ? [report.unified.rejectedSource] : [])
  }
  async function wait(label, predicate, checkUi = true) {
    const deadline = Date.now() + timeout
    do {
      if (checkUi) clean()
      const result = await predicate()
      if (result) return result
      await sleep(25)
    } while (Date.now() < deadline)
    throw new Error(`Timed out waiting for ${label}`)
  }
  async function readFixtureReceipt(file) {
    const receipt = path.join(fixture.root, file)
    return wait(`fixture receipt ${file}`, async () => {
      try {
        const reply = JSON.parse(await fs.readFile(receipt, 'utf8'))
        assert.ok(reply && typeof reply === 'object' && !Array.isArray(reply), `Invalid fixture receipt: ${file}`)
        return reply
      }
      catch (error) { if (error.code === 'ENOENT') return false; throw error }
    })
  }
  async function publishFixture(index) {
    console.log(`C1 fixture publish ${index}`)
    const commit = await readFixtureReceipt(`commit-receipt-${index}.json`)
    if (commit.error) throw new Error(`Fixture publication ${commit.revision} failed: ${commit.error}`)
    return commit
  }
  async function closeDesktop() {
    if (!desktop?.application) return
    // Playwright removes the application handle on early exit. Keep the child from launch.
    const electron = desktop.process
    const exited = electron.exitCode !== null || electron.signalCode !== null
    const started = performance.now()
    if (!exited) await desktop.application.close()
    desktop.application = null
    await wait('desktop backend port to close', async () => {
      try { await fetch(new URL('/api/health', app), { signal: AbortSignal.timeout(500) }); return false }
      catch (error) { if (error.cause?.code === 'ECONNREFUSED') return true; throw error }
    }, false)
    // A forced backend kill also closes the port and can leave Electron reporting success.
    const log = await fs.readFile(path.join(desktop.profile, 'desktop-main.log'), 'utf8')
    const starts = log.match(/\[main\] backend spawned pid=/g) || []
    const exits = [...log.matchAll(/\[backend\] exited code=(\S+) signal=(\S+)/g)]
    if (report.desktop) report.desktop.backendExits = exits.map(m => ({ code: m[1], signal: m[2] }))
    assert.ok(starts.length, 'missing backend start log')
    assert.equal(exits.length, starts.length, 'missing backend exit log')
    for (const exit of exits) assert.deepEqual(exit.slice(1), ['0', 'null'], `unclean backend shutdown: ${exit[0]}`)
    assert.doesNotMatch(log, /\[main\] stopBackend pid=/, 'forced backend stop during normal quit')
    assert.deepEqual([electron.exitCode, electron.signalCode], [0, null], 'unclean Electron shutdown')
    assert.ok(!exited, 'Electron exited before the requested quit')
    if (report.desktop) {
      report.desktop.backendClosed = true
      report.desktop.quitMs ??= []
      report.desktop.quitMs.push(Math.round(performance.now() - started))
    }
  }
  function captureDesktopLog() {
    const proc = desktop.application.process()
    desktop.process = proc
    for (const stream of [proc.stdout, proc.stderr]) stream?.on('data', data => desktopLog.write(data))
  }
  function recordRequestFailure(request) {
    const url = new URL(request.url())
    if (url.origin === app.origin) report.failedRequests.push({
      path: url.pathname, method: request.method(), reason: request.failure().errorText, closing, epoch_ms: Date.now()
    })
  }
  try {
    const { chromium, _electron } = require(values.playwright || 'playwright')
    const reopen = async () => {
      closing = true
      await closeDesktop()
      desktop.application = await _electron.launch(desktop.options)
      report.desktop.backendClosed = false
      captureDesktopLog()
      desktop.application.context().on('requestfailed', recordRequestFailure)
      closing = false
      return desktop.application
    }
    let context
    if (isDesktop) {
      console.log(`Launching ${packaged ? 'the wrapped package' : 'source Electron'} on a disposable profile`)
      desktopLog = createWriteStream(path.join(output, 'desktop.log'), { flags: 'wx' })
      desktopLogDone = finished(desktopLog)
      desktop = await launchDesktop(_electron, fixture, app.port, values.notifications, values['wrapped-gpu'])
      captureDesktopLog()
      report.desktop = await desktop.application.evaluate(({ app }) => ({ profile: app.getPath('userData'),
        session: app.getPath('sessionData'), cache: app.getPath('userCache'), appPath: app.getAppPath(),
        electron: process.versions.electron, chrome: process.versions.chrome, packaged: app.isPackaged, pid: process.pid }))
      assert.deepEqual([report.desktop.profile, report.desktop.session], [desktop.profile, desktop.profile])
      assert.equal(report.desktop.packaged, packaged)
      if (packaged) {
        assert.equal(report.desktop.cache, desktop.cache)
        assert.equal(report.desktop.appPath, path.join(path.dirname(fixture.executable), 'resources', 'app.asar'))
      }
      page = await desktop.application.firstWindow({ timeout: desktop.startupTimeout })
      context = desktop.application.context()
      const accounts = await control('/api/chat/accounts', 'GET')
      if (fixture.unified) assert.equal(fixture.unified.second, account + 'second')
      const expectedAccounts = fixture.secondary || fixture.unified ? [account, account + 'second'] : [account]
      assert.deepEqual(accounts.accounts, expectedAccounts, 'Desktop backend is not using the fixture accounts')
      if (fixture.secondary) {
        assert.deepEqual(accounts.switchableAccounts, expectedAccounts)
        assert.equal(accounts.defaultSwitchableAccount, account)
        assert.deepEqual(accounts.accountInfos.map(info => [info.account, info.dbKeyPresent, info.imageKeyPresent]),
          expectedAccounts.map(name => [name, true, false]))
      }
    } else {
      console.log('Launching Chromium for the isolated chat page')
      browser = await chromium.launch({ headless: true, timeout: 15_000,
        ...(values.browser ? { executablePath: values.browser } : {}) })
      report.browser = browser.version()
      context = await browser.newContext({ viewport: { width: 1360, height: 900 }, locale: 'zh-CN' })
      page = await context.newPage()
    }
    if (values['connection-key']) {
      report.connectionKey = await require('./verify_connection_key.cjs')({ page, fixture, control, app, output, timeout })
      report.status = 'passed'
      console.log(`Validated source Electron saved-key wizard: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values['wrapped-gpu']) {
      report.wrapped = await require('./verify_wrapped_gpu.cjs').measure({
        application: desktop.application, page, fixture, app, control, output, mode: values['wrapped-gpu'],
      })
      if (report.wrapped.renderer.error) throw Error(report.wrapped.renderer.error)
      assert.deepEqual(report.wrapped.gone, [], 'GPU or renderer process exited during the wrapped check')
      report.status = 'passed'
      console.log(`Measured ${values['wrapped-gpu']} annual-report rendering: ${path.join(output, 'browser.json')}`)
      return
    }
    await context.addInitScript(observeRows)
    if (values.interactions) {
      report.sendAttempts = 0
      await page.route(/\/api\/chat\/send(?:[/?]|$)/, route => {
        if (route.request().method() === 'GET') return route.continue()
        report.sendAttempts++
        return route.abort()
      })
    }
    page.on('pageerror', error => report.pageErrors.push(error.message))
    page.on('console', event => { if (event.type() === 'error') report.consoleErrors.push(event.text().slice(0, 300)) })
    context.on('requestfailed', recordRequestFailure)
    const streamPath = '/api/decrypt/snapshot-refresh/events'
    const cdp = await context.newCDPSession(page)
    const streams = new Map()
    cdp.on('Network.requestWillBeSent', event => {
      const url = new URL(event.request.url)
      if (url.origin !== app.origin) return
      if (url.pathname === '/api/decrypt/snapshot-refresh/once' && event.request.method === 'POST') report.manualRefreshRequests++
      if (url.pathname === streamPath && url.searchParams.get('account') === account) {
        streams.set(event.requestId, { offset_ms: 1000 * (event.wallTime - event.timestamp), connected: false })
      }
    })
    cdp.on('Network.responseReceived', event => {
      const stream = streams.get(event.requestId)
      if (!stream) return
      if (values['app-lock'] && event.response.status === 423) return
      if (event.response.status !== 200 || event.response.mimeType !== 'text/event-stream') {
        report.protocolErrors.push('Account SSE did not respond with HTTP 200 text/event-stream')
      } else stream.connected = true
    })
    cdp.on('Network.eventSourceMessageReceived', event => {
      const stream = streams.get(event.requestId)
      if (!stream || event.eventName !== 'snapshot_changed') return
      try {
        const { account: owner, sequence } = JSON.parse(event.data)
        assert.ok(stream.connected && owner === account && Number.isSafeInteger(sequence) && sequence >= 0)
        stream.frame = { sequence, epoch_ms: stream.offset_ms + 1000 * event.timestamp }
        report.sse.push(stream.frame)
      } catch (error) { report.protocolErrors.push(error.message) }
    })
    await cdp.send('Network.enable')
    page.on('response', async response => {
      const url = new URL(response.url())
      if (closing || url.origin !== app.origin) return
      let lockFailure
      if (values['app-lock'] && response.status() === 423) {
        try {
          const { code } = await response.json()
          if (code === 'APP_LOCK_LOCKED' || code === 'APP_LOCK_STARTUP_PENDING') return
          lockFailure = { code }
        } catch (error) {
          if (response.request().failure()?.errorText === 'net::ERR_ABORTED') return
          lockFailure = { readError: error.message }
        }
      }
      if (response.status() >= 400) report.httpErrors.push({ path: url.pathname, status: response.status(), ...lockFailure })
      if (url.searchParams.get('account') !== account) return
      const status = url.pathname === '/api/decrypt/snapshot-refresh/status'
      const messages = url.pathname === '/api/chat/messages' && url.searchParams.get('username') === peer
      if (!status && !messages) return
      const epoch_ms = Date.now()
      try {
        assert.ok(response.ok(), `${url.pathname}: HTTP ${response.status()}`)
        const body = await response.json()
        assert.equal(body.account, account)
        if (status) {
          if (body.error) throw new Error(`Refresh failed in ${body.error.stage}: ${body.error.message}`)
          report.statusReads.push({ epoch_ms, revision: body.revision, generation: body.generation,
            archive_generation: body.archive_generation, phase: body.phase, enabled: body.enabled, running: body.running,
            probe_interval_seconds: body.probe_interval_seconds,
            ...(values['source-contention'] ? { source_busy: body.source_busy, request_id: body.request_id,
              completed_request_id: body.completed_request_id } : {}) })
        } else {
          assert.ok(body.status === 'success' && body.username === peer && Array.isArray(body.messages))
          report.messageReads.push({ epoch_ms, generation: body.snapshotGeneration,
            markers: body.messages.filter(m => m.content === baseline || marker.test(m.content)).map(m => ({ message: m.content, id: String(m.id) })) })
        }
      } catch (error) {
        // The page intentionally aborts superseded reads; no aborted response can satisfy an assertion.
        if (!closing && response.request().failure()?.errorText !== 'net::ERR_ABORTED') report.protocolErrors.push(`${url.pathname}: ${error.message}`)
      }
    })
    const visible = text => page.evaluate(text => window.__c1VisibleRows[text], text)
    const ready = (s, gen) => s.generation === gen && s.archive_generation === gen && s.enabled && !s.running && s.phase === 'waiting'
    const document = await page.goto(new URL(`/chat/${peer}`, app).href, { waitUntil: 'domcontentloaded', timeout })
    report.document_status = document?.status()
    assert.equal(report.document_status, 200, 'The direct chat link must return a successful document')
    if (desktop) {
      report.preload = await page.evaluate(async () => ({ brand: window.wechatDesktop.__brand,
        output: await window.wechatDesktop.getOutputDir(), port: await window.wechatDesktop.getBackendPort() }))
      assert.deepEqual(report.preload, { brand: 'xwechat', output: desktop.output, port: Number(app.port) })
    }
    console.log('Waiting for the real chat window and first SSE frame')
    await wait('baseline chat row and first account SSE frame', async () => report.sse.length && await visible(baseline))
    const first = await visible(baseline)
    const baseWindow = await wait('baseline chat API window', () => report.messageReads.find(r =>
      r.markers.some(m => m.message === baseline && m.id === first.id)))
    if (values['source-contention']) {
      const busy = await wait('native SQLite PENDING lock in the live status', () => report.statusReads.find(s => s.phase === 'source_busy'))
      assert.deepEqual([busy.revision, busy.generation, busy.enabled, busy.running, busy.source_busy?.stage],
        [1, baseWindow.generation, true, false, 'source_probe'])
      assert.match(busy.source_busy.message, /lock is busy at byte 1073741824/)
      assert.ok(busy.request_id > busy.completed_request_id, 'Startup must not acknowledge the blocked check')
      const notice = page.getByRole('status').filter({ hasText: '微信数据库暂时被占用，正在等待继续同步。' })
      await notice.waitFor({ state: 'visible', timeout })
      const sequenceBeforeRelease = report.sse.at(-1).sequence
      const commit = await publishFixture(1)
      assert.equal(commit.revision, 2)
      assert.equal(commit.message, 'synthetic live row 1')
      assert.ok(Number.isFinite(commit.epoch_ms))
      const stillBusy = await wait('a fresh busy poll after source WAL commit', () => report.statusReads.find(
        s => s.epoch_ms > commit.epoch_ms && s.phase === 'source_busy'))
      const old = page.locator('.msg-bubble').getByText(baseline, { exact: true })
      assert.ok(await old.isVisible() && await notice.isVisible(), 'Previous chat and waiting message must remain visible')
      assert.deepEqual([stillBusy.revision, stillBusy.generation, stillBusy.request_id, stillBusy.completed_request_id],
        [busy.revision, busy.generation, busy.request_id, busy.completed_request_id])
      assert.equal(report.sse.at(-1).sequence, sequenceBeforeRelease, 'SSE advanced before the source lock was released')
      assert.equal(await visible(commit.message), undefined, 'The new row appeared during contention')
      await page.screenshot({ path: path.join(output, 'source-busy.png') })

      console.log('C1 fixture release lock')
      const release = await readFixtureReceipt('source-unlocked.json')
      assert.ok(Number.isFinite(release.epoch_ms) && release.epoch_ms > commit.epoch_ms)
      const published = await wait('automatic publication and archive after native unlock', () => report.statusReads.find(
        s => s.revision === commit.revision && s.generation && ready(s, s.generation)))
      assert.notEqual(published.generation, busy.generation)
      assert.deepEqual([published.request_id, published.completed_request_id, published.source_busy],
        [busy.request_id, busy.request_id, null])
      const sse = await wait('post-unlock account SSE', () => report.sse.find(
        event => event.sequence > sequenceBeforeRelease && event.epoch_ms >= release.epoch_ms - 1))
      const dom = await wait('new row in the live chat', () => visible(commit.message))
      assert.ok(dom.epoch_ms >= release.epoch_ms - 1, 'The new row predates native unlock')
      const read = await wait('new row in the matching chat API generation', () => report.messageReads.find(r =>
        r.generation === published.generation && r.markers.some(m => m.message === commit.message && m.id === dom.id)))
      await notice.waitFor({ state: 'hidden', timeout })
      await page.screenshot({ path: path.join(output, 'source-recovered.png') })
      report.contention = { before: busy, committedWhileBusy: commit, stillBusy, releasedAtMs: release.epoch_ms,
        sequenceBeforeRelease, sse, published, message: { ...dom, generation: read.generation }, waitingNoticeCleared: true }
      clean()
      report.status = 'passed'
      console.log(`Validated source Electron SQLite contention recovery: ${path.join(output, 'browser.json')}`)
      return
    }
    const initial = await wait('initial archive and idle continuous watcher', () => report.statusReads.find(s => ready(s, baseWindow.generation)))
    report.baseline = { ...first, revision: initial.revision, generation: baseWindow.generation }
    if (values.interactions) {
      report.interactions = {}
      await require('./verify_chat_interactions.cjs')({ page, fixture, output, report: report.interactions })
      assert.equal(report.sendAttempts, 0, 'Composing and switching drafts must not submit anything')
      clean()
      report.status = 'passed'
      console.log('Validated A1/A4/A5 draft and conversation controls')
      return
    }
    if (values.matters) {
      report.matters = {}
      await require('./verify_chat_matter_reminders.cjs')({ page, fixture, wait, control, app, output, report })
      clean()
      report.status = 'passed'
      console.log(`Validated local matter reminders: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values.notifications) {
      report.notifications = {}
      await require('./verify_chat_notification_popup.cjs')({ application: desktop.application, page, fixture, wait, control,
        output, initial, visible, ready, report })
      clean()
      report.status = 'passed'
      console.log(`Validated ${mode}: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values.popouts) {
      report.popouts = {}
      await require('./verify_chat_session_popout.cjs')({ application: desktop.application, page, fixture, wait, control,
        app, output, initial, visible, ready, report, mainCdp: cdp, publishFixture })
      clean()
      report.status = 'passed'
      console.log(`Validated ${mode}: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values.details) {
      report.details = {}
      await require('./verify_chat_session_details.cjs')({ page, fixture, wait, control, app, output, initial, ready, report, publishFixture })
      clean()
      report.status = 'passed'
      console.log(`Validated source Electron conversation details: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values.diagnostics) {
      report.diagnostics = {}
      await require('./verify_chat_diagnostics.cjs')({ application: desktop.application, page, fixture, wait, control,
        output, initial, visible, ready, report })
      clean()
      report.status = 'passed'
      console.log(`Validated source Electron diagnostics and performance capture: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values['folder-export']) {
      report.folderExport = await require('./verify_chat_folder_export.cjs')({ page, fixture, control, output })
      clean()
      report.status = 'passed'
      console.log(`Validated source Electron native folder export: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values['app-lock']) {
      await require('./verify_chat_application_lock.cjs')({ application: desktop.application, page, fixture, wait,
        app, output, initial, report, publish: publishFixture, reopen, exerciseMemory: !packaged,
        windowsPolicy: values['windows-lock-policy'] && { desktop, electron: _electron, fixture } })
      clean()
      assert.deepEqual(report.failedRequests.filter(row => !row.closing && row.reason !== 'net::ERR_ABORTED'), [],
        'Unexpected request failures during application lock or maintenance')
      report.status = 'passed'
      console.log(`Validated ${packaged ? 'wrapped packaged' : 'source Electron'} application lock: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values['shell-hotkey']) {
      report.shellHotkey = {}
      await require('./verify_windows_b2_hotkey.cjs')({ desktop, page, fixture, wait,
        app, output, electron: _electron, reopen, evidence: report.shellHotkey })
      clean()
      report.status = 'passed'
      console.log(`Validated Windows shortcut dispatch: ${path.join(output, 'browser.json')}`)
      return
    }
    if (values['minutes-search']) {
      report.minutesSearch = await require('./verify_chat_minutes_search.cjs')({ page, fixture, app, output, desktop })
      if (fixture.unified) {
        report.unified = await require('./verify_unified_ai.cjs')({ page, fixture, app, output, desktop })
      }
      clean()
      report.status = 'passed'
      console.log(`Generated documents for the type-only search: ${path.join(output, 'browser.json')}`)
      return
    }
    // An avatar under the stationary pointer can open a card over the next timed bubble.
    await page.mouse.move(2, 2)
    await page.locator('.chat-contact-card').waitFor({ state: 'hidden', timeout })
    let revision = initial.revision
    assert.ok(Number.isFinite(initial.probe_interval_seconds) && initial.probe_interval_seconds > 0, 'Missing watcher probe interval')
    const idleDelays = [.04, .29, .52, .74, .89].map(fraction => Math.round(fraction * initial.probe_interval_seconds * 1000))
    for (let i = 0; i < count; i++) {
      const idle_delay_ms = idleDelays[i % idleDelays.length]
      await sleep(idle_delay_ms)
      const lastSeq = report.sse.at(-1).sequence
      const request_epoch_ms = Date.now()
      let commit
      if (desktop) {
        const state = await control(`/api/decrypt/snapshot-refresh/status?account=${account}`, 'GET')
        assert.ok(ready(state, state.generation) && state.revision === revision, 'Desktop watcher is not ready for this fixture commit')
        commit = await publishFixture(i + 1)
      } else commit = await control('/__c1_fixture/commit', 'POST')
      if (commit.error) throw new Error(`Fixture publication ${commit.revision} failed: ${commit.error}`)
      assert.ok(Number.isFinite(commit.epoch_ms) && commit.message === `synthetic live row ${i + 1}`
        && commit.revision === revision + 1 && Number.isSafeInteger(commit.sharing_conflicts) && commit.sharing_conflicts >= 0,
        'Invalid commit receipt')
      assert.ok(!report.samples.some(row => row.message === commit.message), 'Fixture reused a message marker')
      const dom = await wait(`visible row for revision ${commit.revision}`, () => visible(commit.message))
      const status = await wait('published revision', () => report.statusReads.find(s => s.revision === commit.revision))
      const read = await wait('matching real chat response', () => report.messageReads.find(r => r.generation === status.generation &&
        r.markers.some(m => m.message === commit.message && m.id === dom.id)))
      const sse = await wait('post-commit SSE sequence', () => report.sse.find(s => s.sequence > lastSeq && s.epoch_ms >= commit.epoch_ms - 1))
      assert.ok(dom.epoch_ms >= commit.epoch_ms - 1, 'Live row predates commit')
      report.samples.push({ message: commit.message, revision: commit.revision, generation: status.generation, id: dom.id,
        idle_delay_ms, request_epoch_ms, commit_epoch_ms: commit.epoch_ms, sharing_conflicts: commit.sharing_conflicts, sse_epoch_ms: sse.epoch_ms,
        status_response_epoch_ms: status.epoch_ms, messages_response_epoch_ms: read.epoch_ms, visible_dom_epoch_ms: dom.epoch_ms,
        commit_to_visible_dom_ms: dom.epoch_ms - commit.epoch_ms })
      await wait('archive completion before next change', () => report.statusReads.some(s => ready(s, status.generation)))
      if (i === count - 1) {
        const bubble = page.locator('.message-row[data-msg-id] .msg-bubble').filter({ hasText: new RegExp('^' + commit.message + '$') })
        await bubble.waitFor({ state: 'visible', timeout })
        await page.screenshot({ path: path.join(output, 'last-visible-message.png') })
      }
      revision = commit.revision
    }
    if (desktop) {
      const latest = report.samples.at(-1)
      const archivedRevision = async () => {
        const state = await control(`/api/decrypt/snapshot-refresh/status?account=${account}`, 'GET')
        if (state.error) throw new Error(`Watcher failed in ${state.error.stage}`)
        assert.equal(state.revision, latest.revision)
        return ready(state, latest.generation) && state
      }
      const generations = (await fs.readdir(path.join(desktop.output, 'verified_snapshots')))
        .filter(name => /^generation-[0-9a-f]{32}$/.test(name))
      assert.equal(generations.length, Math.min(3, report.samples.length + 1))
      report.desktop.retainedGenerations = generations.length
      if (values['move-output']) {
        const moved = path.join(fixture.root, 'moved-output')
        assert.equal(await fs.realpath(desktop.output), path.join(fixture.root, 'output'))
        assert.equal(await page.evaluate(() => window.wechatDesktop.getOutputDir()), desktop.output)
        await assert.rejects(fs.lstat(moved), { code: 'ENOENT' })
        const created = await fetch(new URL('/api/chat/exports', app), {
          method: 'POST', redirect: 'error', signal: AbortSignal.timeout(timeout),
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ account, usernames: [peer], format: 'json', background: true, include_media: false }),
        })
        assert.equal(created.status, 200)
        const { job } = await created.json()
        assert.deepEqual([job.account, job.background], [account, true])
        assert.match(job.exportId, /^[a-f0-9]{12}$/)
        const endpoint = '/api/chat/exports/' + job.exportId
        await wait('background ZIP before moving output', async () => {
          const { job: state } = await control(endpoint + '?account=' + account, 'GET')
          if (['running', 'queued'].includes(state.status)) return false
          assert.deepEqual([state.status, state.zipReady], ['done', true], state.error)
          return true
        })
        const before = await downloadZip(job.exportId)
        const originalStreams = new Set(streams.values())
        const start = performance.now()
        const result = await page.evaluate(dir => window.wechatDesktop.setOutputDir(dir), moved)
        assert.deepEqual([result.success, result.changed, result.path], [true, true, moved], result.error)
        report.migration = { exportId: job.exportId, elapsedMs: Math.round(performance.now() - start), bytes: before.length }
        assert.ok(before.equals(await downloadZip(job.exportId)), 'Downloaded ZIP changed after migration')
        const resumed = await wait('account SSE on a new connection before reopening', () =>
          [...streams.values()].find(stream => !originalStreams.has(stream) && stream.frame))
        report.migration.resumed = resumed.frame
        await wait('same archived generation on the replacement backend', archivedRevision)
        await fs.writeFile(path.join(output, 'chat.zip'), before, { flag: 'wx' })
        // A restart must discover the committed setting, not inherit an output override.
        delete desktop.options.env.WECHAT_TOOL_OUTPUT_DIR
        desktop.output = moved
      }
      console.log('Reopening the same isolated desktop profile')
      await reopen()
      page = await desktop.application.firstWindow({ timeout: 90_000 })
      page.on('pageerror', error => report.pageErrors.push(error.message))
      await desktop.application.context().addInitScript(observeRows)
      const reopened = await page.goto(new URL(`/chat/${peer}`, app).href, { waitUntil: 'domcontentloaded', timeout })
      assert.equal(reopened?.status(), 200)
      const restored = await wait('latest message after reopening', () => visible(latest.message))
      assert.equal(restored.id, latest.id)
      const recovered = await wait('same archived generation after reopening', archivedRevision)
      report.desktop.reopened = { revision: recovered.revision, generation: recovered.generation, id: restored.id }
      if (values['move-output']) {
        const info = await page.evaluate(() => window.wechatDesktop.getOutputDirInfo())
        assert.deepEqual([info.path, info.pendingPath], [desktop.output, ''])
        assert.ok((await fs.readFile(path.join(output, 'chat.zip'))).equals(await downloadZip(report.migration.exportId)),
          'Downloaded ZIP changed after cold restart')
      }
      await page.screenshot({ path: path.join(output, 'after-reopen.png') })
    }
    clean()
    if (!values['move-output']) {
      // A fast SSE event is not proof that the user saw the row within one second.
      const late = report.samples.filter(row => row.commit_to_visible_dom_ms >= 1000)
      report.subsecondDisplay = {
        samples: count, visible: count - late.length,
        sse: report.samples.filter(row => row.sse_epoch_ms - row.commit_epoch_ms < 1000).length,
        lateRevisions: late.map(row => row.revision),
      }
      assert.equal(late.length, 0, `${late.length}/${count} messages took at least 1,000 ms to appear in chat`)
    }
    report.status = 'passed'
  } catch (error) {
    report.error = error.message
    if (page) {
      try {
        report.lastPage = await page.evaluate(() => ({ path: location.pathname, title: document.title,
          excerpt: document.body?.innerText.slice(0, 600) }))
        await page.screenshot({ path: path.join(output, 'failure.png'), timeout: 3000 })
      } catch (captureError) { report.captureError = captureError.message }
    }
    throw error
  } finally {
    closing = true
    try {
      if (browser) await browser.close()
      if (desktop) await closeDesktop()
    } catch (error) {
      report.status = 'failed'
      report.closeError = error.message
      if (report.error) throw new Error(`${report.error}; cleanup: ${error.message}`, { cause: error })
      throw error
    }
    finally {
      if (desktopLog) { desktopLog.end(); await desktopLogDone }
      await fs.writeFile(path.join(output, 'browser.json'), JSON.stringify(report, null, 2) + '\n', { flag: 'wx' })
    }
  }
  console.log(`Validated ${report.samples.length} live revision(s): ${path.join(output, 'browser.json')}`)
}

main().catch(error => { console.error(error.message); process.exitCode = 1 })
