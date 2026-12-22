// Build all three pieces from a single commit, not from desktop/dist or an installed app.
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const path = require('node:path')

const repo = path.resolve(__dirname, '../..')
const [source, directory, sevenZip = 'C:\\Program Files\\7-Zip\\7z.exe'] = process.argv.slice(2)
assert.ok(process.platform === 'win32' && /^[0-9a-f]{40}$/.test(source) && path.isAbsolute(directory),
  'Usage: node tools/ui_search_qa/build.cjs <commit-hash> <new-absolute-folder-under-repo-tmp> [7z.exe]')
const root = path.resolve(directory)
const relative = path.relative(path.join(repo, 'tmp'), fs.realpathSync(path.dirname(root)))
assert(!relative.startsWith('..') && !path.isAbsolute(relative))
assert(fs.statSync(sevenZip).isFile())
fs.mkdirSync(root)

const tree = path.join(root, 'source'), desktop = path.join(tree, 'desktop')
const frontend = path.join(tree, 'frontend'), qa = path.join(tree, 'tools/ui_search_qa')
const python = path.join(repo, '.venv/Scripts/python.exe')
const env = { ...process.env, NUXT_TELEMETRY_DISABLED: '1', PYTHONUTF8: '1', PYTHONNOUSERSITE: '1',
  PYTHONPATH: [path.join(tree, 'src'), path.join(tree, 'tools')].join(path.delimiter),
  WECHAT_TOOL_DATA_DIR: path.join(root, 'build-profile'), WECHAT_TOOL_OUTPUT_DIR: path.join(root, 'build-profile/output'),
  WECHAT_TOOL_ENV_FILE: path.join(root, 'build-profile/backend.env'), NUXT_PUBLIC_API_BASE: '/api' }
function run(label, exe, args, cwd = tree) {
  console.log(new Date().toISOString(), label)
  const fd = fs.openSync(path.join(root, label + '.log'), 'wx')
  try {
    execFileSync(exe, args, { cwd, env, windowsHide: true, stdio: ['ignore', fd, fd] })
  } finally { fs.closeSync(fd) }
}
fs.mkdirSync(tree)
const archive = path.join(root, 'source.tar')
run('archive', 'git', ['archive', source, '-o', archive, '--', 'src', 'tools', 'frontend', 'desktop', 'pyproject.toml'], repo)
run('extract', 'tar.exe', ['-xf', archive])
assert(fs.readFileSync(path.join(qa, 'build.cjs')).equals(fs.readFileSync(__filename)), 'Use the builder from the selected commit')
for (const name of ['desktop', 'frontend']) {
  fs.symlinkSync(path.join(repo, name, 'node_modules'), path.join(tree, name, 'node_modules'), 'junction')
}
const fixture = path.join(root, 'fixture')
run('seed', python, ['tools/seed_ui_search.py', fixture])
const resources = path.join(desktop, 'resources')
fs.mkdirSync(path.join(resources, 'qa'), { recursive: true })
const examples = fs.readFileSync(path.join(fixture, 'expected.json'))
fs.writeFileSync(path.join(resources, 'qa/expected.json'), examples)
fs.writeFileSync(path.join(resources, 'qa/build.json'), JSON.stringify({
  source, fixtureSha256: createHash('sha256').update(examples).digest('hex')
}))
run('generate', process.execPath, ['node_modules/@nuxt/cli/bin/nuxi.mjs', 'generate'], frontend)

const packages = ['langchain_core', 'langchain', 'langgraph', 'deepagents', 'langchain_openai',
  'langchain_anthropic', 'wcmatch', 'bracex', 'tiktoken', 'opencc']
const excluded = ['torch', 'transformers', 'frida', 'rapidocr', 'onnxruntime', 'sherpa_onnx',
  'ctranslate2', 'faster_whisper', 'pytest', 'tkinter']
run('freeze', python, ['-m', 'PyInstaller', '--name', 'wechat-backend', '--onedir', '--noupx',
  '--workpath', path.join(root, 'work'), '--distpath', path.join(root, 'dist'), '--specpath', root,
  '--paths', path.join(tree, 'src'), '--paths', path.join(tree, 'tools'), '--icon', path.join(desktop, 'src/icon.ico'),
  '--add-data', path.join(tree, 'src/wechat_decrypt_tool/resources') + ';wechat_decrypt_tool/resources',
  '--hidden-import', 'win32timezone', '--hidden-import', 'langgraph.checkpoint.sqlite.aio',
  '--collect-submodules', 'tiktoken_ext', ...packages.flatMap(p => ['--collect-all', p]),
  ...excluded.flatMap(p => ['--exclude-module', p]), path.join(qa, 'backend.py')])

const name = 'xwechat-ui-search-qa'
const config = require(path.join(desktop, 'electron-builder.json'))
config.appId = 'com.xwechat.uisearchqa'
config.productName = config.executableName = name
config.extraMetadata = { name, qaSource: source }
config.directories.output = path.join(root, 'electron')
config.electronDist = path.join(desktop, 'node_modules/electron/dist')
config.extraResources = [
  { from: path.join(frontend, '.output/public'), to: 'ui' },
  { from: path.join(root, 'dist/wechat-backend'), to: 'backend' },
  { from: 'resources/qa', to: 'qa' },
  config.extraResources.find(resource => resource.to === 'ffmpeg')
]
// This file is replaced only inside the extracted source, not in the author's tree.
fs.copyFileSync(path.join(qa, 'desktop-identity.cjs'), path.join(desktop, 'src/desktop-identity.cjs'))
const configFile = path.join(root, 'electron-qa.json')
fs.writeFileSync(configFile, JSON.stringify(config, null, 2))
run('package', process.execPath, ['node_modules/electron-builder/cli.js', '--projectDir', desktop, '--config', configFile,
  '--win', 'dir', '--x64', '--publish', 'never'], desktop)
const app = path.join(config.directories.output, 'win-unpacked')
const zip = path.join(root, name + '-' + source.slice(0, 10) + '.zip')
run('zip', sevenZip, ['a', '-tzip', '-mx=3', zip, '.\\*'], app)
run('verify', process.execPath, ['tools/verify_windows_package_payload.cjs', '--ui-search-qa',
  sevenZip, zip, app, path.join(root, 'verified')])
console.log(zip)
