'use strict';

const assert = require('node:assert/strict');
const { spawn, spawnSync } = require('node:child_process');
const { randomBytes } = require('node:crypto');
const { once } = require('node:events');
const fs = require('node:fs/promises');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const { REQUEST_HEADER, sealControlRequest, readControlReceipt } = require('../desktop/src/app-lock-transport.cjs');

const host = '127.0.0.1';
const accountsPath = '/api/chat/accounts';
const controlPath = '/api/app-lock';

async function ephemeralPort() {
  const server = net.createServer().listen(0, host);
  await once(server, 'listening');
  const port = server.address().port;
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  return port;
}

function request(port, method, pathname, headers) {
  return new Promise((resolve, reject) => {
    // Direct loopback connection; never use the caller's proxy settings.
    const req = http.request({ hostname: host, port, method, path: pathname, headers, agent: false,
      signal: AbortSignal.timeout(15000) }, async response => {
      try {
        const chunks = [];
        let length = 0;
        for await (const chunk of response) {
          length += chunk.length;
          if (length > 32768) throw new Error('Oversized backend response');
          chunks.push(chunk);
        }
        resolve(new Response(Buffer.concat(chunks), { status: response.statusCode, headers: response.headers }));
      } catch (error) { reject(error); }
    });
    req.on('error', reject);
    req.end();
  });
}

async function waitForHealth(port, child) {
  const deadline = performance.now() + 180000;
  for (;;) {
    assert(child.exitCode === null && child.signalCode === null, 'Backend exited before becoming healthy');
    try {
      const response = await request(port, 'GET', '/api/health');
      const body = await response.json();
      assert(response.status === 200 && body.status === 'healthy' && body.service === 'xwechat', 'Expected xwechat health');
      return response.status;
    } catch (error) {
      if (error.code !== 'ECONNREFUSED') throw error;
      assert(performance.now() < deadline, 'Frozen backend startup timed out');
      await delay(200);
    }
  }
}

