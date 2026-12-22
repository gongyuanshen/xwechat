"""Isolated subprocess worker for WeChat 4.x active handle identity probing.

Runs either as `python -m wechat_decrypt_tool.native_send.identity_probe_worker`
or via frozen `wechat-backend.exe --native-identity-probe`.

Security & reliability invariants (Spec Section 4.1):
- Verifies active OS file handles via NtQuerySystemInformation + NtDuplicateObject
  + GetFileInformationByHandle + GetFinalPathNameByHandleW inside a bounded daemon thread.
- Matches exact canonical path AND NTFS (volume_serial, file_index) under the bound
  db_storage directory — NEVER infers wxid from folder names.
- Requires unambiguous single x64 Weixin.exe and single main window
  (`mmui::MainWindow` or `^Qt[0-9]{3,8}QWindowIcon$`).
- Streams SHA-256 of on-disk Weixin.dll alongside image_size, base_address, and FileVersion.
- Emits single-line JSON protocol responses on stdout and NEVER leaks sensitive paths or
  stack traces in error envelopes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import queue
import sys
import threading
import time
from typing import Any, Callable, Optional

from .errors import HELPER_FAILURE_CODES, is_transient_helper_failure
from .models import (
    QT_WINDOW_CLASS_RE,
    is_valid_identifier,
    is_valid_wechat4_version,
    normalize_windows_path,
)

PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 16_384
MAX_BIND_REQUESTS = 63
MAX_HANDLE_TABLE_BYTES = 128 * 1024 * 1024
MAX_HANDLE_QUERY_RETRIES = 8
MAX_WINDOWS = 4096
MAX_MODULES = 2048
MAX_FILE_HANDLES_PER_PROCESS = 65536
SINGLE_HANDLE_QUERY_TIMEOUT_S = 1.0
DEFAULT_SCAN_BUDGET_S = 15.0
HASH_CHUNK_SIZE = 1024 * 1024

MESSAGE_DB_FAMILIES: tuple[str, ...] = (
    "message\\message_0.db",
    "contact\\contact.db",
    "session\\session.db",
)
FRIEND_DB_FAMILIES: tuple[str, ...] = (
    "message\\message_0.db",
    "contact\\contact.db",
    "session\\session.db",
    "general\\general.db",
)
_WECHAT_MAIN_WINDOW_TITLES = frozenset({"微信", "WeChat"})


class WorkerProbeError(Exception):
    """Fixed-code probe failure emitted to host as {id, error: {code}}."""

    def __init__(self, code: str) -> None:
        safe_code = code if code in HELPER_FAILURE_CODES else "probe_unverifiable"
        super().__init__(safe_code)
        self.code = safe_code


@dataclass(frozen=True)
class TargetFileIdentity:
    rel_path: str
    canonical_path: str
    volume_serial: int
    file_index: int


@dataclass(frozen=True)
class HandleQueryResult:
    ok: bool
    file_type: int = 0
    volume_serial: int = 0
    file_index: int = 0
    canonical_path: str = ""
    error_code: Optional[str] = None


@dataclass(frozen=True)
class WindowCandidate:
    hwnd: int
    tid: int
    window_class: str
    title: str


@dataclass(frozen=True)
class ModuleSnapshot:
    name: str
    version: str
    file_sha256: str
    base_address: str
    image_size: int
    module_path: str


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _normalize_final_path(raw: str) -> str:
    if not raw:
        return ""
    value = raw
    if value.startswith("\\\\?\\UNC\\"):
        return ""
    if value.startswith("\\\\?\\"):
        value = value[4:]
    try:
        return normalize_windows_path(value)
    except Exception:
        return ""


_FILE_TYPE_DISK_CONST = 1


def match_handle_to_target(
    res: HandleQueryResult,
    target_by_id: dict[tuple[int, int], TargetFileIdentity],
) -> Optional[TargetFileIdentity]:
    """Match a handle query result against expected DB targets by (volume, index) + canonical path."""
    if not res.ok:
        if res.error_code == "file_path_unverifiable":
            raise WorkerProbeError("file_path_unverifiable")
        return None
    if res.file_type != _FILE_TYPE_DISK_CONST:
        return None
    target = target_by_id.get((res.volume_serial, res.file_index))
    if target is None:
        return None
    if not res.canonical_path:
        raise WorkerProbeError("file_path_unverifiable")
    if res.canonical_path != target.canonical_path:
        raise WorkerProbeError("file_alias_ambiguous")
    return target


def select_main_window(candidates: list[WindowCandidate]) -> WindowCandidate:
    """Select an unambiguous main window from filtered top-level candidates."""
    if not candidates:
        raise WorkerProbeError("window_unverifiable")
    mmui = [c for c in candidates if c.window_class == "mmui::MainWindow"]
    if len(mmui) > 1:
        raise WorkerProbeError("window_ambiguous")
    if len(mmui) == 1:
        return mmui[0]

    qt_wins = [c for c in candidates if QT_WINDOW_CLASS_RE.fullmatch(c.window_class)]
    if not qt_wins:
        raise WorkerProbeError("window_unverifiable")
    if len(qt_wins) == 1:
        return qt_wins[0]

    # When auxiliary Qt windows (e.g. history/media viewer) coexist with the main
    # window, require a unique exact main-window title match; never guess.
    titled = [c for c in qt_wins if c.title in _WECHAT_MAIN_WINDOW_TITLES]
    if len(titled) == 1:
        return titled[0]
    raise WorkerProbeError("window_ambiguous")


def _compute_binding_sha256(
    account_id: str,
    probe_kind: str,
    pid: int,
    process_started_at: str,
    canonical_db_storage: str,
    matched_targets: list[TargetFileIdentity],
) -> str:
    entries = sorted(
        [t.rel_path, t.canonical_path, t.volume_serial, t.file_index]
        for t in matched_targets
    )
    return _sha256_json(
        [
            "xwechat-native-identity-v1",
            account_id,
            probe_kind,
            pid,
            process_started_at,
            canonical_db_storage,
            entries,
        ]
    )


class BoundedHandleQueryExecutor:
    """Executes potentially blocking Win32 handle queries inside a bounded daemon thread."""

    def __init__(
        self,
        query_fn: Callable[[int], HandleQueryResult],
        *,
        per_handle_timeout_s: float = SINGLE_HANDLE_QUERY_TIMEOUT_S,
    ) -> None:
        self._query_fn = query_fn
        self._per_handle_timeout_s = max(0.05, float(per_handle_timeout_s))
        self._req_q: queue.Queue[Optional[int]] = queue.Queue(maxsize=1)
        self._res_q: queue.Queue[HandleQueryResult] = queue.Queue(maxsize=1)
        self._hung = False
        self._thread = threading.Thread(
            target=self._run, name="native-handle-inspector", daemon=True
        )
        self._thread.start()

    @property
    def hung(self) -> bool:
        return self._hung

    def _run(self) -> None:
        while True:
            handle_val = self._req_q.get()
            if handle_val is None:
                return
            try:
                res = self._query_fn(handle_val)
            except Exception:
                res = HandleQueryResult(ok=False, error_code="handle_unverifiable")
            self._res_q.put(res)

    def inspect(self, dup_handle: int, *, remaining_s: float) -> HandleQueryResult:
        if self._hung:
            raise WorkerProbeError("scan_timeout")
        timeout = min(self._per_handle_timeout_s, max(0.01, remaining_s))
        self._req_q.put(dup_handle)
        try:
            return self._res_q.get(timeout=timeout)
        except queue.Empty:
            self._hung = True
            raise WorkerProbeError("scan_timeout")

    def close(self) -> None:
        if not self._hung and self._thread.is_alive():
            try:
                self._req_q.put_nowait(None)
                self._thread.join(timeout=0.2)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Windows x64 Native API Implementation
# ---------------------------------------------------------------------------
if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes as wt

    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _SYSTEM_EXTENDED_HANDLE_INFO = 64
    _STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
    _PROCESS_QUERY_INFORMATION = 0x0400
    _PROCESS_DUP_HANDLE = 0x0040
    _FILE_READ_ATTRIBUTES = 0x0080
    _FILE_SHARE_ALL = 0x00000007
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_NORMAL = 0x00000080
    _FILE_TYPE_DISK = 1
    _TH32CS_SNAPPROCESS = 0x00000002
    _TH32CS_SNAPMODULE = 0x00000008
    _TH32CS_SNAPMODULE32 = 0x00000010
    _STILL_ACTIVE = 259
    _GW_OWNER = 4
    _GWL_EXSTYLE = -20
    _WS_EX_TOOLWINDOW = 0x00000080
    _ERROR_ACCESS_DENIED = 5
    _ERROR_BAD_LENGTH = 24
    _MAX_PATH = 260
    _MAX_MODULE_NAME32 = 255

    class _SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX(ctypes.Structure):
        _fields_ = [
            ("Object", ctypes.c_void_p),
            ("UniqueProcessId", ctypes.c_size_t),
            ("HandleValue", ctypes.c_size_t),
            ("GrantedAccess", wt.ULONG),
            ("CreatorBackTraceIndex", wt.USHORT),
            ("ObjectTypeIndex", wt.USHORT),
            ("HandleAttributes", wt.ULONG),
            ("Reserved", wt.ULONG),
        ]

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wt.DWORD),
            ("ftCreationTime", wt.FILETIME),
            ("ftLastAccessTime", wt.FILETIME),
            ("ftLastWriteTime", wt.FILETIME),
            ("dwVolumeSerialNumber", wt.DWORD),
            ("nFileSizeHigh", wt.DWORD),
            ("nFileSizeLow", wt.DWORD),
            ("nNumberOfLinks", wt.DWORD),
            ("nFileIndexHigh", wt.DWORD),
            ("nFileIndexLow", wt.DWORD),
        ]

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * _MAX_PATH),
        ]

    class _MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("th32ModuleID", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("GlblcntUsage", wt.DWORD),
            ("ProccntUsage", wt.DWORD),
            ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wt.DWORD),
            ("hModule", wt.HMODULE),
            ("szModule", wt.WCHAR * (_MAX_MODULE_NAME32 + 1)),
            ("szExePath", wt.WCHAR * _MAX_PATH),
        ]

    class _VS_FIXEDFILEINFO(ctypes.Structure):
        _fields_ = [
            ("dwSignature", wt.DWORD),
            ("dwStrucVersion", wt.DWORD),
            ("dwFileVersionMS", wt.DWORD),
            ("dwFileVersionLS", wt.DWORD),
        ]

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _load_win32_apis() -> tuple[Any, Any, Any, Any]:
        ntdll = ctypes.WinDLL("ntdll")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        ver = ctypes.WinDLL("version", use_last_error=True)

        ntdll.NtQuerySystemInformation.restype = wt.LONG
        ntdll.NtQuerySystemInformation.argtypes = [
            wt.ULONG,
            ctypes.c_void_p,
            wt.ULONG,
            ctypes.POINTER(wt.ULONG),
        ]
        ntdll.NtDuplicateObject.restype = wt.LONG
        ntdll.NtDuplicateObject.argtypes = [
            wt.HANDLE,
            wt.HANDLE,
            wt.HANDLE,
            ctypes.POINTER(wt.HANDLE),
            wt.ULONG,
            wt.ULONG,
            wt.ULONG,
        ]

        k32.GetCurrentProcess.restype = wt.HANDLE
        k32.GetCurrentProcess.argtypes = []
        k32.OpenProcess.restype = wt.HANDLE
        k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.CloseHandle.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.IsWow64Process.restype = wt.BOOL
        k32.IsWow64Process.argtypes = [wt.HANDLE, ctypes.POINTER(wt.BOOL)]
        k32.GetProcessTimes.restype = wt.BOOL
        k32.GetProcessTimes.argtypes = [
            wt.HANDLE,
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
        ]
        k32.GetExitCodeProcess.restype = wt.BOOL
        k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k32.CreateFileW.restype = wt.HANDLE
        k32.CreateFileW.argtypes = [
            wt.LPCWSTR,
            wt.DWORD,
            wt.DWORD,
            ctypes.c_void_p,
            wt.DWORD,
            wt.DWORD,
            wt.HANDLE,
        ]
        k32.GetFileType.restype = wt.DWORD
        k32.GetFileType.argtypes = [wt.HANDLE]
        k32.GetFileInformationByHandle.restype = wt.BOOL
        k32.GetFileInformationByHandle.argtypes = [
            wt.HANDLE,
            ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
        ]
        k32.GetFinalPathNameByHandleW.restype = wt.DWORD
        k32.GetFinalPathNameByHandleW.argtypes = [
            wt.HANDLE,
            wt.LPWSTR,
            wt.DWORD,
            wt.DWORD,
        ]
        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
        k32.Process32FirstW.restype = wt.BOOL
        k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Process32NextW.restype = wt.BOOL
        k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Module32FirstW.restype = wt.BOOL
        k32.Module32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_MODULEENTRY32W)]
        k32.Module32NextW.restype = wt.BOOL
        k32.Module32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_MODULEENTRY32W)]

        u32.EnumWindows.restype = wt.BOOL
        u32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
        u32.IsWindow.restype = wt.BOOL
        u32.IsWindow.argtypes = [wt.HWND]
        u32.GetWindowThreadProcessId.restype = wt.DWORD
        u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u32.GetClassNameW.restype = ctypes.c_int
        u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetWindow.restype = wt.HWND
        u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
        u32.GetWindowLongW.restype = wt.LONG
        u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]

        ver.GetFileVersionInfoSizeW.restype = wt.DWORD
        ver.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        ver.GetFileVersionInfoW.restype = wt.BOOL
        ver.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        ver.VerQueryValueW.restype = wt.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wt.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wt.UINT),
        ]

        return ntdll, k32, u32, ver

    def _get_final_path(k32: Any, handle: int) -> str:
        buf_len = 1024
        for _ in range(3):
            buf = ctypes.create_unicode_buffer(buf_len)
            written = k32.GetFinalPathNameByHandleW(wt.HANDLE(handle), buf, buf_len, 0)
            if written == 0:
                return ""
            if written < buf_len:
                return _normalize_final_path(buf.value)
            buf_len = written + 16
        return ""

    def _stat_file_handle(k32: Any, handle: int) -> tuple[int, int, int, int]:
        info = _BY_HANDLE_FILE_INFORMATION()
        if not k32.GetFileInformationByHandle(wt.HANDLE(handle), ctypes.byref(info)):
            raise WorkerProbeError("file_identity_unverifiable")
        file_index = (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow)
        file_size = (int(info.nFileSizeHigh) << 32) | int(info.nFileSizeLow)
        mtime = (int(info.ftLastWriteTime.dwHighDateTime) << 32) | int(info.ftLastWriteTime.dwLowDateTime)
        return int(info.dwVolumeSerialNumber), file_index, file_size, mtime

    def _resolve_target_files(
        k32: Any, db_storage_path: str, rel_paths: tuple[str, ...]
    ) -> tuple[str, list[TargetFileIdentity]]:
        try:
            canonical_root = normalize_windows_path(db_storage_path)
        except Exception:
            raise WorkerProbeError("input_unverifiable")
        if not os.path.isdir(canonical_root) or os.path.islink(canonical_root):
            raise WorkerProbeError("no_active_databases")

        # Resolve root canonical path via realpath so junctions/8.3 names normalize consistently
        real_root = os.path.realpath(canonical_root)
        canonical_root = normalize_windows_path(real_root)

        targets: list[TargetFileIdentity] = []
        missing_count = 0
        for rel in rel_paths:
            full = os.path.join(real_root, rel)
            if not os.path.isfile(full) or os.path.islink(full):
                missing_count += 1
                continue
            h = k32.CreateFileW(
                full,
                _FILE_READ_ATTRIBUTES,
                _FILE_SHARE_ALL,
                None,
                _OPEN_EXISTING,
                _FILE_ATTRIBUTE_NORMAL,
                None,
            )
            if not h or h == _INVALID_HANDLE_VALUE:
                raise WorkerProbeError("database_file_unverifiable")
            try:
                vol, fidx, _, _ = _stat_file_handle(k32, h)
                cpath = _get_final_path(k32, h)
                if not cpath:
                    raise WorkerProbeError("file_path_unverifiable")
                targets.append(
                    TargetFileIdentity(
                        rel_path=rel.lower(),
                        canonical_path=cpath,
                        volume_serial=vol,
                        file_index=fidx,
                    )
                )
            finally:
                k32.CloseHandle(wt.HANDLE(h))

        if not targets:
            raise WorkerProbeError("no_active_databases")
        if missing_count > 0:
            raise WorkerProbeError("database_families_incomplete")
        return canonical_root, targets

    def _enumerate_weixin_pids(k32: Any) -> list[int]:
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE_VALUE:
            raise WorkerProbeError("process_unverifiable")
        pids: list[int] = []
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            ok = k32.Process32FirstW(wt.HANDLE(snap), ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == "weixin.exe" and entry.th32ProcessID > 0:
                    pids.append(int(entry.th32ProcessID))
                ok = k32.Process32NextW(wt.HANDLE(snap), ctypes.byref(entry))
        finally:
            k32.CloseHandle(wt.HANDLE(snap))
        return pids

    def _get_process_creation_filetime(k32: Any, h_proc: int) -> str:
        exit_code = wt.DWORD(0)
        if not k32.GetExitCodeProcess(wt.HANDLE(h_proc), ctypes.byref(exit_code)) or exit_code.value != _STILL_ACTIVE:
            raise WorkerProbeError("process_binding_changed")
        ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        if not k32.GetProcessTimes(
            wt.HANDLE(h_proc), ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)
        ):
            raise WorkerProbeError("process_unverifiable")
        val = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
        if val <= 0:
            raise WorkerProbeError("process_unverifiable")
        return str(val)

    def _query_system_handles(ntdll: Any) -> tuple[Any, int]:
        buf_size = 4 * 1024 * 1024
        ret_len = wt.ULONG(0)
        for _ in range(MAX_HANDLE_QUERY_RETRIES):
            if buf_size > MAX_HANDLE_TABLE_BYTES:
                raise WorkerProbeError("handle_table_limit")
            buf = (ctypes.c_ubyte * buf_size)()
            status = ntdll.NtQuerySystemInformation(
                _SYSTEM_EXTENDED_HANDLE_INFO, buf, buf_size, ctypes.byref(ret_len)
            )
            unsigned = status & 0xFFFFFFFF
            if unsigned == 0:
                count = ctypes.c_size_t.from_buffer(buf, 0).value
                entry_sz = ctypes.sizeof(_SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX)
                if 16 + count * entry_sz > buf_size:
                    raise WorkerProbeError("handle_table_invalid")
                return buf, int(count)
            if unsigned == _STATUS_INFO_LENGTH_MISMATCH:
                buf_size = max(int(ret_len.value) + 1024 * 1024, buf_size * 2)
                continue
            raise WorkerProbeError("handle_query_failed")
        raise WorkerProbeError("handle_query_unstable")

    def _enumerate_process_windows(u32: Any, pid: int) -> list[WindowCandidate]:
        found: list[WindowCandidate] = []
        total_seen = 0
        hit_limit = False

        @_WNDENUMPROC
        def _cb(hwnd: int, _lparam: int) -> bool:
            nonlocal total_seen, hit_limit
            total_seen += 1
            if total_seen > MAX_WINDOWS:
                hit_limit = True
                return False
            if not u32.IsWindow(wt.HWND(hwnd)):
                return True
            win_pid = wt.DWORD(0)
            tid = u32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(win_pid))
            if int(win_pid.value) != pid or int(tid) <= 0:
                return True
            cls_buf = ctypes.create_unicode_buffer(256)
            if u32.GetClassNameW(wt.HWND(hwnd), cls_buf, 256) <= 0:
                return True
            cls_name = cls_buf.value
            if cls_name != "mmui::MainWindow" and not QT_WINDOW_CLASS_RE.fullmatch(cls_name):
                return True
            if u32.GetWindow(wt.HWND(hwnd), _GW_OWNER):
                return True
            ex_style = int(u32.GetWindowLongW(wt.HWND(hwnd), _GWL_EXSTYLE))
            if ex_style & _WS_EX_TOOLWINDOW:
                return True
            title_buf = ctypes.create_unicode_buffer(256)
            u32.GetWindowTextW(wt.HWND(hwnd), title_buf, 256)
            found.append(
                WindowCandidate(
                    hwnd=int(hwnd),
                    tid=int(tid),
                    window_class=cls_name,
                    title=title_buf.value,
                )
            )
            return True

        u32.EnumWindows(_cb, 0)
        if hit_limit:
            raise WorkerProbeError("window_limit")
        return found

    def _read_file_version(ver: Any, path: str) -> str:
        dummy = wt.DWORD(0)
        sz = ver.GetFileVersionInfoSizeW(path, ctypes.byref(dummy))
        if sz <= 0:
            raise WorkerProbeError("module_unverifiable")
        vbuf = (ctypes.c_ubyte * sz)()
        if not ver.GetFileVersionInfoW(path, 0, sz, vbuf):
            raise WorkerProbeError("module_unverifiable")
        pffi = ctypes.c_void_p()
        flen = wt.UINT(0)
        if not ver.VerQueryValueW(vbuf, "\\", ctypes.byref(pffi), ctypes.byref(flen)):
            raise WorkerProbeError("module_unverifiable")
        if not pffi.value or flen.value < ctypes.sizeof(_VS_FIXEDFILEINFO):
            raise WorkerProbeError("module_unverifiable")
        ffi = _VS_FIXEDFILEINFO.from_address(pffi.value)
        ms, ls = int(ffi.dwFileVersionMS), int(ffi.dwFileVersionLS)
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"

    def _hash_module_streaming(k32: Any, module_path: str) -> tuple[str, str]:
        if not os.path.isfile(module_path) or os.path.islink(module_path):
            raise WorkerProbeError("module_unverifiable")
        h_before = k32.CreateFileW(
            module_path,
            _FILE_READ_ATTRIBUTES,
            _FILE_SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if not h_before or h_before == _INVALID_HANDLE_VALUE:
            raise WorkerProbeError("module_unverifiable")
        try:
            id_before = _stat_file_handle(k32, h_before)
            canonical_path = _get_final_path(k32, h_before)
            if not canonical_path or not canonical_path.endswith("\\weixin.dll"):
                raise WorkerProbeError("module_unverifiable")
        finally:
            k32.CloseHandle(wt.HANDLE(h_before))

        hasher = hashlib.sha256()
        total = 0
        try:
            with open(module_path, "rb") as fh:
                while True:
                    chunk = fh.read(HASH_CHUNK_SIZE)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    total += len(chunk)
        except OSError:
            raise WorkerProbeError("module_unverifiable")

        h_after = k32.CreateFileW(
            module_path,
            _FILE_READ_ATTRIBUTES,
            _FILE_SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if not h_after or h_after == _INVALID_HANDLE_VALUE:
            raise WorkerProbeError("module_file_changed")
        try:
            id_after = _stat_file_handle(k32, h_after)
            canonical_after = _get_final_path(k32, h_after)
        finally:
            k32.CloseHandle(wt.HANDLE(h_after))

        if id_after != id_before or canonical_after != canonical_path or total != id_before[2]:
            raise WorkerProbeError("module_file_changed")
        return hasher.hexdigest(), os.path.realpath(module_path)

    def _find_weixin_module(k32: Any, ver: Any, pid: int, *, compute_hash: bool = True) -> ModuleSnapshot:
        snap = _INVALID_HANDLE_VALUE
        for _ in range(5):
            snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPMODULE | _TH32CS_SNAPMODULE32, pid)
            if snap and snap != _INVALID_HANDLE_VALUE:
                break
            if ctypes.get_last_error() == _ERROR_BAD_LENGTH:
                time.sleep(0.01)
                continue
            break
        if not snap or snap == _INVALID_HANDLE_VALUE:
            raise WorkerProbeError("module_snapshot_failed")
        matches: list[tuple[int, int, str]] = []
        count = 0
        try:
            entry = _MODULEENTRY32W()
            entry.dwSize = ctypes.sizeof(_MODULEENTRY32W)
            ok = k32.Module32FirstW(wt.HANDLE(snap), ctypes.byref(entry))
            while ok:
                count += 1
                if count > MAX_MODULES:
                    raise WorkerProbeError("module_limit")
                if entry.szModule.lower() == "weixin.dll":
                    base_addr = int(entry.modBaseAddr or 0)
                    img_size = int(entry.modBaseSize)
                    matches.append((base_addr, img_size, entry.szExePath))
                ok = k32.Module32NextW(wt.HANDLE(snap), ctypes.byref(entry))
        finally:
            k32.CloseHandle(wt.HANDLE(snap))

        if not matches:
            raise WorkerProbeError("module_not_found")
        if len(matches) > 1:
            raise WorkerProbeError("module_unverifiable")
        base_addr, img_size, raw_path = matches[0]
        if base_addr <= 0 or img_size <= 0 or img_size > 536_870_912:
            raise WorkerProbeError("module_unverifiable")

        version = _read_file_version(ver, raw_path)
        if not is_valid_wechat4_version(version):
            raise WorkerProbeError("module_version_unsupported")
        if compute_hash:
            file_sha256, real_path = _hash_module_streaming(k32, raw_path)
        else:
            file_sha256, real_path = "", os.path.realpath(raw_path)
        return ModuleSnapshot(
            name="Weixin.dll",
            version=version,
            file_sha256=file_sha256,
            base_address=hex(base_addr),
            image_size=img_size,
            module_path=real_path,
        )

    def probe_live_windows(
        account_id: str,
        db_storage_path: str,
        purpose: str,
        *,
        scan_budget_s: float = DEFAULT_SCAN_BUDGET_S,
        handle_cache: dict[tuple[str, str], str] | None = None,
    ) -> dict[str, Any]:
        """Run a full fail-closed OS handle + window + Weixin.dll probe on Windows x64."""
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise WorkerProbeError("platform_unsupported")
        if not is_valid_identifier(account_id):
            raise WorkerProbeError("account_invalid")
        if purpose not in ("message", "friend"):
            raise WorkerProbeError("database_purpose_invalid")

        deadline = time.monotonic() + max(1.0, float(scan_budget_s))
        ntdll, k32, u32, ver = _load_win32_apis()

        rel_paths = FRIEND_DB_FAMILIES if purpose == "friend" else MESSAGE_DB_FAMILIES
        probe_kind = (
            "active-friend-database-handles-candidate"
            if purpose == "friend"
            else "active-database-handles-candidate"
        )
        canonical_root, targets = _resolve_target_files(k32, db_storage_path, rel_paths)
        target_by_id: dict[tuple[int, int], TargetFileIdentity] = {
            (t.volume_serial, t.file_index): t for t in targets
        }

        weixin_pids = _enumerate_weixin_pids(k32)
        if not weixin_pids:
            raise WorkerProbeError("process_not_found")

        # Open candidate x64 Weixin.exe processes
        opened_procs: dict[int, tuple[int, str]] = {}
        access_denied = False
        try:
            for pid in weixin_pids:
                h_proc = k32.OpenProcess(_PROCESS_QUERY_INFORMATION | _PROCESS_DUP_HANDLE, False, pid)
                if not h_proc:
                    if ctypes.get_last_error() == _ERROR_ACCESS_DENIED:
                        access_denied = True
                    continue
                is_wow64 = wt.BOOL(0)
                if not k32.IsWow64Process(wt.HANDLE(h_proc), ctypes.byref(is_wow64)) or is_wow64.value:
                    k32.CloseHandle(wt.HANDLE(h_proc))
                    continue
                try:
                    started_at = _get_process_creation_filetime(k32, h_proc)
                except WorkerProbeError:
                    k32.CloseHandle(wt.HANDLE(h_proc))
                    continue
                opened_procs[pid] = (int(h_proc), started_at)

            if not opened_procs:
                raise WorkerProbeError("process_access_denied" if access_denied else "process_not_found")

            # Open sentinel handle to targets[0] in our own process so we discover the exact
            # kernel ObjectTypeIndex for File handles without querying non-file kernel objects.
            h_sentinel = k32.CreateFileW(
                targets[0].canonical_path,
                _FILE_READ_ATTRIBUTES,
                _FILE_SHARE_ALL,
                None,
                _OPEN_EXISTING,
                _FILE_ATTRIBUTE_NORMAL,
                None,
            )
            if not h_sentinel or h_sentinel == _INVALID_HANDLE_VALUE:
                raise WorkerProbeError("database_file_unverifiable")
            try:
                handle_buf, handle_count = _query_system_handles(ntdll)
                my_pid = os.getpid()
                entry_sz = ctypes.sizeof(_SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX)
                base_ptr = ctypes.addressof(handle_buf) + 16
                file_type_index: Optional[int] = None
                pid_handles: dict[int, list[tuple[int, int]]] = {pid: [] for pid in opened_procs}

                for idx in range(handle_count):
                    entry = _SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX.from_address(base_ptr + idx * entry_sz)
                    epid = int(entry.UniqueProcessId)
                    if epid == my_pid and int(entry.HandleValue) == int(h_sentinel):
                        file_type_index = int(entry.ObjectTypeIndex)
                    if epid in pid_handles:
                        pid_handles[epid].append((int(entry.HandleValue), int(entry.ObjectTypeIndex)))
            finally:
                k32.CloseHandle(wt.HANDLE(h_sentinel))

            if file_type_index is None:
                raise WorkerProbeError("handle_layout_unverifiable")

            cur_proc = int(k32.GetCurrentProcess())

            def _inspect_dup(dup_h: int) -> HandleQueryResult:
                try:
                    ft = int(k32.GetFileType(wt.HANDLE(dup_h)))
                    if ft != _FILE_TYPE_DISK:
                        return HandleQueryResult(ok=True, file_type=ft)
                    vol, fidx, _, _ = _stat_file_handle(k32, dup_h)
                    if (vol, fidx) not in target_by_id:
                        return HandleQueryResult(ok=True, file_type=ft, volume_serial=vol, file_index=fidx)
                    cpath = _get_final_path(k32, dup_h)
                    if not cpath:
                        return HandleQueryResult(
                            ok=False,
                            file_type=ft,
                            volume_serial=vol,
                            file_index=fidx,
                            error_code="file_path_unverifiable",
                        )
                    return HandleQueryResult(
                        ok=True,
                        file_type=ft,
                        volume_serial=vol,
                        file_index=fidx,
                        canonical_path=cpath,
                    )
                except WorkerProbeError as exc:
                    return HandleQueryResult(ok=False, error_code=exc.code)
                finally:
                    k32.CloseHandle(wt.HANDLE(dup_h))

            executor = BoundedHandleQueryExecutor(_inspect_dup)
            matched_by_pid: dict[int, dict[str, TargetFileIdentity]] = {}
            try:
                for pid, raw_handles in pid_handles.items():
                    file_handles = [hv for hv, oti in raw_handles if oti == file_type_index]
                    if len(file_handles) > MAX_FILE_HANDLES_PER_PROCESS:
                        raise WorkerProbeError("file_handle_limit")
                    h_proc = opened_procs[pid][0]
                    matched: dict[str, TargetFileIdentity] = {}
                    for hv in file_handles:
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise WorkerProbeError("scan_timeout")
                        dup = wt.HANDLE()
                        st = ntdll.NtDuplicateObject(
                            wt.HANDLE(h_proc),
                            wt.HANDLE(hv),
                            wt.HANDLE(cur_proc),
                            ctypes.byref(dup),
                            _FILE_READ_ATTRIBUTES,
                            0,
                            0,
                        )
                        if (st & 0xFFFFFFFF) != 0 or not dup.value:
                            continue
                        res = executor.inspect(int(dup.value), remaining_s=rem)
                        target = match_handle_to_target(res, target_by_id)
                        if target is None:
                            continue
                        matched[target.rel_path] = target
                        if len(matched) == len(targets):
                            break
                    if matched:
                        matched_by_pid[pid] = matched
            finally:
                executor.close()

            if not matched_by_pid:
                raise WorkerProbeError("no_active_databases")
            if len(matched_by_pid) > 1:
                raise WorkerProbeError("account_identity_ambiguous")

            matched_pid, matched_map = next(iter(matched_by_pid.items()))
            if len(matched_map) < len(targets):
                raise WorkerProbeError("database_families_incomplete")

            h_matched, started_at = opened_procs[matched_pid]
            windows = _enumerate_process_windows(u32, matched_pid)
            win = select_main_window(windows)
            mod = _find_weixin_module(k32, ver, matched_pid, compute_hash=True)

            # Re-verify process start time, window ownership, and module mapping post-hash
            if _get_process_creation_filetime(k32, h_matched) != started_at:
                raise WorkerProbeError("process_binding_changed")
            recheck_pid = wt.DWORD(0)
            recheck_tid = int(u32.GetWindowThreadProcessId(wt.HWND(win.hwnd), ctypes.byref(recheck_pid)))
            if not u32.IsWindow(wt.HWND(win.hwnd)) or int(recheck_pid.value) != matched_pid or recheck_tid != win.tid:
                raise WorkerProbeError("process_binding_changed")
            mod_after = _find_weixin_module(k32, ver, matched_pid, compute_hash=False)
            if mod_after.base_address != mod.base_address or mod_after.image_size != mod.image_size:
                raise WorkerProbeError("module_binding_changed")

            binding_sha256 = _compute_binding_sha256(
                account_id,
                probe_kind,
                matched_pid,
                started_at,
                canonical_root,
                list(matched_map.values()),
            )
            return {
                "protocol": PROTOCOL_VERSION,
                "probeKind": probe_kind,
                "activeDatabaseHandlesMatched": True,
                "nativeLoginVerified": False,
                "sendReady": False,
                "processId": matched_pid,
                "processStartedAtUtcFileTime": started_at,
                "windowHandle": str(win.hwnd),
                "windowThreadId": win.tid,
                "windowClass": win.window_class,
                "module": {
                    "name": mod.name,
                    "version": mod.version,
                    "fileSha256": mod.file_sha256,
                    "baseAddress": mod.base_address,
                    "imageSize": mod.image_size,
                    "modulePath": mod.module_path,
                },
                "bindingSha256": binding_sha256,
                "probedAtUtc": _utc_now_iso(),
            }
        finally:
            for h_proc, _ in opened_procs.values():
                k32.CloseHandle(wt.HANDLE(h_proc))
else:

    def probe_live_windows(
        account_id: str,
        db_storage_path: str,
        purpose: str,
        *,
        scan_budget_s: float = DEFAULT_SCAN_BUDGET_S,
        handle_cache: dict[tuple[str, str], str] | None = None,
    ) -> dict[str, Any]:
        raise WorkerProbeError("platform_unsupported")


# ---------------------------------------------------------------------------
# Stdin/Stdout JSON Protocol Loop
# ---------------------------------------------------------------------------
def handle_protocol_request(
    raw_line: str,
    *,
    request_count: int,
    probe_fn: Callable[[str, str, str], dict[str, Any]] = probe_live_windows,
) -> tuple[dict[str, Any], bool, bool]:
    """Process one single-line JSON request.

    Returns (response_obj, keep_alive_for_bind, force_exit_on_hung_thread).
    """
    if len(raw_line.encode("utf-8", "replace")) > MAX_REQUEST_BYTES:
        return {"id": "", "error": {"code": "request_too_large"}}, False, False

    try:
        req = json.loads(raw_line)
    except Exception:
        return {"id": "", "error": {"code": "invalid_request"}}, False, False

    if not isinstance(req, dict):
        return {"id": "", "error": {"code": "invalid_request"}}, False, False

    req_id = req.get("id")
    if not isinstance(req_id, str) or not req_id or len(req_id) > 128:
        return {"id": "", "error": {"code": "invalid_request"}}, False, False

    method = req.get("method")
    if method not in ("probe", "probeFriend", "bind"):
        return {"id": req_id, "error": {"code": "unsupported_operation"}}, False, False

    if method == "bind" and request_count > MAX_BIND_REQUESTS:
        return {"id": req_id, "error": {"code": "request_limit"}}, False, False

    params = req.get("params")
    if not isinstance(params, dict):
        return {"id": req_id, "error": {"code": "input_unverifiable"}}, False, False

    account_id = params.get("expectedAccountId")
    db_storage_path = params.get("expectedDbStoragePath")
    if not is_valid_identifier(account_id):
        return {"id": req_id, "error": {"code": "account_invalid"}}, False, False
    if not isinstance(db_storage_path, str) or not db_storage_path.strip():
        return {"id": req_id, "error": {"code": "input_unverifiable"}}, False, False

    if method == "probeFriend":
        purpose = "friend"
    elif method == "bind":
        raw_purpose = params.get("purpose", "message")
        if raw_purpose not in ("message", "friend"):
            return {"id": req_id, "error": {"code": "database_purpose_invalid"}}, False, False
        purpose = raw_purpose
    else:
        purpose = "message"

    try:
        result = probe_fn(account_id, db_storage_path, purpose)
        return {"id": req_id, "result": result}, (method == "bind"), False
    except WorkerProbeError as exc:
        keep_alive = method == "bind" and is_transient_helper_failure(exc.code) and exc.code != "scan_timeout"
        force_exit = exc.code == "scan_timeout"
        return {"id": req_id, "error": {"code": exc.code}}, keep_alive, force_exit
    except Exception:
        return {"id": req_id, "error": {"code": "probe_unverifiable"}}, False, False


def worker_main(argv: list[str] | None = None) -> int:
    """Entry point for isolated handle identity probe subprocess."""
    _ = argv
    request_count = 0
    stdin = sys.stdin
    stdout = sys.stdout

    while True:
        line = stdin.readline(MAX_REQUEST_BYTES + 2)
        if not line:
            return 0
        stripped = line.strip()
        if not stripped:
            continue
        request_count += 1
        response, keep_alive, force_exit = handle_protocol_request(
            stripped, request_count=request_count
        )
        stdout.write(json.dumps(response, ensure_ascii=True, separators=(",", ":")) + "\n")
        stdout.flush()
        if force_exit:
            os._exit(0)
        if not keep_alive:
            return 0


if __name__ == "__main__":
    sys.exit(worker_main(sys.argv[1:]))
