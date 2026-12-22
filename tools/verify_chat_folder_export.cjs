const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')

const sha = data => createHash('sha256').update(data).digest('hex')

module.exports = async function verifyChatFolderExport({ page, fixture, control, output }) {
  const selected = path.join(fixture.root, 'selected-destination')
  await fs.mkdir(selected)
  const unrelated = path.join(selected, 'unrelated.txt')
  await fs.writeFile(unrelated, 'preserve fixture notes', { flag: 'wx' })
  await page.getByTestId('chat-session-detail-btn').click()
  await page.getByRole('button', { name: '导出所选聊天', exact: true }).click()
  const form = page.getByRole('dialog', { name: '导出所选聊天' })
  await form.locator('label:has(input[type=radio][value="json"])').click()
  await form.locator('label:has(input[type=radio][value="folder"])').click()
  const target = form.locator('.chat-export-destination')
  console.log(`Select this directory in the real Windows dialog: ${selected}`)
  await target.getByRole('button', { name: '选择目录', exact: true }).click()
  await target.getByText(selected, { exact: true }).waitFor({ state: 'visible', timeout: 140_000 })
  const created = page.waitForResponse(res => new URL(res.url()).pathname === '/api/chat/exports' && res.request().method() === 'POST')
  await form.getByRole('button', { name: '加入后台队列', exact: true }).click()
  const receipt = await created
  assert.ok(receipt.ok(), await receipt.text())
  const sent = receipt.request().postDataJSON()
  assert.deepEqual([sent.account, sent.background, sent.output_mode, sent.output_dir], [fixture.account, true, 'folder', selected])
  assert.equal(sent.baseline, null)
  assert.equal(Object.hasOwn(sent, 'baseline_sha256'), false)
  const { job } = await receipt.json()
  assert.equal(job.account, fixture.account)
  await form.getByRole('status').filter({ hasText: '已加入后台队列' }).waitFor({ state: 'visible' })
  await form.getByRole('button', { name: '关闭导出面板' }).click()
  await page.getByRole('button', { name: '导出', exact: true }).click()
  const center = page.getByRole('dialog', { name: '导出账号归档' })
  await center.getByText('聊天导出任务', { exact: true }).click()
  await center.getByText('已完成', { exact: true }).waitFor({ state: 'visible' })

  const endpoint = `/api/chat/exports/${job.exportId}?account=${fixture.account}`
  const completed = (await control(endpoint, 'GET')).job
  const [chosen, ...extra] = (await fs.readdir(selected, { withFileTypes: true })).filter(entry => entry.isDirectory())
  assert.ok(chosen && extra.length === 0)
  const archive = path.join(selected, chosen.name)
  assert.deepEqual([completed.status, completed.folderReady, completed.folderUnavailable, completed.folderPath], ['done', true, false, archive])
  const saved = center.getByText(`增量目录已更新：${archive}`, { exact: true })
  await saved.waitFor({ state: 'visible' })
  await center.screenshot({ path: path.join(output, 'folder-available.png') })

  const stateName = '.wechat-chat-export.json'
  const baseline = await fs.readFile(path.join(archive, stateName))
  const files = Object.entries(JSON.parse(baseline).files)
  assert.equal(files.length, 4)
  for (const [file, spec] of files) {
    const name = path.resolve(archive, file)
    assert.ok(name.startsWith(archive + path.sep), `Unowned archive path: ${file}`)
    const data = await fs.readFile(name)
    assert.deepEqual([data.length, sha(data)], [spec.size, spec.sha256], file)
  }
  const [messages] = files.find(([name]) => name.endsWith('/messages.json'))
  const rows = JSON.parse(await fs.readFile(path.join(archive, messages), 'utf8')).messages
  assert.equal(rows.length, 601)
  assert.ok(rows.some(row => row.content === 'synthetic baseline row'))

  const moved = path.join(fixture.root, 'moved-export')
  await fs.rename(archive, moved)
  await center.getByRole('button', { name: '刷新任务', exact: true }).click()
  await center.getByText('任务已完成，原保存目录已不可用。', { exact: true }).waitFor({ state: 'visible' })
  assert.equal(await saved.count(), 0)
  const unavailable = (await control(endpoint, 'GET')).job
  assert.deepEqual([unavailable.status, unavailable.folderReady, unavailable.folderUnavailable, unavailable.folderPath], ['done', false, true, ''])
  assert.deepEqual(await fs.readFile(path.join(moved, stateName)), baseline)
  assert.equal(await fs.readFile(unrelated, 'utf8'), 'preserve fixture notes')
  assert.deepEqual(await fs.readdir(selected), ['unrelated.txt'])
  await center.screenshot({ path: path.join(output, 'folder-unavailable.png') })
  return { jobId: job.exportId, messages: rows.length, verifiedFiles: files.length, baselineSha256: sha(baseline),
    fileMovedAfterCompletion: true, stillDone: true, unavailableShown: true }
}
