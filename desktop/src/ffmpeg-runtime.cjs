"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const DEFAULT_VERIFY_TIMEOUT_MS = 10_000;
const DOS_HEADER_SIZE = 64;
const PE_COFF_HEADER_SIZE = 24;
const PE_SECTION_HEADER_SIZE = 40;
const MAX_PE_SECTIONS = 128;

function readExact(fd, length, position) {
  const buffer = Buffer.alloc(length);
  let totalRead = 0;
  while (totalRead < length) {
    const bytesRead = fs.readSync(fd, buffer, totalRead, length - totalRead, position + totalRead);
    if (bytesRead <= 0) break;
    totalRead += bytesRead;
  }
  return totalRead === length ? buffer : buffer.subarray(0, totalRead);
}

function inspectPeFileIntegrity(filePath) {
  const target = String(filePath || "").trim();
  if (!target) {
    return { ok: false, code: "FFMPEG_MISSING", path: "", reason: "未指定 FFmpeg 可执行文件路径。" };
  }

  let stat;
  try {
    stat = fs.statSync(target);
  } catch (err) {
    return {
      ok: false,
      code: "FFMPEG_NOT_FOUND",
      path: target,
      reason: `找不到 FFmpeg 可执行文件：${target}（${err?.code || err?.message || err}）。`,
    };
  }
  if (!stat.isFile()) {
    return {
      ok: false,
      code: "FFMPEG_NOT_A_FILE",
      path: target,
      reason: `FFmpeg 路径不是普通文件：${target}。`,
    };
  }
  if (stat.size === 0) {
    return {
      ok: false,
      code: "FFMPEG_EMPTY_FILE",
      path: target,
      actualSize: 0,
      reason: `FFmpeg 可执行文件为空（0 字节）：${target}。`,
    };
  }
  if (stat.size < DOS_HEADER_SIZE) {
    return {
      ok: false,
      code: "FFMPEG_PE_INVALID",
      path: target,
      actualSize: stat.size,
      reason: `FFmpeg 可执行文件头不完整（仅 ${stat.size} 字节）：${target}。`,
    };
  }

  let fd;
  try {
    fd = fs.openSync(target, "r");
    const dosHeader = readExact(fd, DOS_HEADER_SIZE, 0);
    if (dosHeader.length < DOS_HEADER_SIZE || dosHeader[0] !== 0x4d || dosHeader[1] !== 0x5a) {
      return {
        ok: false,
        code: "FFMPEG_PE_INVALID",
        path: target,
        actualSize: stat.size,
        reason: `FFmpeg 不是有效的 Windows PE 可执行文件（缺少 MZ 文件头）：${target}。`,
      };
    }

    const peOffset = dosHeader.readUInt32LE(0x3c);
    if (peOffset < DOS_HEADER_SIZE || peOffset + PE_COFF_HEADER_SIZE > stat.size) {
      return {
        ok: false,
        code: "FFMPEG_PE_TRUNCATED",
        path: target,
        actualSize: stat.size,
        expectedMinSize: peOffset + PE_COFF_HEADER_SIZE,
        reason: `FFmpeg 可执行文件不完整或已截断（实际 ${stat.size.toLocaleString("en-US")} 字节，PE 头偏移无效）：${target}。`,
      };
    }

    const coff = readExact(fd, PE_COFF_HEADER_SIZE, peOffset);
    if (
      coff.length < PE_COFF_HEADER_SIZE ||
      coff[0] !== 0x50 ||
      coff[1] !== 0x45 ||
      coff[2] !== 0x00 ||
      coff[3] !== 0x00
    ) {
      return {
        ok: false,
        code: "FFMPEG_PE_INVALID",
        path: target,
        actualSize: stat.size,
        reason: `FFmpeg 不是有效的 Windows PE 可执行文件（缺少 PE 签名）：${target}。`,
      };
    }

    const sectionCount = coff.readUInt16LE(6);
    const optionalHeaderSize = coff.readUInt16LE(20);
    const sectionTableOffset = peOffset + PE_COFF_HEADER_SIZE + optionalHeaderSize;
    const sectionTableBytes = sectionCount * PE_SECTION_HEADER_SIZE;
    if (sectionCount === 0 || sectionCount > MAX_PE_SECTIONS) {
      return {
        ok: false,
        code: "FFMPEG_PE_INVALID",
        path: target,
        actualSize: stat.size,
        reason: `FFmpeg PE 节表数量异常（${sectionCount}）：${target}。`,
      };
    }
    if (sectionTableOffset + sectionTableBytes > stat.size) {
      return {
        ok: false,
        code: "FFMPEG_PE_TRUNCATED",
        path: target,
        actualSize: stat.size,
        expectedMinSize: sectionTableOffset + sectionTableBytes,
        reason: `FFmpeg 可执行文件不完整或已截断（实际 ${stat.size.toLocaleString("en-US")} 字节，无法读取完整 PE 节表）：${target}。`,
      };
    }

    const sections = readExact(fd, sectionTableBytes, sectionTableOffset);
    let expectedMinSize = sectionTableOffset + sectionTableBytes;
    for (let i = 0; i < sectionCount; i += 1) {
      const base = i * PE_SECTION_HEADER_SIZE;
      const rawSize = sections.readUInt32LE(base + 16);
      const rawPointer = sections.readUInt32LE(base + 20);
      if (rawSize > 0) {
        const end = rawPointer + rawSize;
        if (end > expectedMinSize) expectedMinSize = end;
      }
    }

    if (stat.size < expectedMinSize) {
      return {
        ok: false,
        code: "FFMPEG_PE_TRUNCATED",
        path: target,
        actualSize: stat.size,
        expectedMinSize,
        reason: `FFmpeg 可执行文件不完整或已截断（实际 ${stat.size.toLocaleString("en-US")} 字节，PE 结构声明至少需要 ${expectedMinSize.toLocaleString("en-US")} 字节）：${target}。`,
      };
    }

    return { ok: true, code: "OK", path: target, actualSize: stat.size, expectedMinSize };
  } catch (err) {
    return {
      ok: false,
      code: "FFMPEG_READ_FAILED",
      path: target,
      reason: `读取 FFmpeg 可执行文件失败：${target}（${err?.message || err}）。`,
    };
  } finally {
    if (fd !== undefined) {
      try {
        fs.closeSync(fd);
      } catch {}
    }
  }
}

