const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const os = require('node:os');
const { spawnSync } = require('node:child_process');
const { createRequire } = require('node:module');

const scriptPath = path.resolve(__dirname, '../scripts/build-backend.cjs');
const { parseVersionTuple, buildVersionInfoText } = vm.runInNewContext(
  `${fs.readFileSync(scriptPath, 'utf8')}\n({ parseVersionTuple, buildVersionInfoText })`,
  { require: createRequire(scriptPath), module: { exports: {} }, __dirname: path.dirname(scriptPath) }
);

test('project version produces matching numeric and string Windows resource versions', () => {
  const tuple = parseVersionTuple('1.0.0');
  assert.deepEqual(Array.from(tuple), [1, 0, 0, 0]);
  const resource = buildVersionInfoText(tuple, tuple.join('.'));
  assert.match(resource, /filevers=\(1, 0, 0, 0\)/);
  assert.match(resource, /prodvers=\(1, 0, 0, 0\)/);
  assert.match(resource, /StringStruct\('FileVersion', '1\.0\.0\.0'\)/);
  assert.match(resource, /StringStruct\('ProductVersion', '1\.0\.0\.0'\)/);
});

test('missing, malformed and out-of-range project versions fail instead of being repaired', () => {
  for (const value of [undefined, null, {}, '', 'invalid', '1', '1.0', '1.0.0.0', '1.0.0-beta.1', '01.0.0', '65536.0.0']) {
    assert.throws(() => parseVersionTuple(value), /desktop\/package\.json.*version/, String(value));
  }
});

test('an isolated build refuses an existing staging root before touching its files', t => {
  const staging = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-build-root-'));
  const sentinel = path.join(staging, 'keep.txt');
  fs.writeFileSync(sentinel, 'existing build');
  t.after(() => { fs.unlinkSync(sentinel); fs.rmdirSync(staging); });
  const result = spawnSync(process.execPath, [scriptPath, '--staging-root', staging], { encoding: 'utf8' });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /EEXIST/);
  assert.deepEqual(fs.readdirSync(staging), ['keep.txt']);
  assert.equal(fs.readFileSync(sentinel, 'utf8'), 'existing build');
});
