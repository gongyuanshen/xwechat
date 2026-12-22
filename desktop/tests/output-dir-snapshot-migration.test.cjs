const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { cleanupOutputDirectoryBackup, migrateOutputDirectory, rollbackOutputDirectoryChange } = require('../src/output-dir.cjs');

const generationName = 'generation-' + 'a'.repeat(32);
const account = 'wxid_test';
const manifestRelative = path.join('verified_snapshots', generationName, 'manifest.json');

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'xwechat-output-move-test-'));
  t.after(() => cleanupOutputDirectoryBackup(root));
  const source = path.join(root, 'source');
  const target = path.join(root, 'relocated-output');
  const generation = path.join(source, 'verified_snapshots', generationName);
  const databases = path.join(generation, 'databases', account);
  const database = path.join(databases, 'contact.db');
  fs.mkdirSync(databases, { recursive: true });
  fs.mkdirSync(path.join(source, 'databases', account), { recursive: true });
  fs.writeFileSync(database, 'database fixture bytes');
  const manifest = {
    status: 'success', account, generation_path: generation, account_path: databases,
    guarantee: 'stable_observation', source_unchanged: true, captured_prefix_unchanged: true,
    capture_boundaries: {}, observation_started_at: '2026-11-14T00:00:00Z',
    observation_completed_at: '2026-11-14T00:00:01Z', total_databases: 1,
    manifest: { 'contact.db': { size: 22, sha256: 'captured-source-fingerprint' } },
    db_diagnostics: { 'contact.db': {
      db_path: path.join(source, '.snapshot-capture', 'contact.db'),
      source_db_path: path.join(root, 'external-wechat', 'db_storage', 'contact.db'),
      output_path: database, success: true, key_authenticated: true, output_size: 22,
      diagnostics: { path: database, integrity_check_ok: true },
      output_header_debug: { path: database, header: 'preserve-debug-evidence' },
    } },
  };
  const original = Buffer.from(JSON.stringify(manifest, null, 2));
  fs.writeFileSync(path.join(source, manifestRelative), original);
  fs.writeFileSync(path.join(source, 'databases', account, '_snapshot_current.json'), JSON.stringify({
    version: 1, account, generation_account: account,
    generation_path: `verified_snapshots/${generationName}`, revision: 1,
    guarantee: 'stable_observation', published_at: '2026-11-14T00:00:01Z',
  }));
  return { root, source, target, manifest, original };
}

function assertRelocated(f) {
  const actual = JSON.parse(fs.readFileSync(path.join(f.target, manifestRelative), 'utf8'));
  const expected = structuredClone(f.manifest);
  expected.generation_path = path.join(f.target, 'verified_snapshots', generationName);
  expected.account_path = path.join(expected.generation_path, 'databases', account);
  const database = path.join(expected.account_path, 'contact.db');
  expected.db_diagnostics['contact.db'].output_path = database;
  expected.db_diagnostics['contact.db'].diagnostics.path = database;
  expected.db_diagnostics['contact.db'].output_header_debug.path = database;
  assert.deepEqual(actual, expected);
  assert.equal(fs.readFileSync(database, 'utf8'), 'database fixture bytes');
}

test('migration rebases snapshot output paths but preserves source provenance and original backup', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assertRelocated(f);
  assert.deepEqual(fs.readFileSync(path.join(result.backupDir, manifestRelative)), f.original);
  assert.equal(fs.existsSync(f.source), false);
});

function putRetentionLedger(f) {
  const retiredName = 'generation-' + 'b'.repeat(32);
  const live = path.join('verified_snapshots', generationName);
  const retired = path.join('.snapshot-retention', retiredName);
  fs.mkdirSync(path.join(f.source, retired), { recursive: true });
  fs.writeFileSync(path.join(f.source, retired, 'segment'), 'still on disk');
  const receipt = (directory, sequence, retiring) => {
    const info = fs.lstatSync(path.join(f.source, directory), { bigint: true });
    return { account, sequence, retiring, device: JSON.rawJSON(String(info.dev)), inode: JSON.rawJSON(String(info.ino)) };
  };
  const relative = path.join('.snapshot-retention', 'ledger.json');
  const ledger = { version: 1, sequence: 8, published: {
    [generationName]: receipt(live, 7, false), [retiredName]: receipt(retired, 2, true),
  } };
  fs.writeFileSync(path.join(f.source, relative), JSON.stringify(ledger));
  return { relative, ledger, live, retired, retiredName };
}

