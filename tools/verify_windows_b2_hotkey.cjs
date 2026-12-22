const assert = require('node:assert/strict')
const { execFile } = require('node:child_process')
const fs = require('node:fs/promises')
const path = require('node:path')
const { promisify } = require('node:util')

const execFileAsync = promisify(execFile)
const witnessTitle = 'xwechat B2 shortcut witness'
const accelerator = key => `CommandOrControl+Alt+Shift+${key}`

async function openWitness(electron, desktop, root) {
  const profile = path.join(root, 'shortcut-witness-profile')
  const entry = path.join(root, 'shortcut-witness.cjs')
  await fs.mkdir(profile)
  await fs.writeFile(entry, `
    const { app, BrowserWindow, globalShortcut } = require('electron');
    for (const name of ['appData', 'userData', 'sessionData', 'userCache', 'crashDumps']) app.setPath(name, ${JSON.stringify(profile)});
    app.whenReady().then(async () => {
      if (!globalShortcut.register(${JSON.stringify(accelerator('F9'))}, () => {})) throw new Error('Witness could not reserve its fixture chord');
      const win = new BrowserWindow({ width: 390, height: 130, title: ${JSON.stringify(witnessTitle)},
        skipTaskbar: true, webPreferences: { nodeIntegration: false } });
      await win.loadURL(${JSON.stringify(`data:text/html,<title>${witnessTitle}</title><p>${witnessTitle}</p>`)});
    }).catch(error => { console.error(error.message); app.exit(1); });
    app.on('window-all-closed', () => app.quit());
    app.on('will-quit', () => globalShortcut.unregisterAll());
  `, { flag: 'wx' })
  return electron.launch({ executablePath: desktop.options.executablePath, cwd: root,
    args: [`--user-data-dir=${profile}`, entry], env: desktop.options.env, timeout: 20_000 })
}

async function checkedWitness(witness, desktop, fixture, originalPid) {
  const witnessPage = await witness.firstWindow({ timeout: 20_000 })
  const foreground = await witness.browserWindow(witnessPage)
  const witnessProcess = await witness.evaluate(({ app }) => ({ pid: process.pid, profile: app.getPath('userData'),
    executable: process.execPath }))
  assert.equal(witnessProcess.profile, path.join(fixture.root, 'shortcut-witness-profile'))
  assert.equal(await fs.realpath(witnessProcess.executable), desktop.options.executablePath)
  const identity = await foreground.evaluate(win => ({ pid: process.pid,
    hwnd: win.getNativeWindowHandle().readBigUInt64LE().toString(), title: win.getTitle() }))
  assert.equal(identity.pid, witnessProcess.pid, 'The witness HWND did not come from the disposable Electron main process')
  assert.notEqual(identity.pid, originalPid)
  assert.equal(identity.title, witnessTitle)
  assert.ok(await witness.evaluate(({ globalShortcut }, key) => globalShortcut.isRegistered(key), accelerator('F9')))
  const freeOnWindows = key => witness.evaluate(({ globalShortcut }, value) => {
    if (!globalShortcut.register(value, () => {})) return false
    globalShortcut.unregister(value)
    return true
  }, accelerator(key))
  const send = async key => {
    await foreground.evaluate(win => win.focus())
    // The native helper independently confirms this exact witness is foreground, or sends nothing.
    const { stdout } = await execFileAsync(path.join(fixture.repo, '.venv', 'Scripts', 'python.exe'), [
      path.join(__dirname, 'send_b2_fixture_hotkey.py'), path.join(fixture.root, 'desktop-fixture.json'),
      String(identity.pid), identity.hwnd, key,
    ], { windowsHide: true, timeout: 5000 })
    const receipt = JSON.parse(stdout)
    assert.deepEqual([receipt.events_sent, receipt.pid, String(receipt.hwnd), receipt.title, receipt.key],
      [8, identity.pid, identity.hwnd, witnessTitle, key])
    return receipt
  }
  return { send, freeOnWindows }
}

