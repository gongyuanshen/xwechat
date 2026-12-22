const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const { constants } = require('node:fs')
const fs = require('node:fs/promises')
const path = require('node:path')

module.exports = async function verifyChatMinutesSearch({ page, fixture, app, output, desktop }) {
  const profile = 'minutes-local-fixture'
  const notes = fixture.minutesNotes
  assert.ok(Array.isArray(notes) && (notes.length === 1 || notes.length === 2) &&
    notes.every(note => typeof note === 'string' && note))
  const count = notes.length
  assert.equal(typeof fixture.minutesRealModel, 'boolean')
  if (count === 2) {
    assert.ok(fixture.minutesRealModel && notes.reduce((size, note) => size + note.length, 0) > 18_000)
  }
  await page.getByTitle('查本会话 (Ctrl+F)', { exact: true }).click()
  await page.locator('.search-scope-inline').getByRole('button', { name: '当前', exact: true }).click()
  const input = page.getByPlaceholder('关键词可留空，按类型浏览...')
  const searchReply = page.waitForResponse(async response => {
    const url = new URL(response.url())
    return response.ok() && url.origin === app.origin && url.pathname === '/api/chat/search' &&
      url.searchParams.get('q') === '' && url.searchParams.get('render_types') === 'system' &&
      url.searchParams.get('username') === fixture.peer && (await response.json()).status === 'success'
  }, { timeout: 45_000 })
  await page.getByLabel('搜索消息类型').selectOption('system')
  const { hits } = await (await searchReply).json()
  assert.equal(await input.inputValue(), '')
  assert.equal(hits.length, count)
  const chronological = [...hits].sort((a, b) => a.createTime - b.createTime)
  if (count === 2) assert.ok(chronological[0].createTime < chronological[1].createTime)
  // Chat search renders system messages with collapsed whitespace.
  const digest = text => createHash('sha256').update(text.replace(/\s+/g, ' ').trim()).digest('hex')
  assert.deepEqual(chronological.map(hit => digest(hit.content)), notes.map(digest))

  const artifacts = []
  for (const [format, action] of [['docx', '打开 Word'], ['pdf', '打开 PDF']]) {
    await page.getByRole('button', { name: `生成已加载的前 ${count} 条结果纪要`, exact: true }).click()
    const dialog = page.getByRole('dialog', { name: '聊天纪要' })
    await dialog.getByText(`前 ${count} 条类型筛选结果`, { exact: false }).waitFor({ state: 'visible' })
    const model = dialog.getByLabel('纪要模型')
    await model.locator(`option[value="${profile}"]`).waitFor({ state: 'attached' })
    await model.selectOption(profile)
    await dialog.getByLabel('文件格式').selectOption(format)
    await dialog.getByText(fixture.minutesModel, { exact: false }).filter({ visible: true }).last().waitFor()
    assert.doesNotMatch(await dialog.innerText(), /没有可用的文本模型/)
    await dialog.screenshot({ path: path.join(output, `selected-${format}.png`) })
    const receipt = page.waitForResponse(response => {
      const url = new URL(response.url())
      return url.origin === app.origin && url.pathname === '/api/chat/minutes' && response.request().method() === 'POST'
    }, { timeout: count === 2 ? 230_000 : fixture.minutesRealModel ? 125_000 : 30_000 })
    await dialog.getByRole('button', { name: '生成纪要', exact: true }).click()
    const response = await receipt
    assert.deepEqual(response.request().postDataJSON(), { account: fixture.account, username: fixture.peer,
      selected_model: { profile_id: profile, model_id: fixture.minutesModel, revision: 1 }, follow: false, format,
      search: { keyword: '', render_types: 'system',
        hits: hits.map(hit => ({ id: hit.id, username: fixture.peer })) } })
    assert.ok(response.ok(), await response.text())
    const saved = await response.json()
    assert.match(saved.id, /^[a-f0-9]{32}$/)
    assert.equal(saved.filename, `${saved.id}.${format}`)
    await dialog.getByRole('button', { name: action, exact: true }).waitFor({ state: 'visible' })
    const file = path.join(desktop.output, 'exports', fixture.account, 'minutes', saved.filename)
    await fs.copyFile(file, path.join(output, `filtered.${format}`), constants.COPYFILE_EXCL)
    await dialog.screenshot({ path: path.join(output, `filtered-${format}.png`) })
    await dialog.getByRole('button', { name: '关闭聊天纪要', exact: true }).click()
    artifacts.push({ format, id: saved.id, bytes: (await fs.stat(file)).size })
  }
  return { keyword: '', type: 'system', hits: hits.length, artifacts }
}