test('migration rebinds live and pending retirement receipts and rollback restores the originals', async t => {
  const f = fixture(t);
  const retention = putRetentionLedger(f);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const text = fs.readFileSync(path.join(f.target, retention.relative), 'utf8');
  const copied = JSON.parse(text, (_key, value, context) => typeof value === 'number' ? BigInt(context.source) : value);
  for (const [name, relative] of [[generationName, retention.live], [retention.retiredName, retention.retired]]) {
    const identity = fs.lstatSync(path.join(f.target, relative), { bigint: true });
    assert.equal(copied.published[name].device, identity.dev);
    assert.equal(copied.published[name].inode, identity.ino);
  }
  assert.equal(copied.sequence, 8n);
  assert.equal(copied.published[retention.retiredName].retiring, true);
  assert.equal(fs.readFileSync(path.join(f.target, retention.retired, 'segment'), 'utf8'), 'still on disk');
  assert.equal(fs.readFileSync(path.join(result.backupDir, retention.relative), 'utf8'), JSON.stringify(retention.ledger));
  await rollbackOutputDirectoryChange({
    previousDir: f.source, currentDir: f.target, backupDir: result.backupDir, sourceWasEmpty: false,
  });
  assert.equal(fs.readFileSync(path.join(f.source, retention.relative), 'utf8'), JSON.stringify(retention.ledger));
});

test('migration refuses a replaced retention source directory', async t => {
  const f = fixture(t);
  const { relative, ledger, retired, retiredName } = putRetentionLedger(f);
  ledger.published[retiredName].inode = JSON.rawJSON(
    String(BigInt(ledger.published[retiredName].inode.rawJSON) + 1n));
  fs.writeFileSync(path.join(f.source, relative), JSON.stringify(ledger));
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /原目录标识不符/);
  assert.equal(fs.readFileSync(path.join(f.source, retired, 'segment'), 'utf8'), 'still on disk');
  assert.equal(fs.existsSync(f.target), false);
});

test('migration preserves integer and decimal provenance tokens without JavaScript number rounding', async t => {
  const f = fixture(t);
  const sourcePath = path.join(f.source, manifestRelative);
  const numericEvidence = '"mtime_ns": 1793786155448223500, "inode": 9007199254740993, "read_ms": 0.12345678901234567890';
  const original = fs.readFileSync(sourcePath, 'utf8').replace('"size": 22,', `${numericEvidence}, "size": 22,`);
  fs.writeFileSync(sourcePath, original);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const relocated = fs.readFileSync(path.join(f.target, manifestRelative), 'utf8');
  assert.match(relocated, /"mtime_ns": 1793786155448223500/);
  assert.match(relocated, /"inode": 9007199254740993/);
  assert.match(relocated, /"read_ms": 0\.12345678901234567890/);
  assert.equal(fs.readFileSync(path.join(result.backupDir, manifestRelative), 'utf8'), original);
});

test('rollback verifies relocated manifests and restores original metadata', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assertRelocated(f);
  await rollbackOutputDirectoryChange({
    previousDir: f.source, currentDir: f.target, backupDir: result.backupDir, sourceWasEmpty: false,
  });
  assert.deepEqual(fs.readFileSync(path.join(f.source, manifestRelative)), f.original);
  assert.equal(fs.existsSync(f.target), false);
});

test('restart resumes a promoted target after source was renamed to its backup', async t => {
  const f = fixture(t);
  await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assertRelocated(f);
  const resumed = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assertRelocated(f);
  assert.deepEqual(fs.readFileSync(path.join(resumed.backupDir, manifestRelative)), f.original);
});

test('restart resumes a verified staging directory with paths rooted at the final destination', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  fs.renameSync(f.target, `${f.target}.migrating-interrupted`);
  fs.renameSync(result.backupDir, f.source);
  const resumed = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assertRelocated(f);
  assert.deepEqual(fs.readFileSync(path.join(resumed.backupDir, manifestRelative)), f.original);
});

