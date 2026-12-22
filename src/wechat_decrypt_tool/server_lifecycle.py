"""Process and Uvicorn server lifecycle helpers for graceful shutdown and restarts."""

from __future__ import annotations

import atexit
import ctypes
import faulthandler
import logging
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_RESTART_WAIT_TIMEOUT_S = 30.0
DEFAULT_RESTART_POLL_INTERVAL_S = 0.15

_active_server_lock = threading.Lock()
_active_server: Any | None = None
_crash_diagnostics_lock = threading.Lock()
_crash_diagnostics_installed = False
_crash_diagnostics_started_at = 0.0
_fault_log_handle: Any | None = None
_fault_log_fd: int | None = None
_orig_sys_excepthook: Any | None = None
_orig_thread_excepthook: Any | None = None
_orig_os_exit: Callable[[int], Any] | None = None
_win32_ctrl_handler_ref: Any | None = None
_win32_unhandled_filter_ref: Any | None = None
_win32_prev_unhandled_filter: Any | None = None

_in_flight_lock = threading.Lock()
_in_flight_seq = 0
_in_flight_requests: dict[int, tuple[str, str, float]] = {}
_recent_requests: deque[tuple[str, str, str]] = deque(maxlen=16)

_WIN32_CTRL_NAMES = {
    0: "CTRL_C_EVENT",
    1: "CTRL_BREAK_EVENT",
    2: "CTRL_CLOSE_EVENT",
    5: "CTRL_LOGOFF_EVENT",
    6: "CTRL_SHUTDOWN_EVENT",
}


class _Win32ExceptionRecord(ctypes.Structure):
    _fields_ = [
        ("ExceptionCode", ctypes.c_uint32),
        ("ExceptionFlags", ctypes.c_uint32),
        ("ExceptionRecord", ctypes.c_void_p),
        ("ExceptionAddress", ctypes.c_void_p),
    ]


class _Win32ExceptionPointers(ctypes.Structure):
    _fields_ = [
        ("ExceptionRecord", ctypes.POINTER(_Win32ExceptionRecord)),
        ("ContextRecord", ctypes.c_void_p),
    ]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@contextmanager
def track_in_flight_request(method: str, safe_path: str) -> Iterator[None]:
    """Track an active HTTP request (method + already-redacted path) for crash diagnostics."""
    global _in_flight_seq
    clean_method = str(method or "GET").upper()[:16]
    clean_path = str(safe_path or "/").split("?", 1)[0][:240]
    started = time.monotonic()
    with _in_flight_lock:
        _in_flight_seq += 1
        req_id = _in_flight_seq
        _in_flight_requests[req_id] = (clean_method, clean_path, started)
        _recent_requests.append((_utc_now_iso(), clean_method, clean_path))
    try:
        yield
    finally:
        with _in_flight_lock:
            _in_flight_requests.pop(req_id, None)


def snapshot_in_flight_requests(*, blocking: bool = True) -> tuple[list[str], list[str]]:
    """Return formatted (in_flight, recent) route summaries without blocking if requested."""
    acquired = _in_flight_lock.acquire(blocking=blocking)
    if not acquired:
        return (["<lock-busy>"], [])
    try:
        now = time.monotonic()
        active = [
            f"{method} {path} ({int((now - started) * 1000)}ms)"
            for method, path, started in list(_in_flight_requests.values())[:12]
        ]
        recent = [f"{ts} {method} {path}" for ts, method, path in list(_recent_requests)[-8:]]
        return active, recent
    finally:
        _in_flight_lock.release()


def _format_request_context(*, blocking: bool = True) -> str:
    active, recent = snapshot_in_flight_requests(blocking=blocking)
    return f"in_flight={active} recent={recent}"


def _write_fault_log_line(message: str) -> None:
    fd = _fault_log_fd
    if fd is None:
        return
    try:
        payload = f"[{_utc_now_iso()}] {message}\n".encode("utf-8", errors="replace")
        os.write(fd, payload)
    except Exception:
        pass


def _default_fault_log_path() -> Path:
    from .app_paths import get_output_dir

    return get_output_dir() / "logs" / "backend_fault.log"


