const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')
const fs = require('node:fs/promises')
const path = require('node:path')
const { setTimeout: sleep } = require('node:timers/promises')

// Installed only in the isolated launcher, before production main loads.
exports.mainProcessProbe = `
{
  const { app, shell } = require('electron');
  const evidence = globalThis.wrappedGpuProbe = { updates: 0, gone: [], reveal: [] };
  app.on('gpu-info-update', () => { evidence.updates++; });
  app.on('child-process-gone', (_event, details) => {
    if (details.type === 'GPU') evidence.gone.push({ reason: details.reason, exitCode: details.exitCode });
  });
  app.on('render-process-gone', (_event, _contents, details) => {
    evidence.gone.push({ type: 'renderer', reason: details.reason, exitCode: details.exitCode });
  });
  shell.showItemInFolder = file => evidence.reveal.push(file);
}
`

function observeWebGL() {
  const canvases = new WeakMap()
  window.wrappedGpuCanvas = canvas => canvases.get(canvas)
  const getContext = HTMLCanvasElement.prototype.getContext
  HTMLCanvasElement.prototype.getContext = function (kind, ...args) {
    const gl = getContext.call(this, kind, ...args)
    if (gl && kind === 'webgl2' && this.classList.contains('echo-world__canvas') && !canvases.has(this)) {
      const state = { gl, clears: 0, lost: 0 }
      canvases.set(this, state)
      this.addEventListener('webglcontextlost', () => state.lost++)
      const clear = gl.clear
      gl.clear = function (mask) {
        state.clears++
        return clear.call(this, mask)
      }
    }
    return gl
  }
}

const percentile = (sorted, p) => sorted[Math.ceil(sorted.length * p) - 1]

