const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')

module.exports = async function verifyChatDiagnostics({ application, page, fixture, wait, control,
  output, initial, visible, ready, report }) {
  const panel = page.getByTestId('diagnostics-panel')
  const toggle = panel.getByRole('switch', { name: '启用性能采样' })
  const card = panel.getByTestId('perf-status-card')
  const status = () => page.evaluate(() => window.wechatDesktop.getPerfSamplerStatus())
  const stages = async () => (await control('/api/system/desktop-diagnostics', 'GET')).snapshotSamples
  const open = async () => {
    await page.getByRole('button', { name: '设置', exact: true }).click()
    await page.getByRole('button', { name: '诊断与性能', exact: true }).click()
    await toggle.scrollIntoViewIfNeeded()
    await card.waitFor({ state: 'visible' })
  }
  const close = async () => {
    await page.getByRole('button', { name: '关闭设置', exact: true }).click()
    await panel.waitFor({ state: 'hidden' })
  }
  async function commit(index, revision) {
    const expected = `synthetic live row ${index + 1}`
    const committedAt = Date.now()
    await fs.rename(path.join(fixture.root, fixture.commits[index]), fixture.wal)
    await wait(`visible synthetic snapshot revision ${revision}`, () => visible(expected))
    await wait(`completed snapshot archive for revision ${revision}`, async () => {
      const state = await control(`/api/decrypt/snapshot-refresh/status?account=${fixture.account}`, 'GET')
      if (state.error) throw new Error(`Snapshot failed at ${state.error.stage}`)
      return state.revision === revision && ready(state, state.generation)
    })
    return committedAt
  }
  async function save(button, result, file) {
    const destination = path.join(output, file)
    console.log(`Select this path in the real Windows save dialog: ${destination}`)
    await panel.getByTestId(button).click()
    const receipt = panel.getByTestId(result)
    await receipt.waitFor({ state: 'visible', timeout: 150_000 })
    assert.ok((await receipt.innerText()).includes(destination), 'The export receipt must confirm the selected path')
    assert.ok((await fs.stat(destination)).size > 0, `${destination} is empty`)
    return destination
  }

  await open()
  assert.equal(await toggle.getAttribute('aria-checked'), 'false')
  assert.deepEqual(await status(), { enabled: false, startedAt: null, sampleCount: 0, longFrameCount: 0, failed: false })
  await toggle.click()
  await card.getByText('采集中', { exact: true }).waitFor({ state: 'visible' })
  assert.equal(await toggle.getAttribute('aria-checked'), 'true')
  const started = await status()
  assert.ok(started.enabled && !started.failed && Date.parse(started.startedAt) > 0, started)

  await page.bringToFront()
  assert.ok(await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().some(win =>
    win.isVisible() && !win.isMinimized() && new URL(win.webContents.getURL()).pathname.startsWith('/chat/'))))
  const frameStart = Date.now()
  const painted = await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => {
    if (document.visibilityState !== 'visible') return resolve(false)
    const marker = document.createElement('div')
    marker.style.cssText = 'position:fixed;top:2px;left:2px;width:12px;height:12px;background:#16a34a;z-index:99999'
    document.body.append(marker)
    const end = performance.now() + 125
    while (performance.now() < end) { /* hold this actual Chromium animation frame */ }
    requestAnimationFrame(() => { marker.remove(); resolve(true) })
  })))
  assert.equal(painted, true, 'The renderer must be visible during the workload')
  await wait('main-process receipt of a real Chromium long frame', async () => (await status()).longFrameCount > started.longFrameCount)
  await close()
  const inCapture = await commit(0, initial.revision + 1)
  assert.ok(inCapture >= Date.parse(started.startedAt))
  await wait('second real process sample', async () => (await status()).sampleCount >= 2)

  await open()
  await panel.getByTestId('perf-refresh-btn').click()
  await wait('ready Settings toggle before stopping', async () => await toggle.isEnabled())
  await toggle.click()
  await card.getByText('未开启', { exact: true }).waitFor({ state: 'visible' })
  const stopped = await status()
  assert.ok(!stopped.enabled && !stopped.failed && stopped.sampleCount >= 2 && stopped.longFrameCount > 0, stopped)
  await close()
  const afterStop = await commit(1, initial.revision + 2)
  await wait('successful post-capture publish in the diagnostic buffer', async () => (await stages()).some(row =>
    row.stage === 'publish' && row.ok && row.finishedAtMs >= afterStop))
  await sleep(2100)
  assert.deepEqual(await status(), stopped, 'Sampling must stop without discarding the capture')

  await open()
  assert.equal(await toggle.getAttribute('aria-checked'), 'false')
  const reportFile = await save('perf-export-btn', 'perf-export-result', 'performance.json')
  const raw = await fs.readFile(reportFile, 'utf8')
  const perf = JSON.parse(raw)
  const endedAt = Date.parse(stopped.startedAt) + perf.summary.durationMs
  assert.equal(perf.summary.enabled, false)
  assert.ok(endedAt <= afterStop, 'Export must retain the stop time')
  assert.equal(perf.samples.length, stopped.sampleCount)
  assert.equal(perf.longFrames.length, stopped.longFrameCount)
  assert.ok(perf.samples.some(row => row.rendererWorkingSetMb > 0 && Number.isFinite(row.rendererCpuPercent)))
  assert.ok(perf.longFrames.some(frame => frame.routeCategory === '/chat' && Date.parse(frame.at) >= frameStart && frame.durationMs >= 100))
  assert.equal(perf.backendSnapshotTimings.status, 'available')
  const currentStages = await stages()
  const inWindow = currentStages.filter(row => row.finishedAtMs >= Date.parse(stopped.startedAt) && row.finishedAtMs <= endedAt)
  assert.deepEqual(perf.backendSnapshotTimings.snapshotSamples, inWindow)
  for (const stage of ['build', 'publish', 'archive']) {
    assert.ok(inWindow.some(row => row.stage === stage && row.ok && row.finishedAtMs >= inCapture), `Missing successful ${stage}`)
  }
  for (const marker of [fixture.account, fixture.peer, path.basename(fixture.root), 'synthetic live row']) {
    assert.ok(!raw.includes(marker), `Private fixture marker in performance report: ${marker}`)
  }
  await save('diag-export-btn', 'diag-export-result', 'diagnostics.zip')
  assert.equal(await panel.getByTestId('diag-backend-warning').count(), 0)
  assert.equal(await panel.locator('[data-testid="diag-export-error"], [data-testid="perf-action-error"]').count(), 0)
  await page.screenshot({ path: path.join(output, 'diagnostics-settings.png') })
  Object.assign(report.diagnostics, { sampler: stopped, performanceStageCount: inWindow.length,
    withinCaptureCommitAtMs: inCapture, afterStopCommitAtMs: afterStop, captureEndedAtMs: endedAt })
}
