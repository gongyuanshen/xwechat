"use strict";

const { AppLockError } = require("./app-lock.cjs");

const WORKER_FLAG = "--app-lock-maintenance";
const MAX_RECEIPT = 4096;

function invokeAppLockMaintenance({ spawnChild, stopChild, body, timeoutMs = 15 * 60_000 }) {
  const input = Buffer.from(JSON.stringify(body), "utf8");
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = spawnChild(WORKER_FLAG);
    } catch (error) {
      input.fill(0);
      reject(new AppLockError("APP_LOCK_MAINTENANCE_SPAWN", "无法启动凭据维护进程"));
      return;
    }

    let transportError = "";
    let length = 0;
    const chunks = [];
    const fault = code => {
      if (transportError) return;
      transportError = code;
      stopChild(child);
    };
    const timer = setTimeout(() => fault("APP_LOCK_MAINTENANCE_TIMEOUT"), timeoutMs);
    child.stdout.on("data", bytes => {
      if (transportError) return;
      length += bytes.length;
      if (length > MAX_RECEIPT) fault("APP_LOCK_MAINTENANCE_BAD_RECEIPT");
      else chunks.push(bytes);
    });
    // Worker stderr is intentionally never copied into app logs.
    child.stderr.resume();
    child.once("error", () => fault("APP_LOCK_MAINTENANCE_SPAWN"));
    child.stdin.once("error", () => fault("APP_LOCK_MAINTENANCE_PIPE"));
    child.once("close", (code, signal) => {
      clearTimeout(timer);
      input.fill(0);
      const failed = errorCode => reject(new AppLockError(errorCode, errorCode === "APP_LOCK_MEMORY_RETAINED"
        ? "仍有加密联系人记忆。请先在私聊详情中按需导出并清空记忆，再关闭应用锁。"
        : `凭据维护未完成（${errorCode}）`));
      if (transportError) return failed(transportError);
      let receipt;
      try {
        receipt = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      } catch {
        return failed("APP_LOCK_MAINTENANCE_BAD_RECEIPT");
      }
      if (signal === null && Number.isInteger(code) && code !== 0 &&
          receipt?.ok === false && typeof receipt.code === "string" && /^APP_LOCK_[A-Z0-9_]{1,60}$/.test(receipt.code)) {
        return failed(receipt.code);
      }
      if (signal !== null || code !== 0 || receipt?.ok !== true ||
          Object.keys(receipt).length !== 3 || receipt.mode !== body.mode || receipt.key_id !== (body.new_key_id ?? "")) {
        return failed("APP_LOCK_MAINTENANCE_BAD_RECEIPT");
      }
      resolve();
    });
    child.stdin.end(input, () => input.fill(0));
  });
}

module.exports = { invokeAppLockMaintenance };