exports.measure = async ({ application, page, fixture, app, control, output, mode }) => {
  const { account, wrappedYear: year } = fixture
  assert.equal(year, 2025)
  const query = '?' + new URLSearchParams({ account, year })
  for (let tries = 0; ; tries++) {
    if (await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().some(win => win.isVisible()))) break
    if (tries >= 100) throw Error('Source desktop window did not become visible')
    await sleep(100)
  }
  await application.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows().find(win => win.isVisible())
    if (!window) throw Error('Source desktop window is not visible')
    window.setContentSize(1280, 800)
    window.focus()
  })
  await page.bringToFront()
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.addInitScript(observeWebGL)

  const search = `?account=${encodeURIComponent(account)}`
  await control('/api/chat/search-index/build' + search, 'POST')
  for (let tries = 0; ; tries++) {
    const { index } = await control('/api/chat/search-index/status' + search, 'GET')
    if (index.ready && index.upToDate && index.build.status === 'ready') break
    if (index.build.status === 'error' || tries >= 300) throw Error('Fixture index not ready: ' + JSON.stringify(index.build))
    await sleep(100)
  }

  const cards = Array.from({ length: 7 }, (_, id) => page.waitForResponse(res => {
    const url = new URL(res.url())
    return url.origin === app.origin && url.pathname === `/api/wrapped/annual/cards/${id}`
  }).then(async response => {
    if (!response.ok()) throw Error(`Wrapped card ${id}: ${response.status()} ${await response.text()}`)
    return response.json()
  }))
  const [, overview, ...other] = await Promise.all([page.goto(new URL('/wrapped/' + query, app).href), ...cards])
  assert.deepEqual([overview.status, overview.account, overview.year], ['ok', account, year])
  assert.deepEqual(other.map(card => card.status), Array(6).fill('ok'))
  const counts = overview.data.annualHeatmap.dailyCounts
  assert.equal(counts.length, 365)
  assert.equal(counts.reduce((sum, n) => sum + n, 0), 601)
  const frameTrigger = page.getByRole('button', { name: '分享 · 选择画幅' })
  await frameTrigger.click()
  await page.getByRole('dialog', { name: '选择分享画幅' }).locator('.wf-item')
    .filter({ has: page.getByText('16:9', { exact: true }) }).click()
  assert.equal(await frameTrigger.locator('.wf-trigger__badge').textContent(), '16:9')
  await frameTrigger.click()
  await page.getByRole('button', { name: '2 / 10 日历后室' }).click()
  await page.locator('.echo-experience[data-scene="1"] .echo-readout').getByRole('heading', { name: '601 条收发' }).waitFor()
  await page.waitForFunction(() => {
    const canvas = document.querySelector('.echo-world__canvas')
    return document.querySelector('.echo-world[data-failed="true"]') || (canvas && window.wrappedGpuCanvas(canvas)?.clears > 0)
  })

  const viewport = await page.evaluate(() => {
    const canvas = document.querySelector('.echo-world__canvas')
    return {
      inner: [innerWidth, innerHeight], dpr: devicePixelRatio, backing: [canvas.width, canvas.height],
      reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches,
      focused: document.hasFocus(), visible: !document.hidden,
    }
  })
  assert.deepEqual([viewport.inner, viewport.focused, viewport.visible, viewport.reducedMotion], [[1280, 800], true, true, false])
  const renderer = await page.evaluate(() => {
    const state = window.wrappedGpuCanvas(document.querySelector('.echo-world__canvas'))
    const error = document.querySelector('.echo-world__error')?.textContent.trim()
    if (!state || error) return { error: error || 'No WebGL2 context captured' }
    const { gl } = state
    const ext = gl.getExtension('WEBGL_debug_renderer_info')
    return { version: gl.getParameter(gl.VERSION), vendor: ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : null,
      renderer: ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : null, clears: state.clears }
  })
  const gpu = await application.evaluate(async ({ app }) => {
    const observed = globalThis.wrappedGpuProbe
    if (!observed.updates) throw Error('No Electron GPU feature update after the scene loaded')
    const raw = await app.getGPUInfo('basic')
    const devices = raw.gpuDevice.map(({ active, vendorId, deviceId, driverVersion, deviceString }) => ({
      active, vendorId, deviceId, driverVersion, deviceString,
    }))
    return { updates: observed.updates, acceleration: app.isHardwareAccelerationEnabled(),
      features: app.getGPUFeatureStatus(), devices, disableGpuSwitch: app.commandLine.hasSwitch('disable-gpu') }
  })
  assert.equal(gpu.disableGpuSwitch, mode === 'default')
  const workload = { year, scene: 1, frame: '16:9', messages: 601, backgroundCards: other.map(card => card.status),
    dailyCountsSha256: createHash('sha256').update(JSON.stringify(counts)).digest('hex') }

  if (renderer.error) {
    await page.screenshot({ path: path.join(output, 'unavailable.png') })
    return { mode, workload, viewport, renderer, gpu, frames: null, capture: null,
      gone: await application.evaluate(() => globalThis.wrappedGpuProbe.gone) }
  }
  await sleep(2000)
  const sample = await page.evaluate(async time => {
    const canvas = document.querySelector('.echo-world__canvas')
    const state = window.wrappedGpuCanvas(canvas)
    const timestamps = []
    const started = performance.now()
    let clears = state.clears
    let lostFocus = false
    await new Promise(resolve => {
      const sampleFrame = timestamp => {
        if (document.hidden || !document.hasFocus()) lostFocus = true
        if (state.clears !== clears) timestamps.push(timestamp)
        clears = state.clears
        if (performance.now() - started >= time || state.lost || lostFocus) resolve()
        else requestAnimationFrame(sampleFrame)
      }
      requestAnimationFrame(sampleFrame)
    })
    return { timestamps, lost: state.lost, lostFocus, elapsed: performance.now() - started,
      failed: !!document.querySelector('.echo-world[data-failed="true"]') }
  }, 8000)
  const intervals = sample.timestamps.slice(1).map((stamp, i) => stamp - sample.timestamps[i]).sort((a, b) => a - b)
  assert.ok(!sample.lostFocus && !sample.lost && !sample.failed && intervals.length > 1, 'Scene sample lost rendering or focus')
  const frames = { count: sample.timestamps.length, elapsedMs: sample.elapsed, p50Ms: percentile(intervals, .5),
    p95Ms: percentile(intervals, .95), p99Ms: percentile(intervals, .99), maxMs: intervals.at(-1),
    over33ms: intervals.filter(ms => ms > 33.34).length, naturalContextLosses: sample.lost }
  await fs.writeFile(path.join(output, 'frame-sample.json'), JSON.stringify({ mode, workload, viewport, gpu, renderer,
    frames, intervalsMs: sample.timestamps.slice(1).map((stamp, i) => stamp - sample.timestamps[i]) }, null, 2), { flag: 'wx' })

  await page.screenshot({ path: path.join(output, 'calendar.png') })
  await frameTrigger.click()
  await page.getByRole('button', { name: '导出当前页为图片' }).click()
  await page.locator('.echo-page-export-status').filter({ hasText: '桌面应用已保存当前空间图片' }).waitFor()
  const savedDir = path.join(fixture.root, 'output', '年度总结')
  const [name, ...unexpected] = await fs.readdir(savedDir)
  assert.ok(/日历后室.*\.png$/.test(name) && unexpected.length === 0)
  const saved = path.join(savedDir, name)
  const capture = await application.evaluate(({ nativeImage }, file) => {
    const image = nativeImage.createFromPath(file)
    if (image.isEmpty()) throw Error('Capture file could not be decoded')
    const { width, height } = image.getSize()
    const rgba = image.toBitmap()
    const pixels = new Set()
    for (let y = 0; y < height; y += 24) for (let x = 0; x < width; x += 24) {
      pixels.add(rgba.readUInt32LE((y * width + x) * 4))
    }
    return { width, height, distinctSampledPixels: pixels.size, reveal: globalThis.wrappedGpuProbe.reveal }
  }, saved)
  assert.deepEqual([capture.width, capture.height, capture.reveal], [1920, 1080, [saved]])
  assert.ok(capture.distinctSampledPixels > 20, 'Capture is blank or unexpectedly uniform')
  delete capture.reveal
  await fs.copyFile(saved, path.join(output, 'exported-calendar.png'))
  return { mode, workload, viewport, renderer, gpu, frames, capture,
    gone: await application.evaluate(() => globalThis.wrappedGpuProbe.gone) }
}
