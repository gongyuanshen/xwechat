const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  inspectPeFileIntegrity,
  verifyFfmpegBinary,
  resolveDesktopFfmpegEnv,
} = require("../src/ffmpeg-runtime.cjs");

function makeTempDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "xwechat-ffmpeg-runtime-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function writeSyntheticPe(filePath, { rawPtr = 0x400, rawSize = 0x1000, actualSize = 0x1400 } = {}) {
  const peOffset = 0x80;
  const optHeaderSize = 0xf0;
  const sectionOffset = peOffset + 24 + optHeaderSize;
  const minHeaderBytes = sectionOffset + 40;
  const buf = Buffer.alloc(Math.max(actualSize, minHeaderBytes));
  // DOS header: MZ + e_lfanew
  buf[0] = 0x4d;
  buf[1] = 0x5a;
  buf.writeUInt32LE(peOffset, 0x3c);
  // PE signature + COFF header (x64, 1 section, optHeaderSize)
  buf.write("PE\0\0", peOffset, "ascii");
  buf.writeUInt16LE(0x8664, peOffset + 4);
  buf.writeUInt16LE(1, peOffset + 6);
  buf.writeUInt16LE(optHeaderSize, peOffset + 20);
  // Section 0 header
  buf.write(".text", sectionOffset, "ascii");
  buf.writeUInt32LE(rawSize, sectionOffset + 16);
  buf.writeUInt32LE(rawPtr, sectionOffset + 20);
  fs.writeFileSync(filePath, buf.subarray(0, actualSize));
}

test("inspectPeFileIntegrity detects truncated, invalid, empty, and missing Windows executables", (t) => {
  const dir = makeTempDir(t);

  const missing = inspectPeFileIntegrity(path.join(dir, "missing.exe"));
  assert.equal(missing.ok, false);
  assert.equal(missing.code, "FFMPEG_NOT_FOUND");

  const emptyPath = path.join(dir, "empty.exe");
  fs.writeFileSync(emptyPath, Buffer.alloc(0));
  const empty = inspectPeFileIntegrity(emptyPath);
  assert.equal(empty.ok, false);
  assert.equal(empty.code, "FFMPEG_EMPTY_FILE");

  const invalidPath = path.join(dir, "not-pe.exe");
  fs.writeFileSync(invalidPath, "<html>502 Bad Gateway</html>".repeat(4));
  const invalid = inspectPeFileIntegrity(invalidPath);
  assert.equal(invalid.ok, false);
  assert.equal(invalid.code, "FFMPEG_PE_INVALID");

  const truncatedPath = path.join(dir, "truncated-ffmpeg.exe");
  writeSyntheticPe(truncatedPath, { rawPtr: 0x400, rawSize: 0x5000, actualSize: 0x1000 });
  const truncated = inspectPeFileIntegrity(truncatedPath);
  assert.equal(truncated.ok, false);
  assert.equal(truncated.code, "FFMPEG_PE_TRUNCATED");
  assert.equal(truncated.actualSize, 0x1000);
  assert.equal(truncated.expectedMinSize, 0x5400);
  assert.match(truncated.reason, /不完整或已截断/);

  const validPath = path.join(dir, "valid-ffmpeg.exe");
  writeSyntheticPe(validPath, { rawPtr: 0x400, rawSize: 0x1000, actualSize: 0x1400 });
  const valid = inspectPeFileIntegrity(validPath);
  assert.equal(valid.ok, true);
  assert.equal(valid.code, "OK");
});