test('malformed snapshot metadata fails before moving or deleting source files', async t => {
  const f = fixture(t);
  fs.writeFileSync(path.join(f.source, manifestRelative), '{invalid-json');
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /snapshot|快照/i);
  assert.equal(fs.readFileSync(path.join(f.source, manifestRelative), 'utf8'), '{invalid-json');
  assert.equal(fs.existsSync(f.target), false);
});

test('a database output path outside its generation is rejected rather than repaired', async t => {
  const f = fixture(t);
  f.manifest.db_diagnostics['contact.db'].output_path = path.join(f.root, 'other-account', 'contact.db');
  const invalid = JSON.stringify(f.manifest);
  fs.writeFileSync(path.join(f.source, manifestRelative), invalid);
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /snapshot|快照/i);
  assert.equal(fs.readFileSync(path.join(f.source, manifestRelative), 'utf8'), invalid);
  assert.equal(fs.existsSync(f.target), false);
});

test('rollback refuses altered database bytes and keeps target and backup', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const database = path.join(f.target, 'verified_snapshots', generationName, 'databases', account, 'contact.db');
  fs.writeFileSync(database, 'Database fixture bytes');
  await assert.rejects(rollbackOutputDirectoryChange({
    previousDir: f.source, currentDir: f.target, backupDir: result.backupDir, sourceWasEmpty: false,
  }), /内容不一致/);
  assert.equal(fs.existsSync(f.target), true);
  assert.equal(fs.existsSync(result.backupDir), true);
});

test('rollback refuses changed snapshot verification evidence', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const manifestPath = path.join(f.target, manifestRelative);
  const altered = fs.readFileSync(manifestPath, 'utf8').replace('2026-11-14T00:00:01Z', '2026-11-14T00:00:02Z');
  fs.writeFileSync(manifestPath, altered);
  await assert.rejects(rollbackOutputDirectoryChange({
    previousDir: f.source, currentDir: f.target, backupDir: result.backupDir, sourceWasEmpty: false,
  }), /内容不一致/);
  assert.equal(fs.readFileSync(manifestPath, 'utf8'), altered);
  assert.equal(fs.existsSync(result.backupDir), true);
});

test('migration without verified snapshots still copies all bytes and supports rollback', async t => {
  const f = fixture(t);
  fs.rmSync(path.join(f.source, 'verified_snapshots'), { recursive: true });
  fs.rmSync(path.join(f.source, 'databases'), { recursive: true });
  const settings = Buffer.from('{"preferred":"unchanged"}');
  fs.writeFileSync(path.join(f.source, 'runtime_settings.json'), settings);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assert.deepEqual(fs.readFileSync(path.join(f.target, 'runtime_settings.json')), settings);
  await rollbackOutputDirectoryChange({
    previousDir: f.source, currentDir: f.target, backupDir: result.backupDir, sourceWasEmpty: false,
  });
  assert.deepEqual(fs.readFileSync(path.join(f.source, 'runtime_settings.json')), settings);
});

function sealedAliases(f) {
  const leaf = path.join('databases', account, 'contact.db');
  const files = [path.join('verified_snapshots', generationName, leaf),
    path.join('.snapshot-retention', 'generation-' + 'b'.repeat(32), leaf),
    path.join('verified_snapshots', '.snapshot-interrupted', leaf)];
  const first = path.join(f.source, files[0]);
  for (const relative of files.slice(1)) {
    const alias = path.join(f.source, relative);
    fs.mkdirSync(path.dirname(alias), { recursive: true });
    fs.linkSync(first, alias);
  }
  fs.chmodSync(first, 0o444);
  return files;
}

const identity = (name) => fs.lstatSync(name, { bigint: true });

