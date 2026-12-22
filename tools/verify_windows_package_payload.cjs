// Inspect a locally built Windows installer or standalone archive without executing it.
const assert = require('node:assert/strict')
const { execFileSync } = require('node:child_process')
const { createHash } = require('node:crypto')
const fs = require('node:fs')
const { createRequire } = require('node:module')
const path = require('node:path')

async function sha256(file) {
  const hash = createHash('sha256')
  for await (const bytes of fs.createReadStream(file)) hash.update(bytes)
  return hash.digest('hex')
}

function files(root, subdirectory = '') {
  return fs.readdirSync(path.join(root, subdirectory), { withFileTypes: true }).flatMap(entry => {
    const name = path.join(subdirectory, entry.name)
    if (entry.isDirectory()) return files(root, name)
    assert.ok(entry.isFile(), `Unexpected non-file in installer payload: ${name}`)
    return [name]
  })
}

async function main(args) {
  const uiSearch = args[0] === '--ui-search-qa'
  if (uiSearch) args = args.slice(1)
  assert.ok(process.platform === 'win32' && args.length === 4 && args.every(arg => path.isAbsolute(arg)),
    'Usage: node tools/verify_windows_package_payload.cjs [--ui-search-qa] <7z.exe> <Setup.exe|standalone.zip> <win-unpacked> <new-output-dir> (absolute paths)')
  const [sevenZip, artifact, stock] = args.slice(0, 3).map(file => fs.realpathSync(file))
  const output = path.resolve(args[3])
  assert.equal(path.basename(sevenZip).toLowerCase(), '7z.exe', 'Pass an installed 7-Zip executable, not the setup program')
  const kind = path.extname(artifact).toLowerCase()
  assert.ok(kind === '.exe' || kind === '.zip', 'Pass the NSIS setup executable or the standalone ZIP')
  const archiveMember = '$PLUGINSDIR\\app-64.7z'
  const uninstallerMember = '$R0\\Uninstall xwechat.exe'
  const expected = files(stock).sort()
  if (uiSearch) assert.equal(kind, '.zip', 'UI Search QA must be portable')
  for (const name of [uiSearch ? 'xwechat-ui-search-qa.exe' : 'xwechat.exe', 'resources/app.asar', 'resources/backend/wechat-backend.exe',
    'resources/ffmpeg/ffmpeg.exe', 'resources/ui/index.html', 'resources/ui/connection/index.html']) {
    assert.ok(expected.includes(path.normalize(name)), `Missing from win-unpacked baseline: ${name}`)
  }
  const privateProfileEntry = /(?:^|[\\/])(?:runtime_settings\.json|backend\.env|desktop-settings\.json|app-lock\.vault\.json|databases|electron-app-data)(?:[\\/]|$)/i
  assert.ok(!expected.some(name => privateProfileEntry.test(name)), 'The unpacked baseline includes profile data')
  fs.mkdirSync(output)

  const extract = (...arguments_) => execFileSync(sevenZip, arguments_, { cwd: output, encoding: 'utf8', windowsHide: true })
  let payloadArchive = artifact
  if (kind === '.exe') {
    const listing = extract('l', '-slt', '-tNsis', artifact)
    fs.writeFileSync(path.join(output, 'nsis-listing.txt'), listing)
    const members = listing.split(/\r?\n/)
    for (const expectedLine of ['Type = Nsis', `Path = ${archiveMember}`, `Path = ${uninstallerMember}`]) {
      assert.equal(members.filter(line => line === expectedLine).length, 1, `Missing or duplicated NSIS entry: ${expectedLine}`)
    }
    extract('e', '-tNsis', artifact, archiveMember, `-o${output}`)
    payloadArchive = path.join(output, 'app-64.7z')
  }
  fs.writeFileSync(path.join(output, 'payload-crc.txt'), extract('t', payloadArchive))
  const payload = path.join(output, 'payload')
  extract('x', payloadArchive, `-o${payload}`)
  assert.deepEqual(files(payload).sort(), expected, 'The payload file list differs from win-unpacked')

  const repo = path.resolve(__dirname, '..')
  const { inspectPeFileIntegrity } = require(path.join(repo, 'desktop/src/ffmpeg-runtime.cjs'))
  const ffmpegPayload = path.join(payload, 'resources', 'ffmpeg', 'ffmpeg.exe')
  const ffmpegIntegrity = inspectPeFileIntegrity(ffmpegPayload)
  assert.ok(ffmpegIntegrity.ok, `Packaged FFmpeg integrity check failed (${ffmpegIntegrity.code}): ${ffmpegIntegrity.reason}`)
  const desktop = createRequire(path.join(repo, 'desktop/package.json'))
  const asar = desktop('@electron/asar')
  const unpackedAsar = path.join(payload, 'resources', 'app.asar')
  const manifest = JSON.parse(asar.extractFile(unpackedAsar, 'package.json'))
  assert.equal(manifest.main, 'src/main.cjs')
  assert.equal(manifest.name, uiSearch ? 'xwechat-ui-search-qa' : 'xwechat')
  if (uiSearch) {
    assert.ok(!expected.includes('xwechat.exe'))
    const build = JSON.parse(fs.readFileSync(path.join(payload, 'resources/qa/build.json')))
    assert.match(build.source, /^[a-f0-9]{40}$/)
    assert.equal(manifest.qaSource, build.source)
    const fixture = path.join(payload, 'resources/qa/expected.json')
    assert.equal(await sha256(fixture), build.fixtureSha256)
    const examples = JSON.parse(fs.readFileSync(fixture))
    assert.deepEqual(Object.keys(examples.松针).sort(), ['chat', 'contacts', 'documents', 'favorites', 'notes', 'ocr', 'sns'])
    assert.equal(examples.青杉.wxid_ui_a.length, 45)
    assert.equal(examples.青杉.wxid_ui_b.length, 1)
    assert.ok(asar.extractFile(unpackedAsar, 'src/desktop-identity.cjs')
      .equals(fs.readFileSync(path.join(__dirname, 'ui_search_qa/desktop-identity.cjs'))))
  } else {
    assert.ok(!manifest.qaSource, 'A QA build reached release verification')
  }
  assert.ok(!asar.listPackage(unpackedAsar).some(name => path.basename(name) === 'packaged_lock_fixture_entry.cjs'),
    'A test entry reached the installer')

  const inventory = []
  for (const name of expected) {
    const sha = await sha256(path.join(payload, name))
    assert.equal(sha, await sha256(path.join(stock, name)), `Packaged payload bytes differ: ${name}`)
    inventory.push({ path: name.split(path.sep).join('/'), sha256: sha })
  }
  const payloadArchiveSha256 = await sha256(payloadArchive)
  const result = { artifact, format: kind === '.zip' ? 'zip' : 'nsis-x64', version: manifest.version, entry: manifest.main,
    ...(uiSearch ? { qaSource: manifest.qaSource } : {}),
    artifactSha256: kind === '.zip' ? payloadArchiveSha256 : await sha256(artifact), payloadArchiveSha256,
    ...(kind === '.exe' ? { uninstallerMember } : {}), baseline: stock, payloadFiles: inventory.length, inventory }
  const report = path.join(output, 'verification.json')
  if (kind === '.exe') {
    // The notebook needs the verified file set, not the developer's absolute paths.
    const config = desktop('./electron-builder.json')
    const { UUID } = desktop('builder-util-runtime')
    // electron-builder NsisTarget: the product's Windows registration key, not the version.
    const guid = config.nsis.guid || UUID.v5(config.appId, UUID.parse('50e065bc-3134-11e6-9bab-38c9862bdaf3'))
    const portable = { format: result.format, version: result.version, guid, artifactSha256: result.artifactSha256,
      payloadFiles: result.payloadFiles, inventory }
    fs.writeFileSync(path.join(output, 'setup-inventory.json'), JSON.stringify(portable, null, 2) + '\n', { flag: 'wx' })
  }
  fs.writeFileSync(report, JSON.stringify(result, null, 2) + '\n', { flag: 'wx' })
  console.log(`Verified ${inventory.length} packaged files without execution: ${report}`)
}

main(process.argv.slice(2)).catch(error => { console.error(error.message); process.exitCode = 1 })
