// Run only against a new, verified, portable UI QA extraction. No installed app or live account.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { createHash } = require('node:crypto')
const [directory, playwright = 'playwright'] = process.argv.slice(2)
assert(directory && path.isAbsolute(directory), 'Usage: node tools/ui_search_qa/verify.cjs <verification-directory> [playwright-path]')
const { _electron } = require(playwright)
const verified = JSON.parse(fs.readFileSync(path.join(directory, 'verification.json')))
const root = path.join(directory, 'payload'), profile = path.join(root, 'QA-profile')
const read = name => fs.readFileSync(path.join(root, name))
const build = JSON.parse(read('resources/qa/build.json'))
const expected = JSON.parse(read('resources/qa/expected.json'))
const exe = 'xwechat-ui-search-qa.exe'
assert.match(verified.qaSource, /^[a-f0-9]{40}$/)
assert.equal(build.source, verified.qaSource)
assert(!fs.existsSync(profile), 'Extract a fresh copy; this check includes the state before TXT extraction')
for (const name of [exe, 'resources/app.asar', 'resources/backend/wechat-backend.exe', 'resources/qa/build.json', 'resources/qa/expected.json']) {
  assert.equal(createHash('sha256').update(read(name)).digest('hex'), verified.inventory.find(item => item.path === name).sha256, name)
}
const output = path.join(directory, 'steps')
fs.mkdirSync(output)

