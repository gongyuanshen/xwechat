"""Centralized FFmpeg discovery, PE integrity inspection, and executable probing."""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import shutil
import struct
import subprocess
import threading
from typing import Literal, NamedTuple, Optional


FFMPEG_PROBE_TIMEOUT_SECONDS = 10.0
_DOS_HEADER_SIZE = 64
_PE_COFF_HEADER_SIZE = 24
_PE_SECTION_HEADER_SIZE = 40
_MAX_PE_SECTIONS = 128
_NON_PE_SCRIPT_EXTENSIONS = frozenset({".bat", ".cmd", ".ps1", ".py", ".sh", ".js", ".cjs", ".mjs"})

_LOGGED_BROKEN_LOCK = threading.Lock()
_LOGGED_BROKEN_KEYS: set[tuple[str, str, int, int]] = set()


class FfmpegUnavailableError(RuntimeError):
    """Raised when a configured or required FFmpeg executable cannot be used."""

    def __init__(self, message: str, *, code: str = "FFMPEG_UNAVAILABLE", executable: str = "") -> None:
        super().__init__(message)
        self.code = str(code or "FFMPEG_UNAVAILABLE")
        self.executable = str(executable or "")


class FfmpegProbeResult(NamedTuple):
    executable: str
    source: Literal["explicit", "env", "path", "none"]
    ok: bool
    code: str
    version: str
    error: str


def inspect_pe_file_integrity(path: Path) -> Optional[tuple[str, str]]:
    """Verify Windows PE header and section bounds without executing the binary.

    Returns `None` when the file passes structural checks, or `(code, reason)` when invalid/truncated.
    """
    try:
        stat = path.stat()
    except OSError as exc:
        return ("FFMPEG_NOT_FOUND", f"找不到 FFmpeg 可执行文件：{path}（{exc}）。")
    if not path.is_file():
        return ("FFMPEG_NOT_A_FILE", f"FFmpeg 路径不是普通文件：{path}。")
    size = int(stat.st_size)
    if size <= 0:
        return ("FFMPEG_EMPTY_FILE", f"FFmpeg 可执行文件为空（0 字节）：{path}。")
    if size < _DOS_HEADER_SIZE:
        return ("FFMPEG_PE_INVALID", f"FFmpeg 可执行文件头不完整（仅 {size} 字节）：{path}。")

    try:
        with path.open("rb") as handle:
            dos_header = handle.read(_DOS_HEADER_SIZE)
            if len(dos_header) < _DOS_HEADER_SIZE or dos_header[:2] != b"MZ":
                return ("FFMPEG_PE_INVALID", f"FFmpeg 不是有效的 Windows PE 可执行文件（缺少 MZ 文件头）：{path}。")

            pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
            if pe_offset < _DOS_HEADER_SIZE or pe_offset + _PE_COFF_HEADER_SIZE > size:
                return (
                    "FFMPEG_PE_TRUNCATED",
                    f"FFmpeg 可执行文件不完整或已截断（实际 {size:,} 字节，PE 头偏移无效）：{path}。",
                )

            handle.seek(pe_offset)
            coff = handle.read(_PE_COFF_HEADER_SIZE)
            if len(coff) < _PE_COFF_HEADER_SIZE or coff[:4] != b"PE\x00\x00":
                return ("FFMPEG_PE_INVALID", f"FFmpeg 不是有效的 Windows PE 可执行文件（缺少 PE 签名）：{path}。")

            _machine, section_count = struct.unpack_from("<HH", coff, 4)
            optional_header_size = struct.unpack_from("<H", coff, 20)[0]
            if section_count <= 0 or section_count > _MAX_PE_SECTIONS:
                return ("FFMPEG_PE_INVALID", f"FFmpeg PE 节表数量异常（{section_count}）：{path}。")

            section_table_offset = pe_offset + _PE_COFF_HEADER_SIZE + optional_header_size
            section_table_bytes = section_count * _PE_SECTION_HEADER_SIZE
            if section_table_offset + section_table_bytes > size:
                return (
                    "FFMPEG_PE_TRUNCATED",
                    f"FFmpeg 可执行文件不完整或已截断（实际 {size:,} 字节，无法读取完整 PE 节表）：{path}。",
                )

            handle.seek(section_table_offset)
            sections = handle.read(section_table_bytes)
            if len(sections) < section_table_bytes:
                return (
                    "FFMPEG_PE_TRUNCATED",
                    f"FFmpeg 可执行文件不完整或已截断（实际 {size:,} 字节，无法读取完整 PE 节表）：{path}。",
                )

            expected_min_size = section_table_offset + section_table_bytes
            for idx in range(section_count):
                base = idx * _PE_SECTION_HEADER_SIZE
                raw_size, raw_pointer = struct.unpack_from("<II", sections, base + 16)
                if raw_size > 0:
                    section_end = raw_pointer + raw_size
                    if section_end > expected_min_size:
                        expected_min_size = section_end

            if size < expected_min_size:
                return (
                    "FFMPEG_PE_TRUNCATED",
                    (
                        f"FFmpeg 可执行文件不完整或已截断"
                        f"（实际 {size:,} 字节，PE 结构声明至少需要 {expected_min_size:,} 字节）：{path}。"
                    ),
                )
    except OSError as exc:
        return ("FFMPEG_READ_FAILED", f"读取 FFmpeg 可执行文件失败：{path}（{exc}）。")

    return None