for (const finish of ['commit', 'rollback']) {
  test(`sealed aliases migrate as writable private files and support ${finish}`, async t => {
    const f = fixture(t), files = sealedAliases(f);
    const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
    const original = identity(path.join(result.backupDir, files[0]));
    assert.equal(original.nlink, 3n);
    assert.equal(original.mode & 0o200n, 0n);
    for (const name of files) {
      const file = identity(path.join(f.target, name));
      assert.equal(file.nlink, 1n);
      assert.notEqual(file.mode & 0o200n, 0n);
      assert.notEqual(file.ino, original.ino);
    }
    if (finish === 'commit') {
      assert.equal(cleanupOutputDirectoryBackup(result.backupDir), true);
      assert.equal(fs.existsSync(result.backupDir), false);
      fs.writeFileSync(path.join(f.target, files[0]), 'only one private copy');
      assert.equal(fs.readFileSync(path.join(f.target, files[1]), 'utf8'), 'database fixture bytes');
    } else {
      await rollbackOutputDirectoryChange({ previousDir: f.source, currentDir: f.target,
        backupDir: result.backupDir, sourceWasEmpty: false });
      assert.equal(fs.existsSync(f.target), false);
      assert.equal(identity(path.join(f.source, files[0])).ino, original.ino);
      assert.equal(identity(path.join(f.source, files[2])).mode & 0o200n, 0n);
      assert.equal(identity(path.join(f.source, files[1])).nlink, 3n);
    }
  });
}

test('backup cleanup refuses an outside alias before removing anything', async t => {
  const f = fixture(t), files = sealedAliases(f);
  const outside = path.join(f.root, 'renamed-outside-file');
  fs.linkSync(path.join(f.source, files[0]), outside);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  assert.throws(() => cleanupOutputDirectoryBackup(result.backupDir), /外部硬链接/);
  assert.equal(identity(outside).nlink, 4n);
  assert.equal(identity(outside).mode & 0o200n, 0n);
  assert.deepEqual(fs.readFileSync(path.join(result.backupDir, manifestRelative)), f.original);
});

test('stale transaction cleanup refuses an arbitrary file hard-linked to the source', async t => {
  const f = fixture(t), files = sealedAliases(f);
  const stale = f.target + '.migrating-interrupted';
  fs.mkdirSync(stale);
  fs.linkSync(path.join(f.source, files[1]), path.join(stale, 'unexpected-name'));
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /外部硬链接/);
  assert.equal(identity(path.join(stale, 'unexpected-name')).mode & 0o200n, 0n);
  assert.equal(identity(path.join(f.source, files[0])).nlink, 4n);
  assert.equal(fs.existsSync(f.target), false);
});

test('recovery and rollback never adopt an already-promoted target with shared databases', async t => {
  const f = fixture(t);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const relative = path.join('verified_snapshots', generationName, 'databases', account, 'contact.db');
  const copied = path.join(f.target, relative);
  fs.unlinkSync(copied);
  fs.linkSync(path.join(result.backupDir, relative), copied);
  await assert.rejects(rollbackOutputDirectoryChange({ previousDir: f.source, currentDir: f.target,
    backupDir: result.backupDir, sourceWasEmpty: false }), /独立副本/);
  fs.renameSync(result.backupDir, f.source);
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /独立副本/);
  assert.equal(identity(copied).nlink, 2n);
  assert.equal(fs.existsSync(f.source), true);
});

test('failed backup removal surfaces a retained directory instead of claiming success', t => {
  const f = fixture(t);
  const backup = path.join(f.root, 'unremoved-backup');
  fs.mkdirSync(backup);
  const remove = fs.rmSync;
  try {
    fs.rmSync = () => {};
    assert.throws(() => cleanupOutputDirectoryBackup(backup), /无法删除目录/);
    assert.equal(fs.existsSync(backup), true);
  } finally {
    fs.rmSync = remove;
  }
});

test('a previously complete staging tree with shared DBs is preserved, not recycled', async t => {
  const f = fixture(t), files = sealedAliases(f);
  const result = await migrateOutputDirectory({ currentDir: f.source, nextDir: f.target });
  const staging = f.target + '.migrating-interrupted';
  fs.renameSync(f.target, staging);
  fs.renameSync(result.backupDir, f.source);
  fs.unlinkSync(path.join(staging, files[1]));
  fs.linkSync(path.join(staging, files[0]), path.join(staging, files[1]));
  await assert.rejects(migrateOutputDirectory({ currentDir: f.source, nextDir: f.target }), /独立副本/);
  assert.equal(identity(path.join(staging, files[0])).nlink, 2n);
  assert.equal(identity(path.join(f.source, files[0])).mode & 0o200n, 0n);
});