async function exercise(app) {
  const errors = [], requests = []
  const page = await app.firstWindow()
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => {
    const url = new URL(request.url())
    if (url.pathname === '/api/search') requests.push(url.searchParams.get('source') + ':' + url.searchParams.get('offset'))
  })
  const win = await app.browserWindow(page)
  await win.evaluate(w => { w.webContents.setBackgroundThrottling(false); w.hide() })
  const identity = await app.evaluate(({ app }) => [
    app.isPackaged, app.getName(), app.getPath('userData'), process.env.WECHAT_TOOL_OUTPUT_DIR, process.env.WECHAT_TOOL_PORT,
  ])
  assert.deepEqual(identity, [true, 'xwechat-ui-search-qa', path.join(profile, 'desktop'), path.join(profile, 'data/output'), '21783'])
  console.log('Portable QA', build.source, verified.artifactSha256)
  const base = 'http://127.0.0.1:21783'
  page.setDefaultTimeout(12000)
  const loc = selector => page.locator(selector)
  const button = (name, parent = page) => parent.getByRole('button', { name, exact: true })
  const snap = name => page.screenshot({ path: path.join(output, name + '.png'), scale: 'css', animations: 'disabled' })
  await page.waitForURL(base + '/**', { timeout: 40000, waitUntil: 'domcontentloaded' })
  await loc('.sidebar-rail-action').first().waitFor()
  await page.setViewportSize({ width: 1200, height: 800 })
  const fileList = loc('.attachment-row')
  const files = expected.青杉.wxid_ui_a
  const query = loc('.search-query input')
  const date = loc('.search-dates input')
  const results = loc('.search-result')
  const chatInput = loc('.contact-search-input')
  async function dates() {
    await date.first().fill(expected.date)
    await date.last().fill(expected.date)
  }
  async function visit(row, id, destination, name) {
    await row.evaluate(node => node.scrollIntoView({ block: 'center' }))
    const top = (await row.boundingBox()).y
    const key = await row.getAttribute('data-search-key')
    const before = requests.length
    await row.locator('[data-search-open]').click()
    await button('返回查找结果').waitFor()
    if (destination === '/chat') {
      const hit = loc('[data-msg-id="' + id + '"][class*="bg-emerald"]')
      await hit.waitFor()
      if (id === expected.松针.ocr[0]) {
        const image = hit.locator('img[alt="图片"][src]')
        await image.waitFor()
        const src = await image.evaluate(async img => {
          await img.decode()
          return img.currentSrc
        })
        assert.equal(new URL(src).origin, base)
        const response = await page.request.get(src)
        assert.equal(response.status(), 200)
        assert.equal(createHash('sha256').update(await response.body()).digest('hex'), expected.ocr_image_sha256)
      }
      // Let layout settle, then test the message scroller, not just the DOM or route.
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))))
      const box = await hit.boundingBox(), frame = await loc('.message-list').boundingBox()
      assert(box && box.y + box.height > frame.y && box.y < frame.y + frame.height, 'Offscreen message: ' + id)
      assert(await hit.evaluate(node => {
        const box = node.getBoundingClientRect()
        return node.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))
      }), 'An overlay covered ' + id)
    } else if (destination === '/library') {
      const title = loc('input[maxlength="200"]:visible').first()
      await title.waitFor()
      assert.equal(await title.inputValue(), '松针项目会议纪要')
    } else {
      const hit = loc('[data-search-original]')
      await hit.waitFor()
      if (destination === '/contacts') assert.match(await loc('.contact-profile-header').innerText(), /松针项目组/)
      if (destination === '/sns') assert.equal(await hit.getAttribute('data-sns-post-id'), id)
      if (destination === '/favorites') assert.match(await hit.innerText(), /松针配色参考/)
    }
    assert(new URL(page.url()).pathname.startsWith(destination))
    await snap(name + '-original')
    await button('返回查找结果').click()
    await row.locator('[data-search-open]:focus').waitFor()
    assert.equal(await row.getAttribute('data-search-key'), key)
    assert.match(await row.getAttribute('class'), /search-returned/)
    assert(Math.abs((await row.boundingBox()).y - top) < 2, 'Lost position: ' + name)
    assert.equal(requests.length, before)
    await snap(name + '-return')
    console.log('Returned', name, id)
  }

  await loc('[data-msg-id]').first().waitFor()
  await button('查本会话').click()
  await button('按日期定位').click()
  await loc('.time-sidebar').waitFor()
  await button('文件', loc('.sidebar-rail')).click()
  await fileList.first().waitFor()
  const kind = loc('.attachment-filters select').nth(1)
  assert.equal(await kind.inputValue(), 'file')
  await query.fill('青杉')
  await dates()
  await button('查询附件').click()
  await fileList.nth(39).waitFor()
  for (const rank of [12, 13, 42, 43]) {
    if (rank === 42) await button('下一页').click()
    const file = files[rank - 1]
    const row = fileList.filter({ hasText: file.name })
    await row.waitFor()
    await visit(row, file.id, '/chat', 'file-' + rank)
    assert.equal(await query.inputValue(), '青杉')
    assert.equal(await date.first().inputValue(), expected.date)
    assert.equal(await date.last().inputValue(), expected.date)
    assert.equal(await kind.inputValue(), 'file')
    assert.equal(await fileList.count(), rank < 40 ? 40 : 5)
  }

  await query.fill('青瓦 白桦')
  await button('查询附件').click()
  await page.getByText('当前条件下没有附件。', { exact: false }).waitFor()
  await snap('not-extracted')
  await query.fill('松针')
  await button('查询附件').click()
  const txt = fileList.filter({ hasText: '松针-青瓦.txt' })
  await button('提取正文', txt).click()
  await button('查看全文', txt).click()
  await txt.getByText('[正文] 松针项目，白桦负责记录。', { exact: true }).last().waitFor()
  await button('关闭全文', txt).click()
  await query.fill('青瓦 白桦')
  await button('全部内容').click()
  await button('搜索').click()
  await loc('[data-source=documents] article').waitFor()
  assert.equal(await loc('[data-source=documents] article').count(), 1)
  assert.match(await loc('[data-source=documents]').innerText(), /命中文件名和正文/)
  await snap('combined-fields')

  for (const embedded of [true, false]) {
    const mode = embedded ? 'chat' : 'page'
    const input = embedded ? chatInput : query
    await page.goto(base + (embedded ? '/chat/wxid_design' : '/search'), { waitUntil: 'domcontentloaded' })
    if (embedded) await loc('[data-msg-id]').first().waitFor()
    requests.length = 0
    await input.fill('松针')
    await input.press('Enter')
    await results.nth(6).waitFor()
    assert.equal(await results.count(), 7)
    assert.equal(requests.length, 7)
    assert.match(await loc('[data-source=documents]').innerText(), /命中文件名和正文/)
    for (const [source, [id, , destination]] of Object.entries(expected.松针)) {
      const row = loc('[data-source=' + source + '] article')
      assert.equal(JSON.parse(await row.getAttribute('data-search-key'))[2], id)
      await visit(row, id, destination, mode + '-' + source)
      assert.equal(await input.inputValue(), '松针')
      assert.equal(await results.count(), 7)
    }
    assert(!decodeURIComponent(page.url()).includes('松针'))
    assert(!await page.evaluate(() => JSON.stringify(localStorage).includes('松针')))

    await input.fill('青杉')
    if (embedded) {
      await input.press('Enter')
      await loc('[data-source=documents] article').first().waitFor()
    }
    await dates()
    requests.length = 0
    await button('只看文件').click()
    await button('展开其余 17 条').click()
    await button('检索范围').click()
    for (const rank of [12, 13, 42, 43]) {
      if (rank === 42) {
        await button('加载更多').click()
        await results.nth(39).waitFor()
        await button('加载更多').click()
        await results.nth(44).waitFor()
      }
      const row = results.nth(rank - 1), id = files[rank - 1].id
      assert.equal(JSON.parse(await row.getAttribute('data-search-key'))[2], id)
      await visit(row, id, '/chat', mode + '-' + rank)
      assert.equal(await results.count(), rank < 40 ? 20 : 45)
      assert.equal(await input.inputValue(), '青杉')
      assert.equal(await date.first().inputValue(), expected.date)
      assert.equal(await date.last().inputValue(), expected.date)
      assert.equal(await button('只看文件').getAttribute('aria-pressed'), 'true')
      assert.equal(await button('检索范围').getAttribute('aria-expanded'), 'true')
    }
    assert.deepEqual(requests, ['documents:0', 'documents:20', 'documents:40'])
  }

  await page.evaluate(() => localStorage.setItem('ui.chat.session_list_width_css_v2', '520'))
  await page.goto(base + '/chat/wxid_design', { waitUntil: 'domcontentloaded' })
  const photos = loc('.message-list img[alt="图片"][src]')
  await photos.nth(1).waitFor()
  await photos.evaluateAll(images => Promise.all(images.map(image => image.decode())))
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))
  const gap = await loc('.message-list').evaluate(el => el.scrollHeight - el.scrollTop - el.clientHeight)
  assert(Math.abs(gap) <= 2, 'Images displaced the last message by ' + gap + ' px')
  console.log('After image decode, tail gap', gap)
  await chatInput.fill('松针')
  await chatInput.press('Enter')
  await results.nth(6).waitFor()
  await button('查看与处理附件').first().click()
  await txt.waitFor()
  for (const width of [980, 1001, 1051, 1200]) {
    await page.setViewportSize({ width, height: width === 1200 ? 800 : 700 })
    await txt.evaluate(el => el.scrollIntoView({ block: 'center' }))
    const area = await loc('[data-search-scroll]').evaluate(el => [el.clientWidth, el.scrollWidth])
    assert.equal(area[0], area[1])
    const copy = await txt.locator('.attachment-copy').boundingBox()
    assert(copy && copy.width >= 200, 'Collapsed attachment at ' + width)
    console.log('Attachment text width', width, copy.width)
    await snap('narrow-' + width)
  }
  assert.deepEqual(errors, [])
}

async function main() {
  const app = await _electron.launch({ executablePath: path.join(root, exe), cwd: root,
    args: ['--disable-background-networking', '--disable-extensions'], timeout: 40000 })
  try {
    await exercise(app)
  } finally { await app.close() }
  console.log('PASS: 26 round trips, manual TXT extraction and four panel widths')
}
main().catch(error => { console.error(error); process.exitCode = 1 })
