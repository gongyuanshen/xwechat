const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')

module.exports = async function verifyChatSessionPopout({ application, page, fixture, wait, control, app,
  output, initial, visible, ready, report, mainCdp, publishFixture }) {
  const { account, peer, secondary } = fixture
  const decoy = `${peer}_decoy`
  const windows = () => application.windows().filter(win => new URL(win.url()).searchParams.get('popout') === '1')
  const mainSession = name => page.getByTestId('session-list-panel').getByText(name, { exact: true })
  const status = (name = account) => control(`/api/decrypt/snapshot-refresh/status?account=${name}`, 'GET')
  const command = async (name, owner, expected, args = {}) => {
    const response = await fetch(new URL(`/api/decrypt/snapshot-refresh/${name}`, app), {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(5000),
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ account: owner, ...args }),
    })
    const body = await response.json()
    assert.equal(response.status, expected, `${name} for ${owner}: ${JSON.stringify(body)}`)
    return body
  }
  const message = n => `synthetic live row ${n}`
  const popupEvents = [], popupReads = [], popupErrors = [], watcherWrites = []
  await page.getByTestId('chat-popout-btn').click()
  const popup = await wait('real conversation window', () => windows()[0])
  const win = await application.browserWindow(popup)
  const identity = () => win.evaluate(w => ({ windowId: w.id, webContentsId: w.webContents.id }))
  const binding = (target = popup) => target.evaluate(async () => ({ brand: window.wechatDesktop.__brand,
    pinned: window.wechatDesktop.isSessionWindow, context: await window.wechatDesktop.getSessionWindowContext(),
    hasAdmin: ['openSessionChatWindow', 'setActiveAccount', 'getOutputDir', 'setNotificationSettings'].some(k => k in window.wechatDesktop) }))
  const expectedBinding = { brand: 'xwechat', pinned: true, context: { account, username: peer }, hasAdmin: false }
  const row = (target, text) => target.locator('.msg-bubble').filter({ hasText: text })
  const popupRow = text => popup.evaluate(text => window.__c1VisibleRows[text], text)

  await wait('new conversation window completing its initial load', async () =>
    await win.evaluate(w => w.isVisible()) && await popupRow('synthetic baseline row'))
  assert.deepEqual(await binding(), expectedBinding)
  popup.on('pageerror', error => popupErrors.push(error.message))
  const cdp = await popup.context().newCDPSession(popup)
  const streams = new Set()
  cdp.on('Network.requestWillBeSent', event => {
    const url = new URL(event.request.url)
    if (url.origin !== app.origin) return
    if (event.request.method === 'POST' && /^\/api\/decrypt\/snapshot-refresh\/(start|stop|once)$/.test(url.pathname)) {
      watcherWrites.push(url.pathname)
    }
    if (url.pathname === '/api/decrypt/snapshot-refresh/events' && url.searchParams.get('account') === account) streams.add(event.requestId)
  })
  cdp.on('Network.eventSourceMessageReceived', event => {
    if (!streams.has(event.requestId) || event.eventName !== 'snapshot_changed') return
    try {
      const data = JSON.parse(event.data)
      assert.ok(data.account === account && Number.isSafeInteger(data.sequence))
      popupEvents.push(data.sequence)
    } catch (error) { popupErrors.push(error.message) }
  })
  popup.on('response', async response => {
    const url = new URL(response.url())
    if (url.origin !== app.origin || url.pathname !== '/api/chat/messages') return
    try {
      assert.equal(url.searchParams.get('account'), account)
      assert.equal(url.searchParams.get('username'), peer)
      assert.ok(response.ok())
      const data = await response.json()
      assert.equal(data.username, peer)
      popupReads.push({ generation: data.snapshotGeneration,
        markers: data.messages.filter(m => /^synthetic live row [12]$/.test(m.content))
          .map(m => ({ message: m.content, id: String(m.id) })) })
    } catch (error) {
      if (response.request().failure()?.errorText !== 'net::ERR_ABORTED') popupErrors.push(error.message)
    }
  })
  await cdp.send('Network.enable')
  // Attach observers before a fresh renderer subscription, while this window has no draft.
  assert.equal((await popup.reload({ waitUntil: 'domcontentloaded' })).status(), 200)
  await wait('pinned conversation baseline and own SSE stream', async () => popupEvents.length &&
    await popupRow('synthetic baseline row') && await win.evaluate(w => w.isVisible()))
  assert.deepEqual(await binding(), expectedBinding)
  assert.equal(await popup.getByTestId('session-list-panel').count(), 0)
  const before = await identity()
  assert.notEqual(before.windowId, await (await application.browserWindow(page)).evaluate(w => w.id))

  const current = await status(), other = await status(secondary.account)
  assert.ok(ready(current, current.generation))
  assert.equal(current.active_account, account)
  const sharedStart = await Promise.all([1, 2].map(() => command('start', account, 202, {
    interval_seconds: current.interval_seconds,
  })))
  assert.ok(sharedStart.every(state => state.enabled && state.active_account === account && state.request_id === current.request_id))
  for (const name of ['start', 'once']) {
    const denied = await command(name, secondary.account, 409)
    assert.equal(denied.detail.stage, 'busy')
  }
  const stoppedOther = await command('stop', secondary.account, 200)
  assert.equal(stoppedOther.active_account, account)
  assert.equal(stoppedOther.enabled, false)
  assert.deepEqual([stoppedOther.generation, stoppedOther.revision], [other.generation, other.revision])
  const stillActive = await status()
  assert.equal(stillActive.active_account, account)
  assert.ok(stillActive.enabled)
  assert.deepEqual([stillActive.generation, stillActive.revision, stillActive.request_id],
    [current.generation, current.revision, current.request_id])
  report.popouts.watcherContention = { owner: account, reusedRequestId: current.request_id,
    rejectedAlternateCommands: ['start', 'once'], alternateStopKeptActiveOwner: true }

  async function publish(n) {
    const prev = await status()
    assert.equal(prev.revision, initial.revision + n - 1)
    assert.ok(ready(prev, prev.generation))
    const commit = await publishFixture(n)
    assert.equal(commit.revision, prev.revision + 1)
    assert.equal(commit.message, message(n))
    return wait(`published and archived revision ${n}`, async () => {
      const next = await status()
      assert.equal(next.error, null)
      return ready(next, next.generation) && next.revision === initial.revision + n && next
    })
  }
  const readMatches = (reads, generation, n, id) => reads.some(read => read.generation === generation &&
    read.markers.some(item => item.message === message(n) && item.id === id))
  const mainSequence = report.sse.at(-1).sequence, popupSequence = popupEvents.at(-1)
  const publishedFirst = await publish(1)
  const both = await wait('both window DOMs, HTTP reads and SSE sequences', async () => {
    const left = await visible(message(1)), right = await popupRow(message(1))
    const event = report.sse.find(item => item.sequence > mainSequence && popupEvents.includes(item.sequence) &&
      item.sequence > popupSequence)
    if (!left || !right || !event) return false
    if (!readMatches(report.messageReads, publishedFirst.generation, 1, left.id) ||
        !readMatches(popupReads, publishedFirst.generation, 1, right.id)) return false
    assert.equal(right.id, left.id)
    return { id: left.id, generation: publishedFirst.generation, sequence: event.sequence }
  })
  report.popouts.both = both
  console.log('Both windows received the same snapshot event and message')

  const priorReads = popupReads.length
  await popup.getByTestId('chat-refresh').click()
  await wait('popout refresh rereading the published view', () =>
    readMatches(popupReads.slice(priorReads), publishedFirst.generation, 1, both.id))
  assert.deepEqual(watcherWrites, [], 'Popout refresh should not modify the shared watcher')

  const draft = 'unsubmitted B2 fixture draft'
  const composer = popup.getByRole('textbox', { name: '输入消息', exact: true })
  await composer.fill(draft)
  await popup.evaluate(() => window.wechatDesktop.close())
  await wait('close hiding the same conversation window', async () => !popup.isClosed() && await win.evaluate(w => !w.isVisible()))
  await page.keyboard.press('Control+k')
  const switcher = page.getByTestId('quick-switcher-input')
  await switcher.waitFor()
  await switcher.press('Home')
  const active = page.locator('[data-testid="quick-switcher-option"][aria-selected="true"]')
  const firstChoice = await active.getAttribute('data-username')
  await switcher.press('ArrowDown')
  assert.notEqual(await active.getAttribute('data-username'), firstChoice)
  await switcher.press('ArrowUp')
  assert.equal(await active.getAttribute('data-username'), firstChoice)
  await switcher.fill(decoy)
  await wait('quick switcher selected the intended session', async () => await active.getAttribute('data-username') === decoy)
  await page.getByTestId('quick-switcher-dialog').screenshot({ path: path.join(output, 'quick-switcher.png') })
  await switcher.press('Enter')
  await wait('main selecting the distinct conversation', async () => new URL(page.url()).pathname === `/chat/${decoy}` &&
    await row(page, 'synthetic decoy row').isVisible())
  report.popouts.quickSwitcher = { firstChoice, selected: decoy, arrows: ['down', 'up'] }
  const publishedSecond = await publish(2)
  await mainSession('Synthetic C1 peer').click({ button: 'right' })
  await page.getByTestId('session-context-popout').click()
  const reopened = await wait('reopened conversation with new row and draft', async () => {
    if (popup.isClosed() || !(await win.evaluate(w => w.isVisible()))) return false
    return popupRow(message(2))
  })
  assert.deepEqual(await identity(), before)
  assert.deepEqual(await binding(), expectedBinding)
  assert.equal(windows().length, 1)
  const draftText = await composer.evaluate(el => el.value ?? el.textContent)
  assert.equal(draftText, draft)
  assert.equal(new URL(page.url()).pathname, `/chat/${decoy}`)
  assert.equal(await row(page, message(2)).count(), 0)
  await wait('reopened window reads the second verified revision', () => readMatches(popupReads, publishedSecond.generation, 2, reopened.id))
  assert.deepEqual(popupErrors, [])
  assert.deepEqual(watcherWrites, [], 'The same-account popout tried to modify the active watcher')
  await popup.screenshot({ path: path.join(output, 'popout-reopened.png') })
  report.popouts.reopened = { ...before, draftPreserved: true, mainPath: new URL(page.url()).pathname, id: reopened.id,
    generation: publishedSecond.generation, revision: publishedSecond.revision, pinned: expectedBinding.context }

  const measureComposer = () => composer.evaluate(async input => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    const history = document.querySelector('.message-list')
    const footer = input.parentElement.querySelector('.chat-input-footer')
    const label = footer.querySelector('.chat-input-btn-send span')
    const notice = footer.querySelector('.chat-input-attachment-notice')
    const workspace = input.closest('.message-input-workspace').getBoundingClientRect()
    return {
      width: innerWidth, buttonLines: label.clientHeight / parseFloat(getComputedStyle(label).lineHeight),
      bottomGap: history.scrollHeight - history.clientHeight - history.scrollTop,
      inputHeight: input.clientHeight, lineHeight: parseFloat(getComputedStyle(input).lineHeight),
      noticeHeight: notice.getBoundingClientRect().height, overflow: footer.scrollWidth - footer.clientWidth,
      footerFits: footer.getBoundingClientRect().bottom <= workspace.bottom && workspace.bottom <= innerHeight,
    }
  })
  const normal = await measureComposer()
  const originalSize = await win.evaluate(w => w.getSize())
  await win.evaluate(w => w.setSize(w.getMinimumSize()[0], w.getSize()[1]))
  const targetWidth = await win.evaluate(w => w.getContentSize()[0])
  assert.ok(targetWidth < normal.width)
  const minimum = await wait('minimum-width conversation layout', async () => {
    const layout = await measureComposer()
    return Math.abs(layout.width - targetWidth) <= 1 && layout
  })
  await popup.screenshot({ path: path.join(output, 'popout-minimum.png') })
  const handle = popup.getByRole('separator', { name: '调整输入框高度' })
  const { x, y, width } = await handle.boundingBox()
  await popup.mouse.move(x + width / 2, y + 2)
  await popup.mouse.down()
  await popup.mouse.move(x + width / 2, y + 80)
  await popup.mouse.up()
  assert.equal(await handle.getAttribute('aria-valuenow'), await handle.getAttribute('aria-valuemin'))
  await composer.fill(Array(30).fill(draft).join('\n'))
  const compact = await measureComposer()
  assert.ok(await composer.evaluate(input => input.scrollHeight > input.clientHeight))
  await composer.fill(draft)
  await handle.dblclick()
  await win.evaluate((w, size) => w.setSize(...size), originalSize)
  report.popouts.layout = { normal, minimum, compact }
  for (const layout of [normal, minimum, compact]) {
    assert.ok(Math.abs(layout.bottomGap) <= 2, `Lost end of history at ${layout.width}px by ${layout.bottomGap}px`)
    assert.equal(layout.buttonLines, 1, `Button label wraps at ${layout.width}px`)
    assert.ok(layout.noticeHeight > 0 && layout.overflow === 0 && layout.footerFits, `Clipped footer at ${layout.width}px`)
    assert.ok(layout.inputHeight >= Math.floor(layout.lineHeight), `Clipped draft at ${layout.width}px`)
  }

  // A group exercises the @chatroom path, which Nuxt can render as either @ or %40.
  const group = `${peer}@chatroom`
  await mainSession('Synthetic B3 group').click()
  await row(page, 'synthetic group row from peer').waitFor()
  await page.getByTestId('chat-popout-btn').click()
  const groupPopup = await wait('independent group window', () => windows().find(w => w !== popup))
  groupPopup.on('pageerror', error => popupErrors.push(error.message))
  groupPopup.on('request', request => {
    const url = new URL(request.url())
    if (url.origin !== app.origin) return
    if (url.searchParams.get('account') === secondary.account) popupErrors.push('Foreign account read in group window')
    if (request.method() !== 'GET' && url.pathname.startsWith('/api/decrypt/snapshot-refresh/')) watcherWrites.push(url.pathname)
  })
  const groupRow = row(groupPopup, 'synthetic group row from peer')
  await groupRow.waitFor()
  const groupInput = groupPopup.getByRole('textbox', { name: '输入消息', exact: true })
  const groupDraft = 'unsent B2 group draft'
  await groupInput.fill(groupDraft)
  await page.getByTestId('chat-popout-btn').click()
  assert.equal(await groupPopup.evaluate(() => window.wechatDesktop.setTitleBarTheme(
    document.documentElement.classList.contains('dark') ? 'dark' : 'light')), true)
  await groupPopup.screenshot({ path: path.join(output, 'popout-group.png') })
  await mainSession('Synthetic C1 peer').click()
  await row(page, message(2)).waitFor()

  const secondaryStreams = new Set(), secondaryEvents = [], secondaryReads = [], secondaryErrors = []
  mainCdp.on('Network.requestWillBeSent', event => {
    const url = new URL(event.request.url)
    if (url.origin === app.origin && url.pathname === '/api/decrypt/snapshot-refresh/events' &&
        url.searchParams.get('account') === secondary.account) secondaryStreams.add(event.requestId)
  })
  mainCdp.on('Network.eventSourceMessageReceived', event => {
    if (!secondaryStreams.has(event.requestId) || event.eventName !== 'snapshot_changed') return
    try {
      const data = JSON.parse(event.data)
      assert.ok(data.account === secondary.account && Number.isSafeInteger(data.sequence))
      secondaryEvents.push(data.sequence)
    } catch (error) { secondaryErrors.push(error.message) }
  })
  page.on('response', async response => {
    const url = new URL(response.url())
    if (url.origin !== app.origin || url.pathname !== '/api/chat/messages' ||
        url.searchParams.get('account') !== secondary.account) return
    try {
      assert.equal(url.searchParams.get('username'), peer)
      assert.ok(response.ok())
      const data = await response.json()
      assert.equal(data.username, peer)
      secondaryReads.push({ generation: data.snapshotGeneration, messages: data.messages })
    } catch (error) {
      if (response.request().failure()?.errorText !== 'net::ERR_ABORTED') secondaryErrors.push(error.message)
    }
  })

  const detailsShown = []
  async function selectAccount(target) {
    await page.getByRole('button', { name: '切换账号', exact: true }).click()
    const dialog = page.locator('.account-info-dialog')
    const choice = dialog.getByRole('button').filter({ has: page.getByText(target, { exact: true }) })
    assert.equal(await choice.getByText('DB', { exact: true }).count(), 1)
    assert.equal(await choice.getByText('图片', { exact: true }).count(), 0, 'The account has no image key')
    const [response] = await Promise.all([page.waitForResponse(item => {
      const url = new URL(item.url())
      return url.origin === app.origin && url.pathname === '/api/chat/account_info' && url.searchParams.get('account') === target
    }), choice.click()])
    assert.ok(response.ok())
    const details = await response.json()
    assert.equal(details.account, target)
    assert.ok(path.isAbsolute(details.dataSourcePath))
    await wait('matching account detail shown in the dialog', () => dialog.getByText(details.dataSourcePath, { exact: true }).isVisible())
    detailsShown.push(details.account)
    await dialog.locator('button[title="关闭"]').click()
  }
  async function assertPinnedDrafts() {
    assert.equal(windows().length, 2)
    assert.deepEqual(await binding(groupPopup), { ...expectedBinding, context: { account, username: group } })
    assert.equal(await groupInput.inputValue(), groupDraft)
    assert.ok(await groupRow.isVisible())
    assert.equal(await row(groupPopup, secondary.message).count(), 0)
    assert.deepEqual(await identity(), before)
    assert.deepEqual(await binding(), expectedBinding)
    assert.equal(await composer.evaluate(el => el.value ?? el.textContent), draft)
    assert.ok(await row(popup, message(2)).isVisible())
    assert.equal(await row(popup, secondary.message).count(), 0)
  }

  const getFilter = owner => page.evaluate(a => window.wechatDesktop.getNotificationSettings(a), owner)
  const setFilter = (owner, patch) => page.evaluate(([a, patch]) => window.wechatDesktop.setNotificationSettings(a, patch), [owner, patch])
  const inherited = await getFilter(account)
  assert.equal(inherited.enabled, false)
  assert.equal(inherited.usesLegacyFilter, true)
  assert.deepEqual(inherited.blacklist, [])
  const primaryFilter = await setFilter(account, { mode: 'whitelist', whitelist: [decoy] })
  assert.equal(primaryFilter.enabled, false)
  assert.equal(primaryFilter.usesLegacyFilter, false)
  assert.deepEqual(primaryFilter.blacklist, [])
  console.log('Switching the main window from the first account to the second')
  await selectAccount(secondary.account)
  const secondInitial = await wait('second account selected and owning the watcher', async () => {
    const view = await status(secondary.account), pinned = await status()
    if (!view.enabled || !ready(view, view.generation) || pinned.active_account !== secondary.account || pinned.enabled ||
        !secondaryEvents.length || !(await row(page, secondary.baseline).isVisible())) return false
    assert.equal(view.active_account, secondary.account)
    assert.equal(pinned.revision, publishedSecond.revision)
    return view
  })
  assert.deepEqual(await getFilter(secondary.account), { ...inherited, account: secondary.account })
  await assert.rejects(setFilter(account, { mode: 'all' }), /账号已改变/)
  const secondaryFilter = await setFilter(secondary.account, { mode: 'blacklist', blacklist: [peer] })
  assert.equal(secondaryFilter.enabled, false)
  assert.deepEqual(secondaryFilter.blacklist, [peer])
  assert.deepEqual(secondaryFilter.whitelist, [])
  const secondarySequence = secondaryEvents.at(-1)
  await fs.rename(secondary.commit, secondary.wal)
  const secondLive = await wait('second account publishing its own WAL while the first-account window remains open', async () => {
    const view = await status(secondary.account)
    if (view.active_account !== secondary.account || !ready(view, view.generation) || view.revision !== secondInitial.revision + 1 ||
        !secondaryEvents.some(seq => seq > secondarySequence) || !(await row(page, secondary.message).isVisible())) return false
    const id = await row(page, secondary.message).evaluate(el => el.closest('[data-msg-id]').getAttribute('data-msg-id'))
    return secondaryReads.some(read => read.generation === view.generation && read.messages.some(m =>
      m.content === secondary.message && String(m.id) === id)) && { id, generation: view.generation, revision: view.revision }
  })
  const pinnedReadCount = popupReads.length
  await popup.getByTestId('chat-refresh').click()
  await wait('pinned window re-reading its published first-account snapshot during the second account sync', () =>
    readMatches(popupReads.slice(pinnedReadCount), publishedSecond.generation, 2, reopened.id))
  await assertPinnedDrafts()
  const pinnedStatus = await status()
  assert.equal(pinnedStatus.active_account, secondary.account)
  assert.equal(pinnedStatus.revision, publishedSecond.revision)
  assert.equal(pinnedStatus.generation, publishedSecond.generation)
  assert.equal(pinnedStatus.enabled, false)
  assert.equal(await row(page, message(2)).count(), 0)
  assert.deepEqual(watcherWrites, [])

  console.log('Switching the main window back to the first account')
  const beforeReturn = report.messageReads.length
  await selectAccount(account)
  await wait('first account owning the watcher again and main reading its own data', async () => {
    const view = await status(), other = await status(secondary.account)
    return view.active_account === account && ready(view, publishedSecond.generation) && !other.enabled &&
      other.active_account === account && await row(page, message(2)).isVisible() &&
      readMatches(report.messageReads.slice(beforeReturn), publishedSecond.generation, 2, reopened.id)
  })
  await assertPinnedDrafts()
  report.popouts.group = { pinned: true, themeApplied: true, draftPreserved: true, windows: windows().length }
  assert.equal(await row(page, secondary.message).count(), 0)
  assert.deepEqual(watcherWrites, [])
  assert.deepEqual([...popupErrors, ...secondaryErrors], [])
  assert.deepEqual(await getFilter(account), primaryFilter)
  await assert.rejects(getFilter(secondary.account), /账号已改变/)
  report.popouts.filters = { primary: primaryFilter.mode, secondary: secondaryFilter.mode,
    inheritedListsHidden: true, freshRulesIsolated: true, staleReadAndWriteRejected: true }
  report.popouts.accountSwitch = { accounts: [account, secondary.account, account], secondLive,
    pinnedRevision: pinnedStatus.revision, draftPreserved: true, popoutWatcherCommands: watcherWrites.length, detailsShown }
}