def _uninstall_win32_diagnostic_hooks() -> None:
    global _win32_ctrl_handler_ref, _win32_unhandled_filter_ref, _win32_prev_unhandled_filter
    if sys.platform != "win32":
        return
    ctrl_ref = _win32_ctrl_handler_ref
    _win32_ctrl_handler_ref = None
    if ctrl_ref is not None:
        try:
            k32 = _get_windows_kernel32()
            k32.SetConsoleCtrlHandler(ctrl_ref, False)
        except Exception:
            pass
    prev_filter = _win32_prev_unhandled_filter
    had_filter = _win32_unhandled_filter_ref is not None
    _win32_unhandled_filter_ref = None
    _win32_prev_unhandled_filter = None
    if had_filter:
        try:
            k32 = _get_windows_kernel32()
            k32.SetUnhandledExceptionFilter(prev_filter)
        except Exception:
            pass


def _install_win32_diagnostic_hooks() -> None:
    global _win32_ctrl_handler_ref, _win32_unhandled_filter_ref, _win32_prev_unhandled_filter
    if sys.platform != "win32":
        return
    try:
        k32 = _get_windows_kernel32()
    except Exception:
        return

    try:
        handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint32)

        def _ctrl_handler(ctrl_type: int) -> int:
            name = _WIN32_CTRL_NAMES.get(int(ctrl_type), f"UNKNOWN_{ctrl_type}")
            _write_fault_log_line(
                f"[win32.console_ctrl] pid={os.getpid()} ctrl_type={ctrl_type}({name}) "
                f"{_format_request_context(blocking=False)}"
            )
            return 0  # FALSE: observe only; do not intercept default/Uvicorn handlers.

        cb = handler_type(_ctrl_handler)
        k32.SetConsoleCtrlHandler.argtypes = [handler_type, ctypes.c_int]
        k32.SetConsoleCtrlHandler.restype = ctypes.c_int
        if k32.SetConsoleCtrlHandler(cb, 1):
            _win32_ctrl_handler_ref = cb
    except Exception as exc:
        logger.warning("Failed to install Win32 console control observer: %s", exc)

    try:
        filter_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(_Win32ExceptionPointers))

        def _unhandled_filter(exc_ptrs: Any) -> int:
            code_hex = "unknown"
            flags_hex = "unknown"
            try:
                if exc_ptrs and exc_ptrs.contents.ExceptionRecord:
                    rec = exc_ptrs.contents.ExceptionRecord.contents
                    code_hex = f"0x{rec.ExceptionCode:08X}"
                    flags_hex = f"0x{rec.ExceptionFlags:08X}"
            except Exception:
                pass
            _write_fault_log_line(
                f"[win32.unhandled_exception] pid={os.getpid()} code={code_hex} flags={flags_hex} "
                f"{_format_request_context(blocking=False)}"
            )
            return 0  # EXCEPTION_CONTINUE_SEARCH

        f_cb = filter_type(_unhandled_filter)
        k32.SetUnhandledExceptionFilter.argtypes = [ctypes.c_void_p]
        k32.SetUnhandledExceptionFilter.restype = ctypes.c_void_p
        prev = k32.SetUnhandledExceptionFilter(ctypes.cast(f_cb, ctypes.c_void_p))
        _win32_unhandled_filter_ref = f_cb
        _win32_prev_unhandled_filter = prev
    except Exception as exc:
        logger.warning("Failed to install Win32 unhandled exception observer: %s", exc)


def _close_fault_log_handle(*, from_atexit: bool = False) -> None:
    global _fault_log_handle, _fault_log_fd, _crash_diagnostics_installed
    global _orig_sys_excepthook, _orig_thread_excepthook, _orig_os_exit
    if from_atexit and _fault_log_fd is not None:
        uptime_s = round(max(0.0, time.monotonic() - _crash_diagnostics_started_at), 3) if _crash_diagnostics_started_at else 0.0
        _write_fault_log_line(
            f"[atexit] pid={os.getpid()} uptime_s={uptime_s} {_format_request_context(blocking=False)}"
        )
    with _crash_diagnostics_lock:
        try:
            atexit.unregister(_on_atexit_fault_log_close)
        except Exception:
            pass
        _uninstall_win32_diagnostic_hooks()
        if _orig_os_exit is not None:
            os._exit = _orig_os_exit
            _orig_os_exit = None
        if _orig_sys_excepthook is not None:
            sys.excepthook = _orig_sys_excepthook
            _orig_sys_excepthook = None
        if _orig_thread_excepthook is not None:
            threading.excepthook = _orig_thread_excepthook
            _orig_thread_excepthook = None
        handle = _fault_log_handle
        _fault_log_handle = None
        _fault_log_fd = None
        _crash_diagnostics_installed = False
    if handle is None:
        return
    try:
        faulthandler.disable()
    except Exception:
        pass
    try:
        handle.close()
    except Exception:
        pass


