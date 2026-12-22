const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')

module.exports = async function verifyChatNotificationPopup({ application, page, fixture, wait, control, output,
  initial, visible, ready, report }) {
  const { account, peer } = fixture
  const decoy = `${peer}_decoy`
  const main = await application.browserWindow(page)
  const work = await application.evaluate(({ screen }) => screen.getPrimaryDisplay().workArea)
  const status = () => control(`/api/decrypt/snapshot-refresh/status?account=${account}`, 'GET')
  const route = pathname => new URL(page.url()).pathname === pathname

  // Observe successful Electron calls without replacing Windows behavior or claiming shell visibility.
  await application.evaluate(({ Tray }) => {
    const setToolTip = Tray.prototype.setToolTip
    Tray.prototype.setToolTip = function (value) {
      setToolTip.call(this, value)
      globalThis.fixtureTrayTip = value
    }
    const setContextMenu = Tray.prototype.setContextMenu
    Tray.prototype.setContextMenu = function (menu) {
      setContextMenu.call(this, menu)
      globalThis.fixtureTrayMenu = menu
    }
  })
  await main.evaluate(w => {
    const setOverlayIcon = w.setOverlayIcon.bind(w)
    w.setOverlayIcon = (image, label) => {
      setOverlayIcon(image, label)
      w.fixtureOverlay = { label, hasIcon: !!image && !image.isEmpty() }
    }
  })
  const badges = count => wait(`taskbar and tray calls at ${count}`, async () => {
    const overlay = await main.evaluate(w => w.fixtureOverlay)
    const tray = await application.evaluate(() => ({
      tip: globalThis.fixtureTrayTip, menu: globalThis.fixtureTrayMenu?.items[0].label,
    }))
    if (tray.tip !== (count ? `xwechat · ${count} 条未读` : 'xwechat')) return false
    assert.equal(tray.menu, count ? `未读消息：${count} 条` : 'xwechat · 暂无未读消息')
    assert.deepEqual(overlay, { hasIcon: count > 0, label: count ? `${count} 条未读消息` : '' })
    return { ...tray, ...overlay }
  })
  const invokeTrayItem = label => application.evaluate((_, label) => {
    const item = globalThis.fixtureTrayMenu.items.find(item => item.label === label)
    if (!item?.enabled) throw new Error('Tray item not available: ' + label)
    item.click()
  }, label)

  async function commit(index, revision) {
    const state = await status()
    assert.ok(state.revision === revision && ready(state, state.generation), 'Watcher must be idle on the preceding revision')
    const wal = path.join(fixture.root, fixture.commits[index - 1])
    console.log(`B1 fixture commit ${index}`)
    await wait(`fresh synthetic WAL ${index}`, async () => {
      try { assert.ok((await fs.lstat(wal)).isFile()); return true }
      catch (error) { if (error.code === 'ENOENT') return false; throw error }
    })
    await fs.rename(wal, fixture.wal)
  }

  async function inspectPopup(label, title, body, position = 'top-right') {
    const popup = await wait(label, async () => {
      for (const candidate of application.windows()) {
        if (candidate.url().startsWith('data:text/html;') && await candidate.locator('.card').isVisible()) return candidate
      }
      return false
    })
    const win = await application.browserWindow(popup)
    const state = await wait(`${label} native window`, async () => {
      const current = await win.evaluate(w => ({ visible: w.isVisible(), focusable: w.isFocusable(),
        onTop: w.isAlwaysOnTop(), bounds: w.getBounds() }))
      return current.visible && current
    })
    const { bounds, ...windowState } = state
    assert.deepEqual(windowState, { visible: true, focusable: false, onTop: true })
    // Verify the OS window stays in the selected corner even if Windows enlarges its frame.
    const left = bounds.x - work.x, right = work.width - left - bounds.width
    const top = bounds.y - work.y, bottom = work.height - top - bounds.height
    const horizontal = position.endsWith('left') ? left : position.endsWith('right') ? right : Math.abs(left - right) / 2
    const vertical = position.startsWith('top') ? top : bottom
    assert.ok(Math.min(left, right, top, bottom) >= 0 && horizontal <= 32 && vertical <= 32,
      `Popup is not contained in ${position}: ${JSON.stringify({ bounds, work })}`)
    assert.equal(await popup.locator('.title').textContent(), title)
    assert.equal(await popup.locator('.body').textContent(), body)
    assert.equal(await popup.evaluate(() => typeof window.wechatDesktop), 'undefined')
    await popup.screenshot({ path: path.join(output, `${label}.png`) })
    report.notifications[label] = { ...state, title, body }
    return popup
  }

  await page.getByRole('button', { name: '设置', exact: true }).click()
  await page.getByRole('button', { name: '新消息通知', exact: true }).click()
  const nativePolicy = page.getByText('Windows 系统通知只显示提醒；要看发送者和正文，请开启轻量浮窗。', { exact: true })
  await nativePolicy.waitFor({ state: 'visible' })
  assert.equal(await page.getByTestId('notif-style-select').inputValue(), 'popup')
  const getSettings = () => page.evaluate(a => window.wechatDesktop.getNotificationSettings(a), account)
  const inherited = await getSettings()
  assert.equal(inherited.usesLegacyFilter, true)
  assert.equal(inherited.mode, 'blacklist')
  assert.deepEqual([inherited.whitelist, inherited.blacklist], [[], []])
  assert.equal(await page.getByTestId('notification-contact-picker').count(), 0)
  await page.screenshot({ path: path.join(output, 'legacy-hidden.png') })
  await page.getByTestId('notif-import-legacy').click()
  const imported = page.locator(`[data-testid="ncp-selected-item"][data-username="${decoy}"]`)
  await imported.waitFor()
  const explicit = await getSettings()
  assert.equal(explicit.usesLegacyFilter, false)
  assert.deepEqual(explicit.blacklist, [decoy])
  report.notifications.legacy = { hiddenUntilImport: true, imported: explicit.blacklist }
  await imported.getByTestId('ncp-remove-item').click()
  await imported.waitFor({ state: 'detached' })
  for (const [mode, username] of [['blacklist', decoy], ['whitelist', peer]]) {
    await page.getByTestId('notif-mode-' + mode).click()
    await page.locator(`[data-testid="ncp-available-item"][data-username="${username}"]`).click()
    await page.locator(`[data-testid="ncp-selected-item"][data-username="${username}"]`).waitFor()
    const settings = await getSettings()
    assert.equal(settings.account, account)
    assert.equal(settings.mode, mode)
    assert.deepEqual(settings[mode], [username])
  }
  const { mode, whitelist, blacklist } = await getSettings()
  assert.deepEqual({ mode, whitelist, blacklist }, { mode: 'whitelist', whitelist: [peer], blacklist: [decoy] })
  report.notifications.filters = { mode, whitelist, blacklist }
  await page.getByTestId('notification-contact-picker').screenshot({ path: path.join(output, 'filters.png') })
  const position = page.getByTestId('notif-position-select')
  for (const corner of ['top-left', 'top-center', 'bottom-left', 'bottom-right']) {
    await position.selectOption(corner)
    await page.getByTestId('notif-test-btn').click()
    const popup = await inspectPopup(corner, 'xwechat 通知测试', '这是一条测试桌面通知，点击可返回主窗口。', corner)
    await popup.getByRole('button', { name: '关闭', exact: true }).click({ noWaitAfter: true })
    await wait('test popup dismissed', () => popup.isClosed())
  }
  await position.selectOption('top-right')
  await page.getByTestId('notif-test-btn').click()
  const testPopup = await inspectPopup('settings-test', 'xwechat 通知测试', '这是一条测试桌面通知，点击可返回主窗口。')
  const notice = page.getByTestId('notif-notice')
  await notice.waitFor({ state: 'visible' })
  const receipt = await notice.textContent()
  assert.equal(receipt, '应用测试浮窗已打开。请检查通知是否可见。')
  report.notifications['settings-test'].receipt = receipt
  report.notifications['settings-test'].nativePolicy = await nativePolicy.textContent()
  assert.equal(await page.getByTestId('notif-action-error').count(), 0)
  await testPopup.getByRole('button', { name: '关闭', exact: true }).click({ noWaitAfter: true })
  await wait('test popup dismissed', () => testPopup.isClosed())
  await page.getByRole('button', { name: '关闭设置', exact: true }).click()
  await invokeTrayItem('静音通知')
  await wait('tray mute persisted', async () => (await getSettings()).muted)
  await invokeTrayItem('隐藏主窗口')
  await wait('tray concealed the main window', () => main.evaluate(w => !w.isVisible()))
  await invokeTrayItem('打开设置')
  await wait('tray restored the main window with settings', async () =>
    await main.evaluate(w => w.isVisible()) && await page.getByTestId('notif-muted-banner').isVisible())
  await invokeTrayItem('静音通知')
  await wait('tray mute cleared in the rendered settings', async () =>
    !(await getSettings()).muted && !(await page.getByTestId('notif-muted-banner').count()))
  await page.getByRole('button', { name: '关闭设置', exact: true }).click()
  report.notifications.trayMenuCallbacks = ['mute', 'hide', 'open-settings', 'unmute']

  // Select a different real conversation first: visiting the default chat route must not satisfy click-through.
  await page.getByTestId('session-list-panel').getByText('Synthetic B1 decoy', { exact: true }).click()
  await wait('selected decoy conversation', async () => route(`/chat/${decoy}`) &&
    await page.locator('.msg-bubble').filter({ hasText: /^synthetic decoy row$/ }).isVisible())
  await page.getByRole('button', { name: '搜索', exact: true }).click()
  await wait('search route outside both conversations', () => route('/search'))
  await commit(1, initial.revision)
  const unmasked = await inspectPopup('unmasked', 'Synthetic C1 peer', 'synthetic live row 1')
  report.notifications.unmasked.badges = await badges(1)
  assert.ok(route('/search'), 'An unsolicited notification changed the main route')

  const toggleAt = Date.now()
  await page.getByRole('button', { name: '开启隐私模式', exact: true }).click()
  await wait('privacy toggle retracting the existing popup', () => unmasked.isClosed())
  report.notifications.privacyRetractionMs = Date.now() - toggleAt
  assert.ok(report.notifications.privacyRetractionMs < 3000, 'The old popup did not close promptly on the privacy change')
  await wait('first notification revision archived', async () => {
    const state = await status()
    return state.revision === initial.revision + 1 && ready(state, state.generation)
  })

  await page.evaluate(() => window.wechatDesktop.minimize())
  await wait('main window minimized', () => main.evaluate(w => w.isMinimized()))
  await commit(2, initial.revision + 1)
  const masked = await inspectPopup('masked', 'xwechat', '有新消息')
  report.notifications.masked.badges = await badges(2)
  assert.ok(await main.evaluate(w => w.isMinimized()), 'The popup restored the main window without a click')
  assert.equal(await masked.locator('img.avatar').count(), 0)
  assert.doesNotMatch(await masked.locator('.card').textContent(), /Synthetic C1 peer|synthetic live row/i)
  await masked.locator('.body').click({ noWaitAfter: true })
  const opened = await wait('actual click opening the target conversation', async () => {
    if (!masked.isClosed() || !route(`/chat/${peer}`) || !(await main.evaluate(w => w.isVisible() && !w.isMinimized()))) return false
    return await visible('synthetic live row 2')
  })
  const published = await wait('target revision archived', async () => {
    const state = await status()
    return state.revision === initial.revision + 2 && ready(state, state.generation) && state
  })
  await wait('matching message in the real chat API response', () => report.messageReads.some(r => r.generation === published.generation &&
    r.markers.some(m => m.message === 'synthetic live row 2' && m.id === opened.id)))
  assert.equal(published.account, account)
  report.notifications.opened = { path: new URL(page.url()).pathname, id: opened.id, revision: published.revision, badges: await badges(0) }
}
