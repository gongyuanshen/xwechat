const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { runPackagedBackendSmoke } = require("../scripts/backend-smoke.cjs");

function scratch(t) {
  const root = fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()), "xwechat-backend-smoke-test-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return root;
}

function childReceipt(status, body) {
  return { status, stdout: JSON.stringify(body) + "\n", stderr: "" };
}

const runtimeReceipt = { ok: true, frozen: true, platform: process.platform, title: "xwechat", snapshot_probe_completed: true };

test("rejects a non-frozen or unverified runtime receipt without starting maintenance", t => {
  const work = scratch(t);
  const sensitive = "unexpected-private-child-output";
  for (const reply of [
    childReceipt(0, { ...runtimeReceipt, frozen: false }),
    childReceipt(0, { ...runtimeReceipt, snapshot_probe_completed: undefined }),
    childReceipt(0, { ...runtimeReceipt, detail: sensitive }),
    { status: 1, stdout: "", stderr: sensitive },
  ]) {
    let calls = 0;
    assert.throws(() => runPackagedBackendSmoke("fixture.exe", work, (_path, args) => {
      assert.deepEqual(args, ["--smoke-backend"]);
      calls++;
      return reply;
    }), error => /Packaged backend runtime smoke/.test(error.message) && !error.message.includes(sensitive));
    assert.equal(calls, 1);
  }
});

test("starts isolated child profiles, preserves the malformed-command guard, and checks a full maintenance cycle", t => {
  const work = scratch(t);
  const inherited = {
    WECHAT_TOOL_DATA_DIR: path.join(work, "do-not-write"),
    WECHAT_TOOL_APP_LOCK_CONTROL: "not-for-smoke",
    PYTHONHOME: "not-for-smoke",
  };
  for (const [name, value] of Object.entries(inherited)) {
    const previous = process.env[name];
    t.after(() => { if (previous === undefined) delete process.env[name]; else process.env[name] = previous; });
    process.env[name] = value;
  }
  const targets = new Set();
  const modes = [];
  const commandKeys = [];
  let token, previousKey, previousId;
  const report = runPackagedBackendSmoke(path.join(work, "fixture.exe"), work, (exe, [flag], options) => {
    assert.equal(exe, path.join(work, "fixture.exe"));
    assert.ok(options.windowsHide && options.timeout > 0);
    assert.equal(options.env.PYTHONHOME, undefined);
    assert.equal(options.env.WECHAT_TOOL_APP_LOCK_CONTROL, undefined);
    assert.equal(path.dirname(options.cwd), work);
    const data = options.env.WECHAT_TOOL_DATA_DIR;
    const output = options.env.WECHAT_TOOL_OUTPUT_DIR;
    assert.equal(path.dirname(data), options.cwd);
    assert.equal(output, path.join(data, "output"));
    assert.equal(path.dirname(options.env.WECHAT_TOOL_ENV_FILE), data);
    targets.add(data);
    if (flag === "--smoke-backend") {
      assert.equal(options.input, undefined);
      return childReceipt(0, runtimeReceipt);
    }

    assert.equal(flag, "--app-lock-maintenance");
    assert.equal(options.env.WECHAT_TOOL_DESKTOP_PARENT_PID, String(process.pid));
    const request = JSON.parse(options.input);
    const settings = path.join(output, "runtime_settings.json");
    const state = path.join(output, ".app_lock_vault_state.json");
    if (!request.mode) {
      assert.deepEqual(request, {});
      token = JSON.parse(fs.readFileSync(settings, "utf8")).mcp_token;
      modes.push("bad_command");
      return childReceipt(2, { ok: false, code: "APP_LOCK_MAINTENANCE_BAD_COMMAND" });
    }
    modes.push(request.mode);
    if (request.mode !== "seal") {
      assert.equal(request.current_key_b64, previousKey);
      assert.equal(request.current_key_id, previousId);
    }
    if (request.mode === "unseal") {
      fs.unlinkSync(state);
      fs.writeFileSync(settings, JSON.stringify({ mcp_token: token }));
      return childReceipt(0, { ok: true, mode: request.mode, key_id: "" });
    }
    previousKey = request.new_key_b64;
    previousId = request.new_key_id;
    commandKeys.push(previousKey);
    assert.equal(Buffer.from(previousKey, "base64").length, 32);
    assert.ok(!Object.values(options.env).includes(previousKey));
    fs.writeFileSync(state, "{}");
    fs.writeFileSync(settings, JSON.stringify({ mcp_token: { __xwechat_sealed__: 1, kid: previousId } }));
    return childReceipt(0, { ok: true, mode: request.mode, key_id: previousId });
  });
  assert.equal(targets.size, 2);
  assert.notEqual(commandKeys[0], commandKeys[1]);
  assert.deepEqual(modes, ["bad_command", "seal", "rekey", "unseal"]);
  const recorded = fs.readFileSync(report, "utf8");
  assert.deepEqual(JSON.parse(recorded).maintenance, modes);
  assert.ok([token, ...commandKeys].every(value => !recorded.includes(value)));
  assert.ok(!fs.existsSync(inherited.WECHAT_TOOL_DATA_DIR));
});

test("fails if the invalid maintenance command changes the fixture despite a correct receipt", t => {
  assert.throws(() => runPackagedBackendSmoke("fixture.exe", scratch(t), (_path, [flag], options) => {
    if (flag === "--smoke-backend") {
      return childReceipt(0, runtimeReceipt);
    }
    assert.equal(options.input, "{}");
    fs.writeFileSync(path.join(options.env.WECHAT_TOOL_OUTPUT_DIR, "runtime_settings.json"), "{}");
    return childReceipt(2, { ok: false, code: "APP_LOCK_MAINTENANCE_BAD_COMMAND" });
  }), /malformed maintenance command modified the isolated profile/);
});
