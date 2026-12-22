'use strict';

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { createHash, randomBytes } = require('node:crypto');
const { once } = require('node:events');
const { createReadStream } = require('node:fs');
const fs = require('node:fs/promises');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { REQUEST_HEADER, sealControlRequest, readControlReceipt } = require('../desktop/src/app-lock-transport.cjs');

const host = '127.0.0.1';
const account = 'wxid_c1bench';
const accountsPath = '/api/chat/accounts';

async function canonical(input) {
  assert(path.isAbsolute(input || ''), 'Expected an absolute fixture path');
  const actual = await fs.realpath(input);
  assert.equal(path.relative(input, actual), '', `Fixture path is redirected: ${input}`);
  return actual;
}

async function validateInputs(executableArg, rootArg) {
  const tmp = await canonical(path.resolve(__dirname, '..', 'tmp'));
  const executable = await canonical(executableArg);
  const relative = path.relative(tmp, executable);
  assert(relative && !path.isAbsolute(relative) && relative.split(path.sep)[0] !== '..' &&
    path.basename(executable).toLowerCase() === 'wechat-backend.exe' && (await fs.stat(executable)).isFile(),
  'Expected a locally built wechat-backend.exe under the repository tmp directory');
  const root = await canonical(rootArg);
  assert(path.relative(tmp, path.dirname(root)) === '' && /^xwechat-b4-restart-[a-z0-9_]+$/.test(path.basename(root)),
    'Expected a disposable B4 fixture root under the repository tmp directory');
  const databases = await canonical(path.join(root, 'output', 'databases'));
  assert.deepEqual(await fs.readdir(databases), [account], 'Expected only the seeded synthetic account');
  const marker = JSON.parse(await fs.readFile(await canonical(path.join(databases, account, 'account.json')), 'utf8'));
  assert.deepEqual(marker, { username: account, nickname: 'Synthetic C1 account' });
  return { executable, root };
}

async function ephemeralPort() {
  const server = net.createServer().listen(0, host);
  await once(server, 'listening');
  const port = server.address().port;
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  return port;
}

function request(port, method, pathname, headers) {
  return new Promise((resolve, reject) => {
    const outbound = http.request({ hostname: host, port, method, path: pathname, headers, agent: false,
      signal: AbortSignal.timeout(15000) }, async incoming => {
      try {
        const chunks = [];
        let length = 0;
        for await (const chunk of incoming) {
          length += chunk.length;
          assert(length <= 32768, `Oversized fixture response: ${pathname}`);
          chunks.push(chunk);
        }
        resolve(new Response(Buffer.concat(chunks), { status: incoming.statusCode, headers: incoming.headers }));
      } catch (error) { reject(error); }
    });
    outbound.on('error', reject);
    outbound.end();
  });
}

