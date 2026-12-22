const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const { createRequire } = require('node:module');
const path = require('node:path');

const repo = path.resolve(__dirname, '..');
const desktop = path.join(repo, 'desktop');
const wrapper = 'packaged_lock_fixture_entry.cjs';
const asar = createRequire(path.join(desktop, 'package.json'))('@electron/asar');

async function sha256(file) {
  const hash = createHash('sha256');
  for await (const chunk of fs.createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

function verifyAsar(stock, fixture) {
  const stockPaths = asar.listPackage(stock).map(name => name.slice(1));
  const fixturePaths = asar.listPackage(fixture).map(name => name.slice(1));
  assert(!stockPaths.includes(wrapper), 'Stock ASAR already contains the fixture wrapper');
  assert.deepEqual(fixturePaths.sort(), [...stockPaths, wrapper].sort(), 'Unexpected ASAR paths');

  const stockPackage = JSON.parse(asar.extractFile(stock, 'package.json'));
  const fixturePackage = JSON.parse(asar.extractFile(fixture, 'package.json'));
  assert.equal(stockPackage.main, 'src/main.cjs');
  assert.equal(fixturePackage.main, wrapper);
  assert.deepEqual({ ...fixturePackage, main: stockPackage.main }, stockPackage, 'Unexpected package.json changes');
  assert(asar.extractFile(fixture, wrapper).equals(fs.readFileSync(path.join(__dirname, wrapper))), 'Fixture wrapper differs from source');

  let identicalFiles = 0;
  for (const name of stockPaths) {
    if (name === 'package.json') continue;
    const before = asar.statFile(stock, name, false);
    const after = asar.statFile(fixture, name, false);
    assert.equal(Boolean(after.files), Boolean(before.files), `ASAR entry changed type: ${name}`);
    assert.equal(after.link, before.link, `ASAR link changed: ${name}`);
    if (before.files || before.link) continue;
    assert.equal(after.unpacked, before.unpacked, `ASAR unpacking changed: ${name}`);
    assert.equal(after.executable, before.executable, `ASAR executable bit changed: ${name}`);
    assert(asar.extractFile(stock, name).equals(asar.extractFile(fixture, name)), `ASAR bytes differ: ${name}`);
    ++identicalFiles;
  }
  return { stockEntries: stockPaths.length, identicalFiles, changedMain: { stock: stockPackage.main, fixture: fixturePackage.main }, addedEntry: wrapper };
}

async function main(args) {
  assert(args.length === 2 && args.every(arg => path.isAbsolute(arg)),
    'Usage: node tools/build_packaged_lock_fixture.cjs <absolute-staging-config.json> <absolute-new-directory-under-tmp>');
  const [sourceConfig, target] = args.map(arg => path.resolve(arg));
  const tmp = path.join(repo, 'tmp');
  assert.equal(path.relative(tmp, path.dirname(target)), '', `Fixture output must be directly under ${tmp}: ${target}`);
  assert(path.basename(target).startsWith('b6-packaged-'), 'Fixture directory must begin with b6-packaged-');
  assert.equal(path.relative(tmp, fs.realpathSync(tmp)), '', `Fixture output parent is redirected: ${tmp}`);

  const config = JSON.parse(fs.readFileSync(sourceConfig, 'utf8'));
  assert(config.asar === true && Array.isArray(config.files) && path.isAbsolute(config.directories?.output || ''),
    'Expected the previous staging config with ASAR enabled, a file list and an absolute output directory');
  assert(fs.statSync(path.join(__dirname, wrapper)).isFile(), `Missing fixture wrapper: ${wrapper}`);

  const stockApp = path.join(config.directories.output, 'win-unpacked');
  const fixtureOut = path.join(target, 'electron');
  const fixtureApp = path.join(fixtureOut, 'win-unpacked');
  const stockAsar = path.join(stockApp, 'resources', 'app.asar');
  const fixtureAsar = path.join(fixtureApp, 'resources', 'app.asar');
  const resourcePaths = ['backend/wechat-backend.exe', 'ui/index.html', 'ui/connection/index.html'];
  const stockHashes = {};
  for (const file of ['app.asar', ...resourcePaths]) stockHashes[file] = await sha256(path.join(stockApp, 'resources', file));

  // Non-recursive creation prevents ever replacing an existing build or following a target junction.
  fs.mkdirSync(target);
  const fixtureConfig = path.join(target, 'electron-builder.fixture.json');
  const buildLog = path.join(target, 'electron-builder.log');
  config.directories.output = fixtureOut;
  config.extraMetadata = { ...config.extraMetadata, main: wrapper };
  config.files.push({ from: __dirname, to: '.', filter: [wrapper] });
  fs.writeFileSync(fixtureConfig, `${JSON.stringify(config, null, 2)}\n`, { flag: 'wx' });

  const builder = path.join(desktop, 'node_modules', 'electron-builder', 'cli.js');
  const builderArgs = [builder, '--projectDir', desktop, '--config', fixtureConfig, '--win', 'dir', '--x64', '--publish', 'never'];
  const logFd = fs.openSync(buildLog, 'wx');
  let build;
  try {
    build = spawnSync(process.execPath, builderArgs, { cwd: desktop, stdio: ['ignore', logFd, logFd], windowsHide: true });
  } finally {
    fs.closeSync(logFd);
  }
  if (build.error) throw build.error;
  assert.equal(build.status, 0, `electron-builder failed (signal ${build.signal}); see ${buildLog}`);

  const entries = verifyAsar(stockAsar, fixtureAsar);
  for (const [file, hash] of Object.entries(stockHashes)) {
    assert.equal(await sha256(path.join(stockApp, 'resources', file)), hash, `Stock asset changed during fixture build: ${file}`);
  }
  const resources = {};
  for (const file of resourcePaths) {
    const stockPath = path.join(stockApp, 'resources', file);
    const fixturePath = path.join(fixtureApp, 'resources', file);
    const sha = await sha256(fixturePath);
    assert.equal(sha, stockHashes[file], `Fixture resource differs from stock: ${file}`);
    resources[file] = { stockPath, fixturePath, sha256: sha };
  }
  const executable = path.join(fixtureApp, 'xwechat.exe');
  assert(fs.statSync(executable).isFile(), `Missing fixture executable: ${executable}`);
  const verification = path.join(target, 'verification.json');
  const evidence = {
    executable,
    sourceConfig,
    fixtureConfig,
    buildLog,
    verification,
    builderCommand: [process.execPath, ...builderArgs],
    asar: { stock: stockAsar, fixture: fixtureAsar, stockSha256: stockHashes['app.asar'], fixtureSha256: await sha256(fixtureAsar), ...entries },
    resources,
    guiLaunched: false,
  };
  const json = `${JSON.stringify(evidence, null, 2)}\n`;
  fs.writeFileSync(verification, json, { flag: 'wx' });
  process.stdout.write(json);
}

main(process.argv.slice(2)).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