def _on_atexit_fault_log_close() -> None:
    _close_fault_log_handle(from_atexit=True)


def _extract_safe_tb_origin(tb: Any) -> str:
    try:
        frames = traceback.extract_tb(tb)
        if not frames:
            return "unknown"
        chosen = frames[-1]
        for frame in reversed(frames):
            if "/wechat_decrypt_tool/" in str(frame.filename or "").replace("\\", "/"):
                chosen = frame
                break
        return f"{Path(chosen.filename).name}:{chosen.lineno}({chosen.name})"
    except Exception:
        return "unknown"


def _extract_safe_caller_origin(skip: int = 2) -> str:
    try:
        frames = traceback.extract_stack()[:-skip]
        if not frames:
            return "unknown"
        chosen = frames[-1]
        for frame in reversed(frames):
            if "/wechat_decrypt_tool/" in str(frame.filename or "").replace("\\", "/"):
                chosen = frame
                break
        return f"{Path(chosen.filename).name}:{chosen.lineno}({chosen.name})"
    except Exception:
        return "unknown"


def install_process_crash_diagnostics(fault_log_path: Path | None = None) -> Path | None:
    """Enable faulthandler, Win32 signal/fault observers, os._exit/atexit hooks, and exception hooks."""
    global _crash_diagnostics_installed, _crash_diagnostics_started_at
    global _fault_log_handle, _fault_log_fd
    global _orig_sys_excepthook, _orig_thread_excepthook, _orig_os_exit
    with _crash_diagnostics_lock:
        if _crash_diagnostics_installed:
            return Path(_fault_log_handle.name) if _fault_log_handle is not None else None
        target = fault_log_path or _default_fault_log_path()
        enabled_path: Path | None = None
        _crash_diagnostics_started_at = time.monotonic()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handle = target.open("a", encoding="utf-8")
            faulthandler.enable(file=handle, all_threads=True)
            _fault_log_handle = handle
            _fault_log_fd = handle.fileno()
            enabled_path = target
            _write_fault_log_line(
                f"[diagnostics.installed] pid={os.getpid()} ppid={os.getppid()} "
                f"python={sys.version.split()[0]}"
            )
            atexit.register(_on_atexit_fault_log_close)
        except Exception as exc:
            logger.warning("Failed to enable faulthandler file %s: %s", target, exc)
            try:
                if sys.stderr is not None and not getattr(sys.stderr, "closed", False):
                    faulthandler.enable(all_threads=True)
            except Exception:
                pass

        _install_win32_diagnostic_hooks()

        prev_os_exit = os._exit
        _orig_os_exit = prev_os_exit

        def _diagnostic_os_exit(status: int) -> Any:
            _write_fault_log_line(
                f"[os._exit] pid={os.getpid()} status={status} "
                f"thread={threading.current_thread().name} "
                f"origin={_extract_safe_caller_origin(skip=2)} "
                f"{_format_request_context(blocking=False)}"
            )
            return prev_os_exit(status)

        os._exit = _diagnostic_os_exit  # type: ignore[assignment]

        prev_sys_hook = sys.excepthook
        _orig_sys_excepthook = prev_sys_hook

        def _sys_excepthook(exc_type, exc_value, exc_tb) -> None:
            if not issubclass(exc_type, KeyboardInterrupt):
                type_name = getattr(exc_type, "__name__", str(exc_type))
                origin = _extract_safe_tb_origin(exc_tb)
                _write_fault_log_line(
                    f"[sys.excepthook] pid={os.getpid()} type={type_name} origin={origin} "
                    f"{_format_request_context(blocking=False)}"
                )
                logger.critical(
                    "Unhandled main-thread exception type=%s origin=%s",
                    type_name,
                    origin,
                )
            prev_sys_hook(exc_type, exc_value, exc_tb)

        prev_thread_hook = threading.excepthook
        _orig_thread_excepthook = prev_thread_hook

        def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
            exc_type = args.exc_type
            if not issubclass(exc_type, SystemExit):
                thread_name = getattr(args.thread, "name", "unknown")
                type_name = getattr(exc_type, "__name__", str(exc_type))
                origin = _extract_safe_tb_origin(args.exc_traceback)
                _write_fault_log_line(
                    f"[threading.excepthook] pid={os.getpid()} thread={thread_name} "
                    f"type={type_name} origin={origin} {_format_request_context(blocking=False)}"
                )
                logger.error(
                    "Unhandled thread exception thread=%s type=%s origin=%s",
                    thread_name,
                    type_name,
                    origin,
                )
            prev_thread_hook(args)

        sys.excepthook = _sys_excepthook
        threading.excepthook = _thread_excepthook
        _crash_diagnostics_installed = True
        return enabled_path

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0x00000000
_WAIT_TIMEOUT = 0x00000102
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_kernel32: Any | None = None
_kernel32_lock = threading.Lock()


