const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const [playwright, executablePath, output, port, account, nextAccount, peer, marker, nextMarker] = process.argv.slice(2)
const { chromium } = require(playwright)
const origin = `http://127.0.0.1:${port}`
const exportPath = '/api/chat/exports'
const zipRoute = exportId => `${exportPath}/${exportId}/download`
const digest = data => createHash('sha256').update(data).digest('hex')
const timeout = 25_000

async function main() {
  const browser = await chromium.launch({ executablePath, headless: true, chromiumSandbox: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1460, height: 920 } })
    await context.addInitScript(() => {
      // Use actual origin-private directory handles; no production permission prompt is altered.
      window.showDirectoryPicker = async () =>
        (await navigator.storage.getDirectory()).getDirectoryHandle(window.fixtureZipDestination, { create: true })
    })
    const page = await context.newPage()
    await page.goto(`${origin}/chat/${peer}`)
    const bubble = text => page.locator('.msg-bubble').getByText(text, { exact: true }).first()
    await page.locator('.msg-bubble').first().waitFor()
    const matches = (url, pathname) => new URL(url).origin === origin && new URL(url).pathname === pathname
    const downloadPath = url => {
      const parsed = new URL(url)
      return parsed.origin === origin && /^\/api\/chat\/exports\/[^/]+\/download$/.test(parsed.pathname)
    }
    const selectAccount = async (id, text) => {
      await page.getByRole('button', { name: '切换账号', exact: true }).click()
      const picker = page.locator('.account-info-dialog')
      const choice = picker.getByRole('button').filter({ has: page.getByText(id, { exact: true }) })
      await choice.click()
      await bubble(text).waitFor()
      await picker.locator('button[title="关闭"]').click()
    }
    if (!await bubble(marker).isVisible()) await selectAccount(account, marker)
    await page.evaluate(async () => {
      const old = await (await navigator.storage.getDirectory()).getDirectoryHandle('old-export', { create: true })
      const writable = await (await old.getFileHandle('keep.txt', { create: true })).createWritable()
      await writable.write('untouched fixture note')
      await writable.close()
    })

    const createZip = async (id, folder, filename) => {
      await page.evaluate(name => { window.fixtureZipDestination = name }, folder)
      await page.getByTestId('chat-session-detail-btn').click()
      await page.getByRole('button', { name: '导出所选聊天', exact: true }).click()
      const dialog = page.getByRole('dialog', { name: '导出所选聊天' })
      await dialog.locator('label:has(input[type=radio][value="json"])').click()
      await dialog.locator('.chat-export-destination').getByRole('button', { name: '选择目录', exact: true }).click()
      await dialog.locator('.chat-export-destination').getByText(`浏览器目录：${folder}`, { exact: true }).waitFor()
      await dialog.getByRole('textbox', { name: '导出文件名' }).fill(filename)
      const [created] = await Promise.all([
        page.waitForResponse(response => matches(response.url(), exportPath) && response.request().method() === 'POST'),
        dialog.getByRole('button', { name: '开始导出' }).click(),
      ])
      assert.ok(created.ok(), await created.text())
      const request = created.request().postDataJSON()
      assert.deepEqual([request.account, request.format, request.output_mode, request.output_dir, !!request.background],
        [id, 'json', 'zip', null, false])
      const { job } = await created.json()
      assert.equal(job.account, id)
      return { dialog, id: job.exportId }
    }

    let release
    let captured
    const waiting = new Promise(resolve => { release = resolve })
    const oldResponseReady = new Promise(resolve => { captured = resolve })
    const delay = async route => {
      let response
      try {
        response = await route.fetch()
        captured({ response, bytes: await response.body(), url: route.request().url() })
        const aborted = await waiting
        if (!aborted) await route.abort()
        else await route.fulfill({ response }).catch(() => {}) // Chromium already acknowledged cancellation.
      } catch (error) {
        captured({ error })
      }
    }
    await page.route(downloadPath, delay)
    try {
      const old = await createZip(account, 'old-export', 'old.zip')
      const held = await Promise.race([oldResponseReady, new Promise((_, reject) => {
        setTimeout(() => reject(Error('Old ZIP never reached the browser gate')), timeout).unref()
      })])
      if (held.error) throw held.error
      assert.ok(matches(held.url, zipRoute(old.id)) && held.response.ok() && held.bytes.length > 0)
      await fs.writeFile(path.join(output, 'old-backend-response.zip'), held.bytes, { flag: 'wx' })
      assert.equal(await old.dialog.locator('.chat-export-task-status').innerText(), '正在保存')
      const pending = old.dialog.locator('.chat-export-result')
      assert.equal(await pending.locator('strong').innerText(), 'ZIP 文件已生成')
      assert.ok(!(await pending.innerText()).includes(account))
      await pending.scrollIntoViewIfNeeded()
      await old.dialog.screenshot({ path: path.join(output, 'old-account-pending.png') })
      const failures = []
      page.on('requestfailed', request => {
        if (matches(request.url(), zipRoute(old.id))) failures.push(request.failure()?.errorText)
      })
      await old.dialog.getByRole('button', { name: '关闭导出面板' }).click()
      await old.dialog.waitFor({ state: 'hidden' })
      assert.deepEqual(failures, [], 'Hiding the panel is not cancellation of its active save')
      await selectAccount(nextAccount, nextMarker)
      if (!failures.length) {
        await page.waitForEvent('requestfailed', { predicate: req => matches(req.url(), zipRoute(old.id)), timeout })
      }
      assert.deepEqual(failures, ['net::ERR_ABORTED'])
      release(true)
      await page.unroute(downloadPath, delay)

      const oldFiles = await page.evaluate(async () => {
        const folder = await (await navigator.storage.getDirectory()).getDirectoryHandle('old-export')
        const entries = []
        for await (const name of folder.keys()) entries.push(name)
        const note = await (await folder.getFileHandle('keep.txt')).getFile()
        return { entries: entries.sort(), note: await note.text() }
      })
      assert.deepEqual(oldFiles, { entries: ['keep.txt'], note: 'untouched fixture note' })

      const download = page.waitForResponse(response => downloadPath(response.url()))
      const current = await createZip(nextAccount, 'new-export', 'current.zip')
      const returned = await download
      assert.ok(matches(returned.url(), zipRoute(current.id)) && returned.ok())
      await current.dialog.getByText(/浏览器目录自动保存成功：current\.zip/).waitFor()
      assert.equal(await current.dialog.locator('.chat-export-task-status').innerText(), '已完成')
      const result = current.dialog.locator('.chat-export-result--success')
      assert.equal(await result.getByText('浏览器目录：new-export', { exact: true }).count(), 1)
      assert.ok(!(await result.innerText()).includes(nextAccount))
      await result.scrollIntoViewIfNeeded()
      const saved = Buffer.from(await page.evaluate(async () => {
        const folder = await (await navigator.storage.getDirectory()).getDirectoryHandle('new-export')
        const file = await (await folder.getFileHandle('current.zip')).getFile()
        return [...new Uint8Array(await file.arrayBuffer())]
      }))
      const hash = digest(await returned.body())
      assert.equal(digest(saved), hash)
      await fs.writeFile(path.join(output, 'current-browser-save.zip'), saved, { flag: 'wx' })
      await current.dialog.screenshot({ path: path.join(output, 'new-account-saved.png') })

      // A directory with the ZIP's name makes a real browser file write impossible.
      await page.evaluate(async () => {
        const root = await navigator.storage.getDirectory()
        const target = await root.getDirectoryHandle('conflict', { create: true })
        await target.getDirectoryHandle('current.zip', { create: true })
      })
      const downloads = []
      page.on('request', req => { if (downloadPath(req.url())) downloads.push(new URL(req.url()).pathname) })
      const saveTo = async (name) => {
        await page.evaluate(folder => { window.fixtureZipDestination = folder }, name)
        const destination = current.dialog.locator('.chat-export-destination')
        await destination.getByRole('button', { name: '更改', exact: true }).click()
        await destination.getByText('浏览器目录：' + name, { exact: true }).waitFor()
        await current.dialog.getByRole('button', { name: '保存到目录', exact: true }).click()
      }
      await saveTo('conflict')
      const failed = current.dialog.locator('.chat-export-result--error')
      await failed.getByRole('button', { name: '重试写入目录', exact: true }).waitFor()
      assert.equal(await current.dialog.locator('.chat-export-task-status').innerText(), '保存失败')
      assert.equal(await result.count(), 0)
      await failed.scrollIntoViewIfNeeded()
      await current.dialog.screenshot({ path: path.join(output, 'save-conflict.png') })
      await saveTo('recovered')
      await result.getByText('浏览器目录保存成功：current.zip', { exact: true }).waitFor()
      const recovered = await page.evaluate(async () => {
        const root = await navigator.storage.getDirectory()
        const conflict = await root.getDirectoryHandle('conflict')
        const original = await conflict.getDirectoryHandle('current.zip')
        const destination = await root.getDirectoryHandle('recovered')
        const file = await (await destination.getFileHandle('current.zip')).getFile()
        return { original: original.kind, bytes: [...new Uint8Array(await file.arrayBuffer())] }
      })
      assert.equal(recovered.original, 'directory')
      assert.equal(digest(Buffer.from(recovered.bytes)), hash)
      assert.deepEqual(downloads, [zipRoute(current.id), zipRoute(current.id)])
      await result.scrollIntoViewIfNeeded()
      await current.dialog.screenshot({ path: path.join(output, 'save-recovered.png') })
      await fs.writeFile(path.join(output, 'browser.json'), JSON.stringify({
        browser: browser.version(), directoryKind: 'origin-private test handles', oldRealZip: digest(held.bytes),
        oldDownloadAborted: failures[0], oldDirectory: oldFiles.entries, newRealZip: hash,
        newBrowserSaveMatchesDownload: true, accountSwitchViaSidebar: true, closeAloneDidNotCancel: true,
        manualSave: { collisionPreserved: recovered.original, explicitDownloads: downloads.length, recoveredSha256: hash },
      }, null, 2), { flag: 'wx' })
    } finally {
      release(false)
    }
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
