"""High-level native message sending service for WeChat 4.x (Frida native-hook edition).

Implements Spec Sections 4.5, 5, 6, 7.1, and 7.2:
- Process-wide shared ExclusiveActionQueue shared with NativeFriendService.
- Durable SQLite intent ledger with startup crash recovery and strict idempotency.
- Bounded transient retries ([4s, 10s], max 2) ONLY on proven `not_attempted`;
  NEVER auto-retries `outcome_unknown` / `needs_review`.
- Behavioral pacing (3s duplicate fence, 1.5s+jitter session cooldown, typing delay
  for multi-line bursts, bounded rolling 15/min & 120/hr caps).
- Dual-source send confirmation: correlates 7 Frida receipt hooks (`local_queued`,
  `server_accepted` / `rejected`) with decrypted DB snapshot observation
  (`local_outgoing_observed`).
- Multi-line sequence bursts with mid-sequence peer/owner interruption checks.
- Clean startup ledger recovery and shutdown driver invalidation/detach.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
import ctypes
import hashlib
import logging
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
import uuid

import psutil
from fastapi import HTTPException

from ..account_identity import (
    canonical_account_name,
    resolve_account_self_rowid,
    resolve_account_self_username,
)
from ..app_paths import get_output_dir
from ..chat_accounts import resolve_chat_account_context
from .. import chat_helpers as chat
from ..snapshot_registry import SnapshotRegistryError, snapshot_read_scope
from .driver import (
    BurstHandle,
    DriverCommitResult,
    DriverInspectResult,
    NativeFridaDriver,
    get_blocked_processes,
    get_native_driver,
)
from .errors import (
    ERR_NATIVE_ABI_UNSUPPORTED,
    ERR_NATIVE_ABI_UNVERIFIED,
    ERR_NATIVE_ACCOUNT_CHANGED,
    ERR_NATIVE_BUSY,
    ERR_NATIVE_IDENTITY_FAILED,
    ERR_NATIVE_PROCESS_QUARANTINED,
    ERR_NATIVE_SEND_REJECTED,
    ERR_NATIVE_SEND_UNKNOWN,
    ERR_NATIVE_UNAVAILABLE,
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
    NativeAccountChangedError,
    NativeBridgeError,
    NativeBusyError,
    NativeIdentityError,
    NativeProcessQuarantinedError,
    NativeSendRejectedError,
    NativeSendUnknownError,
    NativeUnavailableError,
    NativeValidationError,
    WeChatBridgeError,
    WeChatRateLimitExceededError,
)
from .ledger import (
    MAX_BOUNDED_RETRIES,
    TRANSIENT_RETRY_DELAYS_S,
    MessageReserveResult,
    NativeIntentLedger,
)
from .models import (
    MESSAGE_LEDGER_STATUSES,
    AbiStatusKind,
    ConfirmationKind,
    MessageLedgerEntry,
    MessageLedgerStatus,
    MessageReviewResolution,
    NativeCapabilities,
    NativeChannelStatus,
    NativeProbeReport,
    NativeReceiptEvent,
    NativeSendAction,
    NativeSendReceipt,
    VerifiedNativeBinding,
    compute_native_content_sha256,
    is_valid_identifier,
    is_valid_window_class,
    normalize_message_text,
    validate_intent_id,
    validate_native_send_payload,
    validate_review_note,
    validate_send_receipt,
)
from .pacing import (
    MessagePacingReservation,
    NativePacingController,
    get_pacing_controller,
)

logger = logging.getLogger(__name__)

_RETRYABLE_SEND_CODES: frozenset[str] = frozenset(
    {
        ERR_NATIVE_IDENTITY_FAILED,
        ERR_NATIVE_BUSY,
    }
)


# ---------------------------------------------------------------------------
# Process-Wide Shared Exclusive Action Queue (Message + Friend Operations)
# ---------------------------------------------------------------------------
class ExclusiveActionQueue:
    """Event-loop-agnostic exclusive lock shared by message and friend native ops."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._held = False
        self._waiters = 0

    @property
    def locked(self) -> bool:
        with self._cond:
            return self._held

    @property
    def waiter_count(self) -> int:
        with self._cond:
            return self._waiters

    @asynccontextmanager
    async def acquire(self, *, timeout_s: float | None = None) -> AsyncIterator[None]:
        cancelled = threading.Event()

        def _wait_acquire() -> bool:
            deadline = None if timeout_s is None else (time.monotonic() + max(0.0, float(timeout_s)))
            with self._cond:
                self._waiters += 1
                try:
                    while self._held:
                        if cancelled.is_set():
                            return False
                        if deadline is not None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                return False
                            wait_step = min(0.05, remaining)
                        else:
                            wait_step = 0.05
                        self._cond.wait(timeout=max(0.005, wait_step))
                    if cancelled.is_set():
                        return False
                    self._held = True
                    return True
                finally:
                    self._waiters -= 1

        wait_task = asyncio.create_task(asyncio.to_thread(_wait_acquire))
        try:
            acquired = await asyncio.shield(wait_task)
        except asyncio.CancelledError:
            cancelled.set()
            with self._cond:
                self._cond.notify_all()
            try:
                got = await wait_task
            except Exception:
                got = False
            if got:
                self._release()
            raise

        if not acquired:
            raise NativeBusyError(
                "原生操作队列正忙，等待超时，请稍后重试",
                stage="queue.timeout",
            )
        try:
            yield
        finally:
            self._release()

    def _release(self) -> None:
        with self._cond:
            self._held = False
            self._cond.notify(1)


_SHARED_QUEUE_LOCK = threading.Lock()
_SHARED_ACTION_QUEUE: Optional[ExclusiveActionQueue] = None


def get_shared_action_queue() -> ExclusiveActionQueue:
    """Return the process-wide shared exclusive action queue."""
    global _SHARED_ACTION_QUEUE
    with _SHARED_QUEUE_LOCK:
        if _SHARED_ACTION_QUEUE is None:
            _SHARED_ACTION_QUEUE = ExclusiveActionQueue()
        return _SHARED_ACTION_QUEUE


# ---------------------------------------------------------------------------
# Sequence Result & Non-Injecting Local Process Helpers
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NativeSequenceReceipt:
    """Result of a multi-line burst send with optional mid-sequence interruption."""

    account: str
    session: str
    completed: bool
    interrupted: bool
    interruption_reason: Optional[str] = None
    total_segments: int = 0
    sent_segments: tuple[NativeSendReceipt, ...] = ()
    remaining_segments: tuple[str, ...] = ()
    duration_ms: float = 0.0
    timestamp: float = 0.0

    @property
    def confirmation(self) -> Optional[ConfirmationKind]:
        if not self.sent_segments:
            return None
        if all(r.confirmation == "local_outgoing_observed" for r in self.sent_segments):
            return "local_outgoing_observed"
        if all(
            r.confirmation in ("server_accepted", "local_outgoing_observed")
            for r in self.sent_segments
        ):
            return "server_accepted"
        return None


@dataclass(frozen=True)
class _LightweightProcessSnapshot:
    running: bool
    pid: Optional[int]
    process_created_at: Optional[float]
    window_found: bool
    hwnd: Optional[int]
    tid: Optional[int]
    locked: bool
    wechat_version: Optional[str]


@dataclass(frozen=True)
class _CachedProbe:
    observed: _LightweightProcessSnapshot
    report: NativeProbeReport
    binding: VerifiedNativeBinding

    def matches_window(self, pid: int | None, created_at: float | None, hwnd: int | None, tid: int | None) -> bool:
        # A PID can be reused and multiple windows can belong to one process.
        before = self.observed
        return (
            before.running and before.window_found
            and before.process_created_at is not None and before.process_created_at == created_at
            and before.pid == self.binding.pid == pid
            and before.hwnd == self.binding.hwnd == hwnd
            and before.tid == self.binding.tid == tid
        )