def _get_windows_kernel32() -> Any:
    global _kernel32
    if _kernel32 is not None:
        return _kernel32
    with _kernel32_lock:
        if _kernel32 is None:
            from ctypes import wintypes

            lib = ctypes.WinDLL("kernel32", use_last_error=True)
            lib.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            lib.OpenProcess.restype = wintypes.HANDLE
            lib.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            lib.WaitForSingleObject.restype = wintypes.DWORD
            lib.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            lib.GetExitCodeProcess.restype = wintypes.BOOL
            lib.CloseHandle.argtypes = [wintypes.HANDLE]
            lib.CloseHandle.restype = wintypes.BOOL
            _kernel32 = lib
    return _kernel32


def register_active_server(server: Any) -> None:
    """Register the currently running Uvicorn server instance for graceful shutdown."""
    global _active_server
    with _active_server_lock:
        _active_server = server


def unregister_active_server(server: Any | None = None) -> None:
    """Clear the active server registration (matching `server` if provided)."""
    global _active_server
    with _active_server_lock:
        if server is None or _active_server is server:
            _active_server = None


def get_active_server() -> Any | None:
    """Return the currently registered Uvicorn server instance, if any."""
    with _active_server_lock:
        return _active_server


@contextmanager
def active_server_scope(server: Any) -> Iterator[Any]:
    """Register `server` for the duration of the context and clear it in `finally`."""
    register_active_server(server)
    try:
        yield server
    finally:
        unregister_active_server(server)


def run_uvicorn_server(
    app: Any,
    *,
    host: str,
    port: int,
    **config_kwargs: Any,
) -> None:
    """Run a Uvicorn server registered for graceful in-process shutdown."""
    import uvicorn

    config = uvicorn.Config(app, host=host, port=port, **config_kwargs)
    server = uvicorn.Server(config)
    with active_server_scope(server):
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        except SystemExit as exc:
            _write_fault_log_line(
                f"[uvicorn.system_exit] pid={os.getpid()} code={exc.code!r} "
                f"started={getattr(server, 'started', False)} "
                f"force_exit={getattr(server, 'force_exit', False)} "
                f"{_format_request_context(blocking=False)}"
            )
            logger.error(
                "Uvicorn server exited via SystemExit code=%r started=%s force_exit=%s",
                exc.code,
                getattr(server, "started", False),
                getattr(server, "force_exit", False),
            )
            raise
        except BaseException as exc:
            origin = _extract_safe_tb_origin(exc.__traceback__)
            _write_fault_log_line(
                f"[uvicorn.abort] pid={os.getpid()} type={type(exc).__name__} origin={origin} "
                f"{_format_request_context(blocking=False)}"
            )
            logger.critical(
                "Uvicorn server aborted unexpectedly type=%s origin=%s",
                type(exc).__name__,
                origin,
            )
            raise

    if not server.started:
        _write_fault_log_line(
            f"[uvicorn.not_started] pid={os.getpid()} exiting_code=3 "
            f"{_format_request_context(blocking=False)}"
        )
        logger.error("Uvicorn server stopped before startup completed; exiting with code=3")
        sys.exit(3)
    # Uvicorn logs lifespan failures but returns normally from run().
    lifespan_should_exit = bool(getattr(getattr(server, "lifespan", None), "should_exit", False))
    if server.force_exit or lifespan_should_exit:
        captured = list(getattr(server, "_captured_signals", ()))
        _write_fault_log_line(
            f"[uvicorn.abnormal_exit] pid={os.getpid()} force_exit={server.force_exit} "
            f"lifespan_should_exit={lifespan_should_exit} captured_signals={captured} "
            f"exiting_code=1 {_format_request_context(blocking=False)}"
        )
        logger.error(
            "Uvicorn server exited abnormally (force_exit=%s lifespan_should_exit=%s captured_signals=%s); exiting with code=1",
            server.force_exit,
            lifespan_should_exit,
            captured,
        )
        sys.exit(1)


