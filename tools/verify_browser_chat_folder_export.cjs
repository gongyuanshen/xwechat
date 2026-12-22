// The native picker and any permission prompt are operated separately; no picker override.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const [playwright, executablePath, output, root, port, account, peer, phase, mode] = process.argv.slice(2)
const { chromium } = require(playwright)
const origin = `http://127.0.0.1:${port}`
const api = '/api/chat/exports'
const destination = path.join(root, path.basename(root) + '-destination')
const baselineName = '.wechat-chat-export.json'
const timeout = 115_000
const digest = data => createHash('sha256').update(data).digest('hex')
const writeReport = (file, report) => fs.writeFile(path.join(output, file), JSON.stringify(report, null, 2), { flag: 'wx' })

async function main() {
  const context = await chromium.launchPersistentContext(path.join(root, 'edge-profile'), {
    executablePath, headless: false, chromiumSandbox: true, viewport: { width: 1460, height: 920 }, args: ['--no-first-run'],
  })
  try {
    const page = context.pages()[0]
    await page.goto(`${origin}/chat/${peer}`)
    await page.locator('.msg-bubble').getByText('synthetic baseline row', { exact: true }).first().waitFor()
    const browser = await page.evaluate(label => {
      document.title = label
      return { userAgent: navigator.userAgent, origin: location.origin,
        realPicker: /\[native code\]/.test(String(window.showDirectoryPicker)),
        topLevel: window.top === window, secure: isSecureContext, locks: !!navigator.locks, crypto: !!crypto.subtle }
    }, `xwechat isolated C2 ${path.basename(root)}`)
    assert.deepEqual(browser, { ...browser, origin, realPicker: true, topLevel: true, secure: true, locks: true, crypto: true })
    assert.match(browser.userAgent, /Edg\//)
    const requests = []
    page.on('request', request => {
      const url = new URL(request.url())
      if (url.origin === origin && url.pathname.startsWith(api)) requests.push({ pathname: url.pathname, method: request.method() })
    })
    const post = (route) => page.waitForResponse(res => new URL(res.url()).pathname === route && res.request().method() === 'POST', { timeout })
    const get = async route => {
      const response = await page.request.get(`${origin}${api}${route}?account=${encodeURIComponent(account)}`)
      assert.ok(response.ok(), await response.text())
      return response.json()
    }
    const finishSelection = (button, instruction) => {
      console.log(`${instruction} | Edge fixture: ${origin} | exact destination: ${destination}`)
      return button.click()
    }
    async function openForm() {
      await page.getByTestId('chat-session-detail-btn').click()
      await page.getByRole('button', { name: '导出所选聊天', exact: true }).click()
      const form = page.getByRole('dialog', { name: '导出所选聊天' })
      await form.locator('label:has(input[type=radio][value="json"])').click()
      await form.locator('label:has(input[type=radio][value="folder"])').click()
      await form.locator('select:has(option[value="root-by-conversation"])').selectOption('root-by-conversation')
      return form
    }
    const formPicker = form => form.locator('.chat-export-destination').getByRole('button', { name: /^(选择目录|更改)$/ })
    async function queue(form, baseline) {
      await finishSelection(formPicker(form), 'Select the indicated folder in the actual Windows dialog')
      await form.locator('.chat-export-destination').getByText(`浏览器目录：${path.basename(destination)}`, { exact: true }).waitFor({ timeout })
      const [response] = await Promise.all([post(api), form.getByRole('button', { name: '加入后台队列' }).click()])
      assert.ok(response.ok(), await response.text())
      const data = response.request().postDataJSON()
      assert.deepEqual([data.account, data.background, data.output_mode, data.output_dir, data.directory_layout, data.baseline_sha256],
        [account, true, 'folder', null, 'root-by-conversation', baseline])
      await form.getByRole('button', { name: '关闭导出面板' }).click()
      return (await response.json()).job.exportId
    }
    async function openCenter() {
      await page.getByRole('button', { name: '导出', exact: true }).click()
      const center = page.getByRole('dialog', { name: '导出账号归档' })
      await center.getByText('聊天导出任务', { exact: true }).click()
      return center
    }
    const pending = center => center.getByRole('listitem').filter({ has: page.locator('[data-status="awaiting_save"]') })
    async function save(center, id, expectedHash) {
      const returned = post(`${api}/${id}/commit`)
      await finishSelection(pending(center).getByRole('button', { name: '选择目录并保存' }), 'Choose the same folder to save the staged export')
      const response = await returned
      assert.equal(response.status(), 200)
      assert.deepEqual(response.request().postDataJSON(), { state_sha256: expectedHash })
      assert.equal((await get(`/${id}`)).job.status, 'done')
    }

    if (mode === 'cancel') {
      const form = await openForm()
      await finishSelection(formPicker(form), 'Cancel this picker without choosing a folder')
      await form.getByText(/未取得可用目录/).waitFor({ timeout })
      assert.deepEqual(await fs.readdir(destination), ['unrelated.txt'])
      assert.ok(requests.every(r => r.method === 'GET'))
      await form.screenshot({ path: path.join(output, 'cancelled-native-picker.png') })
      await writeReport('cancel.json', { browser, noJobOrFiles: true, errorShown: true, browserBackend: origin })
      return
    }

    if (phase === 'stage') {
      const id = await queue(await openForm(), null)
      const center = await openCenter()
      await pending(center).waitFor()
      const { manifest } = await get(`/${id}/files`)
      assert.equal(manifest.previousBaselineSha256, null)
      assert.deepEqual(await fs.readdir(destination), ['unrelated.txt'])
      await writeReport('staged.json', { id, browserBackend: origin, baseline: manifest.resultBaselineSha256, folderName: manifest.folderName })
      return
    }

    const prior = JSON.parse(await fs.readFile(path.join(output, 'staged.json'), 'utf8'))
    const center = await openCenter()
    await pending(center).waitFor()
    const { manifest } = await get(`/${prior.id}/files`)
    assert.deepEqual([manifest.folderName, manifest.resultBaselineSha256, manifest.directoryLayout],
      [prior.folderName, prior.baseline, 'root-by-conversation'])
    await save(center, prior.id, manifest.resultBaselineSha256)
    assert.equal(path.basename(manifest.folderName), manifest.folderName)
    const archive = path.join(destination, manifest.folderName)
    assert.equal(await fs.realpath(archive), archive)
    const baseline = await fs.readFile(path.join(archive, baselineName))
    const managed = Object.entries(JSON.parse(baseline).files)
    assert.equal(digest(baseline), prior.baseline)
    const document = managed.find(([name]) => /^chat-[^/]+\.json$/.test(name))?.[0]
    assert.ok(document, 'Missing root chat JSON')
    const inventory = async () => {
      const result = {}
      for (const [name, spec] of [[baselineName, { sha256: prior.baseline, size: baseline.length }], ...managed]) {
        const file = path.resolve(archive, name)
        assert.ok(file.startsWith(archive + path.sep) && await fs.realpath(file) === file)
        const info = await fs.stat(file)
        const bytes = await fs.readFile(file)
        assert.deepEqual([digest(bytes), bytes.length], [spec.sha256, spec.size], name)
        result[name] = [info.mtimeMs, info.size]
      }
      assert.ok(!(await fs.readdir(archive)).some(name => name.startsWith('.wechat-chat-export-pending')))
      return result
    }
    const written = await inventory()
    const rows = JSON.parse(await fs.readFile(path.join(archive, document), 'utf8')).messages
    assert.equal(rows.length, 601)
    assert.ok(rows.some(row => row.content === 'synthetic baseline row'))
    await center.getByRole('button', { name: '关闭导出面板' }).click()
    const next = await queue(await openForm(), prior.baseline)
    const finalCenter = await openCenter()
    await pending(finalCenter).waitFor()
    const noOp = (await get(`/${next}/files`)).manifest
    assert.deepEqual([noOp.previousBaselineSha256, noOp.resultBaselineSha256, noOp.state.unchanged, noOp.files, noOp.stale],
      [prior.baseline, prior.baseline, true, [], []])
    await save(finalCenter, next, prior.baseline)
    assert.deepEqual(await inventory(), written)
    assert.equal(await fs.readFile(path.join(destination, 'unrelated.txt'), 'utf8'), 'unowned fixture note')
    await finalCenter.locator('[data-status="done"]').nth(1).waitFor()
    await finalCenter.screenshot({ path: path.join(output, 'completed-native-folder.png') })
    await writeReport('browser.json', { browser, previousBackend: prior.browserBackend, rootDocument: document, messages: rows.length,
      baseline: prior.baseline, verifiedManagedFiles: managed.length, noOpFiles: noOp.files.length, timestampsPreserved: true })
  } finally {
    await context.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