def _should_inspect_pe(path: Path) -> bool:
    ext = path.suffix.lower()
    if ext == ".exe":
        return True
    if os.name != "nt":
        return False
    return ext not in _NON_PE_SCRIPT_EXTENSIONS


@lru_cache(maxsize=32)
def _probe_verified_binary(
    resolved_str: str,
    size: int,
    mtime_ns: int,
    timeout_seconds: float,
    check_pe: bool,
) -> tuple[bool, str, str, str]:
    del size, mtime_ns  # Cache key components for automatic invalidation on file replacement.
    candidate = Path(resolved_str)
    if check_pe:
        pe_issue = inspect_pe_file_integrity(candidate)
        if pe_issue is not None:
            code, reason = pe_issue
            return (
                False,
                code,
                "",
                f"{reason}请重新安装 FFmpeg 或重新运行 desktop/node_modules/ffmpeg-static/install.js 修复。",
            )

    try:
        proc = subprocess.run(
            [resolved_str, "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout_seconds,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired:
        return (
            False,
            "FFMPEG_TIMEOUT",
            "",
            f"FFmpeg 启动自检超时（>{timeout_seconds:g} 秒）：{resolved_str}。",
        )
    except OSError as exc:
        return (
            False,
            "FFMPEG_SPAWN_FAILED",
            "",
            f"无法启动 FFmpeg（{exc}）：{resolved_str}。可能是文件损坏、位数不匹配或被安全软件拦截，请重新安装或修复 FFmpeg。",
        )

    if proc.returncode != 0:
        stderr_detail = proc.stderr.decode("utf-8", errors="replace").strip()[:200]
        suffix = f"；{stderr_detail}" if stderr_detail else ""
        return (
            False,
            "FFMPEG_NONZERO_EXIT",
            "",
            f"FFmpeg 自检返回非零退出码（exit={proc.returncode}）：{resolved_str}{suffix}。",
        )

    stdout_text = proc.stdout.decode("utf-8", errors="replace")
    first_line = next((line.strip() for line in stdout_text.splitlines() if line.strip()), "")
    if "ffmpeg version" not in first_line.lower():
        return (
            False,
            "FFMPEG_UNEXPECTED_OUTPUT",
            "",
            f"FFmpeg 自检输出异常，未检测到版本标识：{resolved_str}。",
        )

    return (True, "OK", first_line, "")


def _resolve_candidate_path(raw: str) -> Optional[Path]:
    expanded = Path(raw).expanduser()
    if expanded.exists():
        return expanded
    found = shutil.which(raw)
    if found:
        return Path(found)
    return None


def probe_ffmpeg_executable(
    executable: str,
    *,
    source: Literal["explicit", "env", "path"] = "explicit",
    timeout_seconds: float = FFMPEG_PROBE_TIMEOUT_SECONDS,
) -> FfmpegProbeResult:
    raw = str(executable or "").strip()
    if not raw:
        return FfmpegProbeResult("", source, False, "FFMPEG_MISSING", "", "未配置 FFmpeg 可执行文件路径。")

    candidate = _resolve_candidate_path(raw)
    if candidate is None:
        return FfmpegProbeResult(
            str(Path(raw).expanduser()),
            source,
            False,
            "FFMPEG_NOT_FOUND",
            "",
            f"找不到配置的 FFmpeg 可执行文件：{raw}。请检查 WECHAT_TOOL_FFMPEG 配置或重新安装 FFmpeg。",
        )

    try:
        stat = candidate.stat()
    except OSError as exc:
        return FfmpegProbeResult(
            str(candidate),
            source,
            False,
            "FFMPEG_NOT_FOUND",
            "",
            f"无法读取 FFmpeg 可执行文件状态：{candidate}（{exc}）。",
        )
    if not candidate.is_file():
        return FfmpegProbeResult(
            str(candidate),
            source,
            False,
            "FFMPEG_NOT_A_FILE",
            "",
            f"FFmpeg 路径不是普通文件：{candidate}。",
        )
    if stat.st_size <= 0:
        return FfmpegProbeResult(
            str(candidate),
            source,
            False,
            "FFMPEG_EMPTY_FILE",
            "",
            f"FFmpeg 可执行文件为空（0 字节）：{candidate}。请重新安装或修复 FFmpeg。",
        )

    resolved_str = str(candidate.resolve())
    ok, code, version, error = _probe_verified_binary(
        resolved_str,
        int(stat.st_size),
        int(stat.st_mtime_ns),
        float(timeout_seconds),
        _should_inspect_pe(candidate),
    )
    return FfmpegProbeResult(resolved_str, source, ok, code, version, error)


def resolve_ffmpeg_status() -> FfmpegProbeResult:
    """Resolve and verify the active FFmpeg binary without masking invalid configuration."""
    env_value = str(os.environ.get("WECHAT_TOOL_FFMPEG") or "").strip()
    if env_value:
        return probe_ffmpeg_executable(env_value, source="env")

    which_exe = shutil.which("ffmpeg") or ""
    if not which_exe:
        return FfmpegProbeResult("", "none", False, "FFMPEG_MISSING", "", "")

    return probe_ffmpeg_executable(which_exe, source="path")


def find_configured_or_path_ffmpeg() -> str:
    """Return the configured WECHAT_TOOL_FFMPEG path (even if broken) or a PATH ffmpeg."""
    env_value = str(os.environ.get("WECHAT_TOOL_FFMPEG") or "").strip()
    if env_value:
        candidate = _resolve_candidate_path(env_value)
        return str(candidate) if candidate is not None else str(Path(env_value).expanduser())
    return shutil.which("ffmpeg") or ""


def require_ffmpeg_executable(ffmpeg: Optional[str] = None, *, purpose: str = "媒体处理") -> str:
    """Validate and return a working FFmpeg path or raise FfmpegUnavailableError."""
    if ffmpeg is None:
        status = resolve_ffmpeg_status()
        if status.ok:
            return status.executable
        if status.source == "none":
            raise FfmpegUnavailableError(
                f"{purpose}需要可用的 FFmpeg；请配置 WECHAT_TOOL_FFMPEG 或将 ffmpeg 加入系统 PATH。",
                code="FFMPEG_MISSING",
            )
        raise FfmpegUnavailableError(
            f"{purpose}失败：{status.error}",
            code=status.code,
            executable=status.executable,
        )

    raw = str(ffmpeg or "").strip()
    if not raw:
        raise FfmpegUnavailableError(
            f"{purpose}需要可用的 FFmpeg；请配置 WECHAT_TOOL_FFMPEG 或将 ffmpeg 加入系统 PATH。",
            code="FFMPEG_MISSING",
        )
    status = probe_ffmpeg_executable(raw, source="explicit")
    if not status.ok:
        raise FfmpegUnavailableError(
            f"{purpose}失败：{status.error}",
            code=status.code,
            executable=status.executable,
        )
    return status.executable


def log_broken_ffmpeg_once(logger, status: FfmpegProbeResult, *, context: str) -> None:
    """Log a broken FFmpeg warning once per (context, binary, size, mtime) to avoid log floods."""
    size = 0
    mtime_ns = 0
    if status.executable:
        try:
            st = Path(status.executable).stat()
            size = int(st.st_size)
            mtime_ns = int(st.st_mtime_ns)
        except OSError:
            pass
    key = (context, status.executable or status.code, size, mtime_ns)
    with _LOGGED_BROKEN_LOCK:
        if key in _LOGGED_BROKEN_KEYS:
            return
        if len(_LOGGED_BROKEN_KEYS) >= 64:
            _LOGGED_BROKEN_KEYS.clear()
        _LOGGED_BROKEN_KEYS.add(key)
    logger.warning("%s skipped because FFmpeg is unusable (%s): %s", context, status.code, status.error)


def clear_ffmpeg_probe_cache() -> None:
    """Clear cached probe results and deduplicated warning keys (primarily for tests)."""
    _probe_verified_binary.cache_clear()
    with _LOGGED_BROKEN_LOCK:
        _LOGGED_BROKEN_KEYS.clear()
