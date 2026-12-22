"""Host client for isolated WeChat 4.x handle identity probing.

Spawns `identity_probe_worker` in an isolated subprocess:
- Frozen (PyInstaller): `[sys.executable, "--native-identity-probe"]`
- Source Python: `[sys.executable, "-m", "wechat_decrypt_tool.native_send.identity_probe_worker"]`

Enforces Spec Section 4.1:
- 20_000 ms total probe budget
- [200, 600, 1500, 3000] ms retries ONLY for transient handle-table races
- Hard kill on timeout / protocol error / cancellation
- Persistent `bind` session supporting up to 63 re-checks per burst
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional
import uuid

from .errors import (
    HELPER_FAILURE_CODES,
    NativeIdentityError,
    is_transient_helper_failure,
)
from .models import (
    HandleIdentityBinding,
    NativeModuleInfo,
    ProbePurpose,
    is_valid_decimal_u64,
    is_valid_hex_pointer,
    is_valid_identifier,
    is_valid_sha256,
    is_valid_wechat4_version,
    is_valid_window_class,
    normalize_windows_path,
)

IDENTITY_PROBE_BUDGET_MS = 20_000
IDENTITY_RECHECK_DELAYS_MS: tuple[int, ...] = (200, 600, 1500, 3000)
MAX_BIND_REQUESTS = 63
MAX_RESPONSE_BYTES = 65_536
CLOCK_BOUNDARY_MAX_LEAD_S = 0.020
CLOCK_BOUNDARY_PAST_SLACK_S = 0.050

_EXPECTED_RESULT_KEYS = frozenset(
    {
        "protocol",
        "probeKind",
        "activeDatabaseHandlesMatched",
        "nativeLoginVerified",
        "sendReady",
        "processId",
        "processStartedAtUtcFileTime",
        "windowHandle",
        "windowThreadId",
        "windowClass",
        "module",
        "bindingSha256",
        "probedAtUtc",
    }
)
_EXPECTED_MODULE_KEYS = frozenset(
    {"name", "version", "fileSha256", "baseAddress", "imageSize", "modulePath"}
)


def build_worker_command() -> list[str]:
    """Return subprocess command for both frozen PyInstaller builds and source Python."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--native-identity-probe"]
    return [sys.executable, "-m", "wechat_decrypt_tool.native_send.identity_probe_worker"]


def _subprocess_creationflags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def resolve_expected_db_storage_path(
    account_id: str,
    explicit_path: str | None = None,
) -> str:
    """Resolve and validate the bound source db_storage directory for *account_id*."""
    if explicit_path is not None:
        raw = str(explicit_path).strip()
        if not raw:
            raise NativeIdentityError(
                "未提供有效的源 db_storage 路径",
                helper_code="input_unverifiable",
                stage="identity.resolve_path",
            )
        try:
            normalize_windows_path(raw)
        except Exception as exc:
            raise NativeIdentityError(
                "源 db_storage 路径格式无效",
                helper_code="input_unverifiable",
                stage="identity.resolve_path",
            ) from exc
        return raw

    try:
        from ..chat_accounts import resolve_chat_account_context

        ctx = resolve_chat_account_context(account_id)
        db_storage = ctx.db_storage_path
    except Exception as exc:
        raise NativeIdentityError(
            "无法解析当前账号的源 db_storage 路径，请确认账号已解密",
            helper_code="no_active_databases",
            stage="identity.resolve_path",
        ) from exc

    if not db_storage:
        raise NativeIdentityError(
            "当前账号缺少源 db_storage 路径绑定，无法校验微信活动句柄",
            helper_code="no_active_databases",
            stage="identity.resolve_path",
        )
    try:
        normalize_windows_path(db_storage)
    except Exception as exc:
        raise NativeIdentityError(
            "账号记录的源 db_storage 路径格式无效",
            helper_code="input_unverifiable",
            stage="identity.resolve_path",
        ) from exc
    return db_storage


def _parse_iso_utc(raw: str) -> float:
    if not isinstance(raw, str) or not raw:
        raise NativeIdentityError("身份探测响应时间无效", stage="identity.parse")
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        raise NativeIdentityError("身份探测响应缺少 UTC 时区", stage="identity.parse")
    return dt.timestamp()


