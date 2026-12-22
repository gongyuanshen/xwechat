// Included only in the scratch B6 package, never in the release ASAR.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { app } = require('electron')

try {
  const env = process.env
  const root = env.WECHAT_TOOL_ACCEPTANCE_ROOT
  assert.ok(app.isPackaged && root && path.isAbsolute(root) && path.basename(root).startsWith('xwechat-c1-chat-'),
    'Packaged B6 acceptance requires a disposable fixture root')
  assert.equal(fs.realpathSync.native(root), root)
  const folder = name => {
    const target = path.join(root, name)
    assert.equal(fs.realpathSync.native(target), target, `Fixture directory must not redirect: ${name}`)
    return target
  }
  const manifest = path.join(root, 'desktop-fixture.json')
  assert.ok(fs.lstatSync(manifest).isFile())
  const { account, peer } = JSON.parse(fs.readFileSync(manifest, 'utf8'))
  assert.deepEqual([account, peer], ['wxid_c1bench', 'wxid_c1bench_peer'])
  const appData = folder('electron-app-data'), profile = folder('electron-app-data/xwechat')
  const cache = folder('electron-cache'), temp = folder('electron-temp')
  assert.equal(app.commandLine.getSwitchValue('user-data-dir'), profile)
  assert.equal(env.WECHAT_TOOL_DATA_DIR, folder('data'))
  assert.equal(env.WECHAT_TOOL_OUTPUT_DIR, folder('output'))
  assert.equal(env.WECHAT_TOOL_ENV_FILE, path.join(root, 'backend.env'))
  assert.deepEqual([env.TEMP, env.TMP, env.WECHAT_TOOL_HOST], [temp, temp, '127.0.0.1'])
  assert.ok(!env.WECHAT_TOOL_UI_DIR && !env.ELECTRON_START_URL, 'Use the bundled UI')
  app.setPath('appData', appData)
  app.setPath('userCache', cache)
  app.setPath('crashDumps', temp)
} catch (error) {
  console.error('[packaged lock fixture]', error.message)
  app.exit(1)
  return
}

require('./src/main.cjs')
