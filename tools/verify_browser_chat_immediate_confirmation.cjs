// Only the picker target and the first acknowledgement are controlled; the backend and writes are real.
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const [playwright, executablePath, output, fixtureRoot, port, account, peer] = process.argv.slice(2)
const { chromium } = require(playwright)
const origin = `http://127.0.0.1:${port}`
const endpoint = '/api/chat/exports'
const matches = (url, pathname) => url.origin === origin && url.pathname === pathname
const hash = bytes => createHash('sha256').update(bytes).digest('hex')

async function main() {
  const browser = await chromium.launch({ executablePath, headless: true, chromiumSandbox: true })
  try {
    const context = await browser.newContext({ viewport: { width: 1460, height: 920 } })
    await context.addInitScript(() => {
      window.showDirectoryPicker = async () =>
        (await navigator.storage.getDirectory()).getDirectoryHandle(window.fixtureDirectory, { create: true })
    })
    const page = await context.newPage()
    await page.goto(`${origin}/chat/${peer}`)
    await page.locator('.msg-bubble').getByText('synthetic baseline row', { exact: true }).first().waitFor()
    const get = route => page.request.get(origin + route)
    const requests = []
    page.on('request', r => {
      const u = new URL(r.url())
      if (u.origin === origin && u.pathname.startsWith(endpoint)) requests.push([r.method(), u.pathname])
    })
    const stages = async id => (await fs.readdir(path.join(fixtureRoot, 'output', 'exports', account)))
      .filter(name => name.startsWith(`.chat-folder-${id}-`))
    const readDirectory = (directory, folderName) => page.evaluate(async ({ directory, folderName }) => {
      const baselineName = '.wechat-chat-export.json'
      const selected = await (await navigator.storage.getDirectory()).getDirectoryHandle(directory)
      const root = await selected.getDirectoryHandle(folderName)
      const sha = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
        b => b.toString(16).padStart(2, '0')).join('')
      const baseline = await (await root.getFileHandle(baselineName)).getFile()
      const parsed = JSON.parse(await baseline.text())
      const files = {}
      let messages
      for (const [relative, spec] of Object.entries(parsed.files)) {
        const names = relative.split('/')
        let parent = root
        for (const name of names.slice(0, -1)) parent = await parent.getDirectoryHandle(name)
        const file = await (await parent.getFileHandle(names.at(-1))).getFile()
        const digest = await sha(await file.arrayBuffer())
        if (file.size !== spec.size || digest !== spec.sha256) throw Error('Managed file did not match: ' + relative)
        files[relative] = { sha256: digest, mtime: file.lastModified, size: file.size }
        if (/^chat-[^/]+\.json$/.test(relative)) {
          const rows = JSON.parse(await file.text()).messages
          messages = { count: rows.length, marker: rows.some(row => row.content === 'synthetic baseline row') }
        }
      }
      for await (const name of root.keys()) {
        if (name.startsWith('.wechat-chat-export-pending')) throw Error('Unexpected write marker after local save')
      }
      return { baseline: { sha256: await sha(await baseline.arrayBuffer()), mtime: baseline.lastModified },
        layout: parsed.config.directoryLayout, files, messages }
    }, { directory, folderName })

    const evidence = []
    for (const reachedBackend of [true, false]) {
      const key = reachedBackend ? 'committed-before-loss' : 'lost-before-commit'
      const isCommit = url => url.origin === origin && /^\/api\/chat\/exports\/[^/]+\/commit$/.test(url.pathname)
      let firstCommit
      let failure
      await page.route(isCommit, async route => {
        try {
          const request = route.request()
          assert.equal(request.method(), 'POST')
          assert.equal(request.postData(), null, 'Immediate commit must remain bodyless')
          const pathname = new URL(request.url()).pathname
          const base = pathname.slice(0, -'/commit'.length)
          const id = base.split('/').at(-1)
          const prepared = await get(base + '/files')
          assert.ok(prepared.ok(), await prepared.text())
          const { manifest } = await prepared.json()
          assert.equal((await stages(id)).length, 1)
          if (reachedBackend) {
            const response = await route.fetch({ maxRedirects: 0 })
            assert.ok(response.ok(), await response.text())
            assert.deepEqual(await response.json(), { status: 'success' })
          }
          const job = (await (await get(base)).json()).job
          assert.equal(job.account, account)
          assert.equal(job.status, 'done')
          assert.equal(job.filesReady, !reachedBackend)
          assert.equal((await stages(id)).length, reachedBackend ? 0 : 1)
          const sample = await get(`${base}/files/${manifest.state.fileId}`)
          assert.equal(sample.status(), reachedBackend ? 404 : 200)
          if (!reachedBackend) assert.equal(hash(await sample.body()), manifest.state.sha256)
          firstCommit = { id, base, pathname, manifest, stageStillAvailable: job.filesReady, stagedFileStatus: sample.status() }
        } catch (error) {
          failure = error
        } finally {
          await route.abort('failed')
        }
      }, { times: 1 })

      await page.evaluate(name => { window.fixtureDirectory = name }, key)
      await page.getByTestId('chat-session-detail-btn').click()
      await page.getByRole('button', { name: '导出所选聊天', exact: true }).click()
      const form = page.getByRole('dialog', { name: '导出所选聊天' })
      await form.locator('label:has(input[type=radio][value="json"])').click()
      await form.locator('label:has(input[type=radio][value="folder"])').click()
      await form.locator('select:has(option[value="root-by-conversation"])').selectOption('root-by-conversation')
      await form.locator('.chat-export-destination').getByRole('button', { name: /^(选择目录|更改)$/ }).click()
      await form.locator('.chat-export-destination').getByText(`浏览器目录：${key}`, { exact: true }).waitFor()
      const [created] = await Promise.all([
        page.waitForResponse(res => matches(new URL(res.url()), endpoint) && res.request().method() === 'POST'),
        form.getByRole('button', { name: '开始更新', exact: true }).click(),
      ])
      assert.ok(created.ok(), await created.text())
      const request = created.request().postDataJSON()
      assert.deepEqual([request.account, request.output_mode, request.directory_layout, Boolean(request.background), request.output_dir],
        [account, 'folder', 'root-by-conversation', false, null])
      const retry = form.getByRole('button', { name: '重新核对并确认', exact: true })
      await retry.waitFor()
      if (failure) throw failure
      assert.equal(firstCommit.id, (await created.json()).job.exportId)
      assert.ok(await form.getByText(/保存确认未完成/).first().isVisible())
      const status = form.locator('.chat-export-task-status')
      assert.equal(await status.innerText(), '保存待确认')
      assert.equal(await form.locator('.chat-export-folder-result__save-state').innerText(), '浏览器目录：' + key)
      await retry.scrollIntoViewIfNeeded()
      await form.screenshot({ path: path.join(output, key + '-pending.png') })
      const { base, pathname, manifest } = firstCommit
      const before = await readDirectory(key, manifest.folderName)
      assert.equal(before.baseline.sha256, manifest.state.sha256)
      assert.equal(before.layout, 'root-by-conversation')
      assert.deepEqual(before.messages, { count: 601, marker: true })
      assert.equal(requests.filter(([method, route]) => method === 'POST' && route === pathname).length, 1)
      const beforeRetry = requests.length
      const [receipt] = await Promise.all([
        page.waitForResponse(res => matches(new URL(res.url()), pathname) && res.request().method() === 'POST'),
        retry.click(),
      ])
      assert.ok(receipt.ok(), await receipt.text())
      assert.deepEqual(await receipt.json(), { status: 'success' })
      assert.equal(receipt.request().postData(), null)
      await form.getByText(/已核对原目录，未重新写入文件/).first().waitFor()
      assert.equal(await status.innerText(), '已完成')
      const retryRequests = requests.slice(beforeRetry).filter(([method, route]) =>
        (method === 'POST' && (route === endpoint || route === pathname)) || route.startsWith(base + '/files'))
      assert.deepEqual(retryRequests, [['POST', pathname]])
      assert.deepEqual(await readDirectory(key, manifest.folderName), before)
      assert.equal((await stages(firstCommit.id)).length, 0)
      assert.equal((await get(base + '/files')).status(), 409)
      await form.screenshot({ path: path.join(output, key + '.png') })
      evidence.push({ key, firstCommitReachedBackend: reachedBackend, stageBeforeRetry: firstCommit.stageStillAvailable,
        stagedFileStatusBeforeRetry: firstCommit.stagedFileStatus,
        explicitRetry: 'bodyless commit only', sameFileDigestsAndTimestamps: true, directory: before })
      await form.getByRole('button', { name: '关闭导出面板' }).click()
      console.log(`${key}: 601 messages; commit-only retry verified`)
    }
    await fs.writeFile(path.join(output, 'browser.json'), JSON.stringify({
      browser: browser.version(), directoryKind: 'origin-private test handles', cases: evidence,
    }, null, 2), { flag: 'wx' })
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