def request_graceful_shutdown() -> str:
    """Request graceful shutdown of the active backend server.

    When a `uvicorn.Server` is registered, sets `server.should_exit = True` so
    Uvicorn finishes active responses, runs FastAPI lifespan shutdown, closes
    listening sockets, and exits cleanly with code 0.

    When no server is registered (for example under an external `uvicorn` CLI or
    `reload=True`), raises `SIGTERM` in-process so Uvicorn's Python signal
    handler triggers graceful shutdown without interrupting the Windows console
    group.
    """
    server = get_active_server()
    if server is not None:
        logger.info("Requesting graceful shutdown on registered Uvicorn server")
        server.should_exit = True
        return "server"

    logger.info("No active Uvicorn server registered; raising SIGTERM for graceful shutdown")
    signal.raise_signal(signal.SIGTERM)
    return "signal"


def is_process_alive(pid: int) -> bool:
    """Return True if a process with the given PID is still running."""
    try:
        target_pid = int(pid)
    except (TypeError, ValueError):
        return False
    if target_pid <= 0:
        return False

    if os.name == "nt":
        kernel32 = _get_windows_kernel32()
        handle = kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE,
            False,
            target_pid,
        )
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            wait_result = kernel32.WaitForSingleObject(handle, 0)
            if wait_result == _WAIT_TIMEOUT:
                return True
            if wait_result == _WAIT_OBJECT_0:
                return False
            from ctypes import wintypes

            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == _STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(target_pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def can_bind_address(host: str, port: int) -> bool:
    """Return True if `(host, port)` can be bound exclusively right now."""
    try:
        target_port = int(port)
        addr = (str(host), target_port)
        family = socket.AF_INET6 if ":" in str(host) else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
            sock.bind(addr)
        return True
    except OSError:
        return False


def wait_for_process_exit_and_port_available(
    old_pid: int,
    host: str,
    port: int,
    *,
    initial_delay_s: float = 0.0,
    timeout_s: float = DEFAULT_RESTART_WAIT_TIMEOUT_S,
    poll_interval_s: float = DEFAULT_RESTART_POLL_INTERVAL_S,
    is_alive_fn: Callable[[int], bool] = is_process_alive,
    can_bind_fn: Callable[[str, int], bool] = can_bind_address,
    sleep_fn: Callable[[float], object] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> bool:
    """Wait until `old_pid` has exited and `(host, port)` can be bound."""
    delay = max(0.0, float(initial_delay_s))
    timeout = max(0.0, float(timeout_s))
    poll = max(0.01, float(poll_interval_s))
    target_port = int(port)

    if delay > 0:
        sleep_fn(delay)

    deadline = monotonic_fn() + timeout
    while True:
        if not is_alive_fn(old_pid) and can_bind_fn(host, target_port):
            return True
        remaining = deadline - monotonic_fn()
        if remaining <= 0:
            return False
        sleep_fn(min(poll, remaining))


def run_delayed_restart_launcher(
    argv: Sequence[str],
    *,
    wait_fn: Callable[..., bool] = wait_for_process_exit_and_port_available,
    popen_fn: Callable[..., Any] = subprocess.Popen,
) -> int:
    """Wait for the previous backend process and port, then spawn the replacement."""
    if len(argv) < 7 or argv[5] != "--":
        raise ValueError(
            "Expected arguments: <old_pid> <host> <port> <delay_s> <timeout_s> -- <command...>"
        )

    old_pid = int(argv[0])
    host = str(argv[1]).strip()
    port = int(argv[2])
    delay_s = float(argv[3])
    timeout_s = float(argv[4])
    target = list(argv[6:])
    if not host or port < 1 or port > 65535 or not target:
        raise ValueError("Invalid restart launcher arguments")

    ready = wait_fn(
        old_pid,
        host,
        port,
        initial_delay_s=delay_s,
        timeout_s=timeout_s,
    )
    if not ready:
        logger.error(
            "Timed out waiting for old backend pid=%s to exit and %s:%s to become available",
            old_pid,
            host,
            port,
        )
        return 1

    popen_fn(target, cwd=os.getcwd(), env=os.environ.copy())
    return 0


if __name__ == "__main__":
    sys.exit(run_delayed_restart_launcher(sys.argv[1:]))
