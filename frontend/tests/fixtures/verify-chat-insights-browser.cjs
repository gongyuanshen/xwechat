// 原生 CDP 隔离验收；无需 Playwright，不连接真实后端或微信。
const launch = require('./fixture-browser.cjs')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { parseArgs } = require('node:util')
const { values } = parseArgs({ options: { playwright: { type: 'string' }, browser: { type: 'string' }, output: { type: 'string' }, fixture: { type: 'string', default: 'http://127.0.0.1:3060/tests/fixtures/chat-insights.html' } } })
if (!values.browser || !values.output) throw new Error('需要 --browser 与 --output 参数')
const output = path.resolve(values.output)
const { setTimeout: pause } = require('node:timers/promises')
async function main() {
  await fs.mkdir(output, { recursive: true })
  const result = { mode: 'headless_synthetic_real_components', remote_model_calls: 0, checks: [], errors: [] }
  let session
  try {
    session = await launch(values, output, result)
    const { send, evaluate, wait, click } = session
    const capture = async (name, selector) => {
      const clip = selector ? await evaluate(`(() => {const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:Math.min(r.height,320),scale:1}})()`) : undefined
      const image = await send('Page.captureScreenshot', { format: 'png', ...(clip ? { clip } : {}) }); await fs.writeFile(path.join(output, `${name}.png`), Buffer.from(image.data, 'base64')); result.checks.push(name)
    }
    const checkLabels = async mode => {
      await wait("document.querySelectorAll('.message-insight-label').length === 1")
      const labels = await evaluate("[...document.querySelectorAll('.message-insight-label')].map(t=>{const s=t.querySelector('summary'),r=t.getBoundingClientRect(),b=t.parentElement.querySelector('.msg-bubble').getBoundingClientRect();return {tag:t.tagName,summary:s.textContent,background:getComputedStyle(s).backgroundColor,tagBackground:getComputedStyle(t).backgroundColor,key:getComputedStyle(t.querySelector('.insight-key')).color,value:getComputedStyle(t.querySelector('.insight-value')).color,title:t.title,below:r.top>=b.bottom,overflow:t.scrollWidth-t.clientWidth,left:r.left,right:r.right}})")
      for (const label of labels) {
        assert.equal(label.tag, 'DETAILS'); assert.equal(label.background, 'rgba(0, 0, 0, 0)'); assert.equal(label.tagBackground, 'rgba(0, 0, 0, 0)')
        assert.notEqual(label.key, label.value); assert.ok(label.title); assert.ok(label.below); assert.equal(label.overflow, 0)
        assert.equal(/[：:]/.test(label.summary), false); assert.equal(label.summary.includes('依据'), false)
        assert.ok(label.left >= 0); assert.ok(label.right <= (await evaluate('innerWidth')))
      }
      result[`${mode}_labels`] = labels
    }
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
    await send('Page.navigate', { url: values.fixture })
    await wait("document.querySelector('.task-detail') && document.body.textContent.includes('人物摘要')")
    await capture('desktop')
    await click('[aria-label="画像分析设置"]')
    await click('[aria-label="显示消息情绪与意图标签"]')
    await click('[aria-label="返回聊天"]')
    await wait("!document.querySelector('.chat-insights-panel')")
    await wait("document.querySelector('.message-insight-label')")
    result.message_layout = await evaluate("(() => { const tag=document.querySelector('.message-insight-label'), avatar=document.querySelector('.message-avatar').getBoundingClientRect(),bubble=document.querySelector('.msg-bubble').getBoundingClientRect(),rect=tag.getBoundingClientRect();return {in_message_column:tag.parentElement.classList.contains('group'),tag_x:rect.x,avatar_right:avatar.right,tag_top:rect.top,bubble_bottom:bubble.bottom} })()")
    assert.equal(result.message_layout.in_message_column, true)
    assert.ok(result.message_layout.tag_x >= result.message_layout.avatar_right)
    assert.ok(result.message_layout.tag_top >= result.message_layout.bubble_bottom)
    assert.ok(result.message_layout.avatar_right > 0 && result.message_layout.bubble_bottom > 0)
    assert.equal(await evaluate("document.querySelectorAll('.msg-bubble').length"), 2)
    assert.match(await evaluate("document.querySelector('.message-insight-label').textContent"), /温暖.*关心/)
    result.checks.push('historical_self_label_excluded')
    await checkLabels('api_light')
    await capture('message-labels-light', '.fake-conversation')
    await click('.message-insight-label summary')
    await wait("document.querySelector('.message-insight-label').open")
    assert.equal(await evaluate("getComputedStyle(document.querySelector('.message-insight-label p')).display==='none'"), false)
    await capture('message-labels-evidence', '.fake-conversation')
    await evaluate("document.querySelector('.message-insight-label summary').focus()")
    assert.equal(await evaluate("document.activeElement === document.querySelector('.message-insight-label summary')"), true)
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', text: '\r', unmodifiedText: '\r', windowsVirtualKeyCode: 13 })
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 })
    await wait("!document.querySelector('.message-insight-label').open")
    result.checks.push('summary_click_and_keyboard_toggle_evidence')
    await evaluate('document.activeElement.blur()')
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='深色模式').click()")
    await pause(400)
    await checkLabels('api_dark'); await capture('message-labels-dark', '.fake-conversation')
    await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
    await checkLabels('api_mobile_dark'); await capture('message-labels-mobile-dark')
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='切换长标签样例').click()")
    await checkLabels('api_mobile_long'); await capture('message-labels-mobile-long')
    assert.equal(await evaluate('document.documentElement.scrollWidth > innerWidth'), false)
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='切换长标签样例').click()")
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='浅色模式').click()")
    await pause(400)
    await checkLabels('api_mobile_light'); await capture('message-labels-mobile-light')
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='重新打开画像').click()")
    await wait("document.querySelector('.task-detail')")
    await evaluate("document.querySelector('.summary-card').scrollIntoView({block:'center'})")
    await capture('desktop-portrait')
    await click('.summary-card [data-source="a"]')
    await wait("document.body.textContent.includes('已定位：synthetic:message:1')")
    await wait("!document.querySelector('.chat-insights-panel') && document.querySelector('.message-insight-label')")
    await capture('source-return')
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='编辑示例消息').click()")
    await wait("!document.querySelector('.message-insight-label')")
    result.checks.push('changed_text_hides_old_tag')
    await click('[aria-label="预览打开画像"]')
    await wait("document.querySelector('.task-detail')")
    await click('[aria-label="画像分析设置"]')
    await evaluate("document.querySelector('.analysis-settings').scrollIntoView({block:'start'})")
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='深色模式').click()")
    await pause(400)
    await capture('desktop-expanded-dark')
    await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
    result.mobile_layout = await evaluate("(() => {const p=document.querySelector('.chat-insights-panel'),s=document.querySelector('.insights-scroll'),r=p.getBoundingClientRect();return {width:r.width,left:r.left,right:r.right,overflow:s.scrollWidth-s.clientWidth}})()")
    assert.ok(result.mobile_layout.width <= 390); assert.equal(result.mobile_layout.overflow, 0)
    await capture('mobile-dark')
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
    const reloaded = new Promise(resolve => session.on('Page.loadEventFired', resolve))
    await send('Page.reload')
    await Promise.race([reloaded, pause(10000, null, { ref: false }).then(() => { throw new Error('Reload timed out') })])
    await wait("document.querySelector('.task-detail') && document.body.textContent.includes('人物摘要')")
    await click('[aria-label="画像分析设置"]')
    await click('.start-analysis'); await wait("document.querySelector('.task-detail').textContent.includes('分析合成批次')")
    assert.match(await evaluate('document.querySelector(".preview-toolbar output").textContent'), /新建合成任务 1/)
    await evaluate("[...document.querySelectorAll('.task-detail button')].find(b=>b.textContent==='取消分析').click()")
    await wait("document.querySelector('.task-detail').textContent.includes('已取消')")
    result.checks.push('only_start_button_creates_and_cancel_returns_real_state')
    await evaluate("[...document.querySelectorAll('.preview-toolbar button')].find(b=>b.textContent==='切换单聊/群聊').click()")
    assert.match(await evaluate('document.querySelector(".preview-toolbar output").textContent'), /成员读取 0/)
    await click('[aria-label="选择分析对象"]'); await wait("document.querySelector('[aria-label=\"画像分析对象\"]').options.length===3")
    assert.match(await evaluate('document.querySelector(".preview-toolbar output").textContent'), /成员读取 1/)
    result.checks.push('group_member_reads_only_on_explicit_selection')
    assert.deepEqual(result.blocked_requests, [])
    assert.deepEqual(result.errors, [])
    result.passed = true
  } catch (error) {
    result.passed = false; result.failure = error.stack; process.exitCode = 1
    if (session) {
      try {
        result.debug = await session.evaluate('document.body.innerText')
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
    console.log(JSON.stringify({ passed: result.passed, checks: result.checks, failure: result.failure, errors: result.errors, output }, null, 2))
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
