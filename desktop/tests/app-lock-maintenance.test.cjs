const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { PassThrough } = require("node:stream");
const { invokeAppLockMaintenance } = require("../src/app-lock-maintenance.cjs");

const body = { mode: "seal", new_key_id: "fixture-key", new_key_b64: "synthetic-test-secret" };
const success = { ok: true, mode: "seal", key_id: "fixture-key" };

function fixture(options = {}) {
  const child = new EventEmitter();
  for (const name of ["stdin", "stdout", "stderr"]) child[name] = new PassThrough();
  let input = "";
  child.stdin.on("data", bytes => { input += Buffer.from(bytes).toString(); });
  const killed = [];
  const result = invokeAppLockMaintenance({
    body, ...options,
    spawnChild: (...args) => {
      assert.deepEqual(args, ["--app-lock-maintenance"]);
      return child;
    },
    stopChild: proc => killed.push(proc),
  });
  return { child, result, input: () => input, killed };
}

test("the migration request is pipe-only and needs child exit plus a drained matching receipt", async () => {
  const { child, result, input } = fixture();
  let settled = false;
  void result.then(() => { settled = true; });
  assert.deepEqual(JSON.parse(input()), body);
  child.emit("exit", 0, null);
  await Promise.resolve();
  assert.equal(settled, false);
  child.stdout.write(JSON.stringify(success));
  child.emit("close", 0, null);
  await result;
});

test("worker nonzero, stale receipt, malformed output, and pipe error stay failures", async () => {
  for (const [code, contents, expected] of [
    [3, '{"ok":false,"code":"APP_LOCK_PROFILE_BUSY"}', "APP_LOCK_PROFILE_BUSY"],
    [0, JSON.stringify({ ...success, key_id: "other-id" }), "APP_LOCK_MAINTENANCE_BAD_RECEIPT"],
    [0, '["invalid"]', "APP_LOCK_MAINTENANCE_BAD_RECEIPT"],
    [0, "", "APP_LOCK_MAINTENANCE_BAD_RECEIPT"],
  ]) {
    const { child, result } = fixture();
    child.stdout.write(contents);
    child.emit("close", code, null);
    await assert.rejects(result, { code: expected });
  }

  const { child, result, killed } = fixture();
  child.stdin.emit("error", new Error("secret input is never propagated"));
  assert.deepEqual(killed, [child]);
  child.emit("close", null, "SIGTERM");
  await assert.rejects(result, { code: "APP_LOCK_MAINTENANCE_PIPE" });
});

test("retained contact memory blocks disabling the lock with an actionable message", async () => {
  const { child, result } = fixture({ body: { mode: "unseal" } });
  child.stdout.write('{"ok":false,"code":"APP_LOCK_MEMORY_RETAINED"}');
  child.emit("close", 4, null);
  await assert.rejects(result, { code: "APP_LOCK_MEMORY_RETAINED", message: /清空记忆/ });
});

test("timeout stops the same worker and cannot resolve until close is observed", async () => {
  const { child, result, killed } = fixture({ timeoutMs: 2 });
  const rejected = assert.rejects(result, { code: "APP_LOCK_MAINTENANCE_TIMEOUT" });
  await new Promise(resolve => setTimeout(resolve, 15));
  assert.deepEqual(killed, [child]);
  child.emit("close", null, "SIGTERM");
  await rejected;
});