def resolve_expected_native_account_id(account: str) -> Optional[str]:
    """Resolve the canonical WeChat wxid expected in Weixin.dll memory for *account*."""
    raw = str(account or "").strip()
    if not raw:
        return None
    canonical = canonical_account_name(raw)
    try:
        ctx = resolve_chat_account_context(raw)
        if ctx.account_dir.exists():
            resolved = canonical_account_name(resolve_account_self_username(ctx.account_dir))
            if resolved and is_valid_identifier(resolved) and "@" not in resolved:
                return resolved
        ctx_canonical = canonical_account_name(ctx.name)
        if ctx_canonical and is_valid_identifier(ctx_canonical) and "@" not in ctx_canonical:
            return ctx_canonical
    except Exception:
        pass
    if canonical and is_valid_identifier(canonical) and "@" not in canonical:
        return canonical
    return None


def _is_workstation_locked() -> bool:
    if sys.platform != "win32" or not hasattr(ctypes, "windll"):
        return False
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
        if not hdesk:
            return True
        user32.CloseDesktop(hdesk)
        return False
    except Exception:
        return False


def _find_wechat_main_processes() -> list[tuple[int, float, Optional[str]]]:
    """Locate running main Weixin.exe / WeChat.exe processes without UIA or injection."""
    candidates: list[tuple[int, int, float, Optional[str]]] = []
    for proc in psutil.process_iter(["pid", "name", "create_time"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name not in ("weixin.exe", "wechat.exe"):
                continue
            try:
                cmdline = proc.cmdline()
            except Exception:
                cmdline = []
            cmdline_str = " ".join(cmdline).lower() if cmdline else ""
            if "--type=" in cmdline_str:
                continue
            created = float(proc.info.get("create_time") or proc.create_time())
            exe_path: Optional[str] = None
            try:
                exe_path = proc.exe()
            except Exception:
                exe_path = None
            candidates.append((len(cmdline_str), int(proc.pid), created, exe_path))
        except Exception:
            continue
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [(pid, created, exe_path) for _, pid, created, exe_path in candidates]


_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080


def _create_win32_user32() -> Any:
    """Create a private Win32 user32 handle with Win64-safe signatures."""
    import ctypes.wintypes as wt

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    wnd_enum_proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    u32.EnumWindows.argtypes = [wnd_enum_proc, wt.LPARAM]
    u32.EnumWindows.restype = wt.BOOL
    u32.IsWindow.argtypes = [wt.HWND]
    u32.IsWindow.restype = wt.BOOL
    u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u32.GetWindowThreadProcessId.restype = wt.DWORD
    u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u32.GetClassNameW.restype = ctypes.c_int
    u32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    u32.GetWindow.restype = wt.HWND
    u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    u32.GetWindowLongW.restype = wt.LONG
    return u32


def _enum_main_windows_for_pid(pid: int, *, user32: Any = None) -> list[tuple[int, int]]:
    """Lightweight Win32 EnumWindows for WeChat 4.x main windows (zero UIA).

    Matches `mmui::MainWindow` or `^Qt[0-9]{3,8}QWindowIcon$` via `is_valid_window_class`
    and filters owned (`GW_OWNER`) and tool (`WS_EX_TOOLWINDOW`) windows to stay aligned
    with `identity_probe_worker.py`.
    """
    if user32 is None:
        if sys.platform != "win32" or not hasattr(ctypes, "WinDLL"):
            return []
        user32 = _create_win32_user32()

    import ctypes.wintypes as wt

    ranked: list[tuple[int, int, int]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    class_buf = ctypes.create_unicode_buffer(256)
    proc_id = wt.DWORD(0)

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if not hwnd or not user32.IsWindow(hwnd):
                return True
            proc_id.value = 0
            tid = int(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id)))
            if int(proc_id.value) != pid or tid <= 0:
                return True
            length = int(user32.GetClassNameW(hwnd, class_buf, 256))
            cls_name = class_buf.value[:length] if length > 0 else ""
            if not is_valid_window_class(cls_name):
                return True
            if user32.GetWindow(hwnd, _GW_OWNER):
                return True
            ex_style = int(user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            if ex_style & _WS_EX_TOOLWINDOW:
                return True
            priority = 0 if cls_name == "mmui::MainWindow" else 1
            ranked.append((priority, int(hwnd), tid))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        return []
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [(hwnd, tid) for _, hwnd, tid in ranked]


def _probe_lightweight_process() -> _LightweightProcessSnapshot:
    locked = _is_workstation_locked()
    procs = _find_wechat_main_processes()
    if not procs:
        return _LightweightProcessSnapshot(
            running=False,
            pid=None,
            process_created_at=None,
            window_found=False,
            hwnd=None,
            tid=None,
            locked=locked,
            wechat_version=None,
        )
    pid, created_at, _exe_path = procs[0]
    windows = _enum_main_windows_for_pid(pid)
    hwnd, tid = windows[0] if windows else (None, None)
    return _LightweightProcessSnapshot(
        running=True,
        pid=pid,
        process_created_at=created_at,
        window_found=hwnd is not None,
        hwnd=hwnd,
        tid=tid,
        locked=locked,
        wechat_version=None,
    )


def _matches_outgoing_content(row: sqlite3.Row, text: str, quote_server_id: Optional[str]) -> bool:
    local_type = int(row["local_type"])
    if quote_server_id:
        if local_type not in (49, 49 + (57 << 32)):
            return False
    elif local_type != 1:
        return False
    decoded = chat._decode_message_content(row["compressed"], row["message_content"])
    if quote_server_id:
        parsed = chat._parse_app_message(decoded)
        if (parsed.get("subType") != 57 or parsed.get("renderType") != "quote"
                or parsed.get("quoteServerId") != quote_server_id):
            return False
        decoded = parsed["content"]
    return normalize_message_text(decoded) == text


def _observe_outgoing_message_in_decrypted_db(
    account: str,
    username: str,
    *,
    text: str,
    local_id_raw: Optional[int] = None,
    server_message_id: Optional[str] = None,
    quote_server_id: Optional[str] = None,
    since_ts: int = 0,
) -> Optional[dict[str, Any]]:
    """Correlate one outgoing row in the latest published account snapshot."""
    expected_text = normalize_message_text(text)
    predicates = ["real_sender_id = ?", "local_id > 0", "server_id > 0"]
    params: list[Any] = []
    match_by = "outgoing_quote" if quote_server_id else "outgoing_text"
    if local_id_raw:
        predicates.append("local_id = ?")
        params.append(local_id_raw)
        match_by = "local_id"
    if server_message_id:
        predicates.append("server_id = ?")
        params.append(server_message_id)
        match_by = "server_id"
    else:
        if since_ts <= 0:
            return None
        predicates.append("create_time BETWEEN ? AND ?")
        params.extend((since_ts, int(time.time())))

    match = None
    # The HTTP request can still be pinned to the generation from before submission.
    with snapshot_read_scope(independent=True) as pins:
        pins.clear()
        ctx = resolve_chat_account_context(account, persist_source=False)
        for db_path in chat._iter_message_db_paths(ctx.account_dir):
            uri = db_path.resolve().as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                conn.text_factory = bytes
                table = chat._resolve_msg_table_name(conn, username)
                if not table:
                    continue
                quoted = chat._quote_ident(table)
                self_rowid, _ = resolve_account_self_rowid(conn, ctx.account_dir)
                cols = {chat._decode_sqlite_text(r[1]).lower() for r in conn.execute(f"PRAGMA table_info({quoted})")}
                if self_rowid is None or "real_sender_id" not in cols:
                    continue
                compressed = "compress_content" if "compress_content" in cols else "NULL"
                rows = conn.execute(
                    f"SELECT local_id, server_id, local_type, message_content, {compressed} AS compressed "
                    f"FROM {quoted} WHERE {' AND '.join(predicates)}",
                    (self_rowid, *params),
                )
                for row in rows:
                    if not server_message_id and not _matches_outgoing_content(row, expected_text, quote_server_id):
                        continue
                    if match is not None:
                        return None  # Ambiguous across rows or shards: keep manual review.
                    match = dict(source="decrypted_db", match_by=match_by, db=db_path.name,
                                 local_id=int(row["local_id"]), server_id=str(int(row["server_id"])))
    return match


async def _await_uninterruptible(
    fn: Callable[..., Any],
    *args: Any,
    on_cancel: Optional[Callable[[], None]] = None,
    **kwargs: Any,
) -> Any:
    """Run blocking driver work off the event loop and wait for completion if cancelled."""
    task = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            cancelled = True
            if on_cancel is not None:
                try:
                    on_cancel()
                except Exception:
                    pass
            if task.cancelled():
                raise
        except Exception:
            if cancelled:
                logger.exception("Native send worker failed while finishing a cancelled request")
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result


def _error_to_probe_report(
    exc: NativeBridgeError,
    snapshot: _LightweightProcessSnapshot,
) -> NativeProbeReport:
    abi_status: AbiStatusKind = "unknown"
    account_matched: Optional[bool] = None
    quarantined = False

    if exc.code == ERR_NATIVE_ABI_UNSUPPORTED:
        abi_status = "unsupported"
    elif exc.code == ERR_NATIVE_ABI_UNVERIFIED:
        abi_status = "unverified"
    elif exc.code == ERR_NATIVE_UNAVAILABLE:
        abi_status = "unavailable"
    elif exc.code == ERR_NATIVE_ACCOUNT_CHANGED:
        abi_status = "supported"
        account_matched = False
    elif exc.code == ERR_NATIVE_PROCESS_QUARANTINED:
        quarantined = True
    elif exc.code == ERR_NATIVE_IDENTITY_FAILED:
        account_matched = False

    return NativeProbeReport(
        running=snapshot.running,
        pid=snapshot.pid,
        window_found=snapshot.window_found,
        hwnd=snapshot.hwnd,
        locked=snapshot.locked,
        native=NativeChannelStatus(
            ready=False,
            wechat_version=snapshot.wechat_version,
            abi_status=abi_status,
            account_matched=account_matched,
            quarantined=quarantined,
            can_quote=False,
            can_mention_members=False,
            can_send_group=False,
            can_accept_friend=False,
            detail=exc.detail,
            error_code=exc.code,
        ),
    )


# ---------------------------------------------------------------------------
# NativeSendService
# ---------------------------------------------------------------------------
class NativeSendService:
    """Coordinated native text send service with pacing, ledger, and dual confirmation."""

    def __init__(
        self,
        *,
        driver: Optional[NativeFridaDriver] = None,
        ledger: Optional[NativeIntentLedger] = None,
        pacing: Optional[NativePacingController] = None,
        action_queue: Optional[ExclusiveActionQueue] = None,
        receipt_poll_interval_s: float = 0.08,
        receipt_timeout_s: float = 20.0,
        retry_delays_s: tuple[float, ...] = TRANSIENT_RETRY_DELAYS_S,
        max_retries: int = MAX_BOUNDED_RETRIES,
        sleep_fn: Optional[Callable[[float], Awaitable[None]]] = None,
        db_observer: Optional[Callable[..., Optional[dict[str, Any]]]] = None,
        process_probe: Optional[Callable[[], _LightweightProcessSnapshot]] = None,
    ) -> None:
        self._driver = driver
        self._explicit_ledger = ledger
        self._auto_ledger: Optional[NativeIntentLedger] = None
        self._ledger_lock = threading.Lock()
        self._pacing = pacing
        self._action_queue = action_queue
        self._receipt_poll_interval_s = max(0.005, float(receipt_poll_interval_s))
        self._receipt_timeout_s = max(0.05, float(receipt_timeout_s))
        self._retry_delays_s = tuple(float(d) for d in retry_delays_s)
        self._max_retries = min(MAX_BOUNDED_RETRIES, max(0, int(max_retries)))
        self._sleep = sleep_fn or asyncio.sleep
        self._db_observer = db_observer or _observe_outgoing_message_in_decrypted_db
        self._process_probe = process_probe or _probe_lightweight_process
        self._cache_lock = threading.Lock()
        self._last_probe_by_account: dict[str, _CachedProbe] = {}
        self._shutting_down = False

    @property
    def driver(self) -> NativeFridaDriver:
        return self._driver if self._driver is not None else get_native_driver()

    @property
    def ledger(self) -> NativeIntentLedger:
        if self._explicit_ledger is not None:
            return self._explicit_ledger
        expected_path = get_output_dir() / "native_send" / "ledger.sqlite3"
        with self._ledger_lock:
            if self._auto_ledger is None or self._auto_ledger.path != expected_path:
                self._auto_ledger = NativeIntentLedger(expected_path)
            return self._auto_ledger

    @property
    def pacing(self) -> NativePacingController:
        return self._pacing if self._pacing is not None else get_pacing_controller()

    @property
    def action_queue(self) -> ExclusiveActionQueue:
        return self._action_queue if self._action_queue is not None else get_shared_action_queue()

    # ------------------------------------------------------------------
    # Lifecycle Hooks (wired in api.py lifespan)
    # ------------------------------------------------------------------
    def recover_startup(self) -> dict[str, int]:
        """Recover interrupted submitted->outcome_unknown and queued->not_attempted intents."""
        self._shutting_down = False
        stats = self.ledger.recover_on_startup()
        if any(stats.values()):
            logger.warning("Native intent ledger startup recovery completed: %s", stats)
        return stats

    async def shutdown(self) -> None:
        """Invalidate driver epochs and safely drain/detach any active Frida sessions."""
        self._shutting_down = True
        with self._cache_lock:
            self._last_probe_by_account.clear()
        await asyncio.to_thread(self.driver.invalidate)

    # ------------------------------------------------------------------
    # Non-Injecting Status & Read-Only Probe (`dryProbe` + `friendDry`)
    # ------------------------------------------------------------------
    def probe_status(self, account: str | None = None) -> NativeProbeReport:
        """Return current channel status without injecting into Weixin.exe."""
        account_key = str(account or "").strip()
        with self._cache_lock:
            cached = self._last_probe_by_account.get(account_key)
        snap = self._process_probe()
        blocked = get_blocked_processes()
        pid_quarantined = bool(
            snap.pid is not None and any(b_pid == snap.pid for b_pid, _ in blocked)
        )

        if cached is not None:
            current = (
                snap.running and snap.window_found and not pid_quarantined
                and cached.matches_window(snap.pid, snap.process_created_at, snap.hwnd, snap.tid)
            )
            with self._cache_lock:
                # Do not overwrite the result of a newer check while this read was in progress.
                if self._last_probe_by_account.get(account_key) is not cached:
                    cached = None
                elif not current:
                    del self._last_probe_by_account[account_key]
                    cached = None

        if not snap.running:
            return NativeProbeReport(
                running=False,
                pid=None,
                window_found=False,
                hwnd=None,
                locked=snap.locked,
                native=NativeChannelStatus(
                    ready=False,
                    wechat_version=None,
                    abi_status="unknown",
                    account_matched=None,
                    quarantined=False,
                    can_quote=False,
                    can_mention_members=False,
                    can_send_group=False,
                    can_accept_friend=False,
                    detail="未检测到运行中的微信进程，请先启动 Windows 微信 4.x 客户端",
                ),
            )

        if pid_quarantined:
            return NativeProbeReport(
                running=True,
                pid=snap.pid,
                window_found=snap.window_found,
                hwnd=snap.hwnd,
                locked=snap.locked,
                native=NativeChannelStatus(
                    ready=False,
                    wechat_version=snap.wechat_version,
                    abi_status="unknown",
                    account_matched=None,
                    quarantined=True,
                    can_quote=False,
                    can_mention_members=False,
                    can_send_group=False,
                    can_accept_friend=False,
                    detail="上次原生会话清理未安全完成，当前微信进程已隔离，请重启微信客户端后恢复",
                    error_code=ERR_NATIVE_PROCESS_QUARANTINED,
                ),
            )

        if cached is not None and not snap.locked:
            return NativeProbeReport(
                running=True,
                pid=snap.pid,
                window_found=snap.window_found,
                hwnd=snap.hwnd,
                locked=snap.locked,
                native=cached.report.native,
                abi_recipe_id=cached.report.abi_recipe_id,
            )

        return NativeProbeReport(
            running=True,
            pid=snap.pid,
            window_found=snap.window_found,
            hwnd=snap.hwnd,
            locked=snap.locked,
            native=NativeChannelStatus(
                ready=False,
                wechat_version=snap.wechat_version,
                abi_status="unknown",
                account_matched=None,
                quarantined=False,
                can_quote=False,
                can_mention_members=False,
                can_send_group=False,
                can_accept_friend=False,
                detail="检测到微信进程，请点击“检测原生发送通道（不发消息）”完成只读自检",
            ),
        )

    def list_native_bindings(self, account: str | None = None) -> list[dict[str, Any]]:
        """List running WeChat process/window candidates for auto-reply binding (zero UIA)."""
        procs = _find_wechat_main_processes()
        account_key = str(account or "").strip()
        with self._cache_lock:
            cached = self._last_probe_by_account.get(account_key)

        out: list[dict[str, Any]] = []
        for pid, created_at, _exe in procs:
            windows = _enum_main_windows_for_pid(pid)
            for hwnd, tid in windows:
                binding = None
                if cached and cached.report.native.account_matched and cached.matches_window(pid, created_at, hwnd, tid):
                    binding = cached.binding
                out.append(
                    {
                        "pid": pid,
                        "process_created_at": created_at,
                        "hwnd": hwnd,
                        "tid": tid,
                        "module_sha256": binding.module_sha256 if binding else "",
                        "native_account_id": binding.native_account_id if binding else "",
                        "wechat_version": binding.wechat_version if binding else "",
                    }
                )
        return out

    async def probe_native(
        self,
        account: str | None = None,
        *,
        include_friend: bool = True,
        expected_db_storage_path: str | None = None,
    ) -> NativeProbeReport:
        """Execute read-only native self-test (`dryProbe` + optional `friendDry`).

        Zero messages sent and zero friends accepted.
        """
        resolved_account = str(account or "").strip()
        if not resolved_account:
            try:
                resolved_account = resolve_chat_account_context(None).name
            except Exception:
                snap = self._process_probe()
                return NativeProbeReport(
                    running=snap.running,
                    pid=snap.pid,
                    window_found=snap.window_found,
                    hwnd=snap.hwnd,
                    locked=snap.locked,
                    native=NativeChannelStatus(
                        ready=False,
                        wechat_version=snap.wechat_version,
                        abi_status="unknown",
                        account_matched=None,
                        quarantined=False,
                        detail="尚未选择或解密微信账号，请先选择账号后再执行只读自检",
                    ),
                )

        if not is_valid_identifier(resolved_account):
            raise NativeValidationError("账号标识格式无效")

        expected_native = resolve_expected_native_account_id(resolved_account)
        async with self.action_queue.acquire():
            snap = await asyncio.to_thread(self._process_probe)
            try:
                result: DriverInspectResult = await _await_uninterruptible(
                    self.driver.inspect,
                    resolved_account,
                    expected_db_storage_path=expected_db_storage_path,
                    expected_native_account_id=expected_native,
                    include_friend=include_friend,
                )
            except NativeBridgeError as exc:
                report = _error_to_probe_report(exc, snap)
                with self._cache_lock:
                    self._last_probe_by_account.pop(resolved_account, None)
                return report

            binding = result.binding
            matched = (
                expected_native is None
                or not binding.native_account_id
                or binding.native_account_id == expected_native
            )
            detail_parts = [f"WeChat {binding.wechat_version} 只读自检通过（未发送任何消息）"]
            if include_friend and not result.friend_ready and result.friend_detail:
                detail_parts.append(f"好友通过暂不可用：{result.friend_detail}")
            report = NativeProbeReport(
                running=True,
                pid=binding.pid,
                window_found=binding.hwnd > 0,
                hwnd=binding.hwnd if binding.hwnd > 0 else snap.hwnd,
                locked=snap.locked,
                native=NativeChannelStatus(
                    ready=bool(matched),
                    wechat_version=binding.wechat_version,
                    abi_status="supported",
                    account_matched=matched,
                    quarantined=False,
                    can_quote=binding.capabilities.can_quote,
                    can_mention_members=binding.capabilities.can_mention_members,
                    can_send_group=binding.capabilities.can_send_group,
                    can_accept_friend=bool(result.friend_ready and matched),
                    detail="；".join(detail_parts),
                    error_code=None if matched else ERR_NATIVE_ACCOUNT_CHANGED,
                ),
                abi_recipe_id=result.abi_recipe_id,
                duration_ms=result.duration_ms,
            )
            with self._cache_lock:
                # A client can change accounts without replacing its main window.
                for owner, previous in tuple(self._last_probe_by_account.items()):
                    if previous.binding.pid == binding.pid and previous.binding.hwnd == binding.hwnd:
                        del self._last_probe_by_account[owner]
                self._last_probe_by_account[resolved_account] = _CachedProbe(snap, report, binding)
            return report

    # ------------------------------------------------------------------
    # Single Message Native Send (with Bounded Transient Retry on not_attempted)
    # ------------------------------------------------------------------
    async def send_text(
        self,
        *,
        account: str,
        username: str,
        content: str,
        intent_id: str | None = None,
        action: NativeSendAction | None = None,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
        verify_before_submit: Optional[Callable[[], None]] = None,
        persist_submission_callback: Optional[Callable[[], None]] = None,
        check_before_send: Optional[Callable[[], Awaitable[None]]] = None,
        observe_local_db: bool = True,
    ) -> NativeSendReceipt:
        """Send one text (or quote/mention) message via native Frida hook.

        - Validates payload and hard-blocks `notify@all` at entry boundary.
        - Reserves durable intent in SQLite ledger (never auto-resends `outcome_unknown`).
        - Applies bounded retries ([4s, 10s], max 2) ONLY on proven `not_attempted`
          transient errors (`WECHAT_NATIVE_IDENTITY_FAILED`, `WECHAT_NATIVE_BUSY`).
        """
        acct = str(account or "").strip()
        recipient = str(username or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("发送账号标识无效")
        validated_intent_id = validate_intent_id(intent_id)
        validate_native_send_payload(recipient, content, action)

        started = time.monotonic()
        content_sha = compute_native_content_sha256(content, action)
        expected_native = (
            expected_native_account_id
            if expected_native_account_id is not None
            else resolve_expected_native_account_id(acct)
        )

        # 1. Reserve durable intent (blocks outcome_unknown/needs_review immediately!)
        reserve: MessageReserveResult = self.ledger.reserve_message_intent(
            account=acct,
            recipient=recipient,
            content_sha256=content_sha,
            intent_id=validated_intent_id,
        )
        if reserve.already_completed:
            existing = reserve.entry
            return NativeSendReceipt(
                success=True,
                account=acct,
                session=recipient,
                operation_id=existing.operation_id,
                intent_id=existing.intent_id,
                content_length=len(content),
                duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                timestamp=existing.updated_at or time.time(),
                confirmation=existing.confirmation,
                server_message_id=existing.server_message_id,
                local_id=existing.local_id_raw,
                status=existing.status,
                evidence={"idempotent_replay": True, "status": existing.status},
            )

        entry = reserve.entry
        attempt_idx = 0

        while True:
            if attempt_idx > 0:
                delay_s = self._retry_delays_s[min(attempt_idx - 1, len(self._retry_delays_s) - 1)]
                await self._sleep(delay_s)
                entry = self.ledger.requeue_message_for_retry(acct, entry.intent_id)

            try:
                return await self._execute_single_attempt(
                    entry=entry,
                    account=acct,
                    recipient=recipient,
                    content=content,
                    content_sha=content_sha,
                    action=action,
                    expected_db_storage_path=expected_db_storage_path,
                    expected_native_account_id=expected_native,
                    verify_before_submit=verify_before_submit,
                    persist_submission_callback=persist_submission_callback,
                    check_before_send=check_before_send,
                    observe_local_db=observe_local_db,
                    started_monotonic=started,
                )
            except NativeBridgeError as exc:
                # Hard rule: NEVER retry once submitted or on outcome_unknown / needs_review!
                current_row = self.ledger.get_message(entry.operation_id)
                not_attempted_safe = (
                    current_row is not None
                    and current_row.status == "not_attempted"
                    and not current_row.attempted
                    and not current_row.needs_review
                )
                can_retry = (
                    not_attempted_safe
                    and not self._shutting_down
                    and exc.retryable
                    and exc.code in _RETRYABLE_SEND_CODES
                    and not exc.submission_attempted
                    and not exc.needs_review
                    and attempt_idx < self._max_retries
                )
                if not can_retry:
                    raise
                attempt_idx += 1
                logger.warning(
                    "Transient pre-commit native failure (%s); scheduling bounded retry %d/%d",
                    exc.code,
                    attempt_idx,
                    self._max_retries,
                )

    async def _execute_single_attempt(
        self,
        *,
        entry: MessageLedgerEntry,
        account: str,
        recipient: str,
        content: str,
        content_sha: str,
        action: NativeSendAction | None,
        expected_db_storage_path: str | None,
        expected_native_account_id: str | None,
        verify_before_submit: Optional[Callable[[], None]],
        persist_submission_callback: Optional[Callable[[], None]],
        check_before_send: Optional[Callable[[], Awaitable[None]]],
        observe_local_db: bool,
        started_monotonic: float,
    ) -> NativeSendReceipt:
        pacing_res: Optional[MessagePacingReservation] = None
        persisted_ref = [False]
        burst: Optional[BurstHandle] = None

        try:
            # Reserve behavioral pacing before entering exclusive action queue
            try:
                pacing_res = self.pacing.reserve_message(
                    account,
                    recipient,
                    content,
                    action=action,
                    content_sha256=content_sha,
                )
            except WeChatBridgeError as exc:
                self._safe_mark_not_attempted(entry.operation_id, exc.code)
                raise

            async with self.action_queue.acquire():
                if verify_before_submit is not None:
                    verify_before_submit()
                if check_before_send is not None:
                    await check_before_send()

                burst = await _await_uninterruptible(
                    self.driver.open_burst,
                    account,
                    expected_db_storage_path=expected_db_storage_path,
                    expected_native_account_id=expected_native_account_id,
                )
                self._assert_native_account_matches(burst.binding, expected_native_account_id)

                try:
                    return await self._send_item_in_burst(
                        burst=burst,
                        entry=entry,
                        account=account,
                        recipient=recipient,
                        content=content,
                        action=action,
                        pacing_res=pacing_res,
                        verify_before_submit=verify_before_submit,
                        persist_submission_callback=persist_submission_callback,
                        observe_local_db=observe_local_db,
                        started_monotonic=started_monotonic,
                        persisted_ref=persisted_ref,
                    )
                finally:
                    close_ok = await _await_uninterruptible(self.driver.close_burst, burst)
                    if not close_ok:
                        logger.error(
                            "Native burst drain/close reported unsafe lifecycle for operation %s",
                            entry.operation_id,
                        )
        except asyncio.CancelledError:
            row = self.ledger.get_message(entry.operation_id)
            if row is not None and row.status == "submitted":
                self._safe_mark_outcome_unknown(entry.operation_id, "CANCELLED_AFTER_SUBMIT")
                if pacing_res is not None:
                    self.pacing.retain_outcome_unknown(pacing_res)
            elif row is not None and row.status == "queued":
                self._safe_mark_not_attempted(entry.operation_id, "CANCELLED_BEFORE_SUBMIT")
                if pacing_res is not None:
                    self.pacing.rollback_not_attempted(pacing_res)
            raise
        except NativeSendRejectedError:
            raise
        except NativeSendUnknownError:
            if pacing_res is not None:
                self.pacing.retain_outcome_unknown(pacing_res)
            raise
        except BaseException as exc:
            row = self.ledger.get_message(entry.operation_id)
            code = getattr(exc, "code", ERR_NATIVE_SEND_UNKNOWN if persisted_ref[0] else ERR_NATIVE_UNAVAILABLE)
            if row is not None and row.status == "submitted":
                self._safe_mark_outcome_unknown(entry.operation_id, code)
                if pacing_res is not None:
                    self.pacing.retain_outcome_unknown(pacing_res)
                if isinstance(exc, NativeSendUnknownError):
                    raise
                raise NativeSendUnknownError(
                    "消息已进入原生提交阶段，但后续处理发生异常，结果不确定且禁止自动重发，请人工核对",
                    stage="service.post_submit",
                ) from exc
            if row is not None and row.status == "queued":
                self._safe_mark_not_attempted(entry.operation_id, code)
                if pacing_res is not None:
                    self.pacing.rollback_not_attempted(pacing_res)
            raise

    # ------------------------------------------------------------------
    # Multi-Line Sequence Burst (AutoReply / Rich Multi-Message Flow)
    # ------------------------------------------------------------------
    async def send_sequence(
        self,
        *,
        account: str,
        username: str,
        segments: list[str],
        intent_prefix: str | None = None,
        first_action: NativeSendAction | None = None,
        segment_actions: list[NativeSendAction | None] | None = None,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
        verify_before_submit: Optional[Callable[[], None]] = None,
        persist_submission_callback: Optional[Callable[[int, str], None]] = None,
        check_before_send: Optional[Callable[[], Awaitable[None]]] = None,
        check_interruption: Optional[Callable[[int, list[NativeSendReceipt]], Awaitable[Optional[str]]]] = None,
        observe_local_db: bool = True,
    ) -> NativeSequenceReceipt:
        """Send a sequence of 1..N text lines in a single native burst session.

        Between lines `k > 0`:
        1. Applies simulated typing delay (`clamp(chars * 45ms, 600ms, 3500ms) +/-25%` CSPRNG jitter).
        2. Invokes `check_interruption(k, sent_receipts)` to check if a new peer message or
           manual owner outgoing message arrived in the session; if so, stops immediately and
           returns exact segment progress without sending remaining lines.
        """
        acct = str(account or "").strip()
        recipient = str(username or "").strip()
        if not is_valid_identifier(acct):
            raise NativeValidationError("发送账号标识无效")
        if not isinstance(segments, list) or not segments:
            raise NativeValidationError("序列发送至少需要一条非空消息")

        if segment_actions is None:
            segment_actions = [first_action] + [None] * (len(segments) - 1)
        elif first_action is not None or len(segment_actions) != len(segments):
            raise NativeValidationError("连发消息与分段操作不匹配")
        else:
            # Keep the validated order stable across waits in the shared queue.
            segment_actions = segment_actions.copy()
        cleaned_segments: list[str] = []
        for seg, seg_action in zip(segments, segment_actions, strict=True):
            if seg_action is not None and not isinstance(seg_action, NativeSendAction):
                raise NativeValidationError("无效的连发分段操作")
            validate_native_send_payload(recipient, seg, seg_action)
            cleaned_segments.append(seg)

        started = time.monotonic()
        base_intent = (intent_prefix or "").strip() or str(uuid.uuid4())
        expected_native = (
            expected_native_account_id
            if expected_native_account_id is not None
            else resolve_expected_native_account_id(acct)
        )
        sent_receipts: list[NativeSendReceipt] = []

        async with self.action_queue.acquire():
            if verify_before_submit is not None:
                verify_before_submit()
            if check_before_send is not None:
                await check_before_send()

            burst = await _await_uninterruptible(
                self.driver.open_burst,
                acct,
                expected_db_storage_path=expected_db_storage_path,
                expected_native_account_id=expected_native,
            )
            self._assert_native_account_matches(burst.binding, expected_native)

            try:
                for idx, seg_text in enumerate(cleaned_segments):
                    seg_action = segment_actions[idx]
                    try:
                        if idx > 0:
                            typing_delay = self.pacing.compute_typing_delay_s(seg_text)
                            if typing_delay > 0:
                                await self._sleep(typing_delay)
                            if check_interruption is not None:
                                reason = await check_interruption(idx, list(sent_receipts))
                                if reason:
                                    return NativeSequenceReceipt(
                                        account=acct,
                                        session=recipient,
                                        completed=False,
                                        interrupted=True,
                                        interruption_reason=str(reason),
                                        total_segments=len(cleaned_segments),
                                        sent_segments=tuple(sent_receipts),
                                        remaining_segments=tuple(cleaned_segments[idx:]),
                                        duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                                        timestamp=time.time(),
                                    )
                            # Re-verify handle binding + live in-memory account between lines
                            await _await_uninterruptible(self.driver.inspect_burst, burst)

                        seg_intent_id = f"{base_intent}:{idx}" if len(cleaned_segments) > 1 else base_intent
                        seg_sha = compute_native_content_sha256(seg_text, seg_action)
                        reserve = self.ledger.reserve_message_intent(
                            account=acct,
                            recipient=recipient,
                            content_sha256=seg_sha,
                            intent_id=seg_intent_id,
                        )
                        if reserve.already_completed:
                            existing = reserve.entry
                            sent_receipts.append(
                                NativeSendReceipt(
                                    success=True,
                                    account=acct,
                                    session=recipient,
                                    operation_id=existing.operation_id,
                                    intent_id=existing.intent_id,
                                    content_length=len(seg_text),
                                    duration_ms=0.0,
                                    timestamp=existing.updated_at or time.time(),
                                    confirmation=existing.confirmation,
                                    server_message_id=existing.server_message_id,
                                    local_id=existing.local_id_raw,
                                    status=existing.status,
                                    evidence={"idempotent_replay": True, "segment_index": idx},
                                )
                            )
                            continue

                        seg_entry = reserve.entry
                        pacing_res: Optional[MessagePacingReservation] = None
                        try:
                            # For k > 0 inside a multi-line burst, wait out any remaining
                            # session cooldown if typing delay was slightly shorter than cooldown.
                            pacing_res = await self._reserve_segment_pacing(
                                account=acct,
                                recipient=recipient,
                                text=seg_text,
                                action=seg_action,
                                content_sha=seg_sha,
                                allow_cooldown_wait=(idx > 0),
                            )
                        except BaseException as exc:
                            code = getattr(exc, "code", "CANCELLED_BEFORE_SUBMIT")
                            self._safe_mark_not_attempted(seg_entry.operation_id, code)
                            raise

                        seg_persist_cb = (
                            (lambda i=idx, op_id=seg_entry.operation_id: persist_submission_callback(i, op_id))
                            if persist_submission_callback is not None
                            else None
                        )
                        try:
                            receipt = await self._send_item_in_burst(
                                burst=burst,
                                entry=seg_entry,
                                account=acct,
                                recipient=recipient,
                                content=seg_text,
                                action=seg_action,
                                pacing_res=pacing_res,
                                verify_before_submit=verify_before_submit,
                                persist_submission_callback=seg_persist_cb,
                                observe_local_db=observe_local_db,
                                started_monotonic=time.monotonic(),
                                persisted_ref=[False],
                            )
                        except BaseException as exc:
                            row = self.ledger.get_message(seg_entry.operation_id)
                            code = getattr(exc, "code", ERR_NATIVE_SEND_UNKNOWN)
                            if row is not None and row.status == "submitted":
                                self._safe_mark_outcome_unknown(seg_entry.operation_id, code)
                                self.pacing.retain_outcome_unknown(pacing_res)
                            elif row is not None and row.status == "queued":
                                self._safe_mark_not_attempted(seg_entry.operation_id, code)
                                self.pacing.rollback_not_attempted(pacing_res)
                            raise
                        # A contradictory receipt must stop the burst before the next bubble.
                        validate_send_receipt(receipt, account=acct, session=recipient,
                                              content=seg_text, intent_id=seg_intent_id)
                        sent_receipts.append(receipt)
                    except BaseException as exc:
                        # Always attach partial progress whenever any step aborts segment `idx`
                        # (including inspect_burst, reserve_message_intent, pacing, or commit).
                        if not hasattr(exc, "sent_segments"):
                            setattr(exc, "sent_segments", tuple(sent_receipts))
                        if not hasattr(exc, "failed_segment_index"):
                            setattr(exc, "failed_segment_index", idx)
                        raise
            finally:
                close_ok = await _await_uninterruptible(self.driver.close_burst, burst)
                if not close_ok:
                    logger.error("Native sequence burst drain/close reported unsafe lifecycle")

        return NativeSequenceReceipt(
            account=acct,
            session=recipient,
            completed=True,
            interrupted=False,
            interruption_reason=None,
            total_segments=len(cleaned_segments),
            sent_segments=tuple(sent_receipts),
            remaining_segments=(),
            duration_ms=round((time.monotonic() - started) * 1000.0, 2),
            timestamp=time.time(),
        )

    async def _reserve_segment_pacing(
        self,
        *,
        account: str,
        recipient: str,
        text: str,
        action: NativeSendAction | None,
        content_sha: str,
        allow_cooldown_wait: bool,
    ) -> MessagePacingReservation:
        for _ in range(3):
            try:
                return self.pacing.reserve_message(
                    account,
                    recipient,
                    text,
                    action=action,
                    content_sha256=content_sha,
                )
            except WeChatRateLimitExceededError as exc:
                if not allow_cooldown_wait or "冷却" not in exc.detail:
                    raise
                await self._sleep(0.5)
        return self.pacing.reserve_message(
            account,
            recipient,
            text,
            action=action,
            content_sha256=content_sha,
        )

    # ------------------------------------------------------------------
    # Internal Burst Item Submission + Dual-Source Receipt Confirmation
    # ------------------------------------------------------------------
    async def _send_item_in_burst(
        self,
        *,
        burst: BurstHandle,
        entry: MessageLedgerEntry,
        account: str,
        recipient: str,
        content: str,
        action: NativeSendAction | None,
        pacing_res: MessagePacingReservation,
        verify_before_submit: Optional[Callable[[], None]],
        persist_submission_callback: Optional[Callable[[], None]],
        observe_local_db: bool,
        started_monotonic: float,
        persisted_ref: list[bool],
    ) -> NativeSendReceipt:
        submit_wall_ts = int(time.time())
        assoc_id = await _await_uninterruptible(
            self.driver.prepare,
            burst,
            operation_id=entry.operation_id,
            recipient=recipient,
            text=content,
            action=action,
        )

        def _before_commit_guard() -> None:
            if verify_before_submit is not None:
                verify_before_submit()
            self.ledger.persist_submission(entry.operation_id)
            persisted_ref[0] = True
            if persist_submission_callback is not None:
                persist_submission_callback()

        commit_res: DriverCommitResult = await _await_uninterruptible(
            self.driver.commit,
            burst,
            entry.operation_id,
            before_commit_guard=_before_commit_guard,
        )

        if commit_res.submission == "not_attempted":
            if not persisted_ref[0]:
                self._safe_mark_not_attempted(
                    entry.operation_id,
                    commit_res.native_code or ERR_NATIVE_IDENTITY_FAILED,
                )
                self.pacing.rollback_not_attempted(pacing_res)
                if commit_res.native_code in ("RUNTIME_ACCOUNT_CHANGED", "NATIVE_ACCOUNT_CHANGED"):
                    raise NativeAccountChangedError(
                        stage=commit_res.stage,
                        native_code=commit_res.native_code,
                    )
                raise NativeIdentityError(
                    "消息在进入原生提交前中止（未发送）",
                    stage=commit_res.stage,
                    native_code=commit_res.native_code,
                    retryable=True,
                )
            # Already persisted `submitted`: stay fail-closed (never revert submitted -> not_attempted)
            self._safe_mark_outcome_unknown(
                entry.operation_id,
                commit_res.native_code or ERR_NATIVE_SEND_UNKNOWN,
            )
            self.pacing.retain_outcome_unknown(pacing_res)
            raise NativeSendUnknownError(
                "提交意图已持久化但原生执行未确认，已标记待核对并禁止自动重发",
                stage=commit_res.stage,
                native_code=commit_res.native_code,
            )

        if commit_res.submission != "call_completed":
            self._safe_mark_outcome_unknown(
                entry.operation_id,
                commit_res.native_code or ERR_NATIVE_SEND_UNKNOWN,
            )
            self.pacing.retain_outcome_unknown(pacing_res)
            raise NativeSendUnknownError(
                stage=commit_res.stage,
                native_code=commit_res.native_code,
            )

        effective_assoc_id = commit_res.association_id or assoc_id
        return await self._confirm_receipts(
            burst=burst,
            entry=entry,
            account=account,
            recipient=recipient,
            content=content,
            quote_server_id=action.quote.server_id if action and action.quote else None,
            association_id=effective_assoc_id,
            pacing_res=pacing_res,
            observe_local_db=observe_local_db,
            submit_wall_ts=submit_wall_ts,
            started_monotonic=started_monotonic,
        )

    async def _confirm_receipts(
        self,
        *,
        burst: BurstHandle,
        entry: MessageLedgerEntry,
        account: str,
        recipient: str,
        content: str,
        quote_server_id: Optional[str],
        association_id: Optional[str],
        pacing_res: MessagePacingReservation,
        observe_local_db: bool,
        submit_wall_ts: int,
        started_monotonic: float,
    ) -> NativeSendReceipt:
        op_id = entry.operation_id

        async def observe(local_id=None, server_id=None):
            return await asyncio.to_thread(
                self._db_observer, account, recipient, text=content, since_ts=submit_wall_ts,
                quote_server_id=quote_server_id, local_id_raw=local_id, server_message_id=server_id,
            )

        # Branch A: Receipt hooks not supported on this burst -> acknowledge + DB observation
        if not burst.receipt_tracking or not association_id:
            await _await_uninterruptible(self.driver.acknowledge_burst, burst, op_id)
            db_match = await observe() if observe_local_db else None
            if db_match is not None:
                server_id = db_match.get("server_id")
                local_id = db_match.get("local_id")
                self.ledger.mark_message_local_outgoing_observed(
                    op_id,
                    server_message_id=server_id,
                    local_id_raw=local_id,
                )
                return NativeSendReceipt(
                    success=True,
                    account=account,
                    session=recipient,
                    operation_id=op_id,
                    intent_id=entry.intent_id,
                    content_length=len(content),
                    duration_ms=round((time.monotonic() - started_monotonic) * 1000.0, 2),
                    timestamp=time.time(),
                    confirmation="local_outgoing_observed",
                    server_message_id=server_id,
                    local_id=local_id,
                    status="local_outgoing_observed",
                    evidence={"status": "local_outgoing_observed", "db_match": db_match},
                )
            self._safe_mark_outcome_unknown(op_id, ERR_NATIVE_SEND_UNKNOWN)
            self.pacing.retain_outcome_unknown(pacing_res)
            raise NativeSendUnknownError(
                "原生回执通道不可用且本地快照未观察到出站记录，请人工核对，禁止自动重发",
                stage="receipt.no_observer",
            )

        # Branch B: 7-hook receipt polling + optional decrypted DB confirmation
        deadline = time.monotonic() + self._receipt_timeout_s
        local_queued_seen = False
        released = False
        local_id_raw: Optional[int] = None
        last_queued_event: Optional[NativeReceiptEvent] = None

        while True:
            events: list[NativeReceiptEvent] = await _await_uninterruptible(
                self.driver.poll_receipts,
                burst,
                op_id,
            )

            for ev in events:
                if ev.local_id_raw is not None and ev.local_id_raw > 0:
                    local_id_raw = ev.local_id_raw

                if ev.kind == "local_queued" and not local_queued_seen:
                    local_queued_seen = True
                    last_queued_event = ev
                    self.ledger.record_local_queued(
                        op_id,
                        local_id_raw=local_id_raw,
                        metadata_update={"receipt_queued_seq": ev.sequence},
                    )
                    if not released:
                        await _await_uninterruptible(
                            self.driver.release_invocation,
                            burst,
                            op_id,
                            association_id=ev.association_id,
                            credential_sha256=ev.credential_sha256,
                        )
                        released = True

                if ev.kind == "business_result":
                    if ev.outcome == "accepted":
                        server_msg_id = ev.server_message_id
                        self.ledger.mark_message_server_accepted(
                            op_id,
                            server_message_id=server_msg_id,
                            local_id_raw=local_id_raw,
                            metadata_update={
                                "base_code": ev.base_code,
                                "item_code": ev.item_code,
                            },
                        )
                        if released:
                            await _await_uninterruptible(
                                self.driver.settle_receipt,
                                burst,
                                op_id,
                                association_id=association_id,
                                outcome="accepted",
                            )
                        confirmation: ConfirmationKind = "server_accepted"
                        final_status = "server_accepted"
                        evidence: dict[str, Any] = {
                            "status": "server_accepted",
                            "local_queued": local_queued_seen,
                            "local_id_raw": local_id_raw,
                            "server_message_id": server_msg_id,
                            "base_code": ev.base_code,
                            "item_code": ev.item_code,
                        }
                        if observe_local_db:
                            try:
                                db_match = await observe(local_id_raw, server_msg_id)
                            except (HTTPException, SnapshotRegistryError, OSError, sqlite3.Error, ValueError) as exc:
                                # A secondary read failure cannot undo a recorded server acceptance.
                                evidence["snapshot_error"] = type(exc).__name__
                                logger.error("Snapshot verification failed after server acceptance: %s", type(exc).__name__)
                                db_match = None
                            if db_match is not None:
                                self.ledger.mark_message_local_outgoing_observed(
                                    op_id,
                                    server_message_id=server_msg_id or db_match.get("server_id"),
                                    local_id_raw=local_id_raw or db_match.get("local_id"),
                                )
                                confirmation = "local_outgoing_observed"
                                final_status = "local_outgoing_observed"
                                evidence["status"] = "local_outgoing_observed"
                                evidence["db_match"] = db_match
                        return NativeSendReceipt(
                            success=True,
                            account=account,
                            session=recipient,
                            operation_id=op_id,
                            intent_id=entry.intent_id,
                            content_length=len(content),
                            duration_ms=round((time.monotonic() - started_monotonic) * 1000.0, 2),
                            timestamp=time.time(),
                            confirmation=confirmation,
                            server_message_id=server_msg_id,
                            local_id=local_id_raw,
                            status=final_status,
                            evidence=evidence,
                        )

                    if ev.outcome == "rejected":
                        self.ledger.mark_message_rejected(
                            op_id,
                            error_code=ERR_NATIVE_SEND_REJECTED,
                            metadata_update={
                                "base_code": ev.base_code,
                                "item_code": ev.item_code,
                            },
                        )
                        if released:
                            await _await_uninterruptible(
                                self.driver.settle_receipt,
                                burst,
                                op_id,
                                association_id=association_id,
                                outcome="rejected",
                            )
                        raise NativeSendRejectedError(
                            f"微信服务端拒绝了本次消息发送（baseCode={ev.base_code}, itemCode={ev.item_code}）",
                            stage="receipt.business_result",
                        )

                    # business_result outcome == "unknown"
                    self._safe_mark_outcome_unknown(op_id, ERR_NATIVE_SEND_UNKNOWN)
                    self.pacing.retain_outcome_unknown(pacing_res)
                    if released:
                        await _await_uninterruptible(
                            self.driver.settle_receipt,
                            burst,
                            op_id,
                            association_id=association_id,
                            outcome="unknown",
                        )
                    raise NativeSendUnknownError(
                        "微信服务端回执结果不明确，已标记待核对且禁止自动重发",
                        stage="receipt.business_result",
                    )

            if time.monotonic() >= deadline:
                break
            await self._sleep(self._receipt_poll_interval_s)

        # Receipt polling timed out before business_result arrived:
        # Attempt dual-source local decrypted DB observation before declaring outcome_unknown.
        if observe_local_db:
            db_match = await observe(local_id_raw)
            if db_match is not None:
                server_id = db_match.get("server_id")
                matched_local_id = local_id_raw or db_match.get("local_id")
                self.ledger.mark_message_local_outgoing_observed(
                    op_id,
                    server_message_id=server_id,
                    local_id_raw=matched_local_id,
                )
                if released:
                    await _await_uninterruptible(
                        self.driver.settle_receipt,
                        burst,
                        op_id,
                        association_id=association_id,
                        outcome="accepted",
                    )
                return NativeSendReceipt(
                    success=True,
                    account=account,
                    session=recipient,
                    operation_id=op_id,
                    intent_id=entry.intent_id,
                    content_length=len(content),
                    duration_ms=round((time.monotonic() - started_monotonic) * 1000.0, 2),
                    timestamp=time.time(),
                    confirmation="local_outgoing_observed",
                    server_message_id=server_id,
                    local_id=matched_local_id,
                    status="local_outgoing_observed",
                    evidence={
                        "status": "local_outgoing_observed",
                        "local_queued": local_queued_seen,
                        "local_id_raw": matched_local_id,
                        "db_match": db_match,
                    },
                )

        # Fail closed: timeout without server_accepted or local_outgoing_observed is NEVER success.
        self._safe_mark_outcome_unknown(op_id, ERR_NATIVE_SEND_UNKNOWN)
        self.pacing.retain_outcome_unknown(pacing_res)
        if released:
            try:
                await _await_uninterruptible(
                    self.driver.settle_receipt,
                    burst,
                    op_id,
                    association_id=association_id,
                    outcome="unknown",
                )
            except Exception as exc:
                logger.warning(
                    "Failed to settle unknown receipt for op_id=%s association_id=%s: %s",
                    op_id,
                    association_id,
                    exc,
                )
        detail = (
            "消息已进入微信本地队列，但等待服务端确认超时且本地快照未观察到出站记录；已禁止自动重发，请人工核对"
            if last_queued_event is not None
            else "等待原生发送回执超时，结果不确定；已禁止自动重发，请人工核对"
        )
        raise NativeSendUnknownError(detail, stage="receipt.timeout")

    # ------------------------------------------------------------------
    # Send Ledger Query & Manual Review (Phase A2 - NEVER auto-resends)
    # ------------------------------------------------------------------
    def list_operations(
        self,
        *,
        account: str | None = None,
        username: str | None = None,
        intent_id: str | None = None,
        needs_review: bool | None = None,
        statuses: tuple[MessageLedgerStatus, ...] | None = None,
        limit: int = 50,
    ) -> tuple[list[MessageLedgerEntry], int, int]:
        acct = str(account).strip() if account is not None and str(account).strip() else None
        if acct is not None and not is_valid_identifier(acct):
            raise NativeValidationError("账号标识无效")
        recipient = str(username).strip() if username is not None and str(username).strip() else None
        if recipient is not None and not is_valid_identifier(recipient):
            raise NativeValidationError("会话标识无效")
        validated_intent = validate_intent_id(intent_id) if intent_id is not None and str(intent_id).strip() else None
        if statuses:
            for st in statuses:
                if st not in MESSAGE_LEDGER_STATUSES:
                    raise NativeValidationError(f"无效的状态筛选值: {st}")
        return self.ledger.list_message_operations(
            account=acct,
            recipient=recipient,
            intent_id=validated_intent,
            needs_review=needs_review,
            statuses=statuses,
            limit=limit,
        )

    def review_operation(
        self,
        operation_id: str,
        *,
        resolution: MessageReviewResolution,
        note: str = "",
    ) -> MessageLedgerEntry:
        """Record manual resolution for an `outcome_unknown`/`needs_review` operation.

        NEVER triggers an automatic resend; `confirmed_not_sent` leaves the old
        intent closed so the user can manually resend with a fresh `intent_id`.
        """
        op_id = str(operation_id or "").strip()
        if not op_id or not is_valid_identifier(op_id):
            raise NativeValidationError("operation_id 格式无效")
        clean_note = validate_review_note(note)
        return self.ledger.review_message_operation(
            op_id,
            resolution=resolution,
            note=clean_note,
        )

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _assert_native_account_matches(
        binding: VerifiedNativeBinding,
        expected_native_account_id: Optional[str],
    ) -> None:
        if (
            expected_native_account_id
            and binding.native_account_id
            and binding.native_account_id != expected_native_account_id
        ):
            raise NativeAccountChangedError(
                stage="service.account_verify",
                native_code="RUNTIME_ACCOUNT_CHANGED",
            )

    def _safe_mark_not_attempted(self, operation_id: str, error_code: Optional[str]) -> None:
        try:
            row = self.ledger.get_message(operation_id)
            if row is not None and row.status == "queued":
                self.ledger.mark_message_not_attempted(operation_id, error_code=error_code)
        except Exception:
            logger.debug("Ignoring ledger mark_not_attempted transition error", exc_info=True)

    def _safe_mark_outcome_unknown(self, operation_id: str, error_code: Optional[str]) -> None:
        try:
            row = self.ledger.get_message(operation_id)
            if row is not None and row.status == "submitted":
                self.ledger.mark_message_outcome_unknown(
                    operation_id,
                    error_code=error_code or ERR_NATIVE_SEND_UNKNOWN,
                )
        except Exception:
            logger.debug("Ignoring ledger mark_outcome_unknown transition error", exc_info=True)


# ---------------------------------------------------------------------------
# Process-Wide Singleton
# ---------------------------------------------------------------------------
_DEFAULT_SERVICE_LOCK = threading.Lock()
_DEFAULT_SERVICE: Optional[NativeSendService] = None


def get_native_send_service() -> NativeSendService:
    global _DEFAULT_SERVICE
    with _DEFAULT_SERVICE_LOCK:
        if _DEFAULT_SERVICE is None:
            _DEFAULT_SERVICE = NativeSendService()
        return _DEFAULT_SERVICE


__all__ = [
    "ExclusiveActionQueue",
    "NativeSendService",
    "NativeSequenceReceipt",
    "get_native_send_service",
    "get_shared_action_queue",
    "resolve_expected_native_account_id",
]
