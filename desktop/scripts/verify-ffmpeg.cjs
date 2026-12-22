"use strict";

const path = require("node:path");
const { parseArgs } = require("node:util");
const { verifyFfmpegBinary } = require("../src/ffmpeg-runtime.cjs");

function resolveTargetPath(explicitPath) {
  const raw = String(explicitPath || "").trim();
  if (raw) return path.resolve(raw);
  try {
    return String(require("ffmpeg-static") || "").trim();
  } catch (err) {
    throw new Error(`Unable to resolve ffmpeg-static binary: ${err?.message || err}`);
  }
}

function main() {
  const { values } = parseArgs({
    options: {
      path: { type: "string" },
      "no-exec": { type: "boolean", default: false },
    },
  });
  const target = resolveTargetPath(values.path);
  const check = verifyFfmpegBinary(target, { execute: !values["no-exec"] });
  if (!check.ok) {
    console.error(`[verify-ffmpeg] FAILED (${check.code}): ${check.reason}`);
    console.error(
      "[verify-ffmpeg] Repair on Windows PowerShell:\n" +
      '  Remove-Item -Force "desktop\\node_modules\\ffmpeg-static\\ffmpeg.exe" -ErrorAction SilentlyContinue\n' +
      '  Remove-Item -Recurse -Force "$env:LOCALAPPDATA\\ffmpeg-static-nodejs\\Cache" -ErrorAction SilentlyContinue\n' +
      '  node "desktop\\node_modules\\ffmpeg-static\\install.js"'
    );
    process.exit(1);
  }
  console.log(`[verify-ffmpeg] OK: ${check.path}${check.version ? ` (${check.version})` : ""}`);
}

if (require.main === module) {
  try {
    main();
  } catch (err) {
    console.error(`[verify-ffmpeg] ${err?.message || err}`);
    process.exit(1);
  }
}

module.exports = { main, resolveTargetPath };