function shouldInspectPe(filePath, platform) {
  const ext = path.extname(filePath).toLowerCase();
  if (ext === ".exe") return true;
  if (platform !== "win32") return false;
  return ![".bat", ".cmd", ".ps1", ".js", ".cjs", ".mjs", ".py", ".sh"].includes(ext);
}

function verifyFfmpegBinary(
  ffmpegPath,
  { execute = true, spawn = spawnSync, timeoutMs = DEFAULT_VERIFY_TIMEOUT_MS, platform = process.platform } = {}
) {
  const target = String(ffmpegPath || "").trim();
  if (!target) {
    return { ok: false, code: "FFMPEG_MISSING", path: "", version: "", reason: "未配置 FFmpeg 可执行文件路径。" };
  }

  let stat;
  try {
    stat = fs.statSync(target);
  } catch (err) {
    return {
      ok: false,
      code: "FFMPEG_NOT_FOUND",
      path: target,
      version: "",
      reason: `找不到 FFmpeg 可执行文件：${target}（${err?.code || err?.message || err}）。`,
    };
  }
  if (!stat.isFile()) {
    return {
      ok: false,
      code: "FFMPEG_NOT_A_FILE",
      path: target,
      version: "",
      reason: `FFmpeg 路径不是普通文件：${target}。`,
    };
  }
  if (stat.size === 0) {
    return {
      ok: false,
      code: "FFMPEG_EMPTY_FILE",
      path: target,
      version: "",
      reason: `FFmpeg 可执行文件为空（0 字节）：${target}。`,
    };
  }

  if (shouldInspectPe(target, platform)) {
    const pe = inspectPeFileIntegrity(target);
    if (!pe.ok) {
      return { ...pe, version: "" };
    }
  }

  if (!execute) {
    return { ok: true, code: "OK", path: target, version: "", reason: "" };
  }

  let result;
  try {
    result = spawn(target, ["-version"], {
      encoding: "utf8",
      windowsHide: true,
      timeout: timeoutMs,
      stdio: ["ignore", "pipe", "pipe"],
      maxBuffer: 64 * 1024,
    });
  } catch (err) {
    return {
      ok: false,
      code: "FFMPEG_SPAWN_FAILED",
      path: target,
      version: "",
      reason: `无法启动 FFmpeg（${err?.code || err?.message || err}）：${target}。`,
    };
  }

  if (result?.error) {
    const timedOut = result.error.code === "ETIMEDOUT";
    return {
      ok: false,
      code: timedOut ? "FFMPEG_TIMEOUT" : "FFMPEG_SPAWN_FAILED",
      path: target,
      version: "",
      reason: timedOut
        ? `FFmpeg 启动自检超时（>${timeoutMs}ms）：${target}。`
        : `无法启动 FFmpeg（${result.error.code || result.error.message}）：${target}。`,
    };
  }

  if (result?.status !== 0) {
    const stderr = String(result?.stderr || "").trim().slice(0, 200);
    return {
      ok: false,
      code: "FFMPEG_NONZERO_EXIT",
      path: target,
      version: "",
      reason: `FFmpeg 自检返回非零退出码（exit=${result?.status ?? "null"}）：${target}${stderr ? `；${stderr}` : ""}。`,
    };
  }

  const firstLine = String(result?.stdout || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find(Boolean) || "";
  if (!/ffmpeg\s+version/i.test(firstLine)) {
    return {
      ok: false,
      code: "FFMPEG_UNEXPECTED_OUTPUT",
      path: target,
      version: "",
      reason: `FFmpeg 自检输出异常，未检测到版本标识：${target}。`,
    };
  }

  return { ok: true, code: "OK", path: target, version: firstLine, reason: "" };
}

function resolveDesktopFfmpegEnv({
  currentEnvValue = "",
  bundledPath = "",
  isPackaged = false,
  verify = verifyFfmpegBinary,
  existsSync = fs.existsSync,
} = {}) {
  const configured = String(currentEnvValue || "").trim();
  if (configured) {
    const check = verify(configured);
    return {
      envValue: configured,
      check,
      logMessage: check.ok
        ? `[main] using configured ffmpeg: ${configured} (${check.version || "verified"})`
        : `[main] configured ffmpeg verification failed (${check.code}): ${check.reason}`,
    };
  }

  const bundled = String(bundledPath || "").trim();
  if (!bundled) {
    return {
      envValue: "",
      check: null,
      logMessage: "[main] bundled ffmpeg path unavailable",
    };
  }

  const present = existsSync(bundled);
  if (!present && !isPackaged) {
    return {
      envValue: "",
      check: {
        ok: false,
        code: "FFMPEG_NOT_FOUND",
        path: bundled,
        version: "",
        reason: `找不到内置 FFmpeg：${bundled}。`,
      },
      logMessage: `[main] bundled ffmpeg not found: ${bundled}`,
    };
  }

  const check = verify(bundled);
  // Keep WECHAT_TOOL_FFMPEG pointing at a corrupt/missing packaged binary so the
  // backend entry boundary surfaces the explicit failure instead of silently falling back.
  return {
    envValue: bundled,
    check,
    logMessage: check.ok
      ? `[main] using bundled ffmpeg: ${bundled} (${check.version || "verified"})`
      : `[main] bundled ffmpeg verification failed (${check.code}): ${check.reason}`,
  };
}

module.exports = {
  DEFAULT_VERIFY_TIMEOUT_MS,
  inspectPeFileIntegrity,
  verifyFfmpegBinary,
  resolveDesktopFfmpegEnv,
};
