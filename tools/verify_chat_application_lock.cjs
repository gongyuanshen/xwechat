const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')

module.exports = async function verifyChatApplicationLock({ application, page, fixture, wait, app, output,
  initial, report, publish, reopen, windowsPolicy, exerciseMemory }) {
  const { account, peer } = fixture
  const password = 'B6 isolated fixture password!'
  const draft = 'Synthetic B6 draft (never sent)'
  const draftField = page.getByRole('textbox', { name: '输入消息' })
  const http = endpoint => fetch(new URL(endpoint, app), { redirect: 'error', signal: AbortSignal.timeout(1500) })
  const accountsPath = '/api/chat/accounts'
  const statePath = `/api/decrypt/snapshot-refresh/status?account=${encodeURIComponent(account)}`
  const lockPage = (instance, file) => instance.windows().find(window =>
    window.url().startsWith('file:') && new URL(window.url()).pathname.endsWith(`/app-lock-ui/${file}`))
  const localWindow = (instance, file) => wait(`bundled app-lock ${file}`, () => lockPage(instance, file), false)
  const row = (window, text) => window.locator('.msg-bubble').getByText(text, { exact: true })
  const identity = win => win.evaluate(window => ({ windowId: window.id, webContentsId: window.webContents.id }))
  const visibleRowId = (window, text) => row(window, text).evaluate(node => node.closest('[data-msg-id]')?.getAttribute('data-msg-id'))
  const evidence = report.appLock = {}
  const main = await application.browserWindow(page)
  const original = await identity(main)
  await page.getByTestId('chat-popout-btn').click()
  const popoutPage = await wait('real chat popout', () => application.windows().find(window =>
    window.url().startsWith(app.origin + '/') && new URL(window.url()).searchParams.get('popout') === '1'), false)
  const popout = await application.browserWindow(popoutPage)
  const originalPopout = await identity(popout)
  assert.notEqual(originalPopout.webContentsId, original.webContentsId)
  await row(popoutPage, 'synthetic baseline row').waitFor({ state: 'visible' })
  const popupDraft = popoutPage.getByRole('textbox', { name: '输入消息', exact: true })
  await popupDraft.fill('Synthetic B6 popout draft (never sent)')
  await page.bringToFront()
  const dismissSettings = async () => {
    const close = page.getByRole('button', { name: '关闭设置', exact: true })
    if (await close.isVisible()) await close.click()
  }
  const openSettings = async (target = page, instance = application) => {
    await target.getByRole('button', { name: '设置', exact: true }).click()
    await target.getByRole('button', { name: '应用锁', exact: true }).click()
    await target.getByTestId('open-app-lock-settings').click()
    return localWindow(instance, 'settings.html')
  }
  const denied = async (code, { allowStartup = false } = {}) => {
    const response = await http(accountsPath)
    assert.equal(response.status, 423)
    assert.equal(response.headers.get('cache-control'), 'no-store')
    const body = await response.json()
    assert.ok(body.code === code || (allowStartup && body.code === 'APP_LOCK_STARTUP_PENDING'),
      `Unexpected lock refusal: ${body.code}`)
    return { status: response.status, code: body.code }
  }
  const unlock = async (window, value) => {
    const input = window.locator('#password')
    await wait('unlock form ready', () => input.isEnabled(), false)
    await input.fill(value)
    await window.getByRole('button', { name: '解锁', exact: true }).click()
  }
  const checkSurfaces = async locked => {
    for (const [target, handle] of [[page, main], [popoutPage, popout]]) {
      assert.deepEqual(await handle.evaluate(w => [w.isVisible(), w.isContentProtected()]), [!locked, locked])
      const lateState = await target.evaluate(() => {
        const states = []
        const off = window.wechatDesktop.onAppLockChanged(value => states.push(value))
        off()
        return states
      })
      assert.deepEqual(lateState, [locked])
    }
    if (locked) {
      await assert.rejects(page.evaluate(a => window.wechatDesktop.getNotificationSettings(a), account), /已锁定/)
      await assert.rejects(popoutPage.evaluate(() => window.wechatDesktop.getSessionWindowContext()), /已锁定/)
    }
  }
  const restored = async () => {
    await wait('same main renderer restored', () => main.evaluate(window => window.isVisible()), false)
    await wait('same chat popout restored', () => popout.evaluate(window => window.isVisible()), false)
    assert.deepEqual(await identity(main), original)
    assert.deepEqual(await identity(popout), originalPopout)
    assert.equal(await draftField.inputValue(), draft)
    assert.equal(await popupDraft.inputValue(), 'Synthetic B6 popout draft (never sent)')
    await checkSurfaces(false)
    const response = await http(accountsPath)
    assert.equal(response.status, 200)
    assert.deepEqual((await response.json()).accounts, [account])
    await dismissSettings()
  }

  await draftField.fill(draft)
  const savePassword = async (form, value) => {
    await form.locator('#new-password').fill(value)
    await form.locator('#confirm-password').fill(value)
    await form.locator('#submit').click()
    await wait('backend confirmed credential migration', async () =>
      (await form.locator('#description').textContent()) === '迁移已确认。继续后请使用新密码解锁。', false)
    await form.locator('#close').click()
  }
  await savePassword(await openSettings(), password)
  const firstLock = await localWindow(application, 'index.html')
  evidence.enable = await denied('APP_LOCK_LOCKED', { allowStartup: true })
  await checkSurfaces(true)
  await unlock(firstLock, `${password}:wrong`)
  await wait('explicit wrong-password refusal', async () =>
    /应用锁密码错误/.test(await firstLock.locator('#message').textContent()), false)
  assert.equal(await firstLock.locator('#password').inputValue(), '')
  await denied('APP_LOCK_LOCKED', { allowStartup: true })
  await firstLock.screenshot({ path: path.join(output, 'app-lock-wrong-password.png') })
  await unlock(firstLock, password)
  await restored()
  evidence.enable.reusedMainDraft = true

  const policy = await openSettings()
  await policy.locator('#switch-policy').click()
  if (windowsPolicy) {
    await policy.locator('#idle-timeout').selectOption('0')
    await policy.locator('#lock-hotkey').fill('CommandOrControl+Alt+Shift+F7')
  }
  await policy.locator('#tray-lock').check()
  await policy.locator('#policy-form button[type="submit"]').click()
  await wait('tray-lock policy saved', async () =>
    (await policy.locator('#message').textContent()) === '自动锁定设置已保存。', false)
  await policy.locator('#close').click()
  await dismissSettings()

  // Begin on a live watcher so the re-lock check cannot pass with a renderer already stale.
  await wait('live watcher before hiding to tray', async () => {
    const response = await http(statePath)
    assert.equal(response.status, 200)
    const state = await response.json()
    assert.equal(state.error, null, `Refresh failed before real tray lock: ${state.error?.stage}`)
    return state.enabled && state.phase === 'waiting' && state.revision === initial.revision
  }, false)
  const setNotifications = patch => page.evaluate(([a, values]) =>
    window.wechatDesktop.setNotificationSettings(a, values), [account, patch])
  const settings = await setNotifications({ enabled: true, style: 'popup', popupDurationMs: 30000 })
  assert.equal(settings.style, 'popup')
  const receipt = await page.evaluate(a => window.wechatDesktop.sendTestNotification(a), account)
  assert.deepEqual(receipt, { nativeAccepted: false, popupShown: true })
  const preview = await wait('visible B1 preview before B6 lock', () =>
    application.windows().find(w => w.url().startsWith('data:text/html;')), false)
  assert.ok(await (await application.browserWindow(preview)).evaluate(w => w.isVisible()))
  const hidingAt = Date.now()
  await page.evaluate(() => window.wechatDesktop.close())
  await wait('lock withdrew the preview', () => preview.isClosed(), false)
  const previewClosedMs = Date.now() - hidingAt
  assert.ok(previewClosedMs < 3000, 'The preview must be withdrawn at lock, not expire on its timer')
  await wait('main hidden by tray close', async () => !(await main.evaluate(window => window.isVisible())), false)
  await wait('chat popout hidden by tray lock', async () => !(await popout.evaluate(window => window.isVisible())), false)
  await wait('tray policy denied new protected HTTP', async () => (await http(accountsPath)).status === 423, false)
  evidence.tray = { ...await denied('APP_LOCK_LOCKED'), previewClosedMs }
  await checkSurfaces(true)
  await sleep(1800)
  await denied('APP_LOCK_LOCKED')
  await assert.rejects(page.evaluate(() => window.wechatDesktop.getBackendPort()), /应用已锁定/)
  await application.evaluate(({ app }) => { app.emit('activate') })
  const trayLock = await localWindow(application, 'index.html')
  await unlock(trayLock, password)
  await restored()
  await setNotifications({ enabled: false })
  evidence.tray.reusedMainDraft = true

  await wait('live watcher recovered after tray unlock', async () => {
    const response = await http(statePath)
    assert.equal(response.status, 200)
    const state = await response.json()
    assert.equal(state.error, null, `Refresh failed after real tray unlock: ${state.error?.stage}`)
    return state.enabled && state.phase === 'waiting' && state.revision === initial.revision
  }, false)
  const seq = report.sse.at(-1).sequence
  const marker = 'synthetic live row 1'
  const popoutRead = popoutPage.waitForResponse(async response => {
    const url = new URL(response.url())
    if (!response.ok() || url.origin !== app.origin || url.pathname !== '/api/chat/messages' ||
        url.searchParams.get('account') !== account || url.searchParams.get('username') !== peer) return false
    return (await response.json()).messages.some(message => message.content === marker)
  })
  const archived = wait('post-unlock archived generation', async () => {
    const response = await http(statePath)
    assert.equal(response.status, 200)
    const state = await response.json()
    assert.equal(state.error, null, `Refresh failed while archiving resumed data: ${state.error?.stage}: ${state.error?.message}`)
    return state.revision === initial.revision + 1 && state.archive_generation === state.generation && state
  }, false)
  const [commit, popoutResponse, published] = await Promise.all([publish(1), popoutRead, archived])
  assert.equal(commit.message, marker)
  assert.equal(commit.revision, initial.revision + 1)
  assert.ok(Number.isFinite(commit.epoch_ms))
  await row(page, marker).waitFor({ state: 'visible' })
  await row(popoutPage, marker).waitFor({ state: 'visible' })
  const event = await wait('SSE after actual fixture publication', () =>
    report.sse.find(item => item.sequence > seq && item.epoch_ms >= commit.epoch_ms - 1), false)
  const mainId = await visibleRowId(page, marker)
  assert.ok(mainId)
  assert.equal(await visibleRowId(popoutPage, marker), mainId)
  await wait('main chat HTTP receipt matches committed row and generation', () =>
    report.messageReads.find(read => read.generation === published.generation && read.epoch_ms >= commit.epoch_ms - 1 &&
      read.markers.some(message => message.message === marker && message.id === mainId)), false)
  const popoutBody = await popoutResponse.json()
  assert.equal(popoutBody.account, account)
  assert.equal(popoutBody.snapshotGeneration, published.generation)
  assert.equal(String(popoutBody.messages.find(message => message.content === marker).id), mainId)
  assert.equal(await draftField.inputValue(), draft)
  assert.equal(report.manualRefreshRequests, 0)
  await page.screenshot({ path: path.join(output, 'app-lock-tray-restored.png') })
  evidence.tray.resumed = { revision: published.revision, generation: published.generation, id: mainId, sequence: event.sequence }

  if (windowsPolicy) {
    const chord = 'CommandOrControl+Alt+Shift+F7'
    await assert.rejects(page.evaluate(key => window.wechatDesktop.setGlobalHotkey(key), chord), /冲突/)
    await page.evaluate(() => window.wechatDesktop.minimize())
    await wait('taskbar minimize without locking', () => main.evaluate(win => win.isMinimized()), false)
    assert.equal((await http(accountsPath)).status, 200)
    await main.evaluate(w => w.restore())
    const { sendFixtureLockShortcut } = require('./verify_windows_b2_hotkey.cjs')
    const input = await sendFixtureLockShortcut(windowsPolicy)
    await wait('Windows lock shortcut denied protected reads', async () => (await http(accountsPath)).status === 423, false)
    await checkSurfaces(true)
    evidence.shortcut = { input, ...await denied('APP_LOCK_LOCKED'), conflictRejected: true, taskbarStayedUnlocked: true }
    await application.evaluate(({ app }) => { app.emit('activate') })
    await unlock(await localWindow(application, 'index.html'), password)
    await restored()

    const idleSettings = await openSettings()
    await idleSettings.locator('#switch-policy').click()
    assert.equal(await idleSettings.locator('#lock-hotkey').inputValue(), chord)
    await idleSettings.locator('#lock-hotkey').fill('')
    await idleSettings.locator('#tray-lock').uncheck()
    await idleSettings.locator('#idle-timeout').selectOption('5')
    await idleSettings.locator('#policy-form button[type="submit"]').click()
    await idleSettings.locator('#message.saved').waitFor()
    await idleSettings.screenshot({ path: path.join(output, 'app-lock-idle-policy.png') })
    await idleSettings.locator('#close').click()
    await dismissSettings()
    assert.equal(await application.evaluate(({ globalShortcut }, key) => globalShortcut.isRegistered(key), chord), false)
    const idle = () => application.evaluate(({ powerMonitor }) => ({
      seconds: powerMonitor.getSystemIdleTime(), state: powerMonitor.getSystemIdleState(300),
    }))
    const start = await idle()
    assert.ok(start.seconds < 300 && start.state === 'active', 'Need an observed active-to-idle transition')
    const deadline = Date.now() + 540_000
    const observation = { start, lastOpen: start.seconds, peakSeconds: start.seconds, resets: 0 }
    evidence.idle = observation
    console.log('B6 awaiting a real five-minute Windows idle interval')
    while (Date.now() < deadline) {
      const response = await http(accountsPath)
      await response.arrayBuffer()
      const current = await idle()
      if (current.seconds < observation.lastOpen) observation.resets++
      observation.peakSeconds = Math.max(observation.peakSeconds, current.seconds)
      if (response.status === 423) {
        assert.equal(current.state, 'idle')
        assert.ok(current.seconds >= 300 && current.seconds < 315)
        assert.ok(observation.lastOpen >= 295, 'Missing a successful read near the idle threshold')
        await checkSurfaces(true)
        Object.assign(observation, { locked: current }, await denied('APP_LOCK_LOCKED'))
        await application.evaluate(({ app }) => { app.emit('activate') })
        await unlock(await localWindow(application, 'index.html'), password)
        await restored()
        observation.bothDraftsPreserved = true
        return
      }
      assert.equal(response.status, 200)
      assert.ok(current.seconds < 315, 'The application stayed open past the idle interval')
      observation.lastOpen = current.seconds
      await sleep(1000)
    }
    throw new Error(`No five-minute Windows idle lock in nine minutes (peak ${observation.peakSeconds}s, ${observation.resets} resets)`)
  }
  const preference = '只喝乌龙茶，不加糖。'
  const confirmMemory = async (target, panel, name, expected) => {
    const confirm = target.waitForEvent('dialog').then(async dialog => {
      assert.equal(dialog.type(), 'confirm')
      assert.match(dialog.message(), expected)
      await dialog.accept()
    })
    await Promise.all([confirm, panel.getByRole('button', { name }).click()])
  }
  const memoryPanel = async target => {
    await target.getByTestId('chat-session-detail-btn').click()
    await target.getByTestId('contact-memory-toggle').click()
    const panel = target.getByRole('region', { name: '联系人记忆' })
    await panel.getByRole('button', { name: '添加记忆' }).waitFor()
    return panel
  }
  if (exerciseMemory) {
    const panel = await memoryPanel(page)
    await panel.getByText('这里还没有记忆。').waitFor()
    await panel.getByRole('button', { name: '记忆体检' }).click()
    await panel.getByText('未发现冲突、过期承诺或索引异常。').waitFor()
    assert.ok(await panel.getByText('创建回滚点', { exact: true }).isDisabled())
    await panel.getByRole('button', { name: '添加记忆' }).click()
    await panel.getByLabel('类别').selectOption('preference')
    await panel.getByLabel('主题').fill('饮茶习惯')
    await panel.getByLabel('内容').fill(preference)
    await panel.getByRole('button', { name: '保存记忆' }).click()
    await panel.getByText(preference).waitFor()
    await panel.getByRole('button', { name: '记忆体检' }).click()
    await panel.getByText('未发现冲突、过期承诺或索引异常。').waitFor()
    await panel.getByLabel('搜索已入库记忆').fill('乌龙茶')
    await panel.getByRole('button', { name: '向量检索' }).click()
    await panel.getByRole('button', { name: '匹配 1', pressed: true }).waitFor()
    await panel.screenshot({ path: path.join(output, 'contact-memory.png') })
    await panel.getByText('快照、回滚与清空').click()
    const passphrase = 'Synthetic memory archive password!'
    const archivePassword = panel.getByLabel('快照口令')
    await archivePassword.fill(passphrase)
    // Electron owns this download and would otherwise open a native Save As dialog.
    const filename = path.join(fixture.root, 'memory.xwmem')
    const download = await main.evaluateHandle((win, filename) => {
      const receipt = {}
      win.webContents.session.once('will-download', (_, item) => {
        receipt.name = item.getFilename()
        item.setSavePath(filename)
        item.once('done', (_, state) => { receipt.state = state })
      })
      return receipt
    }, filename)
    await panel.getByRole('button', { name: '导出加密快照' }).click()
    await panel.getByText(/已请求下载/).waitFor()
    const state = await wait('Electron memory snapshot download', () => download.evaluate(d => d.state), false)
    assert.equal(state, 'completed')
    const suggested = await download.evaluate(d => d.name)
    await download.dispose()
    assert.match(suggested, /\.xwmem$/)
    const bytes = await fs.readFile(filename)
    assert.ok(JSON.parse(bytes.toString()).sealed)
    assert.ok(!bytes.includes(preference) && !bytes.includes(passphrase))
    assert.equal(await archivePassword.inputValue(), '')
    const changed = '这次喝柠檬茶。'
    await panel.getByRole('button', { name: '编辑', exact: true }).click()
    await panel.getByLabel('内容').fill(changed)
    await panel.getByRole('button', { name: '保存记忆' }).click()
    await panel.getByText(changed).waitFor()
    await archivePassword.fill(passphrase)
    await panel.getByLabel('选择加密快照').setInputFiles({
      name: suggested, mimeType: 'application/octet-stream', buffer: bytes
    })
    await confirmMemory(page, panel, '导入快照', /替换记忆/)
    await panel.getByText(preference).waitFor()
    for (const expected of [changed, preference]) {
      await confirmMemory(page, panel, '回滚记忆', /交换记忆/)
      await panel.getByText(expected).waitFor()
    }
    await page.getByTestId('session-detail-close-btn').click()
  }
  const rotated = 'B6 rotated fixture password!'
  const change = await openSettings()
  await change.locator('#current-password').fill(password)
  await savePassword(change, rotated)
  const afterChange = await localWindow(application, 'index.html')
  await checkSurfaces(true)
  await unlock(afterChange, password)
  await wait('retired password rejected', async () =>
    /应用锁密码错误/.test(await afterChange.locator('#message').textContent()), false)
  evidence.rotation = await denied('APP_LOCK_LOCKED', { allowStartup: true })
  await unlock(afterChange, rotated)
  await restored()
  evidence.rotation.bothDraftsPreserved = true

  const cold = await reopen()
  const coldUnlock = await localWindow(cold, 'index.html')
  const coldWindows = await cold.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().map(window => window.webContents.getURL()))
  assert.equal(coldWindows.length, 1, 'Only the local unlock window may exist when a sealed profile starts')
  assert.ok(coldWindows[0].startsWith('file:'))
  evidence.cold = await denied('APP_LOCK_LOCKED', { allowStartup: true })
  await unlock(coldUnlock, rotated)
  const reopenedPage = await wait('regular renderer opened by verified unlock', () => cold.windows().find(window =>
    window.url().startsWith(app.origin + '/')), false)
  reopenedPage.on('pageerror', error => report.pageErrors.push(error.message))
  assert.equal((await reopenedPage.goto(new URL(`/chat/${peer}`, app).href, { waitUntil: 'domcontentloaded' })).status(), 200)
  await row(reopenedPage, marker).waitFor({ state: 'visible' })
  assert.equal(await visibleRowId(reopenedPage, marker), mainId)
  const recovered = await http(statePath)
  assert.equal(recovered.status, 200)
  const recoveredState = await recovered.json()
  assert.equal(recoveredState.revision, published.revision)
  assert.equal(recoveredState.generation, published.generation)
  evidence.cold.recoveredRevision = recoveredState.revision
  if (exerciseMemory) {
    const blocked = await openSettings(reopenedPage, cold)
    await blocked.locator('input[name="action"][value="disable"]').check()
    await blocked.locator('#current-password').fill(rotated)
    await blocked.locator('#submit').click()
    await blocked.getByText(/仍有加密联系人记忆/).waitFor()
    assert.ok(await blocked.locator('#submit').isEnabled())
    assert.equal((await http(accountsPath)).status, 200)
    await blocked.screenshot({ path: path.join(output, 'memory-disable-blocked.png') })
    await blocked.locator('#close').click()
    await reopenedPage.getByRole('button', { name: '关闭设置', exact: true }).click()
    const panel = await memoryPanel(reopenedPage)
    await panel.getByText(preference).waitFor()
    await panel.getByText('快照、回滚与清空').click()
    await confirmMemory(reopenedPage, panel, '清空此联系人记忆', /永久删除/)
    await panel.getByText('该联系人的记忆和设置已清空。').waitFor()
    await reopenedPage.getByTestId('session-detail-close-btn').click()
    evidence.contactMemory = { vectorHit: true, emptyCheck: true, encryptedRoundTrip: true, rollback: true,
      survivedRotationAndRestart: true, disableBlockedWithoutShutdown: true, cleared: true }
  }
  const disable = await openSettings(reopenedPage, cold)
  await disable.locator('input[name="action"][value="disable"]').check()
  await disable.locator('#current-password').fill(rotated)
  await disable.locator('#submit').click()
  await wait('confirmed disable migration', async () =>
    (await disable.locator('#description').textContent()) === '应用锁已停用，数据已重新开放。', false)
  await disable.locator('#close').click()
  await wait('protected API reopened after confirmed disable', async () => (await http(accountsPath)).status === 200, false)
  const unsealed = await reopen()
  const home = await unsealed.firstWindow()
  home.on('pageerror', error => report.pageErrors.push(error.message))
  await wait('regular renderer starts without a password after disable', () => home.url().startsWith(app.origin + '/'), false)
  assert.equal(lockPage(unsealed, 'index.html'), undefined)
  assert.equal((await home.goto(new URL(`/chat/${peer}`, app).href, { waitUntil: 'domcontentloaded' })).status(), 200)
  await row(home, marker).waitFor({ state: 'visible' })
  assert.equal(await visibleRowId(home, marker), mainId)
  evidence.disabled = { unlockedOnRestart: true, recoveredMessage: mainId }
}