test("verifyFfmpegBinary rejects truncated PE before spawning and classifies execution failures", (t) => {
  const dir = makeTempDir(t);
  const truncatedPath = path.join(dir, "ffmpeg.exe");
  writeSyntheticPe(truncatedPath, { rawPtr: 0x400, rawSize: 0x8000, actualSize: 0x800 });

  let spawnCalls = 0;
  const truncatedCheck = verifyFfmpegBinary(truncatedPath, {
    platform: "win32",
    spawn() {
      spawnCalls += 1;
      return { status: 0, stdout: "ffmpeg version 6.1.1", stderr: "" };
    },
  });
  assert.equal(truncatedCheck.ok, false);
  assert.equal(truncatedCheck.code, "FFMPEG_PE_TRUNCATED");
  assert.equal(spawnCalls, 0);

  const validPath = path.join(dir, "good-ffmpeg.exe");
  writeSyntheticPe(validPath, { rawPtr: 0x400, rawSize: 0x1000, actualSize: 0x1400 });

  const spawnErr = verifyFfmpegBinary(validPath, {
    platform: "win32",
    spawn: () => ({ error: Object.assign(new Error("WinError 193"), { code: "UNKNOWN" }) }),
  });
  assert.equal(spawnErr.ok, false);
  assert.equal(spawnErr.code, "FFMPEG_SPAWN_FAILED");

  const timeoutErr = verifyFfmpegBinary(validPath, {
    platform: "win32",
    spawn: () => ({ error: Object.assign(new Error("timed out"), { code: "ETIMEDOUT" }) }),
  });
  assert.equal(timeoutErr.ok, false);
  assert.equal(timeoutErr.code, "FFMPEG_TIMEOUT");

  const nonZero = verifyFfmpegBinary(validPath, {
    platform: "win32",
    spawn: () => ({ status: 1, stdout: "", stderr: "missing dll" }),
  });
  assert.equal(nonZero.ok, false);
  assert.equal(nonZero.code, "FFMPEG_NONZERO_EXIT");
  assert.match(nonZero.reason, /missing dll/);

  const badBanner = verifyFfmpegBinary(validPath, {
    platform: "win32",
    spawn: () => ({ status: 0, stdout: "not ffmpeg at all\n", stderr: "" }),
  });
  assert.equal(badBanner.ok, false);
  assert.equal(badBanner.code, "FFMPEG_UNEXPECTED_OUTPUT");

  const ok = verifyFfmpegBinary(validPath, {
    platform: "win32",
    spawn: () => ({ status: 0, stdout: "ffmpeg version 6.1.1-static\ncopyright\n", stderr: "" }),
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.code, "OK");
  assert.equal(ok.version, "ffmpeg version 6.1.1-static");
});

test("resolveDesktopFfmpegEnv preserves corrupt bundled path instead of silently dropping it", () => {
  const configuredBroken = resolveDesktopFfmpegEnv({
    currentEnvValue: "C:\\custom\\ffmpeg.exe",
    bundledPath: "C:\\bundled\\ffmpeg.exe",
    isPackaged: true,
    verify: (target) => ({ ok: false, code: "FFMPEG_PE_TRUNCATED", path: target, version: "", reason: "truncated" }),
  });
  assert.equal(configuredBroken.envValue, "C:\\custom\\ffmpeg.exe");
  assert.match(configuredBroken.logMessage, /configured ffmpeg verification failed.*FFMPEG_PE_TRUNCATED/);

  const bundledBrokenDev = resolveDesktopFfmpegEnv({
    currentEnvValue: "",
    bundledPath: "C:\\dev\\ffmpeg.exe",
    isPackaged: false,
    existsSync: () => true,
    verify: (target) => ({ ok: false, code: "FFMPEG_PE_TRUNCATED", path: target, version: "", reason: "truncated" }),
  });
  assert.equal(bundledBrokenDev.envValue, "C:\\dev\\ffmpeg.exe");
  assert.match(bundledBrokenDev.logMessage, /bundled ffmpeg verification failed.*FFMPEG_PE_TRUNCATED/);

  const bundledMissingPackaged = resolveDesktopFfmpegEnv({
    currentEnvValue: "",
    bundledPath: "C:\\app\\resources\\ffmpeg\\ffmpeg.exe",
    isPackaged: true,
    existsSync: () => false,
    verify: (target) => ({ ok: false, code: "FFMPEG_NOT_FOUND", path: target, version: "", reason: "missing" }),
  });
  assert.equal(bundledMissingPackaged.envValue, "C:\\app\\resources\\ffmpeg\\ffmpeg.exe");
  assert.match(bundledMissingPackaged.logMessage, /bundled ffmpeg verification failed.*FFMPEG_NOT_FOUND/);

  const bundledMissingDev = resolveDesktopFfmpegEnv({
    currentEnvValue: "",
    bundledPath: "C:\\dev\\missing\\ffmpeg.exe",
    isPackaged: false,
    existsSync: () => false,
    verify: () => assert.fail("dev missing binary should not execute verify"),
  });
  assert.equal(bundledMissingDev.envValue, "");
  assert.match(bundledMissingDev.logMessage, /bundled ffmpeg not found/);

  const bundledValid = resolveDesktopFfmpegEnv({
    currentEnvValue: "",
    bundledPath: "C:\\app\\ffmpeg.exe",
    isPackaged: true,
    existsSync: () => true,
    verify: (target) => ({ ok: true, code: "OK", path: target, version: "ffmpeg version 6.1.1", reason: "" }),
  });
  assert.equal(bundledValid.envValue, "C:\\app\\ffmpeg.exe");
  assert.match(bundledValid.logMessage, /using bundled ffmpeg.*ffmpeg version 6\.1\.1/);
});