module.exports = async function verifyWindowsB2Hotkey({ desktop, page, fixture, wait, app, output, electron, reopen, evidence }) {
  assert.equal(process.platform, 'win32')
  const application = desktop.application
  let witness
  const settings = async target => {
    await target.getByRole('button', { name: '设置', exact: true }).click()
    await target.getByRole('button', { name: '桌面行为', exact: true }).click()
    return target.getByTestId('desktop-global-hotkey-setting')
  }
  const configured = target => target.evaluate(() => window.wechatDesktop.getGlobalHotkey())
  const persisted = async () => JSON.parse(await fs.readFile(path.join(desktop.profile, 'desktop-settings.json'), 'utf8'))
  const assertChord = async (target, instance, key) => {
    const hotkey = key ? accelerator(key) : ''
    assert.deepEqual(await configured(target), { hotkey, registered: !!key, error: '' })
    assert.equal((await persisted()).globalShowHideHotkey, hotkey)
    if (key) assert.ok(await instance.evaluate(({ globalShortcut }, value) => globalShortcut.isRegistered(value), hotkey))
  }
  const record = async key => {
    const button = page.getByTestId('desktop-hotkey-record-btn')
    await button.click()
    await button.press(`Control+Alt+Shift+${key}`)
  }
  const windowIdentity = handle => handle.evaluate(win => ({ window: win.id, contents: win.webContents.id }))
  evidence.inputs = []

  try {
    const main = await application.browserWindow(page)
    const original = await windowIdentity(main)
    const originalPid = await application.evaluate(() => process.pid)
    const draft = page.getByRole('textbox', { name: '输入消息', exact: true })
    await draft.fill('Synthetic B2 shortcut draft, never sent')
    const setting = await settings(page)
    await wait('hotkey setting loaded and initially unregistered', async () =>
      await setting.getByTestId('desktop-hotkey-record-btn').isEnabled() && (await configured(page)).hotkey === '', false)
    assert.deepEqual(await configured(page), { hotkey: '', registered: false, error: '' })
    await record('F7')
    await wait('first chord accepted through Settings', async () =>
      (await configured(page)).registered && (await configured(page)).hotkey === accelerator('F7'), false)
    await assertChord(page, application, 'F7')

    witness = await openWitness(electron, desktop, fixture.root)
    const { send, freeOnWindows } = await checkedWitness(witness, desktop, fixture, originalPid)

    await record('F9')
    const error = setting.getByTestId('desktop-hotkey-error')
    await wait('Settings reports the other process holding the chord', async () =>
      await error.isVisible() && /注册失败.*占用/.test(await error.innerText()), false)
    await assertChord(page, application, 'F7')
    evidence.conflictPreserved = true
    await page.screenshot({ path: path.join(output, 'shortcut-conflict.png') })

    assert.ok(await main.evaluate(win => win.isVisible() && !win.isMinimized()))
    evidence.inputs.push(await send('F7'))
    await wait('native shortcut hides the main window', async () => !(await main.evaluate(win => win.isVisible())), false)
    evidence.inputs.push(await send('F7'))
    await wait('native shortcut reveals the same main window', () => main.evaluate(win => win.isVisible()), false)
    assert.deepEqual(await windowIdentity(main), original)
    assert.equal(await draft.inputValue(), 'Synthetic B2 shortcut draft, never sent')
    evidence.reusedWindowAndDraft = true

    await record('F8')
    await wait('replacement chord accepted through Settings', async () => (await configured(page)).hotkey === accelerator('F8'), false)
    await assertChord(page, application, 'F8')
    assert.ok(await freeOnWindows('F7'), 'Old chord was not released by Windows')
    evidence.replacedAndReleased = true
    const silent = page.getByTestId('desktop-silent-start-switch')
    assert.equal(await silent.getAttribute('aria-checked'), 'false')
    await silent.click()
    await wait('silent start persisted', async () => (await persisted()).silentStart === true, false)

    console.log('Reopening the same disposable profile with silent startup')
    const cold = await reopen()
    assert.notEqual(await cold.evaluate(() => process.pid), originalPid)
    const coldPage = await cold.firstWindow({ timeout: desktop.startupTimeout })
    const coldMain = await cold.browserWindow(coldPage)
    await wait('hidden main renderer loaded from the fixture backend', () => coldMain.evaluate((win, origin) =>
      win.webContents.getURL().startsWith(`${origin}/`) && !win.webContents.isLoading(), app.origin), false)
    assert.equal(await coldMain.evaluate(win => win.isVisible()), false, 'Silent start unexpectedly showed the window')
    await assertChord(coldPage, cold, 'F8')
    evidence.inputs.push(await send('F8'))
    await wait('persisted native shortcut reveals the cold-started window', () => coldMain.evaluate(win => win.isVisible()), false)
    evidence.silentStartupRevealed = true

    await settings(coldPage)
    await coldPage.getByTestId('desktop-hotkey-clear-btn').click()
    await wait('shortcut cleared through Settings', async () => (await configured(coldPage)).hotkey === '', false)
    await assertChord(coldPage, cold, null)
    assert.ok(await freeOnWindows('F8'), 'Cleared chord was not released by Windows')
    evidence.clearedAndReleased = true
  } finally {
    if (witness) await witness.close()
  }
}

module.exports.sendFixtureLockShortcut = async ({ desktop, fixture, electron }) => {
  const pid = await desktop.application.evaluate(() => process.pid)
  const witness = await openWitness(electron, desktop, fixture.root)
  try {
    const { send } = await checkedWitness(witness, desktop, fixture, pid)
    const registered = await desktop.application.evaluate(({ globalShortcut }, key) => globalShortcut.isRegistered(key), accelerator('F7'))
    assert.ok(registered, 'The disposable app did not register the lock shortcut')
    return await send('F7')
  } finally {
    await witness.close()
  }
}
