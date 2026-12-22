// Actual Vue components in an isolated Chrome profile; fixture API only.
const launch = require('./fixture-browser.cjs')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { parseArgs } = require('node:util')
const { values } = parseArgs({ options: { playwright: { type: 'string' }, browser: { type: 'string' }, output: { type: 'string' },
  'review-only': { type: 'boolean' }, fixture: { type: 'string', default: 'http://127.0.0.1:3078/tests/fixtures/auto-reply.html' } } })
if (!values.browser || !values.output) throw new Error('Require --browser and --output')
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
async function main() {
  const output = path.resolve(values.output)
  await fs.mkdir(output, { recursive: true })
  const result = { synthetic_only: true, model_calls: 0, wechat_sends: 0, checks: [], errors: [] }
  let session, acceptHistoryConfirm = false
  try {
    session = await launch(values, output, result, message => {
      result.dialogs = [...(result.dialogs || []), message]
      return acceptHistoryConfirm
    })
    const { send, evaluate, wait } = session
    const shot = async name => { const metrics = await send('Page.getLayoutMetrics'); const capture = await send('Page.captureScreenshot', name.endsWith('-dropdown') ? { format: 'png', captureBeyondViewport: false } : { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width: Math.max(metrics.cssContentSize.width, metrics.cssLayoutViewport.clientWidth), height: Math.max(metrics.cssContentSize.height, metrics.cssLayoutViewport.clientHeight), scale: 1 } }); await fs.writeFile(path.join(output, `${name}.png`), Buffer.from(capture.data, 'base64')) }
    const historyCases = [
      ['history-desktop', 1100, 'review-dialog', false, 1, false, true], ['history-narrow', 540, 'review-dialog', false, 1, false, true],
    ]
    const cases = values['review-only'] ? historyCases : [
      ['model-unselected-desktop', 1280, 'settings-dialog', true], ['model-selected-desktop', 1280, 'settings-dialog'],
      ['model-narrow', 560, 'settings-dialog', true], ['model-zoomed', 1200, 'settings-dialog', true, 1.5],
      ['settings-desktop', 1280, 'settings'], ['settings-narrow', 560, 'settings'], ['toolbar-desktop', 1100, 'chat'], ['toolbar-narrow', 390, 'chat'],
      ['toolbar-plan-desktop', 1100, 'chat-plan'], ['toolbar-plan-narrow', 390, 'chat-plan'],
      ['scope-running-desktop', 1280, 'settings-dialog', false, 1, true], ['scope-running-narrow', 560, 'settings-dialog', false, 1, true],
      ...historyCases,
    ]
    for (const [name, width, mode, unselected, zoom = 1, running = false, historyCase = false] of cases) {
      await send('Emulation.setDeviceMetricsOverride', { width, height: zoom > 1 ? 800 : 980, deviceScaleFactor: zoom, mobile: false })
      await send('Page.navigate', { url: `${values.fixture}?mode=${mode}${unselected ? '&unselected' : ''}${running ? '&running&many' : ''}${historyCase ? '&history' : ''}` })
      await wait(!mode.startsWith('chat') ? 'document.querySelector(".ar-content")' : 'document.querySelector(".auto-reply-control [role=status]")?.textContent.includes("待核实")')
      if (name.startsWith('model-')) {
        await evaluate('document.querySelector(".ar-model summary").scrollIntoView({block:"center"})')
        await evaluate('document.querySelector(".ar-model summary").click()')
        await wait('document.querySelector(".ar-model details").open')
        // Existing selections first open strength controls; inspect the model list too.
        if (!unselected) {
          await evaluate('document.querySelector(".ar-model .strength-center").click()')
          await wait('document.querySelector(".ar-model .model-list")')
        }
        const popup = await evaluate(`(()=>{const rect=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom}};const button=document.querySelector('.ar-model .model-list-heading>button');const text=[...button.childNodes].find(node=>node.nodeType===3&&node.textContent.trim());const range=document.createRange();range.selectNodeContents(text);return {trigger:rect(document.querySelector('.ar-model summary')),menu:rect(document.querySelector('.ar-model .agent-selection-popover')),container:rect(document.querySelector('.qa-dialog-scroll')),backTextLines:range.getClientRects().length}})()`)
        result.checks.push({ name, zoom, popup })
        await shot(name)
        assert.ok(Math.abs(popup.menu.left - popup.trigger.left) < 2, `Model list must align with trigger: ${JSON.stringify(popup)}`)
        assert.ok(popup.menu.top >= popup.trigger.bottom, `Model list must open below trigger: ${JSON.stringify(popup)}`)
        assert.ok(popup.menu.left >= popup.container.left && popup.menu.right <= popup.container.right, `Model list must not be clipped horizontally: ${JSON.stringify(popup)}`)
        assert.ok(popup.menu.bottom <= popup.container.bottom, `Model list must remain visible vertically: ${JSON.stringify(popup)}`)
        assert.equal(popup.backTextLines, 1, `Back label must remain on one line: ${JSON.stringify(popup)}`)
      }
      if (running) {
        assert.equal(await evaluate('document.querySelector("[aria-label=自动回复总开关]")'), null)
        assert.equal(await evaluate('document.querySelectorAll(".ar-session").length'), 0)
        const before = await evaluate('document.querySelector(".ar-content").scrollHeight')
        await evaluate('document.querySelector("[aria-label=自动回复范围]").scrollIntoView({block:"center"})')
        await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        await evaluate('document.querySelector("[aria-label=自动回复范围]").click()')
        await wait('document.querySelector("[aria-multiselectable=true]")')
        await evaluate('document.querySelectorAll(".ui-select-actions button")[1].click()')
        await wait('document.querySelector("[aria-label=自动回复范围]").textContent.includes("选择群聊或个人")')
        await evaluate('document.querySelector(".ui-select-menu [role=option]").click()')
        await wait('document.querySelector("[aria-label=自动回复范围]").textContent.includes("0 个群聊、1 个私聊")')
        await evaluate('document.querySelector(".ui-select-actions button").click()')
        await wait('document.querySelector("[aria-label=自动回复范围]").textContent.includes("47 个群聊、10 个私聊")')
        const dropdown = await evaluate(`(()=>{const e=document.querySelector('.ui-select-menu'),r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,height:r.height,scrollHeight:e.scrollHeight,selected:e.querySelectorAll('[role=option][aria-selected=true]').length}})()`)
        assert.equal(dropdown.selected, 57)
        assert.ok(dropdown.height <= 280 && dropdown.scrollHeight > dropdown.height)
        assert.ok(dropdown.left >= 0 && dropdown.right <= width && dropdown.top >= 0 && dropdown.bottom <= 980)
        result.checks.push({ name: `${name}-dropdown`, dropdown })
        await shot(`${name}-dropdown`)
        await evaluate('document.querySelector(".ui-select-search input").dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}))')
        await wait('!document.querySelector(".ui-select-menu")')
        assert.equal(await evaluate('document.querySelectorAll(".ar-session").length'), 0)
        assert.equal(await evaluate('document.querySelector(".ar-content").scrollHeight'), before)
      }
      if (historyCase) {
        await wait('document.querySelector(".ar-pagination").textContent.includes("共 6 条 · 第 1 页")')
        assert.equal(await evaluate('document.querySelectorAll(".ar-records > li").length'), 5)
        assert.equal(await evaluate('[...document.querySelector(".ar-records > li").querySelectorAll("button")].some(button=>button.textContent.trim()==="删除记录")'), false)
        await evaluate('document.querySelector(".ar-records > li details summary").click()')
        const receipts = await evaluate(`(() => {
          const row = document.querySelector('.ar-records > li');
          return { batch: row.querySelector('[data-testid="auto-reply-batch-evidence"]').innerText,
            segments: [...row.querySelectorAll('[data-testid="auto-reply-segment-evidence"] div')].map(e => e.innerText),
            partialWarning: row.querySelector('.ar-review').innerText.includes('分段回执不能证明整批已发出'),
            identifierExposed: row.innerHTML.includes('fixture-private-segment-server-id') }
        })()`)
        assert.deepEqual(receipts, { batch: '无批次级回执，见下方分段回执。',
          segments: ['第 1 段：服务端已受理', '第 2 段：本地已观测发出'], partialWarning: true, identifierExposed: false })
        result.checks.push({ name: `${name}-partial-receipts`, receipts })
        await evaluate('document.querySelector(".ar-history").scrollIntoView({block:"start"})')
        await evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        await shot(`${name}-page-one`)
        await evaluate('[...document.querySelectorAll(".ar-pagination button")].find(button=>button.textContent.trim()==="下一页").click()')
        await wait('document.querySelector(".ar-pagination").textContent.includes("共 6 条 · 第 2 页")')
        assert.equal(await evaluate('document.querySelectorAll(".ar-records > li").length'), 1)
        acceptHistoryConfirm = true
        await evaluate('[...document.querySelectorAll(".ar-records button")].find(button=>button.textContent.trim()==="删除记录").click()')
        acceptHistoryConfirm = false
        await wait('document.querySelector(".ar-pagination")?.textContent.includes("共 5 条 · 第 1 页")')
        assert.equal(result.dialogs.at(-1), '删除这条回复记录？仅从本程序的回复历史中移除，不会删除或撤回微信消息。')
        assert.equal(await evaluate('document.querySelectorAll(".ar-records > li").length'), 5)
        assert.equal(await evaluate('[...document.querySelectorAll(".ar-pagination button")].every(button=>button.disabled)'), true)
        await evaluate('document.querySelector("[aria-label=记录状态筛选]").click()')
        await evaluate('[...document.querySelectorAll(".ui-select-menu [role=option]")].find(option=>option.textContent.trim()==="待核实").click()')
        await wait('document.querySelector(".ar-pagination")?.textContent.includes("共 1 条 · 第 1 页")')
        const bulkButton = '[...document.querySelectorAll(".ar-history > .ar-heading button")].find(button=>button.textContent.trim()==="一键删除")'
        await evaluate(`${bulkButton}.click()`)
        assert.equal(result.dialogs.at(-1), '一键删除当前账号所有会话、所有分页中可删除的回复记录？此操作不受当前筛选影响，正在处理和待核对的记录会保留。仅从本程序的回复历史中移除，不会删除或撤回微信消息。')
        assert.equal(await evaluate('window.autoReplyAcceptance.requests.filter(request=>request.method==="DELETE").length'), 1)
        acceptHistoryConfirm = true
        await evaluate(`${bulkButton}.click()`)
        acceptHistoryConfirm = false
        await wait('document.querySelector(".ar-history > [role=status]")?.textContent === "已删除 4 条回复记录。"')
        await wait('document.querySelector(".ar-pagination")?.textContent.includes("共 1 条 · 第 1 页")')
        assert.equal(await evaluate('document.querySelector("[aria-label=记录状态筛选]").textContent.trim()'), '待核实')
        assert.equal(await evaluate('document.querySelectorAll(".ar-records > li").length'), 1)
        assert.equal(await evaluate('document.querySelector(".ar-records > li strong").textContent'), '产品测试群')
        assert.equal(await evaluate('[...document.querySelectorAll(".ar-records button")].some(button=>button.textContent.trim()==="删除记录")'), false)
        const historyRequests = await evaluate('window.autoReplyAcceptance.requests.filter(request=>request.path.startsWith("/auto-reply/history"))')
        const deleteRequests = historyRequests.filter(request => request.method === 'DELETE')
        assert.equal(deleteRequests.length, 2)
        assert.deepEqual(deleteRequests.at(-1), { path: `/auto-reply/history?account=${encodeURIComponent('演示数据账号')}`, method: 'DELETE', retry: 0 })
        assert.ok(historyRequests.filter(request => request.method === 'GET').every(request => new URL(request.path, 'http://fixture').searchParams.get('page_size') === '5'))
        assert.equal(new URL(historyRequests.at(-1).path, 'http://fixture').searchParams.get('status'), 'needs_review')
        const headingButtons = await evaluate(`(()=>{const e=document.querySelector('.ar-history > .ar-heading');return [...e.querySelectorAll('button')].map(button=>{const range=document.createRange();range.selectNodeContents(button);const r=button.getBoundingClientRect();return {text:button.textContent.trim(),lines:range.getClientRects().length,left:r.left,right:r.right,top:r.top,bottom:r.bottom}})})()`)
        assert.ok(headingButtons.every(button => button.lines === 1 && button.left >= 0 && button.right <= width), JSON.stringify(headingButtons))
        assert.ok(Math.abs(headingButtons[0].top - headingButtons[1].top) < 3, JSON.stringify(headingButtons))
        const widthCheck = await evaluate('({scroll:document.querySelector(".qa-dialog-scroll").scrollWidth,client:document.querySelector(".qa-dialog-scroll").clientWidth})')
        assert.ok(widthCheck.scroll <= widthCheck.client, JSON.stringify(widthCheck))
        result.checks.push({ name: `${name}-pagination-delete-bulk`, widthCheck, headingButtons, historyRequests })
        const refresh = '[...document.querySelectorAll(".ar-history > .ar-heading button")].find(button=>button.textContent.trim()==="刷新状态")'
        const review = 'document.querySelector(".ar-review button")'
        await evaluate(`window.autoReplyAcceptance.failNextHistory(); ${refresh}.click()`)
        await wait(`document.querySelector('.ar-history [role="alert"]')?.textContent.includes('合成历史读取故障') && ${review}?.disabled`)
        await evaluate(`${review}.click()`)
        const reviewWrites = 'window.autoReplyAcceptance.requests.filter(request=>request.method==="POST")'
        assert.deepEqual(await evaluate(reviewWrites), [])
        await evaluate(`${refresh}.click()`)
        await wait(`!${review}?.disabled && ${review} !== null`)
        await evaluate(`window.autoReplyAcceptance.loseNextReviewReceipt(); ${review}.click()`)
        await wait(`document.querySelector('.ar-history [role="alert"]')?.textContent.includes('无法确认操作结果') && ${review}?.disabled`)
        assert.equal(await evaluate(`${bulkButton}.disabled`), true)
        await evaluate(`${review}.click()`)
        const post = [{ path: '/auto-reply/review', method: 'POST', retry: 0 }]
        assert.deepEqual(await evaluate(reviewWrites), post)
        await shot(`${name}-unknown-review`)
        await evaluate(`${refresh}.click()`)
        await wait('!document.querySelector(".ar-history [role=alert]") && document.querySelector(".ar-empty")')
        await evaluate('document.querySelector("[aria-label=记录状态筛选]").click()')
        await evaluate('[...document.querySelectorAll(".ui-select-menu [role=option]")].find(option=>option.textContent.trim()==="全部状态").click()')
        await wait('document.querySelector(".ar-records").textContent.includes("人工核对已发出") && !document.querySelector(".ar-review")')
        assert.deepEqual(await evaluate(reviewWrites), post)
        result.checks.push({ name: `${name}-review-reconciliation`, staleHistoryWrites: 0, reviewWrites: post, terminalFoundByRead: true })
      }
      const layout = await evaluate(`(() => {
        const tools = document.querySelector('.chat-input-tools')
        const rect = selector => document.querySelector(selector).getBoundingClientRect()
        const toolbar = tools && {
          flexWrap: getComputedStyle(tools).flexWrap,
          controlWhiteSpace: getComputedStyle(document.querySelector('.auto-reply-control')).whiteSpace,
          tops: [...tools.children].map(child => child.getBoundingClientRect().top),
          overflow: tools.parentElement.scrollWidth - tools.parentElement.clientWidth,
          editor: rect('.chat-input-textarea').height,
          footerFits: rect('.chat-input-footer').bottom <= rect('.message-input-workspace').bottom,
        }
        return { width: innerWidth, documentWidth: document.documentElement.scrollWidth, toolbar, requests: window.autoReplyAcceptance.requests }
      })()`)
      assert.ok(layout.documentWidth <= width, JSON.stringify(layout))
      assert.ok(layout.requests.every(request => request.method === 'GET' || (historyCase && (
        (request.method === 'DELETE' && (request.path.startsWith('/auto-reply/history/') || request.path.startsWith('/auto-reply/history?'))) ||
        (request.method === 'POST' && request.path === '/auto-reply/review' && request.retry === 0)))))
      assert.deepEqual(await evaluate('({synthetic_only:window.autoReplyAcceptance.synthetic_only,model_calls:window.autoReplyAcceptance.model_calls,wechat_sends:window.autoReplyAcceptance.wechat_sends})'), { synthetic_only: true, model_calls: 0, wechat_sends: 0 })
      if (layout.toolbar) {
        assert.equal(await evaluate("document.querySelectorAll('.chat-input-footer .plan-usage').length"), mode === 'chat-plan' ? 1 : 0)
        const { flexWrap, controlWhiteSpace, tops, overflow, editor, footerFits } = layout.toolbar
        assert.equal(controlWhiteSpace, 'nowrap')
        assert.equal(flexWrap, width <= 900 ? 'wrap' : 'nowrap')
        if (width > 900) assert.ok(Math.max(...tops) - Math.min(...tops) < 3)
        assert.equal(overflow, 0)
        assert.ok(editor >= 23 && footerFits, JSON.stringify(layout.toolbar))
      }
      result.checks.push({ name, ...layout }); await shot(name)
    }
    assert.deepEqual(result.blocked_requests, [])
    assert.deepEqual(result.errors, []); result.passed = true
  } catch (error) {
    result.passed = false; result.failure = error.stack; process.exitCode = 1
    if (session) {
      try {
        result.debug = await session.evaluate('({body:document.body.innerText,requests:window.autoReplyAcceptance?.requests})')
        const screenshot = await session.send('Page.captureScreenshot', { format: 'png' })
        await fs.writeFile(path.join(output, 'failure.png'), Buffer.from(screenshot.data, 'base64'))
      } catch (captureError) { result.capture_error = captureError.message }
    }
  } finally {
    if (session) {
      await session.close()
      result.browser_closed = true
    }
    await fs.writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2))
    console.log(JSON.stringify({ passed: result.passed, checks: result.checks.map(check => check.name), errors: result.errors, failure: result.failure, output }, null, 2))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
