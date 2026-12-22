const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const path = require('node:path')

module.exports = async function verifyChatSessionDetails({ page, fixture, wait, control, app, output, initial, ready, report, publishFixture }) {
  const { account, peer } = fixture
  const group = `${peer}@chatroom`
  const drawer = page.getByTestId('session-detail-drawer')
  const fastSection = drawer.getByTestId('session-detail-fast-section')
  const total = drawer.getByTestId('detail-metric-total')
  const extraError = drawer.getByTestId('session-detail-extra-error')
  const extraLoading = drawer.getByTestId('session-detail-extra-loading')
  const open = page.getByTestId('chat-session-detail-btn')
  const close = drawer.getByTestId('session-detail-close-btn')
  const refresh = drawer.getByTestId('session-detail-refresh-btn')
  const mainPortrait = drawer.getByTestId('session-detail-main-avatar')
  const status = () => control(`/api/decrypt/snapshot-refresh/status?account=${account}`, 'GET')
  const route = username => decodeURIComponent(new URL(page.url()).pathname) === `/chat/${username}`
  const matches = (url, pathname, params = {}) => url.origin === app.origin && decodeURIComponent(url.pathname) === pathname &&
    url.searchParams.get('account') === account && Object.entries(params).every(([key, value]) => url.searchParams.get(key) === value)
  const detailPath = (username, phase) => `/api/chat/sessions/${username}/detail-${phase}`
  const replied = (pathname, params) => page.waitForResponse(r => matches(new URL(r.url()), pathname, params))
  const unfilteredReply = username => page.waitForResponse(r => {
    const url = new URL(r.url())
    return matches(url, '/api/chat/messages', { username }) && !url.searchParams.has('render_types') &&
      !url.searchParams.has('sender_username')
  })
  const hasText = (locator, text) => locator.getByText(text, { exact: true }).isVisible()
  const row = text => page.locator('.msg-bubble').filter({ hasText: text })
  const failed = new Set()
  page.on('requestfailed', request => failed.add(request))

  function avatarUrl(username) {
    const url = new URL('/api/chat/avatar', app.origin)
    url.search = new URLSearchParams({ account, username })
    return url
  }
  async function assertPngResponse(username, sha256) {
    const response = await page.request.get(avatarUrl(username).href, { maxRedirects: 0 })
    assert.equal(response.status(), 200)
    assert.equal(response.headers()['content-type'], 'image/png')
    assert.equal(createHash('sha256').update(await response.body()).digest('hex'), sha256)
  }
  async function assertDecodedPortrait(container) {
    const image = container.locator('img')
    await wait('locally stored avatar decoded in the drawer', async () => await image.isVisible() &&
      await image.evaluate(node => node.complete && node.naturalWidth === 2 && node.naturalHeight === 3))
    assert.ok(matches(new URL(await image.evaluate(node => node.currentSrc)), '/api/chat/avatar', { username: peer }))
  }
  async function assertFailedPortrait(container, initial) {
    await container.getByRole('img', { name: '头像未能加载' }).waitFor({ state: 'visible' })
    assert.equal(await container.locator('img').count(), 0)
    assert.match(await container.innerText(), new RegExp(`^${initial}`))
  }

  async function holdExtra(target) {
    let held = null
    // Delay only the outbound request; continue with its untouched URL, headers and real server response.
    await page.route(url => matches(url, detailPath(target, 'extra')), route => { held = route }, { times: 1 })
    return () => wait('gated deep statistics request', () => held)
  }
  async function json(response) {
    assert.ok(response.ok(), `${response.url()} returned ${response.status()}`)
    const data = await response.json()
    assert.equal(data.status, 'success')
    return data
  }
  async function showFast(button, target, generation) {
    const [reply] = await Promise.all([replied(detailPath(target, 'fast')), button.click()])
    const data = await json(reply)
    assert.deepEqual([data.account, data.username, data.snapshotGeneration], [account, target, generation])
    await wait('rendered basic conversation identity', () => hasText(fastSection, data.displayName))
  }
  async function releaseExtra(held, target, generation, count) {
    const [reply] = await Promise.all([page.waitForResponse(r => r.url() === held.request().url()), held.continue()])
    const data = await json(reply)
    assert.deepEqual([data.account, data.username, data.snapshotGeneration, data.totalMessages], [account, target, generation, count])
    return data
  }
  async function publish(n) {
    const before = await status()
    assert.ok(ready(before, before.generation) && before.revision === initial.revision + n - 1)
    await publishFixture(n)
    return wait(`verified and archived fixture revision ${n}`, async () => {
      const next = await status()
      assert.equal(next.error, null)
      return next.revision === initial.revision + n && ready(next, next.generation) && next.generation
    })
  }

  const first = await holdExtra(peer)
  await showFast(open, peer, initial.generation)
  assert.ok(await extraLoading.isVisible())
  assert.equal(await total.count(), 0)
  await assertPngResponse(peer, fixture.detailPortrait.sha256)
  await assertDecodedPortrait(mainPortrait)
  const baseline = await releaseExtra(await first(), peer, initial.generation, 601)
  assert.deepEqual([baseline.myMessageCount, baseline.kindCounts.text, baseline.kindCounts.link, baseline.shardDistribution.length], [0, 599, 1, 1])
  assert.equal(baseline.shardDistribution[0].dbName, 'message_0.db')
  await wait('rendered private conversation total', () => hasText(total, '601'))
  await drawer.screenshot({ path: path.join(output, 'private-drawer.png') })
  report.details.twoStages = { basicBeforeStats: true, total: 601, text: 599, link: 1 }

  const styleToggle = drawer.getByTestId('reply-style-toggle')
  const style = drawer.getByRole('region', { name: '我的表达画像' })
  await styleToggle.click()
  await style.getByText('暂无本人文字样本，仍可手动填写偏好。').waitFor()
  const tone = style.getByLabel('语气句长')
  await tone.fill('简短、自然')
  await style.getByRole('button', { name: '保存偏好' }).click()
  await style.getByText('已保存到本机').waitFor()
  await styleToggle.click()
  await styleToggle.click()
  await wait('persisted writing preference after reopening', async () => await tone.isVisible() && await tone.inputValue() === '简短、自然')
  await style.locator('select').selectOption(group)
  await style.getByRole('button', { name: '查看近期发言' }).click()
  await style.getByText('synthetic group row from peer').waitFor()
  assert.equal(await style.locator('li').count(), 1)
  assert.doesNotMatch(await style.innerText(), /synthetic first group row from self/)
  await style.screenshot({ path: path.join(output, 'reply-style.png') })
  await style.getByRole('button', { name: '试写回复' }).click()
  await style.getByText('请在设置 → AI 服务中配置模型。').waitFor()
  await style.getByLabel('假设对方发来').fill('周末一起去散步吗？')
  assert.ok(await style.getByRole('button', { name: '生成草稿' }).isDisabled())
  assert.equal(await style.getByLabel('检索已入库记忆', { exact: false }).isChecked(), false)
  await style.locator('[aria-label="试写回复"]').screenshot({ path: path.join(output, 'reply-preview.png') })
  report.details.replyStyle = { ownerSamples: 0, editReopened: true, sharedGroupMessages: 1, modelRequired: true }
  await styleToggle.click()

  const textChip = drawer.getByTestId('detail-kind-text')
  await wait('system row present before text filtering', () => hasText(page, 'synthetic system marker'))
  await Promise.all([replied('/api/chat/messages', { username: peer, render_types: 'text' }), textChip.click()])
  assert.equal(await textChip.getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('select.message-filter-select').inputValue(), 'text')
  await wait('text filter including the app message and excluding the system row', async () =>
    await row('Synthetic text app message').isVisible() && await row('Synthetic card without URL').isVisible() &&
    !await hasText(page, 'synthetic system marker'))
  report.details.twoStages.appMessageCountedAsText = true
  const [links] = await Promise.all([replied('/api/chat/messages', { username: peer, render_types: 'link' }),
    drawer.getByTestId('detail-kind-link').click()])
  assert.deepEqual((await json(links)).messages.map(item => item.title), ['Synthetic card with URL'])
  await Promise.all([unfilteredReply(peer), total.click()])
  assert.equal(await page.locator('select.message-filter-select').inputValue(), 'all')
  await wait('private total restoring messages excluded by the Link filter', () => hasText(page, 'synthetic system marker'))
  assert.equal(await drawer.count(), 0)

  await open.click()
  await wait('drawer reopened on the original generation', () => hasText(total, '601'))
  const next = await publish(1)
  const pendingRefresh = await holdExtra(peer)
  await showFast(refresh, peer, next)
  const refreshed = await pendingRefresh()
  assert.equal(new URL(refreshed.request().url()).searchParams.get('refresh'), 'true')
  assert.ok(await extraLoading.isVisible(), 'Show loading, not a snapshot error while new statistics are pending')
  assert.equal(await extraError.count(), 0)
  assert.equal(await total.count(), 0)
  await releaseExtra(refreshed, peer, next, 602)
  await wait('refreshed private conversation total', () => hasText(total, '602'))

  await close.click()
  const crossing = await holdExtra(peer)
  await showFast(open, peer, next)
  const latest = await publish(2)
  await releaseExtra(await crossing(), peer, latest, 603)
  await wait('explicit error for two completed reads crossing a verified generation', () => extraError.isVisible())
  assert.match(await extraError.innerText(), /聊天快照在读取期间已更新/)
  assert.equal(await total.count(), 0)
  const [retryReply] = await Promise.all([replied(detailPath(peer, 'extra'), { refresh: 'true' }),
    drawer.getByTestId('session-detail-extra-retry-btn').click()])
  assert.equal((await json(retryReply)).snapshotGeneration, latest)
  await wait('retry rendering matched-generation statistics', () => hasText(total, '603'))
  report.details.generations = { refreshWaited: true, mismatchBlocked: true, retryTotal: 603 }

  await drawer.getByTestId('session-detail-close-btn').click()
  await page.getByRole('button', { name: '查本会话', exact: true }).click()
  const scope = page.locator('.search-scope-inline button[title="当前会话"].scope-inline-btn-active')
  await scope.waitFor({ state: 'visible' })
  assert.equal(await drawer.count(), 0)
  const search = page.locator('.search-input-inline')
  await search.fill('synthetic baseline row')
  const [match] = await Promise.all([replied('/api/chat/search', { username: peer, q: 'synthetic baseline row' }), search.press('Enter')])
  assert.ok(match.ok())
  await page.locator('.sidebar-result-content').getByText('synthetic baseline row', { exact: true }).waitFor({ state: 'visible' })
  await page.locator('.search-sidebar-close').click()

  const older = await holdExtra(peer)
  await showFast(open, peer, latest)
  const oldRequest = (await older()).request()
  await page.getByTestId('session-list-panel').getByText('Synthetic B1 decoy', { exact: true }).click()
  await wait('selection cancelling the old statistics request', async () => route(`${peer}_decoy`) &&
    await drawer.count() === 0 && failed.has(oldRequest))
  assert.equal(oldRequest.failure()?.errorText, 'net::ERR_ABORTED')
  await open.click()
  await wait('decoy renders its own one-message total', () => hasText(total, '1'))
  await assertPngResponse(`${peer}_decoy`, fixture.detailPortrait.truncatedSha256)
  await assertFailedPortrait(mainPortrait, 'S')
  await close.click()
  await page.getByTestId('session-list-panel').getByText('Synthetic C1 peer', { exact: true }).click({ button: 'right' })
  await page.getByTestId('session-context-detail').click()
  await wait('context-menu entry switching back to the private drawer', () => hasText(total, '603'))
  await assertDecodedPortrait(mainPortrait)
  const commonGroup = drawer.getByTestId('detail-common-group-row').filter({ hasText: 'Synthetic B3 group' })
  const absent = await page.request.get(avatarUrl(group).href, { maxRedirects: 0 })
  assert.equal(absent.status(), 404)
  assert.equal((await absent.json()).detail, 'Avatar not found.')
  await assertFailedPortrait(commonGroup.getByTestId('session-detail-row-avatar'), '群')
  await commonGroup.click()
  await wait('shared-group click opening the actual group conversation', async () => route(group) && await drawer.count() === 0)
  await open.click()
  await wait('actual group statistics', () => hasText(total, '4'))
  assert.ok(await fastSection.getByText('Synthetic B3 announcement', { exact: true }).isVisible())
  assert.ok(await hasText(drawer.getByTestId('detail-metric-mine'), '2'))
  await assertFailedPortrait(mainPortrait, 'S')
  const sender = drawer.getByTestId('detail-top-sender-row').and(drawer.locator(`[data-sender-username=${JSON.stringify(peer)}]`))
  assert.ok(await hasText(sender, '2 · 50.0%'))
  await assertDecodedPortrait(sender.getByTestId('session-detail-row-avatar'))
  await sender.scrollIntoViewIfNeeded()
  await page.screenshot({ path: path.join(output, 'group-video-ranking.png') })
  report.details.avatars = { decodedLocalPng: true, blankLocalResult: 404, corruptPngResponse: 200,
    absentAndDecodeFailedVisible: true, unaffectedSenderPortrait: true }
  const mine = drawer.getByTestId('detail-metric-mine')
  const [mineReply] = await Promise.all([
    replied('/api/chat/messages', { username: group, sender_username: account }), mine.click(),
  ])
  const myRows = (await json(mineReply)).messages
  assert.deepEqual(myRows.map(item => item.localId).sort(), [1, 4])
  assert.ok(myRows.every(item => item.isSent))
  await wait('self filter visible', async () => await mine.getAttribute('aria-pressed') === 'true' &&
    await row('synthetic first group row from self').isVisible() && !await row('synthetic group row from peer').count())
  const shard = drawer.getByTestId('detail-shard-row')
  const [aroundReply] = await Promise.all([replied('/api/chat/messages/around', { username: group }), shard.click()])
  const shardAnchor = (await json(aroundReply)).anchorId
  assert.equal(shardAnchor, myRows.find(item => item.localId === 1).id)
  await page.getByTitle('回到最新', { exact: true }).waitFor()
  await row('synthetic group row from peer').waitFor()
  await page.getByTitle('回到最新', { exact: true }).click()
  await wait('returning from a shard restores the self filter', async () =>
    await page.getByTestId('sender-filter-banner').isVisible() && !await row('synthetic group row from peer').count())
  await open.click()
  await sender.waitFor()
  const [senderReply] = await Promise.all([
    replied('/api/chat/messages', { username: group, sender_username: peer }), sender.click(),
  ])
  const senderRows = (await json(senderReply)).messages
  assert.deepEqual(senderRows.map(m => m.localId).sort(), [2, 3])
  const peerVideo = senderRows.find(m => m.localId === 3)
  assert.deepEqual([peerVideo.renderType, peerVideo.senderUsername], ['video', peer])
  const videoRow = page.locator(`[data-msg-id=${JSON.stringify(peerVideo.id)}]`)
  const banner = page.getByTestId('sender-filter-banner')
  await wait('group sender filter applying in the live view', async () => await banner.isVisible() &&
    await row('synthetic group row from peer').isVisible() && await videoRow.isVisible() &&
    !await row('synthetic first group row from self').count())
  const [anchorReply] = await Promise.all([replied('/api/chat/messages/anchor', { username: group, kind: 'first' }),
    drawer.getByTestId('session-detail-jump-first').click()])
  const anchor = await json(anchorReply)
  assert.ok(anchor.anchorId)
  const firstRow = page.locator(`[data-msg-id=${JSON.stringify(anchor.anchorId)}]`)
  await wait('group first-message context showing the other sender', () => firstRow.isVisible())
  assert.match(await firstRow.innerText(), /synthetic first group row from self/)
  assert.equal(await banner.count(), 0, 'Unfiltered first-message context must not say it is filtered by sender')
  await page.getByTitle('回到最新', { exact: true }).click()
  await wait('return to live view retaining the sender filter', async () => await banner.isVisible() &&
    await row('synthetic group row from peer').isVisible() && !await row('synthetic first group row from self').count())
  await open.click()
  await wait('group total available while one sender is selected', () => hasText(total, '4'))
  await Promise.all([unfilteredReply(group), total.click()])
  await wait('group total restoring both senders', async () => !await banner.count() &&
    await row('synthetic group row from peer').isVisible() && await row('synthetic first group row from self').isVisible())
  report.details.actions = { kindFilter: 'text', searchScope: 'conversation', priorRequestAborted: true, decoyTotal: 1,
    commonGroup: group, sender: peer, firstMessageId: anchor.anchorId, senderFilterRestored: true,
    allMessagesClearedKindAndSender: true, linkTileMatchedVisibleMessages: true,
    groupTotal: 4, myGroupMessages: myRows.length, shardAnchor, selfFilterRestored: true, rankedPeerMessages: senderRows.length, nativeVideoIncludedInSenderFilter: true }
}
