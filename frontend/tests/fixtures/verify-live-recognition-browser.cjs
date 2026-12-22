// Real Chrome + real recognition components; only the fixture HTTP/SSE boundary is synthetic.
const launch = require('./fixture-browser.cjs')
const fs = require('node:fs/promises')
const path = require('node:path')
const assert = require('node:assert/strict')
const { parseArgs } = require('node:util')
const { values } = parseArgs({ options: { playwright: { type: 'string' }, browser: { type: 'string' }, output: { type: 'string' }, fixture: { type: 'string', default: 'http://127.0.0.1:3074/tests/fixtures/live-recognition.html' } } })
if (!values.browser || !values.output) throw new Error('Require --browser and --output')
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
async function main() {
  const output = path.resolve(values.output)
  await fs.mkdir(output, { recursive: true })
  const result = { synthetic_only: true, real_components: ['ConversationPane', 'MessageRecognitionControl', 'MessageList', 'MessageItem', 'MessageInsightLabel', 'useMessageRecognition'], real_model_calls: 0, checks: [], errors: [] }
  let session
  try {
    session = await launch(values, output, result)
    const { send, evaluate, wait, click } = session
    const snapshot = () => evaluate('window.liveAcceptance.snapshot()')
    const shot = async name => { const capture = await send('Page.captureScreenshot', { format: 'png' }); await fs.writeFile(path.join(output, `${name}.png`), Buffer.from(capture.data, 'base64')) }
    await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false })
    await send('Page.navigate', { url: values.fixture })
    await wait('window.liveAcceptance?.snapshot().ready && document.querySelector("[role=switch]")')
    let state = await snapshot()
    assert.equal(state.enabled, false); assert.equal(state.requests.filter(r => r.path.endsWith('/batches')).length, 0)
    assert.match(await evaluate('document.querySelector(".recognition-model").textContent'), /model-a · 可能产生费用/)
    result.checks.push('default_off_and_cost_warning')
    await click('[role=switch]'); await wait('window.liveAcceptance.snapshot().batch?.status === "running"')
    await click('[data-test=partial]'); await wait('document.querySelectorAll(".message-insight-label").length === 1')
    assert.equal((await snapshot()).batch.status, 'running')
    const submitted = (await snapshot()).requests.find(r => r.path.endsWith('/batches')).body.messages
    assert.deepEqual(submitted.map(row => row.identity), ['s:101', 's:103'])
    result.checks.push('complete_label_visible_before_batch_finished', 'own_messages_excluded')
    await shot('desktop-light-partial')
    await click('[data-test=finish]'); await wait('window.liveAcceptance.snapshot().batch?.status === "completed"')
    await wait('document.querySelectorAll(".message-insight-label").length === 2')
    const before = (await snapshot()).requests.filter(r => r.path.endsWith('/batches')).length
    await click('[role=switch]'); await wait('!window.liveAcceptance.snapshot().enabled && document.querySelectorAll(".message-insight-label").length === 0')
    await click('[role=switch]'); await wait('window.liveAcceptance.snapshot().enabled && document.querySelectorAll(".message-insight-label").length === 2')
    assert.equal((await snapshot()).requests.filter(r => r.path.endsWith('/batches')).length, before)
    result.checks.push('off_hides_on_restores_without_new_batch')
    await click('[data-test=group]'); await wait('window.liveAcceptance.snapshot().scope.username === "group@chatroom" && window.liveAcceptance.snapshot().ready && !window.liveAcceptance.snapshot().enabled')
    assert.equal(await evaluate('document.querySelector(".recognition-mood") === null'), true)
    await click('[role=switch]'); await wait('window.liveAcceptance.snapshot().batch?.status === "running"')
    await click('[data-test=partial]'); await wait('document.querySelector(".recognition-mood")?.textContent.includes("群聊氛围") && document.querySelectorAll(".message-insight-label").length === 1')
    result.checks.push('group_scope_and_real_header_independent')
    await click('[data-test=fail]'); await wait('document.querySelector(".recognition-error")?.textContent.includes("synthetic-429")')
    const failedCount = (await snapshot()).requests.filter(r => r.path.endsWith('/batches')).length
    await pause(300)
    assert.equal((await snapshot()).requests.filter(r => r.path.endsWith('/batches')).length, failedCount)
    assert.equal(await evaluate('document.querySelectorAll(".message-insight-label").length'), 1)
    await shot('desktop-failure')
    await click('.recognition-error button'); await wait('window.liveAcceptance.snapshot().batch?.status === "running" && !window.liveAcceptance.snapshot().error')
    const retry = (await snapshot()).requests.filter(r => r.path.endsWith('/batches')).at(-1).body
    assert.equal(retry.retry, true); assert.equal(retry.messages.length, 1); assert.equal(retry.messages[0].identity, 's:203')
    await click('[data-test=finish]'); await wait('window.liveAcceptance.snapshot().batch?.status === "completed" && document.querySelectorAll(".message-insight-label").length === 2')
    result.checks.push('failed_stream_keeps_partial_explicit_retry_only_missing')
    await click('[data-test=theme]'); await pause(400); await shot('desktop-dark')
    await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
    await pause(150)
    result.mobile = await evaluate('(()=>{const h=document.querySelector(".chat-header"),r=h.getBoundingClientRect();return {viewport:innerWidth,documentWidth:document.documentElement.scrollWidth,headerWidth:r.width,headerScrollWidth:h.scrollWidth,headerClientWidth:h.clientWidth,controls:[...h.querySelectorAll("button,select")].map(e=>{const q=e.getBoundingClientRect();return {label:e.ariaLabel||e.title||e.textContent,left:q.left,right:q.right}})}})()')
    result.mobile.recognitionOverflow = await evaluate('(()=>{const bar=document.querySelector(".chat-input-toolbar");return bar.scrollWidth-bar.clientWidth})()')
    await shot('mobile-dark')
    assert.equal(result.mobile.recognitionOverflow, 0)
    assert.ok(result.mobile.documentWidth <= 390, JSON.stringify(result.mobile))
    assert.ok(result.mobile.headerScrollWidth <= result.mobile.headerClientWidth, JSON.stringify(result.mobile))
    assert.ok(result.mobile.controls.every(control => control.left >= 0 && control.right <= 390), JSON.stringify(result.mobile))
    await click('[data-test=theme]'); await pause(400); await shot('mobile-light')
    result.checks.push('real_header_390px_no_overflow_light_and_dark')
    assert.deepEqual(result.blocked_requests, [])
    assert.deepEqual(result.errors, [])
    result.final_state = await snapshot(); result.passed = true
  } catch (error) {
    result.passed = false; result.failure = error.stack; process.exitCode = 1
    if (session) {
      try {
        result.debug = await session.evaluate('({body:document.body.innerText,state:window.liveAcceptance?.snapshot()})')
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
