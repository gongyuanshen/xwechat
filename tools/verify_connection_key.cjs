const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')

module.exports = async function verifyConnectionKey({ page, fixture, control, app, output, timeout }) {
  const keyPath = '/api/decrypt/snapshot-refresh/key-check'
  const statusPath = `/api/decrypt/snapshot-refresh/status?account=${encodeURIComponent(fixture.account)}`
  const before = await control(statusPath, 'GET')
  assert.ok(before.generation && !before.enabled && !before.running)
  const requests = []
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.origin === app.origin && url.pathname.startsWith('/api/')) {
      requests.push({ path: url.pathname, method: request.method(), account: url.searchParams.get('account') })
    }
  })
  const document = await page.goto(new URL('/connection', app).href, { waitUntil: 'domcontentloaded', timeout })
  assert.equal(document.status(), 200)
  const selector = page.locator('#connection-account')
  await selector.locator(`option[value="${fixture.account}"]`).waitFor({ state: 'attached', timeout })
  assert.equal(await selector.inputValue(), '')
  const steps = page.getByTestId('stepper').locator('[data-step-status]')
  const statuses = () => steps.evaluateAll(elements => elements.map(el => el.dataset.stepStatus))
  assert.deepEqual(await statuses(), ['pending', 'pending', 'pending', 'pending'])
  await selector.selectOption(fixture.account)

  const action = page.getByTestId('connection-check-key')
  const reading = page.getByTestId('connection-read')
  const sending = page.getByTestId('connection-send-badge')
  await reading.getByText('已保存，未重新校验', { exact: true }).waitFor({ state: 'visible', timeout })
  assert.equal(await sending.textContent(), '未检查，与读取独立')
  assert.equal(requests.filter(request => request.path === keyPath).length, 0)
  const preserved = [
    ['output', 'account_keys.json'],
    ['output', 'databases', fixture.account, '_source.json'],
    ['output', 'databases', fixture.account, '_snapshot_current.json'],
    [fixture.account, 'db_storage', 'message', 'message_0.db'],
    [fixture.account, 'db_storage', 'session', 'session.db'],
  ].map(parts => path.join(fixture.root, ...parts))
  const originals = await Promise.all(preserved.map(file => fs.readFile(file)))

  const reply = page.waitForResponse(response => new URL(response.url()).pathname === keyPath, { timeout })
  await action.click()
  const response = await reply
  assert.equal(response.status(), 200)
  const checked = await response.json()
  assert.deepEqual(checked, { account: fixture.account, status: 'verified', verified_roles: ['message', 'session'] })
  await reading.getByText('消息库与会话库首页已校验', { exact: true }).waitFor({ state: 'visible', timeout })
  assert.deepEqual(await statuses(), ['done', 'done', 'done', 'pending'])
  assert.equal(await sending.textContent(), '未检查，与读取独立')
  assert.equal(await page.getByTestId('connection-open-chat').isEnabled(), true)
  assert.deepEqual(requests.filter(request => request.path === keyPath), [{ path: keyPath, method: 'GET', account: fixture.account }])
  assert.ok((await Promise.all(preserved.map(file => fs.readFile(file))))
    .every((bytes, index) => bytes.equals(originals[index])), 'Key check changed a fixture source, credential or pointer file')

  const after = await control(statusPath, 'GET')
  assert.equal(after.revision, before.revision)
  assert.equal(after.generation, before.generation)
  assert.ok(!after.enabled && !after.running)
  await page.screenshot({ path: path.join(output, 'connection-key-verified.png') })

  // This negative control never reaches directory discovery on the host.
  const denied = 'WECHAT_DISCOVERY_DENIED'
  const marker = 'synthetic-private-error'
  await page.route('**/api/wechat/discover*', route => route.fulfill({
    status: 403, json: { detail: { code: denied, message: marker } },
  }))
  await page.getByTestId('connection-discover').click()
  const notice = page.getByRole('alert').filter({ hasText: marker })
  const opener = notice.getByTestId('error-notice-guide-btn')
  await opener.waitFor({ state: 'visible', timeout })
  const beforeGuide = requests.length
  await opener.click()
  const dialog = page.getByTestId('error-reference-dialog')
  const search = dialog.getByTestId('error-ref-search-input')
  const result = dialog.getByTestId('error-ref-item')
  assert.equal(await search.inputValue(), denied)
  assert.equal(await result.getAttribute('data-code'), denied)
  assert.ok(!(await dialog.innerText()).includes(marker))
  await search.fill('saved_key_check_source_changed')
  assert.equal(await result.getAttribute('data-code'), 'saved_key_check_source_changed')
  await search.fill('WECHAT_NATIVE_ABI_UNSUPPORTED')
  assert.equal(await result.getAttribute('data-code'), 'WECHAT_NATIVE_ABI_UNSUPPORTED')
  await page.screenshot({ path: path.join(output, 'error-reference.png') })
  await search.press('Escape')
  await dialog.waitFor({ state: 'detached', timeout })
  assert.ok(await opener.evaluate(el => document.activeElement === el))
  assert.equal(requests.length, beforeGuide)
  assert.deepEqual(await statuses(), ['done', 'done', 'done', 'pending'])
  assert.equal(await sending.textContent(), '未检查，与读取独立')
  const guide = { syntheticDenial: denied, apiRequests: requests.length - beforeGuide, focusRestored: true }

  const beforeSettings = requests.length
  await notice.getByTestId('error-notice-settings-btn').click()
  const exportButton = page.getByTestId('diag-export-btn')
  await exportButton.waitFor({ state: 'visible', timeout })
  await page.waitForFunction(button => {
    const { x, y, width, height } = button.getBoundingClientRect()
    return button.contains(document.elementFromPoint(x + width / 2, y + height / 2))
  }, await exportButton.elementHandle(), { timeout })
  assert.equal(await page.getByTestId('open-app-lock-settings').locator('..').getByRole('alert').count(), 0,
    'Opening diagnostics must not show a false lock error')
  await page.getByRole('button', { name: '关闭设置', exact: true }).click()
  await exportButton.waitFor({ state: 'hidden', timeout })

  // Exercise the path-only handoff independently of the host WeChat installation.
  const directory = 'D:\\data\\b5-synthetic-directory'
  await page.evaluate(data_dir => sessionStorage.setItem('selectedAccount', JSON.stringify({ data_dir })), directory)
  // Closing Settings can still leave requests in flight in the outgoing document.
  const preparation = new URL('/decrypt/', app)
  let beforeHandoff
  page.on('framenavigated', frame => {
    if (frame === page.mainFrame() && frame.url() === preparation.href) beforeHandoff ??= requests.length
  })
  const blocked = []
  await page.route(/\/api\/(?:decrypt|keys|get_.*key|media|wechat)/, route => {
    if (beforeHandoff === undefined) return route.continue()
    blocked.push(new URL(route.request().url()).pathname)
    return route.abort('blockedbyclient')
  })
  const platform = page.waitForResponse(response => new URL(response.url()).pathname === '/api/system/platform', { timeout })
  await page.goto(preparation.href, { waitUntil: 'domcontentloaded', timeout })
  assert.equal((await platform).status(), 200)
  assert.ok(beforeHandoff >= beforeSettings)
  assert.equal(await page.locator('#dbPath').inputValue(), directory + '\\db_storage')
  assert.equal(await page.evaluate(() => sessionStorage.getItem('selectedAccount')), null)
  assert.ok(!page.url().includes('b5-synthetic-directory'))
  const field = page.locator('#key')
  const submit = page.locator('form button[type="submit"]')
  assert.equal(await field.getAttribute('type'), 'password')
  assert.equal(await field.isVisible(), false)
  await submit.click()
  await field.waitFor({ state: 'visible', timeout })
  assert.ok(await field.evaluate(el => el.validity.valueMissing && document.activeElement === el))
  await field.fill('g'.repeat(64))
  await page.locator('details:has(#key) summary').click()
  await submit.click()
  await page.getByRole('alert').filter({ hasText: '有效的十六进制字符串' }).waitFor({ state: 'visible', timeout })
  assert.ok(await field.isVisible())
  assert.deepEqual(blocked, [])
  assert.deepEqual(requests.filter(request => request.method !== 'GET' || /scheduled-sends|send-status|native-send/.test(request.path)), [])
  await page.screenshot({ path: path.join(output, 'manual-validation.png') })
  return { checked, unchangedFiles: preserved.length, generationUnchanged: true, watcherStayedOff: true, sendStayedUnchecked: true,
    guide, diagnosticsInView: true, pathOnlyHandoff: true, invalidInputBlocked: true,
    requests: requests.slice(0, beforeSettings), settingsRequests: requests.slice(beforeSettings, beforeHandoff),
    handoffRequests: requests.slice(beforeHandoff) }
}