def parse_identity_response(
    raw_line: str,
    *,
    request_id: str,
    account_id: str,
    started_at_wall: float,
    purpose: ProbePurpose = "message",
    wall_clock: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> HandleIdentityBinding:
    """Strictly parse and validate one JSON response line from identity_probe_worker."""
    if not isinstance(raw_line, str) or len(raw_line.encode("utf-8", "replace")) > MAX_RESPONSE_BYTES:
        raise NativeIdentityError("身份探测响应超长或格式异常", stage="identity.parse")
    lines = [ln for ln in raw_line.strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        raise NativeIdentityError("身份探测响应必须为单行 JSON", stage="identity.parse")

    try:
        resp = json.loads(lines[0])
    except Exception as exc:
        raise NativeIdentityError("身份探测响应 JSON 解析失败", stage="identity.parse") from exc

    if not isinstance(resp, dict) or resp.get("id") != request_id:
        raise NativeIdentityError("身份探测响应编号不匹配", stage="identity.parse")

    keys = set(resp.keys())
    if keys == {"id", "error"}:
        err = resp["error"]
        if not isinstance(err, dict) or set(err.keys()) != {"code"}:
            raise NativeIdentityError("身份探测错误信封格式异常", stage="identity.parse")
        code = err["code"]
        if not isinstance(code, str) or code not in HELPER_FAILURE_CODES:
            raise NativeIdentityError("身份探测返回未定义错误码", stage="identity.parse")
        raise NativeIdentityError(
            f"微信进程身份句柄核验未通过（{code}）",
            helper_code=code,
            stage="identity.helper",
            retryable=is_transient_helper_failure(code),
        )

    if keys != {"id", "result"} or not isinstance(resp["result"], dict):
        raise NativeIdentityError("身份探测结果结构异常", stage="identity.parse")

    val = resp["result"]
    if set(val.keys()) != _EXPECTED_RESULT_KEYS:
        raise NativeIdentityError("身份探测结果字段不完整", stage="identity.parse")

    required_kind = (
        "active-friend-database-handles-candidate"
        if purpose == "friend"
        else "active-database-handles-candidate"
    )
    pid = val["processId"]
    tid = val["windowThreadId"]
    if (
        val["protocol"] != 1
        or val["probeKind"] != required_kind
        or val["activeDatabaseHandlesMatched"] is not True
        or val["nativeLoginVerified"] is not False
        or val["sendReady"] is not False
        or isinstance(pid, bool)
        or not isinstance(pid, int)
        or pid <= 0
        or pid > 0xFFFFFFFF
        or not is_valid_decimal_u64(val["processStartedAtUtcFileTime"])
        or not is_valid_decimal_u64(val["windowHandle"])
        or isinstance(tid, bool)
        or not isinstance(tid, int)
        or tid <= 0
        or tid > 0xFFFFFFFF
        or not is_valid_window_class(val["windowClass"])
        or not is_valid_sha256(val["bindingSha256"])
    ):
        raise NativeIdentityError("身份探测结果字段校验失败", stage="identity.parse")

    mod = val["module"]
    if not isinstance(mod, dict) or set(mod.keys()) != _EXPECTED_MODULE_KEYS:
        raise NativeIdentityError("Weixin.dll 模块信息字段异常", stage="identity.parse")
    img_size = mod["imageSize"]
    try:
        norm_mod_path = normalize_windows_path(mod["modulePath"])
    except Exception as exc:
        raise NativeIdentityError("Weixin.dll 路径无效", stage="identity.parse") from exc

    if (
        mod["name"] != "Weixin.dll"
        or not is_valid_wechat4_version(mod["version"])
        or not is_valid_sha256(mod["fileSha256"])
        or not is_valid_hex_pointer(mod["baseAddress"])
        or isinstance(img_size, bool)
        or not isinstance(img_size, int)
        or img_size <= 0
        or img_size > 536_870_912
        or not norm_mod_path.endswith("\\weixin.dll")
    ):
        raise NativeIdentityError("Weixin.dll 模块元数据校验失败", stage="identity.parse")

    observed_at = _parse_iso_utc(val["probedAtUtc"])
    now_wall = wall_clock()
    lead = observed_at - now_wall
    if 0 < lead <= CLOCK_BOUNDARY_MAX_LEAD_S:
        sleep_fn(lead + 0.001)
        now_wall = wall_clock()
    if observed_at < (started_at_wall - CLOCK_BOUNDARY_PAST_SLACK_S) or observed_at > now_wall:
        raise NativeIdentityError("身份探测时间戳超出允许时钟窗口", stage="identity.parse")

    hwnd_hex = "0x" + format(int(val["windowHandle"]), "x")
    return HandleIdentityBinding(
        protocol=1,
        probe_kind=val["probeKind"],
        account_id=account_id,
        active_database_handles_matched=True,
        native_login_verified=False,
        send_ready=False,
        process_id=pid,
        process_started_at_utc_filetime=val["processStartedAtUtcFileTime"],
        window_handle=hwnd_hex,
        window_thread_id=tid,
        window_class=val["windowClass"],
        module=NativeModuleInfo(
            name=mod["name"],
            version=mod["version"],
            file_sha256=mod["fileSha256"],
            base_address=mod["baseAddress"],
            image_size=img_size,
            module_path=mod["modulePath"],
        ),
        binding_sha256=val["bindingSha256"],
        probed_at_utc=val["probedAtUtc"],
    )


def _kill_process_quietly(proc: subprocess.Popen[bytes]) -> None:
    try:
        if proc.poll() is None:
            proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=3.0)
    except Exception:
        pass


def _run_oneshot_worker(
    command: list[str],
    request_payload: dict[str, Any],
    timeout_s: float,
) -> str:
    """Spawn an isolated worker for one request, hard-killing it if timeout expires."""
    encoded = (json.dumps(request_payload, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=_subprocess_creationflags(),
        )
    except OSError as exc:
        raise NativeIdentityError(
            "无法启动身份探测子进程",
            helper_code="probe_unverifiable",
            stage="identity.spawn",
        ) from exc

    try:
        stdout_bytes, _ = proc.communicate(input=encoded, timeout=max(0.05, timeout_s))
    except subprocess.TimeoutExpired as exc:
        _kill_process_quietly(proc)
        raise NativeIdentityError(
            "身份探测子进程超时并已强制终止",
            helper_code="scan_timeout",
            stage="identity.timeout",
            retryable=True,
        ) from exc
    except Exception as exc:
        _kill_process_quietly(proc)
        raise NativeIdentityError(
            "身份探测子进程通信失败",
            helper_code="probe_unverifiable",
            stage="identity.io",
        ) from exc

    if len(stdout_bytes) > MAX_RESPONSE_BYTES:
        raise NativeIdentityError("身份探测子进程输出超出限制", stage="identity.io")
    try:
        return stdout_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise NativeIdentityError("身份探测子进程输出编码无效", stage="identity.io") from exc


def probe_identity(
    account_id: str,
    *,
    purpose: ProbePurpose = "message",
    expected_db_storage_path: str | None = None,
    budget_ms: int = IDENTITY_PROBE_BUDGET_MS,
    retry_delays_ms: tuple[int, ...] = IDENTITY_RECHECK_DELAYS_MS,
    cancel_check: Callable[[], None] | None = None,
    worker_command: list[str] | None = None,
    monotonic_clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> HandleIdentityBinding:
    """Run an isolated handle identity probe with 20s budget and transient-only retries."""
    if not is_valid_identifier(account_id):
        raise NativeIdentityError(
            "无效的微信账号标识",
            helper_code="account_invalid",
            stage="identity.validate",
            retryable=False,
        )
    if purpose not in ("message", "friend"):
        raise NativeIdentityError(
            "无效的身份探测用途",
            helper_code="database_purpose_invalid",
            stage="identity.validate",
            retryable=False,
        )

    db_storage_path = resolve_expected_db_storage_path(account_id, expected_db_storage_path)
    command = list(worker_command) if worker_command is not None else build_worker_command()
    method = "probeFriend" if purpose == "friend" else "probe"
    deadline = monotonic_clock() + max(0.1, float(budget_ms) / 1000.0)

    attempt = 0
    while True:
        if cancel_check is not None:
            cancel_check()
        remaining_s = deadline - monotonic_clock()
        if remaining_s <= 0:
            raise NativeIdentityError(
                "微信身份探测总预算已耗尽",
                helper_code="scan_timeout",
                stage="identity.budget",
                retryable=False,
            )

        req_id = str(uuid.uuid4())
        started_wall = wall_clock()
        payload = {
            "id": req_id,
            "method": method,
            "params": {
                "expectedAccountId": account_id,
                "expectedDbStoragePath": db_storage_path,
            },
        }
        try:
            raw_out = _run_oneshot_worker(command, payload, remaining_s)
            if cancel_check is not None:
                cancel_check()
            binding = parse_identity_response(
                raw_out,
                request_id=req_id,
                account_id=account_id,
                started_at_wall=started_wall,
                purpose=purpose,
                wall_clock=wall_clock,
                sleep_fn=sleep_fn,
            )
            if monotonic_clock() >= deadline:
                raise NativeIdentityError(
                    "微信身份探测结果超出总预算",
                    helper_code="scan_timeout",
                    stage="identity.budget",
                    retryable=False,
                )
            return binding
        except NativeIdentityError as exc:
            if cancel_check is not None:
                cancel_check()
            if (
                not is_transient_helper_failure(exc.helper_code)
                or attempt >= len(retry_delays_ms)
            ):
                raise
            delay_s = float(retry_delays_ms[attempt]) / 1000.0
            if monotonic_clock() + delay_s >= deadline:
                raise
            attempt += 1
            sleep_fn(delay_s)


async def async_probe_identity(
    account_id: str,
    *,
    purpose: ProbePurpose = "message",
    expected_db_storage_path: str | None = None,
    budget_ms: int = IDENTITY_PROBE_BUDGET_MS,
    retry_delays_ms: tuple[int, ...] = IDENTITY_RECHECK_DELAYS_MS,
    cancel_check: Callable[[], None] | None = None,
    worker_command: list[str] | None = None,
) -> HandleIdentityBinding:
    return await asyncio.to_thread(
        probe_identity,
        account_id,
        purpose=purpose,
        expected_db_storage_path=expected_db_storage_path,
        budget_ms=budget_ms,
        retry_delays_ms=retry_delays_ms,
        cancel_check=cancel_check,
        worker_command=worker_command,
    )


class IdentityBindSession:
    """Persistent isolated worker session using `bind` (up to 63 requests per burst)."""

    def __init__(
        self,
        account_id: str,
        *,
        purpose: ProbePurpose = "message",
        expected_db_storage_path: str | None = None,
        max_requests: int = MAX_BIND_REQUESTS,
        budget_ms: int = IDENTITY_PROBE_BUDGET_MS,
        retry_delays_ms: tuple[int, ...] = IDENTITY_RECHECK_DELAYS_MS,
        worker_command: list[str] | None = None,
        monotonic_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not is_valid_identifier(account_id):
            raise NativeIdentityError(
                "无效的微信账号标识",
                helper_code="account_invalid",
                stage="identity.bind_init",
                retryable=False,
            )
        if purpose not in ("message", "friend"):
            raise NativeIdentityError(
                "无效的身份探测用途",
                helper_code="database_purpose_invalid",
                stage="identity.bind_init",
                retryable=False,
            )
        self.account_id = account_id
        self.purpose: ProbePurpose = purpose
        self.db_storage_path = resolve_expected_db_storage_path(
            account_id, expected_db_storage_path
        )
        self.max_requests = min(MAX_BIND_REQUESTS, max(1, int(max_requests)))
        self.budget_ms = int(budget_ms)
        self.retry_delays_ms = retry_delays_ms
        self._command = list(worker_command) if worker_command is not None else build_worker_command()
        self._monotonic = monotonic_clock
        self._wall = wall_clock
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._line_queue: queue.Queue[Optional[bytes]] = queue.Queue()
        self._reader_thread: Optional[threading.Thread] = None
        self._requests_used = 0
        self._closed = False
        self._broken = False
        self._spawn()

    @property
    def requests_used(self) -> int:
        return self._requests_used

    @property
    def closed(self) -> bool:
        return self._closed

    def _spawn(self) -> None:
        try:
            proc = subprocess.Popen(
                self._command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=_subprocess_creationflags(),
            )
        except OSError as exc:
            self._broken = True
            self._closed = True
            raise NativeIdentityError(
                "无法启动常驻身份探测子进程",
                helper_code="probe_unverifiable",
                stage="identity.bind_spawn",
            ) from exc

        self._proc = proc
        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            args=(proc,),
            name="native-identity-bind-reader",
            daemon=True,
        )
        self._reader_thread.start()

    def _read_stdout_loop(self, proc: subprocess.Popen[bytes]) -> None:
        stdout = proc.stdout
        if stdout is None:
            self._line_queue.put(None)
            return
        try:
            while True:
                line = stdout.readline(MAX_RESPONSE_BYTES + 2)
                if not line:
                    break
                self._line_queue.put(line)
        except Exception:
            pass
        finally:
            self._line_queue.put(None)

    def _abort_worker(self) -> None:
        self._broken = True
        proc = self._proc
        if proc is not None:
            _kill_process_quietly(proc)

    def _send_one_bind(self, timeout_s: float) -> HandleIdentityBinding:
        if self._closed or self._broken or self._proc is None or self._proc.poll() is not None:
            raise NativeIdentityError(
                "身份探测会话已关闭或失效",
                helper_code="probe_unverifiable",
                stage="identity.bind",
                retryable=False,
            )
        if self._requests_used >= self.max_requests:
            self._abort_worker()
            raise NativeIdentityError(
                f"身份探测会话已达到最大请求次数上限（{self.max_requests} 次）",
                helper_code="request_limit",
                stage="identity.bind",
                retryable=False,
            )

        self._requests_used += 1
        req_id = str(uuid.uuid4())
        started_wall = self._wall()
        payload = {
            "id": req_id,
            "method": "bind",
            "params": {
                "expectedAccountId": self.account_id,
                "expectedDbStoragePath": self.db_storage_path,
                "purpose": self.purpose,
            },
        }
        encoded = (json.dumps(payload, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.write(encoded)
            self._proc.stdin.flush()
        except OSError as exc:
            self._abort_worker()
            raise NativeIdentityError(
                "写入身份探测会话失败",
                helper_code="probe_unverifiable",
                stage="identity.bind_io",
                retryable=False,
            ) from exc

        try:
            raw_bytes = self._line_queue.get(timeout=max(0.05, timeout_s))
        except queue.Empty as exc:
            self._abort_worker()
            raise NativeIdentityError(
                "常驻身份探测响应超时并已强制终止子进程",
                helper_code="scan_timeout",
                stage="identity.bind_timeout",
                retryable=False,
            ) from exc

        if raw_bytes is None:
            self._abort_worker()
            raise NativeIdentityError(
                "身份探测子进程意外退出",
                helper_code="probe_unverifiable",
                stage="identity.bind_eof",
                retryable=False,
            )
        if len(raw_bytes) > MAX_RESPONSE_BYTES:
            self._abort_worker()
            raise NativeIdentityError("身份探测响应超出长度限制", stage="identity.bind_parse")

        try:
            raw_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            self._abort_worker()
            raise NativeIdentityError("身份探测响应编码无效", stage="identity.bind_parse") from exc

        try:
            return parse_identity_response(
                raw_text,
                request_id=req_id,
                account_id=self.account_id,
                started_at_wall=started_wall,
                purpose=self.purpose,
                wall_clock=self._wall,
                sleep_fn=self._sleep,
            )
        except NativeIdentityError as exc:
            # Keep persistent bind pipe open across transient non-timeout helper races;
            # tear down immediately on scan_timeout, protocol error, or terminal error.
            if not is_transient_helper_failure(exc.helper_code) or exc.helper_code == "scan_timeout":
                self._abort_worker()
            raise

    def probe(self, *, cancel_check: Callable[[], None] | None = None) -> HandleIdentityBinding:
        """Execute one identity re-check within this bind session (transient retries within 20s)."""
        with self._lock:
            deadline = self._monotonic() + max(0.1, float(self.budget_ms) / 1000.0)
            attempt = 0
            while True:
                if cancel_check is not None:
                    cancel_check()
                remaining_s = deadline - self._monotonic()
                if remaining_s <= 0:
                    self._abort_worker()
                    raise NativeIdentityError(
                        "身份探测总预算已耗尽",
                        helper_code="scan_timeout",
                        stage="identity.bind_budget",
                        retryable=False,
                    )
                try:
                    binding = self._send_one_bind(remaining_s)
                    if cancel_check is not None:
                        cancel_check()
                    if self._monotonic() >= deadline:
                        raise NativeIdentityError(
                            "身份探测结果超出总预算",
                            helper_code="scan_timeout",
                            stage="identity.bind_budget",
                            retryable=False,
                        )
                    return binding
                except NativeIdentityError as exc:
                    if cancel_check is not None:
                        cancel_check()
                    if (
                        self._broken
                        or not is_transient_helper_failure(exc.helper_code)
                        or attempt >= len(self.retry_delays_ms)
                    ):
                        raise
                    delay_s = float(self.retry_delays_ms[attempt]) / 1000.0
                    if self._monotonic() + delay_s >= deadline:
                        raise
                    attempt += 1
                    self._sleep(delay_s)

    async def async_probe(
        self, *, cancel_check: Callable[[], None] | None = None
    ) -> HandleIdentityBinding:
        return await asyncio.to_thread(self.probe, cancel_check=cancel_check)

    def close(self) -> bool:
        """Cleanly close stdin, wait up to 3s, then hard-kill if needed."""
        with self._lock:
            self._closed = True
            proc = self._proc
            if proc is None:
                return True
            try:
                if proc.stdin is not None and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    _kill_process_quietly(proc)
            exited = proc.poll() is not None
            self._proc = None
            return exited

    def __enter__(self) -> "IdentityBindSession":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()


__all__ = [
    "IDENTITY_PROBE_BUDGET_MS",
    "IDENTITY_RECHECK_DELAYS_MS",
    "MAX_BIND_REQUESTS",
    "IdentityBindSession",
    "async_probe_identity",
    "build_worker_command",
    "parse_identity_response",
    "probe_identity",
    "resolve_expected_db_storage_path",
]
