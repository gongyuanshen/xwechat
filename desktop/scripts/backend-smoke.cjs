"use strict";

const { spawnSync } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

function runPackagedBackendSmoke(executable, workDir, spawn = spawnSync) {
  const cwd = fs.mkdtempSync(path.join(fs.realpathSync(workDir), "backend-smoke-"));
  const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
    !/^(WECHAT_TOOL_|PYTHON|PYINSTALLER_|_PYI_)/i.test(name)));

  function profile(name) {
    const data = path.join(cwd, name);
    const output = path.join(data, "output");
    fs.mkdirSync(output, { recursive: true });
    return { data, output, env: {
      ...env,
      WECHAT_TOOL_DATA_DIR: data,
      WECHAT_TOOL_OUTPUT_DIR: output,
      WECHAT_TOOL_ENV_FILE: path.join(data, "fixture.env"),
      WECHAT_TOOL_ENABLE_CONSOLE_LOG: "0",
    } };
  }

  function invoke(flag, environment, label, expectedStatus, expected, input) {
    const result = spawn(path.resolve(executable), [flag], {
      cwd, env: environment, input, encoding: "utf8", windowsHide: true,
      timeout: 30000, maxBuffer: 64 * 1024,
    });
    if (result.error || result.status !== expectedStatus ||
        (input !== undefined && result.stderr.trim())) {
      // Worker streams are untrusted and might accidentally contain a fixture key.
      throw new Error(`Packaged backend ${label} failed (${result.error?.code || result.signal || `exit ${result.status}`})`);
    }
    let receipt;
    try {
      receipt = JSON.parse(result.stdout);
    } catch {
      throw new Error(`Packaged backend ${label} did not return a JSON receipt`);
    }
    if (!receipt || typeof receipt !== "object" || Array.isArray(receipt) ||
        Object.keys(receipt).length !== Object.keys(expected).length ||
        Object.entries(expected).some(([key, value]) => !Object.hasOwn(receipt, key) || receipt[key] !== value)) {
      throw new Error(`Packaged backend ${label} returned an unexpected receipt`);
    }
    return receipt;
  }

  const runtime = invoke("--smoke-backend", profile("runtime").env, "runtime smoke", 0,
    { ok: true, frozen: true, platform: process.platform, title: "xwechat", snapshot_probe_completed: true });

  const maintenance = profile("maintenance");
  maintenance.env.WECHAT_TOOL_DESKTOP_PARENT_PID = String(process.pid);
  const token = `backend-smoke-${randomBytes(16).toString("hex")}`;
  const settings = path.join(maintenance.output, "runtime_settings.json");
  const original = JSON.stringify({ mcp_token: token });
  fs.writeFileSync(settings, original, { flag: "wx" });
  const worker = (label, request, expectedStatus, expected) => invoke("--app-lock-maintenance", maintenance.env,
    label, expectedStatus, expected, JSON.stringify(request));
  worker("maintenance command validation", {}, 2, { ok: false, code: "APP_LOCK_MAINTENANCE_BAD_COMMAND" });
  const entries = fs.readdirSync(maintenance.output);
  if (fs.readdirSync(maintenance.data).join("\0") !== "output" ||
      entries.length !== 1 || entries[0] !== "runtime_settings.json" || fs.readFileSync(settings, "utf8") !== original) {
    throw new Error("Packaged backend malformed maintenance command modified the isolated profile");
  }

  const first = randomBytes(32).toString("base64"), second = randomBytes(32).toString("base64");
  const firstId = "smoke-first", secondId = "smoke-second";
  const operations = [
    [{ mode: "seal", new_key_b64: first, new_key_id: firstId }, firstId],
    [{ mode: "rekey", current_key_b64: first, current_key_id: firstId, new_key_b64: second, new_key_id: secondId }, secondId],
    [{ mode: "unseal", current_key_b64: second, current_key_id: secondId }, ""],
  ];
  for (const [request, keyId] of operations) {
    worker(`maintenance ${request.mode}`, request, 0, { ok: true, mode: request.mode, key_id: keyId });
    const contents = fs.readFileSync(settings, "utf8");
    const stored = JSON.parse(contents).mcp_token;
    const persisted = fs.readdirSync(maintenance.output);
    if ((keyId ? contents.includes(token) || stored?.__xwechat_sealed__ !== 1 || stored.kid !== keyId : stored !== token) ||
        persisted.includes(".app_lock_vault_state.json") !== Boolean(keyId) ||
        persisted.includes(".app_lock_migration.journal.json") || persisted.includes(".app_lock_backups")) {
      throw new Error(`Packaged backend maintenance ${request.mode} did not leave the expected isolated profile state`);
    }
  }

  const report = path.join(cwd, "backend-smoke.json");
  fs.writeFileSync(report, JSON.stringify({ runtime, maintenance: ["bad_command", "seal", "rekey", "unseal"] }, null, 2) + "\n",
    { flag: "wx" });
  return report;
}

module.exports = { runPackagedBackendSmoke };
