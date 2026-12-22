const assert = require('node:assert/strict')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')

module.exports = async function verifyChatMatterReminders({ page, fixture, wait, control, app, output, report }) {
  const { account, peer } = fixture
  const title = 'Synthetic B4 matter'
  const message = 'synthetic baseline row'
  const dialog = page.getByRole('dialog', { name: '从原消息保存事项' })
  const details = page.getByRole('region', { name: '事项详情' })
  const advance = details.getByTestId('matter-reminder-before-15m').locator('em')
  const due = details.getByTestId('matter-reminder-on-time').locator('em')
  const list = () => control(`/api/matters?account=${account}`, 'GET')
  const reply = (pathname, method) => page.waitForResponse(r => {
    const url = new URL(r.url())
    return url.origin === app.origin && url.pathname === pathname && url.searchParams.get('account') === account &&
      r.request().method() === method
  })
  const posted = async (pathname, method, click) => {
    const [response] = await Promise.all([reply(pathname, method), click.click()])
    assert.ok(response.ok(), `${method} ${pathname}: ${response.status()} ${await response.text()}`)
    return response.json()
  }
  async function deadlineAfter(seconds) {
    // datetime-local stores local minutes, not UTC or seconds.
    const { value, timestamp } = await page.evaluate(minimum => {
      const date = new Date(Math.ceil((Date.now() + minimum * 1000) / 60_000) * 60_000)
      const two = number => String(number).padStart(2, '0')
      return { value: `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}T${two(date.getHours())}:${two(date.getMinutes())}`,
        timestamp: date.getTime() / 1000 }
    }, seconds)
    await dialog.locator('input[type=datetime-local]').fill(value)
    return timestamp
  }
  async function queue() {
    const url = new URL(`/api/ai/events?notifications=true&account=${account}`, app)
    const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(6000) })
    assert.equal(response.status, 200)
    assert.match(response.headers.get('content-type'), /^text\/event-stream/)
    const reader = response.body.getReader(), decoder = new TextDecoder()
    let buffer = ''
    try {
      while (!buffer.includes(': heartbeat\n\n')) {
        const { value, done } = await reader.read()
        assert.ok(!done, 'Notification stream ended before its first heartbeat')
        buffer += decoder.decode(value, { stream: true })
        assert.ok(buffer.length < 128_000, 'Fixture stream exceeded one isolated queue page')
      }
      return buffer.split(': heartbeat\n\n', 1)[0].split('\n\n').filter(Boolean).map(frame => {
        const data = frame.split('\n').find(line => line.startsWith('data: '))
        assert.ok(data)
        return JSON.parse(data.slice(6))
      })
    } finally { await reader.cancel() }
  }

  await page.locator('.msg-bubble').getByText(message, { exact: true }).click({ button: 'right' })
  await page.getByRole('button', { name: '保存事项 / 更新期限', exact: true }).click()
  assert.equal(await dialog.locator('blockquote').innerText(), message)
  await dialog.getByLabel('事项标题').fill(title)
  const createdDue = await deadlineAfter(120)
  await dialog.getByRole('checkbox', { name: '提前 15 分钟与准点提醒', exact: true }).check()
  const created = await posted('/api/matters', 'POST', dialog.getByRole('button', { name: '保存事项', exact: true }))
  assert.equal(created.account, account)
  assert.equal(created.title, title)
  assert.deepEqual([created.source.username, created.source.anchor, created.source.text], [peer, report.baseline.id, message])
  assert.deepEqual([created.due_at, created.reminder_enabled, created.reminder_revision], [createdDue, true, 1])

  const key = (revision, suffix = '') => `matter:${created.id}:${revision}${suffix}`
  async function queued(label, expected) {
    return wait(label, async () => {
      const events = await queue()
      const found = events.find(e => e.unique_key === expected)
      if (!found) { await sleep(750); return false }
      assert.deepEqual(events.map(e => e.unique_key), [expected])
      assert.equal(found.account, account)
      assert.equal(found.delivered, 0)
      return found
    })
  }
  const advanceBody = deadline => ({ title: '事项即将到期', body: '打开事项面板查看并更新状态',
    target: { account, matter_id: created.id }, stage: 'advance', expires_at: deadline })
  const original = await queued('original advance notification', key(1, ':advance'))
  assert.deepEqual(original.body, advanceBody(createdDue))
  await page.getByRole('button', { name: '事项', exact: true }).click()
  await page.locator('.matter-list').getByText(title, { exact: true }).click()
  assert.ok(await details.getByTestId('matter-reminder-browser-note').isVisible())

  async function reschedule(seconds, revision) {
    await details.getByRole('button', { name: '依据此原文确认期限', exact: true }).click()
    assert.equal(await dialog.locator('blockquote').innerText(), message)
    const timestamp = await deadlineAfter(seconds)
    const updated = await posted(`/api/matters/${created.id}/reschedule`, 'POST', dialog.getByRole('button', { name: '确认更新期限', exact: true }))
    assert.deepEqual([updated.id, updated.due_at, updated.reminder_revision], [created.id, timestamp, revision])
    return timestamp
  }
  await reschedule(1200, 2)
  assert.deepEqual(await queue(), [], 'Rescheduling past the advance window must remove the older pending notification')
  // Allow six dispatcher ticks before the deadline. The detail page no longer has a 30s poll.
  const deadline = await reschedule(12, 3)
  const reads = []
  const observeRead = response => {
    const url = new URL(response.url())
    if (url.origin === app.origin && url.pathname.startsWith('/api/matters') && response.request().method() === 'GET') {
      reads.push({ detail: url.pathname === `/api/matters/${created.id}`, owner: url.searchParams.get('account') === account,
        status: response.status() })
    }
  }
  page.on('response', observeRead)
  const fresh = await queued('rescheduled advance notification', key(3, ':advance'))
  assert.deepEqual(fresh.body, advanceBody(deadline))
  assert.notEqual(fresh.id, original.id)
  assert.equal((await list())[0].advance_notified_revision, 3)
  report.matters.advance = { previousRevisionRevoked: true, eventID: fresh.id, revision: 3 }
  await advance.getByText('已入队', { exact: true }).waitFor({ state: 'visible', timeout: 8_000 })
  assert.ok(reads.length > 0)
  report.matters.advance.detailReads = reads.length
  assert.equal(await due.innerText(), '待提醒')
  await details.screenshot({ path: path.join(output, 'matter-advance.png') })

  console.log('Waiting for the real clock to reach the rescheduled deadline')
  await sleep(Math.max(0, deadline * 1000 - Date.now()))
  const dueEvent = await queued('on-time notification replacing unacknowledged advance notification', key(3))
  assert.deepEqual(dueEvent.body, { title: '事项已到期', body: '打开事项面板查看并更新状态',
    target: { account, matter_id: created.id } })
  assert.ok(dueEvent.created >= deadline)
  assert.notEqual(dueEvent.id, fresh.id)
  const persisted = (await list())[0]
  assert.deepEqual([persisted.advance_notified_revision, persisted.notified_revision], [3, 3])
  await due.getByText('已入队', { exact: true }).waitFor({ state: 'visible', timeout: 8_000 })
  const observedAfterDeadlineMs = Date.now() - deadline * 1000
  page.off('response', observeRead)
  assert.ok(reads.length > report.matters.advance.detailReads)
  assert.ok(reads.every(r => r.detail && r.owner && r.status === 200), JSON.stringify(reads))
  await details.screenshot({ path: path.join(output, 'matter-due.png') })
  report.matters.due = { eventID: dueEvent.id, revision: 3, advanceStillPending: false, automaticDisplay: true,
    detailReads: reads.length - report.matters.advance.detailReads, observedAfterDeadlineMs }

  const completed = await posted(`/api/matters/${created.id}`, 'PATCH', details.getByRole('button', { name: '标记完成', exact: true }))
  assert.deepEqual([completed.id, completed.status, completed.reminder_revision], [created.id, 'done', 4])
  await details.getByText('此事项已完成，后续提醒已停止。', { exact: true }).waitFor({ state: 'visible' })
  assert.equal(await details.getByTestId('matter-reminder-milestones').count(), 0)
  assert.deepEqual(await queue(), [])
  report.matters.completed = { pendingEvents: 0, revision: 4 }
}