async function run(executableArg, scratchArg) {
  assert(process.platform === 'win32' && path.isAbsolute(executableArg || '') && path.isAbsolute(scratchArg || ''),
    'Usage: node tools/verify_frozen_backend_lifecycle.cjs <absolute wechat-backend.exe> <absolute scratch parent>');
  const executable = await fs.realpath(executableArg);
  assert(path.basename(executable).toLowerCase() === 'wechat-backend.exe' && (await fs.stat(executable)).isFile(),
    'Expected an existing wechat-backend.exe');
  const cwd = await fs.mkdtemp(path.join(await fs.realpath(scratchArg), 'frozen-backend-lifecycle-'));
  const output = path.join(cwd, 'output');
  const temp = path.join(cwd, 'temp');
  await Promise.all([fs.mkdir(output), fs.mkdir(temp)]);

  const token = randomBytes(24).toString('hex');
  const key = randomBytes(32).toString('base64');
  const keyId = `fixture-${randomBytes(8).toString('hex')}`;
  const secret = randomBytes(32).toString('hex');
  const settings = path.join(output, 'runtime_settings.json');
  await fs.writeFile(settings, JSON.stringify({ mcp_token: token }), { flag: 'wx' });
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !/^(WECHAT_TOOL_|PYTHON|PYINSTALLER_|_PYI_|TEMP$|TMP$|TMPDIR$)/i.test(name)));
  Object.assign(env, {
    TEMP: temp, TMP: temp,
    WECHAT_TOOL_DATA_DIR: cwd,
    WECHAT_TOOL_OUTPUT_DIR: output,
    WECHAT_TOOL_ENV_FILE: path.join(cwd, 'fixture.env'),
    WECHAT_TOOL_ENABLE_CONSOLE_LOG: '0',
    WECHAT_TOOL_DESKTOP_PARENT_PID: String(process.pid),
    WECHAT_TOOL_HOST: host,
  });

  const seal = spawnSync(executable, ['--app-lock-maintenance'], {
    cwd, env, windowsHide: true, encoding: 'utf8', timeout: 60000, maxBuffer: 65536,
    input: JSON.stringify({ mode: 'seal', new_key_id: keyId, new_key_b64: key }),
  });
  assert(!seal.error && seal.status === 0 && !seal.stderr.trim() &&
    seal.stdout.trim() === JSON.stringify({ ok: true, mode: 'seal', key_id: keyId }), 'Frozen seal failed');
  const sealed = await fs.readFile(settings, 'utf8');
  assert(!sealed.includes(token) && JSON.parse(sealed).mcp_token?.kid === keyId, 'Fixture token was not sealed');

  const port = await ephemeralPort();
  const child = spawn(executable, [], { cwd, windowsHide: true, stdio: 'ignore', env: {
    ...env, WECHAT_TOOL_PORT: String(port), WECHAT_TOOL_APP_LOCK_CONTROL: secret,
  } });
  const exited = once(child, 'close').then(([code, signal]) => ({ code, signal }), () => ({ spawnFailed: true }));
  let counter = 0;
  async function control(method, route, expectedStatus, body) {
    const pathname = controlPath + route;
    const packet = sealControlRequest(secret, ++counter, method, pathname, body);
    const response = await request(port, method, pathname, { [REQUEST_HEADER]: packet });
    const receipt = await readControlReceipt(secret, packet, response);
    assert(response.status === expectedStatus, `Unexpected control status for ${route}: ${response.status}`);
    return receipt;
  }
  async function protectedRefusal(code) {
    const response = await request(port, 'GET', accountsPath);
    const body = await response.json();
    assert(response.status === 423 && body.code === code && response.headers.get('cache-control') === 'no-store',
      `Expected protected request to be denied with ${code}`);
    return { status: response.status, code };
  }

  try {
    const health = await waitForHealth(port, child);
    // Authenticate the instance before sending any account request on the chosen port.
    const cold = await control('GET', '/status', 200);
    assert(cold.enabled === true && cold.locked === true && cold.corrupt === false && cold.key_id === keyId, 'Expected the isolated sealed vault');
    const beforeUnlock = await protectedRefusal('APP_LOCK_STARTUP_PENDING');
    const wrong = await control('POST', '/session/unlock', 403, { key_b64: randomBytes(32).toString('base64'), key_id: keyId });
    assert(wrong.code === 'APP_LOCK_INVALID_KEY', 'Incorrect key was not rejected as expected');
    await protectedRefusal('APP_LOCK_STARTUP_PENDING');
    const unlocked = await control('POST', '/session/unlock', 200, { key_b64: key, key_id: keyId });
    assert(unlocked.ok === true && unlocked.status?.locked === false && unlocked.status.key_id === keyId, 'Missing unlock confirmation');
    const accounts = await request(port, 'GET', accountsPath);
    const body = await accounts.json();
    assert(accounts.status === 200 && Array.isArray(body.accounts) && body.accounts.length === 0 &&
      accounts.headers.get('cache-control') === 'no-store', 'Unlocked endpoint did not use the empty isolated profile');
    const locked = await control('POST', '/session/lock', 200, {});
    assert(locked.ok === true && locked.status?.locked === true && locked.status.key_id === keyId, 'Missing re-lock confirmation');
    const afterRelock = await protectedRefusal('APP_LOCK_LOCKED');
    const shutdown = await control('POST', '/session/shutdown', 200, {});
    assert(shutdown.ok === true && shutdown.accepted === true, 'Missing shutdown confirmation');
    const exit = await Promise.race([exited, delay(60000, { timedOut: true }, { ref: false })]);
    assert(exit.code === 0 && exit.signal === null, 'Backend did not close cleanly after shutdown');

    const report = path.join(cwd, 'frozen-backend-lifecycle.json');
    await fs.writeFile(report, JSON.stringify({ health, beforeUnlock, wrongKeyStatus: 403, afterUnlock: accounts.status,
      isolatedAccounts: body.accounts.length, afterRelock, shutdownAccepted: true, cleanExit: true }, null, 2) + '\n', { flag: 'wx' });
    return report;
  } finally {
    if (child.exitCode === null && child.signalCode === null) {
      child.kill();
      await Promise.race([exited, delay(10000, undefined, { ref: false })]);
    }
  }
}

if (require.main === module) {
  run(process.argv[2], process.argv[3]).then(report => console.log(report)).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