async function run([executableArg, rootArg, ...extra]) {
  assert(process.platform === 'win32' && executableArg && rootArg &&
    (!extra.length || (extra.length === 1 && extra[0] === '--payload-ui')),
  'Usage: node tools/run_isolated_frozen_fixture.cjs <absolute local wechat-backend.exe> <absolute seeded fixture root> [--payload-ui]');
  const { executable, root } = await validateInputs(executableArg, rootArg);
  let ui;
  if (extra.length) {
    const backend = path.dirname(executable);
    const resources = path.dirname(backend);
    const payload = path.dirname(resources);
    assert.deepEqual([path.basename(payload), path.basename(resources), path.basename(backend)], ['payload', 'resources', 'backend'],
      'Use --payload-ui only with backend and UI extracted from the same Windows artifact');
    ui = await canonical(path.join(resources, 'ui'));
    assert((await fs.stat(await canonical(path.join(ui, 'index.html')))).isFile(), 'Missing extracted UI index');
  }
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(executable)) hash.update(chunk);
  const data = path.join(root, 'data');
  const temp = path.join(root, 'temp');
  const home = path.join(root, 'home');
  const envFile = path.join(root, 'backend.env');
  await fs.mkdir(data, { recursive: true });
  await canonical(data);
  await fs.mkdir(temp);
  await fs.mkdir(path.join(home, 'AppData', 'Local'), { recursive: true });
  await fs.mkdir(path.join(home, 'AppData', 'Roaming'));
  await fs.writeFile(envFile, '', { flag: 'wx' });
  // Do not inherit the operator's model credentials, desktop controls, proxy or Python configuration.
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    /^(SystemRoot|windir|SystemDrive|ComSpec|Path|PATHEXT|OS|PROCESSOR_ARCHITECTURE|NUMBER_OF_PROCESSORS)$/i.test(name)));
  const port = await ephemeralPort();
  const secret = randomBytes(32).toString('hex');
  Object.assign(env, { TEMP: temp, TMP: temp, TMPDIR: temp, HOME: home, USERPROFILE: home,
    LOCALAPPDATA: path.join(home, 'AppData', 'Local'), APPDATA: path.join(home, 'AppData', 'Roaming'),
    WECHAT_TOOL_DATA_DIR: data, WECHAT_TOOL_OUTPUT_DIR: path.join(root, 'output'), WECHAT_TOOL_ENV_FILE: envFile,
    WECHAT_TOOL_HOST: host, WECHAT_TOOL_PORT: String(port), WECHAT_TOOL_ENABLE_CONSOLE_LOG: '0',
    WECHAT_TOOL_DESKTOP_PARENT_PID: String(process.pid), WECHAT_TOOL_APP_LOCK_CONTROL: secret });
  if (ui) env.WECHAT_TOOL_UI_DIR = ui;
  const child = spawn(executable, [], { cwd: root, windowsHide: true, stdio: ['ignore', 'inherit', 'inherit'], env });
  const exited = once(child, 'close').then(([code, signal]) => ({ code, signal }), error => ({ error: error.message }));
  let exit;
  void exited.then(result => { exit = result; });
  let counter = 0;
  async function control(method, route, body) {
    const pathname = '/api/app-lock' + route;
    const packet = sealControlRequest(secret, ++counter, method, pathname, body);
    const response = await request(port, method, pathname, { [REQUEST_HEADER]: packet });
    const receipt = await readControlReceipt(secret, packet, response);
    assert.equal(response.status, 200, `Unexpected signed control response for ${route}`);
    return receipt;
  }

  try {
    const deadline = Date.now() + 180000;
    for (;;) {
      assert(!exit, `Frozen backend exited before startup: ${JSON.stringify(exit)}`);
      try {
        const health = await request(port, 'GET', '/api/health');
        const body = await health.json();
        assert(health.status === 200 && body.service === 'xwechat' && body.status === 'healthy', 'Unrecognized loopback service');
        break;
      } catch (error) {
        if (error.code !== 'ECONNREFUSED') throw error;
        assert(Date.now() < deadline, 'Timed out waiting for the frozen backend health endpoint');
        await delay(200);
      }
    }
    const cold = await control('GET', '/status');
    assert(cold.enabled === false && cold.locked === false && cold.corrupt === false && cold.key_id === '',
      'Signed receipt did not identify the unsealed fixture profile');
    const pending = await request(port, 'GET', accountsPath);
    assert(pending.status === 423 && (await pending.json()).code === 'APP_LOCK_STARTUP_PENDING',
      'Protected route was not closed before signed startup approval');
    const approved = await control('POST', '/startup/approve', {});
    assert.equal(approved.ok, true);
    assert.deepEqual(approved.status, cold);
    const accounts = await request(port, 'GET', accountsPath);
    assert.equal(accounts.status, 200);
    assert.deepEqual((await accounts.json()).accounts, [account]);

    const seed = { pid: child.pid, port };
    const ready = path.join(root, 'native-receipts.json');
    await fs.writeFile(ready + '.tmp', JSON.stringify(seed), { flag: 'wx' });
    await fs.rename(ready + '.tmp', ready);

    const eof = (async () => {
      for await (const _chunk of process.stdin) throw new Error('Frozen fixture shutdown accepts EOF only');
      return true;
    })();
    assert(await Promise.race([eof, exited.then(() => false)]), 'Frozen backend exited before shutdown was requested');
    const shutdown = await control('POST', '/session/shutdown', {});
    assert(shutdown.ok === true && shutdown.accepted === true, 'Signed orderly shutdown was not accepted');
    const result = await Promise.race([exited, delay(60000, { timedOut: true }, { ref: false })]);
    assert.deepEqual(result, { code: 0, signal: null }, 'Frozen child did not exit cleanly');
    const report = { ...seed, executable, sha256: hash.digest('hex'), account, healthStatus: 200,
      signedStatus: true, preApprovalStatus: pending.status, startupApproved: true, signedShutdownAccepted: true, exitCode: result.code };
    if (ui) report.ui = ui;
    await fs.writeFile(path.join(root, 'frozen-lifecycle.json'), JSON.stringify(report) + '\n', { flag: 'wx' });
  } finally {
    process.stdin.destroy();
    if (!exit) {
      child.kill();
      await Promise.race([exited, delay(10000, undefined, { ref: false })]);
    }
  }
}

run(process.argv.slice(2)).catch(error => { console.error(error); process.exitCode = 1; });
