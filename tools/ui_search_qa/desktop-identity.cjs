// Replaces only the identity module in the portable QA build, before the instance lock.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { ipcMain } = require('electron')

function configureDesktopIdentity(app) {
  const name = 'xwechat-ui-search-qa'
  assert(app.isPackaged && path.basename(process.execPath) === name + '.exe')
  const root = path.join(path.dirname(process.execPath), 'QA-profile')
  const marker = path.join(root, 'source.txt')
  const { source } = JSON.parse(fs.readFileSync(path.join(process.resourcesPath, 'qa/build.json')))
  if (!fs.existsSync(root)) {
    fs.mkdirSync(root)
    fs.writeFileSync(marker, source, { flag: 'wx' })
  }
  assert.equal(fs.readFileSync(marker, 'utf8'), source, 'Extract the QA archive into a new directory')
  function folder(key) {
    const dir = path.join(root, key)
    fs.mkdirSync(dir, { recursive: true })
    assert.equal(path.relative(dir, fs.realpathSync(dir)), '', 'Unexpected redirected QA path')
    return dir
  }
  app.setName(name)
  app.setAppUserModelId('com.xwechat.uisearchqa')
  for (const key of ['appData', 'userCache', 'temp', 'crashDumps', 'logs']) app.setPath(key, folder(key))
  for (const key of ['userData', 'sessionData']) app.setPath(key, folder('desktop'))
  for (const key of Object.keys(process.env)) {
    if (/^(WECHAT_TOOL_|ELECTRON_START_URL$)/i.test(key)) delete process.env[key]
  }
  Object.assign(process.env, {
    WECHAT_TOOL_HOST: '127.0.0.1', WECHAT_TOOL_PORT: '21783',
    WECHAT_TOOL_DATA_DIR: folder('data'), WECHAT_TOOL_OUTPUT_DIR: folder('data/output'),
    WECHAT_TOOL_ENV_FILE: path.join(root, 'data/backend.env'),
    TMP: folder('temp'), TEMP: folder('temp')
  })
  app.on('session-created', session => {
    session.webRequest.onBeforeRequest((details, callback) => {
      const url = new URL(details.url)
      callback({ cancel: ['http:', 'https:', 'ws:', 'wss:'].includes(url.protocol) &&
        url.origin !== 'http://127.0.0.1:' + process.env.WECHAT_TOOL_PORT })
    })
  })
  app.once('browser-window-created', () => {
    for (const channel of ['app:setOutputDir', 'app:setAutoLaunch', 'backend:setPort', 'backend:setMcpLanAccess', 'app:openExternalUrl']) {
      ipcMain.removeHandler(channel)
      ipcMain.handle(channel, () => { throw new Error('离线 QA 包禁止修改系统启动、网络与资料目录或打开外部网址。') })
    }
  })
}
module.exports = { configureDesktopIdentity }
