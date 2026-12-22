"""Short-lived Frida host driver for WeChat 4.x native send and friend acceptance.

Implements Spec Sections 4.3, 4.4, 5, 7.2, and 9.1:
- Process-wide exclusive attach/session coordination (never attaches twice concurrently).
- Short-lived lifecycle: attach -> load -> setup -> dry -> prepare -> commit ->
  poll receipts -> close -> drain (100 ms polls up to 20 s) -> unload (3 s) -> detach (3 s).
- Fail-closed quarantine on failed drain/unload/detach: NEVER force-unloads and NEVER
  kills Weixin.exe; retains (session, script) in module-level `retained_contexts` and
  records `(pid, process_started_at)` in `blocked_processes`, rejecting subsequent
  operations with `WECHAT_NATIVE_PROCESS_QUARANTINED`.
- Enforces `SEND_LEASE_MS = 120_000`, `RECEIPT_LEASE_MS = 190_000`, max 3 unsettled
  operations per burst, single recipient per burst, one-shot `operation_id` /
  `submitOnce` fence, and `epoch` invalidation on shutdown/close.
- Strictly sanitizes all RPC diagnostics and exceptions so pointers, message bodies,
  tickets, wxids, paths, and native stack traces never leak across diagnostics/errors.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import inspect
import json
import logging
import re
import secrets
import sys
import threading
import time
from typing import Any, Callable, Literal, Optional
import uuid

from .abi_catalog import NativeAbiCatalog, get_abi_catalog
from .errors import (
    ERR_FRIEND_OUTCOME_UNKNOWN,
    ERR_NATIVE_ACCOUNT_CHANGED,
    ERR_NATIVE_INVALID_REQUEST,
    ERR_NATIVE_PROCESS_QUARANTINED,
    ERR_NATIVE_SEND_UNKNOWN,
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
    NativeAccountChangedError,
    NativeBridgeError,
    NativeBusyError,
    NativeIdentityError,
    NativeManifestError,
    NativeProcessQuarantinedError,
    NativeSendUnknownError,
    NativeUnavailableError,
    NativeValidationError,
)
from .identity_probe import IdentityBindSession, probe_identity
from .models import (
    CompiledAgentBundle,
    DriverSubmissionOutcome,
    FriendAcceptCredential,
    FriendNativeResult,
    HandleIdentityBinding,
    NativeCapabilities,
    NativeReceiptEvent,
    NativeSendAction,
    ProbePurpose,
    VerifiedNativeBinding,
    compute_native_content_sha256,
    compute_payload_digest,
    is_chatroom,
    is_valid_identifier,
    is_valid_sha256,
    validate_native_send_payload,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Protocol & Lifecycle Constants (Spec Section 4.4)
# ---------------------------------------------------------------------------
RPC_TIMEOUT_S: float = 15.0
TEARDOWN_RPC_TIMEOUT_S: float = 3.0
DRAIN_TIMEOUT_S: float = 20.0
DRAIN_POLL_INTERVAL_S: float = 0.1
UNLOAD_TIMEOUT_S: float = 3.0
DETACH_TIMEOUT_S: float = 3.0

SEND_LEASE_MS: int = 120_000
RECEIPT_LEASE_MS: int = 190_000
FRIEND_COMPLETION_TIMEOUT_S: float = 120.0
FRIEND_POLL_INTERVAL_S: float = 0.1

MAX_OUTSTANDING_PER_BURST: int = 3
MAX_CONSUMED_OPERATIONS: int = 4096

# ---------------------------------------------------------------------------
# Module-Level Quarantine & Retention State (Survives Driver Re-Instantiation)
# ---------------------------------------------------------------------------
_QUARANTINE_LOCK = threading.Lock()
# Retains `(session, script)` pairs whenever drain/unload/detach fails so Python GC
# never tears down a Frida script whose native trampolines or allocations are still live.
retained_contexts: set[tuple[Any, Any]] = set()
# Records `(pid, process_started_at_utc_filetime)` for quarantined WeChat processes.
blocked_processes: set[tuple[int, str]] = set()


def is_process_quarantined(pid: int, process_started_at: str) -> bool:
    """Return True if `(pid, process_started_at)` has been quarantined."""
    with _QUARANTINE_LOCK:
        return (int(pid), str(process_started_at)) in blocked_processes


def get_blocked_processes() -> frozenset[tuple[int, str]]:
    """Return an immutable snapshot of quarantined `(pid, process_started_at)` pairs."""
    with _QUARANTINE_LOCK:
        return frozenset(blocked_processes)


def get_retained_context_count() -> int:
    """Return the number of retained `(session, script)` pairs pinned in memory."""
    with _QUARANTINE_LOCK:
        return len(retained_contexts)


# ---------------------------------------------------------------------------
# Strict Diagnostic Allowlists (Zero Pointer / Body / Ticket / Stack Leakage)
# ---------------------------------------------------------------------------
_UUID_RE = re.compile(
    r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$",
    re.IGNORECASE,
)
_SAFE_RECEIPT_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")

_ALLOWED_RPC_METHODS: frozenset[str] = frozenset(
    {
        "preflight",
        "setup",
        "dry",
        "prepare",
        "commit",
        "acknowledge",
        "nativeAccountIdentity",
        "receiptEvents",
        "releaseInvocation",
        "settleReceipt",
        "cancel",
        "close",
        "status",
        "friendSetup",
        "friendDry",
        "friendPrepare",
        "friendCommit",
        "friendStatus",
        "friendClose",
    }
)

_ALLOWED_NATIVE_CODES: frozenset[str] = frozenset(
    {
        # native_dispatch.js
        "DISPATCH_INVALID_OPERATION",
        "DISPATCH_CLOSED",
        "DISPATCH_POISONED",
        "DISPATCH_OPERATION_REUSED",
        "DISPATCH_BUSY",
        "DISPATCH_SYNC_ACTION_REQUIRED",
        "DISPATCH_OPERATION_LIMIT",
        "DISPATCH_CLOCK_FAILED",
        "DISPATCH_PID_MISMATCH",
        "DISPATCH_WINDOW_MISMATCH",
        "DISPATCH_RUNTIME_FAILED",
        "DISPATCH_POST_FAILED",
        "DISPATCH_CANCELLED",
        "DISPATCH_ACTION_IN_PROGRESS",
        "DISPATCH_DETACH_FAILED",
        "DISPATCH_TIMEOUT",
        "DISPATCH_ACTION_FAILED",
        "DISPATCH_COMPLETED",
        # native_message.js
        "NATIVE_ALLOCATION_FAILED",
        "NATIVE_ALREADY_RELEASED",
        "NATIVE_ATOMIC_UNAVAILABLE",
        "NATIVE_BAD_INPUT",
        "NATIVE_CALL_FAILED",
        "NATIVE_CONSTRUCTION_FAILED",
        "NATIVE_IMAGE_MISMATCH",
        "NATIVE_INVALID_HANDLE",
        "NATIVE_LAYOUT_MISMATCH",
        "NATIVE_MEMORY_FAILED",
        "NATIVE_PROFILE_MISMATCH",
        "NATIVE_RELEASE_FAILED",
        "NATIVE_RUNTIME_BUSY",
        "NATIVE_RUNTIME_POISONED",
        "NATIVE_RUNTIME_UNAVAILABLE",
        "NATIVE_SUBMIT_OUTCOME_UNKNOWN",
        "NATIVE_SUBMIT_REUSED",
        "NATIVE_SUBMIT_UNAVAILABLE",
        "NATIVE_ACCOUNT_CHANGED",
        # native_receipt.js
        "NATIVE_RECEIPT_LAYOUT_MISMATCH",
        "NATIVE_RECEIPT_UNAVAILABLE",
        "NATIVE_RECEIPT_PROFILE_MISMATCH",
        "NATIVE_RECEIPT_CLOCK_FAILED",
        "NATIVE_RECEIPT_IMAGE_MISMATCH",
        "NATIVE_RECEIPT_DUPLICATE_JOB",
        "NATIVE_RECEIPT_INVALID_BINDING",
        "NATIVE_RECEIPT_REUSED",
        # native_runtime.js
        "RUNTIME_API_UNAVAILABLE",
        "RUNTIME_BINDING_MISMATCH",
        "RUNTIME_CANCELLED",
        "RUNTIME_CLOSE_FAILED",
        "RUNTIME_CLOSED",
        "RUNTIME_COMMIT_REUSED",
        "RUNTIME_DEPENDENCY_UNAVAILABLE",
        "RUNTIME_DIAGNOSTICS_FAILED",
        "RUNTIME_DISPATCH_FAILED",
        "RUNTIME_DRY_FAILED",
        "RUNTIME_DRY_OWNERSHIP_RETAINED",
        "RUNTIME_DRY_REQUIRED",
        "RUNTIME_DRY_REUSED",
        "RUNTIME_INVALID_OPERATION",
        "RUNTIME_INVALID_REQUEST",
        "RUNTIME_INVALID_TEXT",
        "RUNTIME_NATIVE_FAILED",
        "RUNTIME_NOT_SETUP",
        "RUNTIME_OPERATION_MISMATCH",
        "RUNTIME_PIN_FAILED",
        "RUNTIME_PIN_UNAVAILABLE",
        "RUNTIME_PIN_UNCERTAIN",
        "RUNTIME_PREFLIGHT_FAILED",
        "RUNTIME_PREPARE_REUSED",
        "RUNTIME_RECEIPT_INVALID",
        "RUNTIME_RECEIPT_REQUIRED",
        "RUNTIME_RECEIPT_UNAVAILABLE",
        "RUNTIME_WINDOW_FULL",
        "RUNTIME_SETUP_FAILED",
        "RUNTIME_SETUP_REUSED",
        "RUNTIME_SUBMIT_RESULT_UNKNOWN",
        "RUNTIME_SUBMIT_UNAVAILABLE",
        "RUNTIME_THREAD_MISMATCH",
        "RUNTIME_ACCOUNT_UNAVAILABLE",
        "RUNTIME_ACCOUNT_CHANGED",
        # native_friend.js & native_friend_runtime.js
        "FRIEND_NATIVE_LAYOUT_MISMATCH",
        "FRIEND_NATIVE_PROFILE_MISMATCH",
        "FRIEND_NATIVE_INPUT_INVALID",
        "FRIEND_NATIVE_DEPENDENCY_UNAVAILABLE",
        "FRIEND_NATIVE_POISONED",
        "FRIEND_NATIVE_IMAGE_CHANGED",
        "FRIEND_NATIVE_CALL_FAILED",
        "FRIEND_NATIVE_OBSERVER_FAILED",
        "FRIEND_NATIVE_OPERATION_REUSED",
        "FRIEND_NATIVE_DRY_FAILED",
        "FRIEND_NATIVE_ACCOUNT_CHANGED",
        "FRIEND_NATIVE_OUTCOME_UNKNOWN",
        "FRIEND_NATIVE_PREPARE_FAILED",
        "FRIEND_NATIVE_PENDING",
        "FRIEND_RUNTIME_INVALID_REQUEST",
        "FRIEND_RUNTIME_NOT_READY",
        "FRIEND_RUNTIME_BINDING_CHANGED",
        "FRIEND_RUNTIME_PREFLIGHT_FAILED",
        "FRIEND_RUNTIME_ACCOUNT_CHANGED",
        "FRIEND_RUNTIME_PIN_FAILED",
        "FRIEND_RUNTIME_SETUP_FAILED",
        "FRIEND_RUNTIME_DRY_FAILED",
        "FRIEND_RUNTIME_PREPARE_FAILED",
        "FRIEND_RUNTIME_OUTCOME_UNKNOWN",
        # driver-level fixed native codes
        "DRIVER_RPC_TIMEOUT",
        "DRIVER_RPC_FAILED",
        "DRIVER_RPC_UNAVAILABLE",
        "DRIVER_ATTACH_TIMEOUT",
        "DRIVER_SCRIPT_TIMEOUT",
        "DRIVER_LOAD_TIMEOUT",
        "DRIVER_UNLOAD_TIMEOUT",
        "DRIVER_DETACH_TIMEOUT",
        "DRIVER_DRAIN_TIMEOUT",
        "DRIVER_INVALIDATED",
        "DRIVER_SEND_LEASE_EXPIRED",
        "DRIVER_RECEIPT_LEASE_EXPIRED",
        "DRIVER_INVALID_RESPONSE",
        "DRIVER_RECEIPT_INVALID",
        "DRIVER_UNSAFE_LIFECYCLE",
    }
)

_ALLOWED_DETACH_REASONS: frozenset[str] = frozenset(
    {
        "application-requested",
        "process-replaced",
        "process-terminated",
        "connection-terminated",
        "device-lost",
    }
)

_ALLOWED_RUNTIME_PHASES: frozenset[str] = frozenset(
    {
        "idle",
        "ready",
        "validating",
        "abi_verified",
        "dry_failed",
        "prepared",
        "constructing",
        "submitting",
        "call_completed",
        "awaiting_receipts",
        "outcome_unknown",
        "not_attempted",
        "cancelled",
    }
)

_ALLOWED_NATIVE_STAGES: frozenset[str] = frozenset(
    {
        "api.not_created",
        "api.preflight",
        "api.ready",
        "runtime.diagnostics_unavailable",
        "dry.completed",
        "submit.image",
        "submit.message.populated",
        "submit.call_completed",
        "carrier.initialize",
        "friend.not_created",
        "friend.api",
        "friend.scratch.allocate",
        "friend.scratch.bounds",
        "friend.scratch.initialize",
        "friend.construct",
        "friend.construct.validate",
        "friend.request.release",
        "friend.context.construct",
        "friend.context.release",
        "friend.dry.complete",
        "friend.execute",
    }
)


def _sanitize_code(value: Any) -> Optional[str]:
    if isinstance(value, str) and value in _ALLOWED_NATIVE_CODES:
        return value
    return None


def _sanitize_operation_uuid(value: Any) -> Optional[str]:
    if isinstance(value, str) and _UUID_RE.fullmatch(value):
        return value
    return None


def _sanitize_status_snapshot(value: Any) -> Optional[dict[str, Any]]:
    """Extract only fixed boolean/int/allowlisted stage fields from RPC status."""
    if not isinstance(value, dict):
        return None
    diag = value.get("diagnostics")
    diag_dict = diag if isinstance(diag, dict) else {}

    def _b(obj: dict[str, Any], key: str) -> Optional[bool]:
        v = obj.get(key)
        return v if isinstance(v, bool) else None

    def _i(obj: dict[str, Any], key: str) -> Optional[int]:
        v = obj.get(key)
        return v if type(v) is int and v >= -1 else None

    stage = diag_dict.get("stage")
    failure_stage = diag_dict.get("failureStage")
    phase = value.get("phase")
    return {
        "closed": _b(value, "closed"),
        "poisoned": _b(value, "poisoned"),
        "pending": _b(value, "pending"),
        "running": _b(value, "running"),
        "detached": _b(value, "detached"),
        "detachFailed": _b(value, "detachFailed"),
        "nativePinned": _b(value, "nativePinned"),
        "phase": phase if isinstance(phase, str) and phase in _ALLOWED_RUNTIME_PHASES else None,
        "diagnostics": {
            "stage": stage if isinstance(stage, str) and stage in _ALLOWED_NATIVE_STAGES else None,
            "failureStage": (
                failure_stage
                if isinstance(failure_stage, str) and failure_stage in _ALLOWED_NATIVE_STAGES
                else None
            ),
            "nativeCalls": _i(diag_dict, "nativeCalls"),
            "nativeInFlight": _i(diag_dict, "nativeInFlight"),
            "activeRecords": _i(diag_dict, "activeRecords"),
            "quarantinedRecords": _i(diag_dict, "quarantinedRecords"),
            "poisoned": _b(diag_dict, "poisoned"),
            "safeToUnload": _b(diag_dict, "safeToUnload"),
        },
    }


def _canonical_json_sha256(payload: Any) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _copy_receipt_data(value: Any, *, budget: list[int] | None = None, depth: int = 0) -> Any:
    """Strictly validate and deep-copy bounded primitive receipt payloads."""
    if budget is None:
        budget = [0]
    budget[0] += 1
    if budget[0] > 128 or depth > 6:
        raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        if len(value) > 256:
            raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
        return value
    if isinstance(value, (int, float)):
        if value != value or value in (float("inf"), float("-inf")):
            raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
        return value
    if not isinstance(value, dict):
        raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
    out: dict[str, Any] = {}
    for k, v in value.items():
        if not isinstance(k, str) or not _SAFE_RECEIPT_KEY_RE.fullmatch(k):
            raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
        out[k] = _copy_receipt_data(v, budget=budget, depth=depth + 1)
    return out


def _is_safe_drain_status(
    status: Any,
    *,
    purpose: ProbePurpose,
    receipt_required: bool,
) -> bool:
    """Verify the strict drain criteria before unloading/detaching Frida."""
    if not isinstance(status, dict):
        return False
    diag = status.get("diagnostics")
    if not isinstance(diag, dict):
        return False
    base_safe = (
        status.get("running") is False
        and status.get("pending") is False
        and status.get("detached") is True
        and status.get("nativePinned") is False
        and diag.get("safeToUnload") is True
    )
    if not base_safe:
        return False
    if purpose == "friend":
        return True
    receipts = status.get("receipts")
    receipts_supported = isinstance(receipts, dict) and receipts.get("supported") is True
    if receipt_required or receipts_supported:
        return (
            isinstance(receipts, dict)
            and receipts.get("supported") is True
            and receipts.get("closed") is True
            and receipts.get("detached") is True
            and receipts.get("pinned") is False
            and receipts.get("creationUnknown") is False
        )
    return True


def _generate_dispatch_nonce() -> str:
    """Return a 128-bit hex nonce whose high 64 bits are guaranteed non-zero."""
    for _ in range(16):
        nonce = secrets.token_hex(16)
        if nonce[:16] != "0" * 16:
            return nonce
    return "1" + secrets.token_hex(15)[1:] + secrets.token_hex(8)


def _action_supported(
    capabilities: NativeCapabilities,
    recipient: str,
    action: NativeSendAction | None,
) -> bool:
    group = is_chatroom(recipient)
    if group and not capabilities.can_send_group:
        return False
    if action is not None and not action.is_empty:
        if action.quote is not None:
            if group or action.mentions or not capabilities.can_quote or action.quote.local_type != 1:
                return False
        if action.mentions:
            if not group or not capabilities.can_mention_members:
                return False
    return True


def _default_frida_loader() -> Any:
    try:
        import frida  # type: ignore[import-not-found]
    except Exception as exc:
        raise NativeUnavailableError(
            "Frida 运行时不可用，请检查 frida 依赖是否已安装",
            stage="driver.frida_load",
            native_code="DRIVER_RPC_UNAVAILABLE",
        ) from exc
    if not callable(getattr(frida, "attach", None)):
        raise NativeUnavailableError(
            "Frida 运行时缺少 attach 接口",
            stage="driver.frida_load",
            native_code="DRIVER_RPC_UNAVAILABLE",
        )
    return frida


# ---------------------------------------------------------------------------
# Internal Control Exceptions (Never Exposed Raw)
# ---------------------------------------------------------------------------
class _DriverInternalError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------
# Public Result & Handle Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BurstHandle:
    """Opaque handle representing an active short-lived message burst attachment."""

    burst_id: str
    account_id: str
    binding: VerifiedNativeBinding
    receipt_tracking: bool
    send_deadline_monotonic: float
    opened_at: float


@dataclass(frozen=True)
class DriverCommitResult:
    """Result of committing one prepared native message operation."""

    operation_id: str
    submission: DriverSubmissionOutcome
    association_id: Optional[str] = None
    native_code: Optional[str] = None
    stage: str = "commit"
    entered: bool = False
    cleanup: Optional[str] = None


@dataclass(frozen=True)
class DriverInspectResult:
    """Result of a read-only native channel inspection (`dryProbe` + optional `friendDry`)."""

    binding: VerifiedNativeBinding
    friend_ready: bool
    friend_detail: Optional[str] = None
    abi_recipe_id: str = ""
    duration_ms: float = 0.0


@dataclass(frozen=True)
class DriverFriendInspectResult:
    """Result of a read-only native friend-acceptance ABI inspection (`friendDry`)."""

    supported: bool
    ready: bool
    wechat_version: str
    account_id: str
    native_account_id: str
    identity: HandleIdentityBinding
    abi_recipe_id: str
    checked_at: float


@dataclass(frozen=True)
class DriverFriendAcceptResult:
    """Result of executing native friend-request acceptance (`VerifyUser`)."""

    operation_id: str
    request_id: str
    state: Literal["server_accepted", "not_attempted", "outcome_unknown"]
    native_result: Optional[FriendNativeResult] = None
    error_code: Optional[str] = None
    native_code: Optional[str] = None
    stage: str = "friend_accept"
    entered: bool = False


# ---------------------------------------------------------------------------
# Internal Mutable Session & Burst State
# ---------------------------------------------------------------------------
@dataclass(eq=False)
class _AttachedContext:
    diagnostic_id: int
    purpose: ProbePurpose
    pid: int
    process_started_at: str
    process_key: str
    check: dict[str, Any]
    bundle: CompiledAgentBundle
    frida_mod: Any
    session: Any = None
    script: Any = None
    native_account_id: str = ""
    receipt_supported: bool = False
    capabilities: NativeCapabilities = field(default_factory=NativeCapabilities)
    load_started: bool = False
    terminated: bool = False
    cleaned: bool = False
    close_requested: bool = False
    quarantined: bool = False
    in_flight_rpc_count: int = 0
    cancellables: set[Any] = field(default_factory=set)
    cleanup_stage: str = "not_started"
    cleanup_error_code: Optional[str] = None
    cleanup_status: Optional[dict[str, Any]] = None
    cleanup_lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class _BurstOperationState:
    operation_id: str
    association_id: Optional[str]
    recipient: str
    content_sha256: Optional[str] = None
    payload_digest: Optional[str] = None
    committed: bool = False
    completed: bool = False
    released: bool = False
    release_digest: Optional[str] = None
    settled: bool = False
    settlement: Optional[str] = None
    receipt_deadline_monotonic: Optional[float] = None
    event_hashes: dict[int, str] = field(default_factory=dict)
    queued_credentials: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class _BurstState:
    handle: BurstHandle
    account_id: str
    expected_native_account_id: Optional[str]
    epoch: int
    context: _AttachedContext
    bind_session: IdentityBindSession
    identity: HandleIdentityBinding
    identity_key: str
    capabilities: NativeCapabilities
    session_id: str
    generation: str
    send_deadline_monotonic: float
    recipient: Optional[str] = None
    active_op: Optional[_BurstOperationState] = None
    outstanding: dict[str, _BurstOperationState] = field(default_factory=dict)
    completed: dict[str, _BurstOperationState] = field(default_factory=dict)
    accepting: bool = True
    closed: bool = False
    cleaned_ok: Optional[bool] = None
    close_lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass(frozen=True)
class _CachedBindingRecord:
    epoch: int
    identity_key: str
    process_key: str
    native_account_id: str
    capabilities: NativeCapabilities
    abi_recipe_id: str
    session_id: str
    generation: str


@dataclass(frozen=True)
class _CachedFriendBinding:
    epoch: int
    friend_epoch: int
    identity_key: str
    native_account_id: str


# ---------------------------------------------------------------------------
# Frida Host Driver
# ---------------------------------------------------------------------------
class NativeFridaDriver:
    """Thread-safe, short-lived Frida host driver with strict drain & quarantine."""

    def __init__(
        self,
        *,
        catalog: NativeAbiCatalog | None = None,
        frida_loader: Callable[[], Any] | None = None,
        identity_prober: Callable[..., HandleIdentityBinding] | None = None,
        bind_session_factory: Callable[..., IdentityBindSession] | None = None,
        rpc_timeout_s: float = RPC_TIMEOUT_S,
        teardown_rpc_timeout_s: float = TEARDOWN_RPC_TIMEOUT_S,
        drain_timeout_s: float = DRAIN_TIMEOUT_S,
        drain_poll_interval_s: float = DRAIN_POLL_INTERVAL_S,
        unload_timeout_s: float = UNLOAD_TIMEOUT_S,
        detach_timeout_s: float = DETACH_TIMEOUT_S,
        send_lease_ms: int = SEND_LEASE_MS,
        receipt_lease_ms: int = RECEIPT_LEASE_MS,
        friend_completion_timeout_s: float = FRIEND_COMPLETION_TIMEOUT_S,
        friend_poll_interval_s: float = FRIEND_POLL_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._catalog = catalog
        self._frida_loader = frida_loader or _default_frida_loader
        self._identity_prober = identity_prober or probe_identity
        self._bind_session_factory = bind_session_factory or IdentityBindSession
        self._rpc_timeout_s = float(rpc_timeout_s)
        self._teardown_rpc_timeout_s = float(teardown_rpc_timeout_s)
        self._drain_timeout_s = float(drain_timeout_s)
        self._drain_poll_interval_s = float(drain_poll_interval_s)
        self._unload_timeout_s = float(unload_timeout_s)
        self._detach_timeout_s = float(detach_timeout_s)
        self._send_lease_ms = int(send_lease_ms)
        self._receipt_lease_ms = int(receipt_lease_ms)
        self._friend_completion_timeout_s = float(friend_completion_timeout_s)
        self._friend_poll_interval_s = float(friend_poll_interval_s)
        self._clock = clock
        self._wall_clock = wall_clock
        self._sleep = sleep_fn

        # Single process-wide coordination state
        self._state_lock = threading.RLock()
        self._busy = False
        self._epoch = 0
        self._friend_epoch = 0
        self._context_seq = 0
        self._lifecycle_seq = 0
        self._contexts: set[_AttachedContext] = set()
        self._bursts: dict[str, _BurstState] = {}
        self._closed_burst_results: dict[str, bool] = {}
        self._cached_binding: Optional[_CachedBindingRecord] = None
        self._friend_bindings: dict[str, _CachedFriendBinding] = {}
        self._consumed_operations: set[str] = set()
        self._process_images: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Sanitized Diagnostics & Status Snapshot
    # ------------------------------------------------------------------
    def _log_lifecycle(
        self,
        event: str,
        ctx: Optional[_AttachedContext] = None,
        **fields: Any,
    ) -> None:
        """Emit strictly sanitized lifecycle logs (no pointers, bodies, tickets, wxids)."""
        try:
            with self._state_lock:
                self._lifecycle_seq += 1
                seq = self._lifecycle_seq
            payload = {
                "version": 1,
                "sequence": seq,
                "event": event,
                "contextId": ctx.diagnostic_id if ctx is not None else None,
                **fields,
            }
            logger.info("[XWeChatNativeLifecycle] %s", json.dumps(payload, separators=(",", ":")))
        except Exception:
            # Diagnostic sinks must never alter native ownership or return outcomes.
            pass

    def get_status_snapshot(self) -> dict[str, Any]:
        """Return a sanitized read-only snapshot of driver state."""
        with self._state_lock:
            return {
                "busy": self._busy,
                "active_burst_count": len(self._bursts),
                "epoch": self._epoch,
                "friend_epoch": self._friend_epoch,
                "quarantined_process_count": len(get_blocked_processes()),
                "retained_context_count": get_retained_context_count(),
                "cached_binding_ready": self._cached_binding is not None,
            }

    def is_quarantined(self, pid: int, process_started_at: str) -> bool:
        return is_process_quarantined(pid, process_started_at)

    # ------------------------------------------------------------------
    # Internal Guards & Quarantine
    # ------------------------------------------------------------------
    def _get_catalog(self) -> NativeAbiCatalog:
        return self._catalog if self._catalog is not None else get_abi_catalog()

    def _assert_epoch(self, expected_epoch: int, expected_friend_epoch: int | None = None) -> None:
        with self._state_lock:
            if self._epoch != expected_epoch:
                raise _DriverInternalError("DRIVER_INVALIDATED")
            if expected_friend_epoch is not None and self._friend_epoch != expected_friend_epoch:
                raise _DriverInternalError("DRIVER_INVALIDATED")

    def _assert_not_quarantined(self, identity: HandleIdentityBinding) -> None:
        if is_process_quarantined(identity.process_id, identity.process_started_at_utc_filetime):
            raise NativeProcessQuarantinedError(
                stage="driver.quarantine_check",
                native_code="DRIVER_UNSAFE_LIFECYCLE",
            )

    def _quarantine_context(self, ctx: _AttachedContext) -> None:
        """Pin `(session, script)` forever and block `(pid, process_started_at)`.

        NEVER force-unloads and NEVER kills Weixin.exe.
        """
        proc_pair = (ctx.pid, ctx.process_started_at)
        with _QUARANTINE_LOCK:
            blocked_processes.add(proc_pair)
            if ctx.session is not None or ctx.script is not None:
                retained_contexts.add((ctx.session, ctx.script))
        with self._state_lock:
            if self._cached_binding is not None and self._cached_binding.process_key == ctx.process_key:
                self._cached_binding = None
            ctx.quarantined = True
        self._log_lifecycle(
            "process_quarantined",
            ctx,
            cleanupStage=ctx.cleanup_stage,
            cleanupError=ctx.cleanup_error_code,
        )

    def _record_process_image(self, identity: HandleIdentityBinding) -> None:
        image_key = f"{identity.module.version}/{identity.module.file_sha256}"
        with self._state_lock:
            existing = self._process_images.get(identity.process_key)
            if existing is not None and existing != image_key:
                raise NativeIdentityError(
                    "检测到微信进程加载的 Weixin.dll 镜像发生变化，已中止操作",
                    helper_code="module_binding_changed",
                    stage="driver.image_check",
                    retryable=False,
                )
            if existing is None and len(self._process_images) >= 4096:
                self._process_images.clear()
            self._process_images[identity.process_key] = image_key

    def _compile_bundle(self, identity: HandleIdentityBinding) -> CompiledAgentBundle:
        catalog = self._get_catalog()
        # Manifest SHA-256 verification runs fail-closed before catalog/agent loading.
        catalog.verify_manifest()
        return catalog.compile_for_module(
            identity.module.module_path,
            identity.module.version,
            identity.module.file_sha256,
            expected_size_of_image=identity.module.image_size,
        )

    def _probe(
        self,
        account_id: str,
        *,
        purpose: ProbePurpose,
        expected_db_storage_path: str | None,
        expected_epoch: int,
        expected_friend_epoch: int | None = None,
    ) -> HandleIdentityBinding:
        def _cancel_check() -> None:
            self._assert_epoch(expected_epoch, expected_friend_epoch)

        binding = self._identity_prober(
            account_id,
            purpose=purpose,
            expected_db_storage_path=expected_db_storage_path,
            cancel_check=_cancel_check,
        )
        self._assert_epoch(expected_epoch, expected_friend_epoch)
        self._assert_not_quarantined(binding)
        self._record_process_image(binding)
        return binding

    # ------------------------------------------------------------------
    # Bounded Frida Execution Helpers (Thread + Cancellable)
    # ------------------------------------------------------------------
    def _new_cancellable(self, frida_mod: Any) -> Any:
        cancellable_cls = getattr(frida_mod, "Cancellable", None)
        if callable(cancellable_cls):
            try:
                return cancellable_cls()
            except Exception:
                return None
        return None

    def _cancel_quietly(self, cancellable: Any) -> None:
        if cancellable is None:
            return
        cancel_fn = getattr(cancellable, "cancel", None)
        if callable(cancel_fn):
            try:
                cancel_fn()
            except Exception:
                pass

    def _call_bounded(
        self,
        fn: Callable[[], Any],
        timeout_s: float,
        *,
        cancellable: Any = None,
        timeout_code: str,
        error_code: str = "DRIVER_RPC_FAILED",
    ) -> Any:
        """Execute a blocking Frida call in a daemon thread with a hard wall timeout."""
        done = threading.Event()
        box: dict[str, Any] = {}

        def _worker() -> None:
            try:
                if cancellable is not None and hasattr(cancellable, "__enter__"):
                    with cancellable:
                        box["value"] = fn()
                else:
                    box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - intentionally sanitized
                box["error"] = exc
            finally:
                done.set()

        thread = threading.Thread(target=_worker, name="xwechat-frida-call", daemon=True)
        thread.start()
        finished = done.wait(timeout=max(0.05, float(timeout_s)))
        if not finished:
            self._cancel_quietly(cancellable)
            raise _DriverInternalError(timeout_code)
        if "error" in box:
            err = box["error"]
            if isinstance(err, _DriverInternalError):
                raise err
            # NEVER propagate raw Frida exception text, addresses, or stack traces.
            raise _DriverInternalError(error_code)
        return box.get("value")

    def _get_rpc_callable(self, script: Any, method: str) -> Callable[..., Any]:
        if method not in _ALLOWED_RPC_METHODS:
            raise _DriverInternalError("DRIVER_RPC_UNAVAILABLE")
        exports = getattr(script, "exports_sync", None)
        if exports is None:
            exports = getattr(script, "exports", None)
        if exports is None:
            raise _DriverInternalError("DRIVER_RPC_UNAVAILABLE")
        fn = getattr(exports, method, None)
        if not callable(fn):
            raise _DriverInternalError("DRIVER_RPC_UNAVAILABLE")
        return fn

    def _rpc(
        self,
        ctx: _AttachedContext,
        method: str,
        args: list[Any] | None = None,
        *,
        timeout_s: float | None = None,
        teardown: bool = False,
    ) -> Any:
        if ctx.script is None or ctx.terminated:
            raise _DriverInternalError("DRIVER_RPC_UNAVAILABLE")
        call_args = list(args) if args is not None else []
        effective_timeout = self._rpc_timeout_s if timeout_s is None else float(timeout_s)
        cancellable = self._new_cancellable(ctx.frida_mod)
        op_uuid = _sanitize_operation_uuid(call_args[0]) if call_args else None
        started = self._clock()
        ctx.in_flight_rpc_count += 1
        if not teardown and cancellable is not None:
            ctx.cancellables.add(cancellable)
        try:
            rpc_fn = self._get_rpc_callable(ctx.script, method)
            result = self._call_bounded(
                lambda: rpc_fn(*call_args),
                effective_timeout,
                cancellable=cancellable,
                timeout_code="DRIVER_RPC_TIMEOUT",
                error_code="DRIVER_RPC_FAILED",
            )
            if isinstance(result, dict) and result.get("ok") is False:
                self._log_lifecycle(
                    "rpc_rejected",
                    ctx,
                    method=method,
                    operationId=op_uuid,
                    teardown=teardown,
                    code=_sanitize_code(result.get("code")),
                )
            return result
        except _DriverInternalError as exc:
            elapsed_ms = max(0, int((self._clock() - started) * 1000))
            self._log_lifecycle(
                "rpc_failed",
                ctx,
                method=method,
                operationId=op_uuid,
                teardown=teardown,
                elapsedMs=elapsed_ms,
                code=_sanitize_code(exc.code),
                terminated=ctx.terminated,
            )
            raise
        finally:
            ctx.in_flight_rpc_count = max(0, ctx.in_flight_rpc_count - 1)
            if cancellable is not None:
                ctx.cancellables.discard(cancellable)

    # ------------------------------------------------------------------
    # Attach, Open, Dry, Drain & Cleanup
    # ------------------------------------------------------------------
    def _cleanup_context(self, ctx: _AttachedContext) -> bool:
        """Strictly drain agent state before unload (3s) and detach (3s).

        Quarantines `(pid, process_started_at)` and pins `(session, script)` if
        any drain, unload, or detach step fails or times out.
        """
        with ctx.cleanup_lock:
            if ctx.cleaned or ctx.terminated:
                with self._state_lock:
                    self._contexts.discard(ctx)
                return True
            if ctx.quarantined:
                return False
            ctx.close_requested = True

            try:
                if ctx.session is None:
                    ctx.cleaned = True
                    ctx.cleanup_stage = "complete"
                    with self._state_lock:
                        self._contexts.discard(ctx)
                    return True

                if ctx.load_started and ctx.script is not None:
                    close_method = "friendClose" if ctx.purpose == "friend" else "close"
                    status_method = "friendStatus" if ctx.purpose == "friend" else "status"

                    ctx.cleanup_stage = "close"
                    try:
                        self._rpc(
                            ctx,
                            close_method,
                            [],
                            timeout_s=self._teardown_rpc_timeout_s,
                            teardown=True,
                        )
                    except _DriverInternalError as exc:
                        ctx.cleanup_error_code = _sanitize_code(exc.code)

                    deadline = self._clock() + max(0.05, self._drain_timeout_s)
                    drained = False
                    while True:
                        if ctx.terminated:
                            ctx.cleaned = True
                            ctx.cleanup_stage = "terminated"
                            with self._state_lock:
                                self._contexts.discard(ctx)
                            return True
                        ctx.cleanup_stage = "status"
                        status_res: Any = None
                        try:
                            status_res = self._rpc(
                                ctx,
                                status_method,
                                [],
                                timeout_s=self._teardown_rpc_timeout_s,
                                teardown=True,
                            )
                        except _DriverInternalError as exc:
                            ctx.cleanup_error_code = _sanitize_code(exc.code)
                        ctx.cleanup_status = _sanitize_status_snapshot(status_res)
                        if _is_safe_drain_status(
                            status_res,
                            purpose=ctx.purpose,
                            receipt_required=ctx.receipt_supported,
                        ):
                            drained = True
                            break
                        if ctx.terminated:
                            ctx.cleaned = True
                            ctx.cleanup_stage = "terminated"
                            with self._state_lock:
                                self._contexts.discard(ctx)
                            return True
                        if self._clock() >= deadline:
                            break
                        self._sleep(self._drain_poll_interval_s)

                    if not drained:
                        ctx.cleanup_error_code = "DRIVER_DRAIN_TIMEOUT"
                        self._quarantine_context(ctx)
                        return False

                # Safe drain is now proven; proceed to bounded unload (3s) -> detach (3s).
                if ctx.script is not None:
                    ctx.cleanup_stage = "unload"
                    cancellable = self._new_cancellable(ctx.frida_mod)
                    self._call_bounded(
                        lambda: ctx.script.unload(),
                        self._unload_timeout_s,
                        cancellable=cancellable,
                        timeout_code="DRIVER_UNLOAD_TIMEOUT",
                        error_code="DRIVER_UNLOAD_TIMEOUT",
                    )

                ctx.cleanup_stage = "detach"
                cancellable = self._new_cancellable(ctx.frida_mod)
                self._call_bounded(
                    lambda: ctx.session.detach(),
                    self._detach_timeout_s,
                    cancellable=cancellable,
                    timeout_code="DRIVER_DETACH_TIMEOUT",
                    error_code="DRIVER_DETACH_TIMEOUT",
                )

                ctx.cleaned = True
                ctx.cleanup_stage = "complete"
                with self._state_lock:
                    self._contexts.discard(ctx)
                return True
            except _DriverInternalError as exc:
                ctx.cleanup_error_code = _sanitize_code(exc.code)
                self._quarantine_context(ctx)
                return False
            except Exception:
                ctx.cleanup_error_code = "DRIVER_UNSAFE_LIFECYCLE"
                self._quarantine_context(ctx)
                return False

    def _open_context(
        self,
        identity: HandleIdentityBinding,
        bundle: CompiledAgentBundle,
        *,
        account_id: str,
        expected_native_account_id: str | None,
        purpose: ProbePurpose,
        expected_epoch: int,
        expected_friend_epoch: int | None = None,
    ) -> _AttachedContext:
        self._assert_not_quarantined(identity)
        self._assert_epoch(expected_epoch, expected_friend_epoch)
        if not is_valid_identifier(account_id):
            raise NativeValidationError("无效的账号标识", stage="driver.open")
        required_kind = (
            "active-friend-database-handles-candidate"
            if purpose == "friend"
            else "active-database-handles-candidate"
        )
        if identity.probe_kind != required_kind:
            raise NativeIdentityError(
                "身份探测类型与当前操作不匹配",
                helper_code="probe_purpose_mismatch",
                stage="driver.open",
                retryable=False,
            )
        if purpose == "friend":
            friend_profile = bundle.profile.get("friend")
            if not isinstance(friend_profile, dict) or friend_profile.get("version") != 1:
                raise NativeAbiUnsupportedError(
                    "当前微信版本 ABI 配置不包含好友通过支持",
                    stage="driver.open_friend",
                )

        frida_mod = self._frida_loader()
        self._assert_epoch(expected_epoch, expected_friend_epoch)

        with self._state_lock:
            self._context_seq += 1
            diag_id = self._context_seq

        check_payload = {
            "profile": copy.deepcopy(bundle.profile),
            "expectedPid": identity.process_id,
            "modulePath": identity.module.module_path,
        }
        ctx = _AttachedContext(
            diagnostic_id=diag_id,
            purpose=purpose,
            pid=identity.process_id,
            process_started_at=identity.process_started_at_utc_filetime,
            process_key=identity.process_key,
            check=check_payload,
            bundle=bundle,
            frida_mod=frida_mod,
        )
        with self._state_lock:
            self._contexts.add(ctx)

        try:
            # 1. Attach to verified Weixin.exe PID
            attach_cancellable = self._new_cancellable(frida_mod)
            if attach_cancellable is not None:
                ctx.cancellables.add(attach_cancellable)
            try:
                session = self._call_bounded(
                    lambda: frida_mod.attach(identity.process_id),
                    self._rpc_timeout_s,
                    cancellable=attach_cancellable,
                    timeout_code="DRIVER_ATTACH_TIMEOUT",
                    error_code="DRIVER_RPC_UNAVAILABLE",
                )
            finally:
                if attach_cancellable is not None:
                    ctx.cancellables.discard(attach_cancellable)

            ctx.session = session
            on_session = getattr(session, "on", None)
            if callable(on_session):
                def _on_detached(reason: Any = None, *_rest: Any) -> None:
                    safe_reason = reason if isinstance(reason, str) and reason in _ALLOWED_DETACH_REASONS else "unknown"
                    self._log_lifecycle(
                        "session_detached",
                        ctx,
                        reason=safe_reason,
                        closeRequested=ctx.close_requested,
                        inFlightRpcCount=ctx.in_flight_rpc_count,
                    )
                    if safe_reason == "process-terminated":
                        ctx.terminated = True
                        with self._state_lock:
                            self._contexts.discard(ctx)
                            if (
                                self._cached_binding is not None
                                and self._cached_binding.process_key == ctx.process_key
                            ):
                                self._cached_binding = None

                try:
                    on_session("detached", _on_detached)
                except Exception:
                    pass

            self._assert_epoch(expected_epoch, expected_friend_epoch)

            # 2. Create script (zero native work on load)
            create_cancellable = self._new_cancellable(frida_mod)
            if create_cancellable is not None:
                ctx.cancellables.add(create_cancellable)
            try:
                script = self._call_bounded(
                    lambda: session.create_script(
                        bundle.agent_source,
                        name="xwechat-native-owned-runtime",
                    ),
                    self._rpc_timeout_s,
                    cancellable=create_cancellable,
                    timeout_code="DRIVER_SCRIPT_TIMEOUT",
                    error_code="DRIVER_RPC_UNAVAILABLE",
                )
            finally:
                if create_cancellable is not None:
                    ctx.cancellables.discard(create_cancellable)

            ctx.script = script
            on_script = getattr(script, "on", None)
            if callable(on_script):
                def _on_message(message: Any = None, *_rest: Any) -> None:
                    if isinstance(message, dict) and message.get("type") == "error":
                        # Never log message['description'] or message['stack']!
                        self._log_lifecycle(
                            "script_error",
                            ctx,
                            closeRequested=ctx.close_requested,
                            inFlightRpcCount=ctx.in_flight_rpc_count,
                        )

                try:
                    on_script("message", _on_message)
                except Exception:
                    pass

            self._assert_epoch(expected_epoch, expected_friend_epoch)

            # 3. Load script
            ctx.load_started = True
            load_cancellable = self._new_cancellable(frida_mod)
            if load_cancellable is not None:
                ctx.cancellables.add(load_cancellable)
            try:
                self._call_bounded(
                    lambda: script.load(),
                    self._rpc_timeout_s,
                    cancellable=load_cancellable,
                    timeout_code="DRIVER_LOAD_TIMEOUT",
                    error_code="DRIVER_RPC_UNAVAILABLE",
                )
            finally:
                if load_cancellable is not None:
                    ctx.cancellables.discard(load_cancellable)

            self._assert_epoch(expected_epoch, expected_friend_epoch)

            # 4. Run setup / friendSetup RPC
            hwnd_int = identity.hwnd_int
            if hwnd_int <= 0:
                raise NativeIdentityError(
                    "微信主窗口句柄无效",
                    helper_code="window_unverifiable",
                    stage="driver.open",
                    retryable=False,
                )
            setup_method = "friendSetup" if purpose == "friend" else "setup"
            setup_payload = {
                "accountId": account_id,
                "check": ctx.check,
                "dispatch": {
                    "expectedPid": identity.process_id,
                    "windowHandle": f"0x{hwnd_int:x}",
                    "windowThreadId": identity.window_thread_id,
                    "randomNonce": _generate_dispatch_nonce(),
                },
            }
            setup_res = self._rpc(ctx, setup_method, [setup_payload])
            if not isinstance(setup_res, dict) or setup_res.get("ok") is not True:
                native_code = _sanitize_code(setup_res.get("code") if isinstance(setup_res, dict) else None)
                if native_code in ("RUNTIME_ACCOUNT_CHANGED", "FRIEND_RUNTIME_ACCOUNT_CHANGED", "NATIVE_ACCOUNT_CHANGED"):
                    raise NativeAccountChangedError(
                        stage="driver.setup",
                        native_code=native_code,
                    )
                raise NativeAbiUnverifiedError(
                    "原生 Frida 代理初始化验证未通过",
                    stage="driver.setup",
                    native_code=native_code or "RUNTIME_SETUP_FAILED",
                )

            if bundle.profile.get("account"):
                live_account = setup_res.get("nativeAccountId")
                if not is_valid_identifier(live_account) or "@" in live_account:
                    raise NativeAccountChangedError(
                        "无法读取有效的微信实时登录账号标识",
                        stage="driver.setup",
                        native_code="RUNTIME_ACCOUNT_UNAVAILABLE",
                    )
                ctx.native_account_id = live_account
                if expected_native_account_id is not None and live_account != expected_native_account_id:
                    raise NativeAccountChangedError(
                        stage="driver.account_verify",
                        native_code="RUNTIME_ACCOUNT_CHANGED",
                    )

            self._assert_epoch(expected_epoch, expected_friend_epoch)
            return ctx
        except BaseException as exc:
            safe = self._cleanup_context(ctx)
            if not safe and not isinstance(exc, NativeProcessQuarantinedError):
                raise NativeProcessQuarantinedError(
                    stage="driver.open_cleanup",
                    native_code=ctx.cleanup_error_code or "DRIVER_UNSAFE_LIFECYCLE",
                ) from None
            if isinstance(exc, NativeBridgeError):
                raise
            if isinstance(exc, _DriverInternalError):
                raise self._map_internal_error(exc, stage="driver.open") from None
            raise NativeUnavailableError(
                "原生 Frida 会话建立失败",
                stage="driver.open",
                native_code="DRIVER_RPC_FAILED",
            ) from None

    def _run_dry_probe(
        self,
        ctx: _AttachedContext,
        expected_epoch: int,
    ) -> NativeCapabilities:
        self._assert_epoch(expected_epoch)
        result = self._rpc(ctx, "dry", [str(uuid.uuid4()), ctx.check])
        self._assert_epoch(expected_epoch)
        if not isinstance(result, dict):
            raise NativeAbiUnverifiedError(
                "原生 dryProbe 返回结构异常",
                stage="driver.dry",
                native_code="DRIVER_INVALID_RESPONSE",
            )
        val = result.get("value")
        if (
            result.get("status") != "completed"
            or result.get("started") is not True
            or not isinstance(val, dict)
            or val.get("ok") is not True
            or val.get("nativeAbiVerified") is not True
            or val.get("constructOnly") is not True
        ):
            code = _sanitize_code(
                (val.get("code") if isinstance(val, dict) else None) or result.get("code")
            )
            if code in ("RUNTIME_ACCOUNT_CHANGED", "NATIVE_ACCOUNT_CHANGED"):
                raise NativeAccountChangedError(stage="driver.dry", native_code=code)
            raise NativeAbiUnverifiedError(
                "原生消息 ABI 干跑自检未通过",
                stage="driver.dry",
                native_code=code or "RUNTIME_DRY_FAILED",
            )
        if val.get("canSubmit") is not True:
            raise NativeAbiUnverifiedError(
                "原生消息 ABI 当前不可提交",
                stage="driver.dry",
                native_code="RUNTIME_SUBMIT_UNAVAILABLE",
            )
        ctx.receipt_supported = val.get("receiptObservationSupported") is True
        caps = NativeCapabilities(
            can_quote=val.get("canQuote") is True,
            can_mention_members=val.get("canMentionMembers") is True,
            can_send_group=val.get("canSendGroup") is True,
            can_accept_friend=False,
            receipt_tracking=ctx.receipt_supported,
        )
        ctx.capabilities = caps
        return caps

    def _run_friend_dry_probe(
        self,
        ctx: _AttachedContext,
        expected_epoch: int,
        expected_friend_epoch: int,
    ) -> None:
        self._assert_epoch(expected_epoch, expected_friend_epoch)
        result = self._rpc(ctx, "friendDry", [str(uuid.uuid4()), ctx.check])
        self._assert_epoch(expected_epoch, expected_friend_epoch)
        if not isinstance(result, dict):
            raise NativeAbiUnverifiedError(
                "好友通过 friendDry 返回结构异常",
                stage="driver.friend_dry",
                native_code="DRIVER_INVALID_RESPONSE",
            )
        val = result.get("value")
        if (
            result.get("status") != "completed"
            or result.get("started") is not True
            or not isinstance(val, dict)
            or val.get("ok") is not True
            or val.get("constructOnly") is not True
            or val.get("canSubmit") is not True
        ):
            code = _sanitize_code(
                (val.get("code") if isinstance(val, dict) else None) or result.get("code")
            )
            if code in ("FRIEND_RUNTIME_ACCOUNT_CHANGED", "FRIEND_NATIVE_ACCOUNT_CHANGED"):
                raise NativeAccountChangedError(stage="driver.friend_dry", native_code=code)
            raise NativeAbiUnverifiedError(
                "好友通过原生 ABI 干跑自检未通过",
                stage="driver.friend_dry",
                native_code=code or "FRIEND_RUNTIME_DRY_FAILED",
            )

    def _recheck_native_account(self, ctx: _AttachedContext) -> None:
        if not ctx.bundle.profile.get("account"):
            return
        res = self._rpc(ctx, "nativeAccountIdentity", [])
        if (
            not isinstance(res, dict)
            or res.get("ok") is not True
            or res.get("accountId") != ctx.native_account_id
        ):
            code = _sanitize_code(res.get("code") if isinstance(res, dict) else None)
            raise NativeAccountChangedError(
                stage="driver.account_recheck",
                native_code=code or "RUNTIME_ACCOUNT_CHANGED",
            )

    def _map_internal_error(
        self,
        exc: _DriverInternalError,
        *,
        stage: str,
    ) -> NativeBridgeError:
        code = _sanitize_code(exc.code)
        if code == "DRIVER_INVALIDATED":
            return NativeBusyError(
                "原生通道会话已失效或正在关闭",
                stage=stage,
                native_code=code,
                retryable=False,
            )
        if code in ("DRIVER_SEND_LEASE_EXPIRED", "DRIVER_RECEIPT_LEASE_EXPIRED"):
            return NativeIdentityError(
                "原生发送租约已过期，请重新建立发送会话",
                stage=stage,
                native_code=code,
                retryable=True,
            )
        if code in ("DRIVER_DRAIN_TIMEOUT", "DRIVER_UNLOAD_TIMEOUT", "DRIVER_DETACH_TIMEOUT", "DRIVER_UNSAFE_LIFECYCLE"):
            return NativeProcessQuarantinedError(stage=stage, native_code=code)
        if code in ("DRIVER_RPC_UNAVAILABLE", "DRIVER_ATTACH_TIMEOUT", "DRIVER_SCRIPT_TIMEOUT", "DRIVER_LOAD_TIMEOUT"):
            return NativeUnavailableError(
                "原生 Frida 代理连接超时或不可用",
                stage=stage,
                native_code=code,
            )
        return NativeAbiUnverifiedError(
            "原生 Frida RPC 调用异常或返回无效响应",
            stage=stage,
            native_code=code or "DRIVER_RPC_FAILED",
        )

    # ------------------------------------------------------------------
    # Exclusive Coordination Helpers
    # ------------------------------------------------------------------
    def _acquire_exclusive(self) -> tuple[int, int]:
        with self._state_lock:
            if self._busy or self._bursts:
                raise NativeBusyError(stage="driver.lock")
            self._busy = True
            return self._epoch, self._friend_epoch

    def _release_exclusive(self) -> None:
        with self._state_lock:
            self._busy = False

    def _acquire_burst_busy(self, handle: BurstHandle) -> _BurstState:
        with self._state_lock:
            if self._busy:
                raise NativeBusyError(stage="driver.burst_lock")
            burst = self._bursts.get(handle.burst_id)
            if burst is None or burst.closed or burst.context.terminated or burst.context.quarantined:
                raise NativeIdentityError(
                    "原生发送会话已关闭或失效",
                    stage="driver.burst_state",
                    native_code="DRIVER_INVALIDATED",
                    retryable=False,
                )
            if burst.epoch != self._epoch:
                raise NativeIdentityError(
                    "原生发送会话因驱动失效已终止",
                    stage="driver.burst_epoch",
                    native_code="DRIVER_INVALIDATED",
                    retryable=False,
                )
            self._busy = True
            return burst

    def _retained_burst_deadline(self, burst: _BurstState) -> float:
        deadline = burst.send_deadline_monotonic
        for op in burst.outstanding.values():
            if op.receipt_deadline_monotonic is not None:
                deadline = max(deadline, op.receipt_deadline_monotonic)
        return deadline

    def _assert_burst_lease(
        self,
        burst: _BurstState,
        *,
        access: Literal["send", "receipt", "retained"],
        operation_id: str | None = None,
    ) -> None:
        if burst.closed or burst.context.terminated or burst.context.quarantined:
            raise _DriverInternalError("DRIVER_INVALIDATED")
        self._assert_epoch(burst.epoch)
        now = self._clock()
        if now >= self._retained_burst_deadline(burst):
            raise _DriverInternalError("DRIVER_RECEIPT_LEASE_EXPIRED")
        if access == "send":
            if now >= burst.send_deadline_monotonic:
                raise _DriverInternalError("DRIVER_SEND_LEASE_EXPIRED")
        elif access == "receipt":
            assert operation_id is not None
            op = burst.outstanding.get(operation_id) or burst.completed.get(operation_id)
            if op is None or op.receipt_deadline_monotonic is None or now >= op.receipt_deadline_monotonic:
                raise _DriverInternalError("DRIVER_RECEIPT_LEASE_EXPIRED")

    # ------------------------------------------------------------------
    # Public Read-Only Inspection (`dryProbe` + `friendDry`)
    # ------------------------------------------------------------------
    def inspect(
        self,
        account_id: str,
        *,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
        include_friend: bool = True,
    ) -> DriverInspectResult:
        """Run a read-only native self-test (`dryProbe` + optional `friendDry`).

        Zero messages are sent and zero friend requests are accepted. Always drains,
        unloads, and detaches cleanly before returning.
        """
        if not is_valid_identifier(account_id):
            raise NativeValidationError("无效的账号标识", stage="driver.inspect")
        started = self._clock()
        expected_epoch, expected_friend_epoch = self._acquire_exclusive()
        ctx: Optional[_AttachedContext] = None
        friend_ctx: Optional[_AttachedContext] = None
        try:
            identity = self._probe(
                account_id,
                purpose="message",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
            )
            bundle = self._compile_bundle(identity)
            ctx = self._open_context(
                identity,
                bundle,
                account_id=account_id,
                expected_native_account_id=expected_native_account_id,
                purpose="message",
                expected_epoch=expected_epoch,
            )
            native_acct = ctx.native_account_id
            caps = self._run_dry_probe(ctx, expected_epoch)
            safe = self._cleanup_context(ctx)
            ctx = None
            if not safe:
                raise NativeProcessQuarantinedError(
                    stage="driver.inspect_cleanup",
                    native_code="DRIVER_UNSAFE_LIFECYCLE",
                )

            after = self._probe(
                account_id,
                purpose="message",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
            )
            if after.identity_key != identity.identity_key:
                raise NativeIdentityError(
                    "自检期间微信进程或句柄绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="driver.inspect_recheck",
                    retryable=True,
                )

            # Optional read-only friendDry check
            friend_ready = False
            friend_detail: Optional[str] = None
            if include_friend and isinstance(bundle.profile.get("friend"), dict):
                try:
                    friend_identity = self._probe(
                        account_id,
                        purpose="friend",
                        expected_db_storage_path=expected_db_storage_path,
                        expected_epoch=expected_epoch,
                        expected_friend_epoch=expected_friend_epoch,
                    )
                    friend_ctx = self._open_context(
                        friend_identity,
                        bundle,
                        account_id=account_id,
                        expected_native_account_id=expected_native_account_id or (native_acct or None),
                        purpose="friend",
                        expected_epoch=expected_epoch,
                        expected_friend_epoch=expected_friend_epoch,
                    )
                    friend_native_acct = friend_ctx.native_account_id
                    self._run_friend_dry_probe(friend_ctx, expected_epoch, expected_friend_epoch)
                    friend_safe = self._cleanup_context(friend_ctx)
                    friend_ctx = None
                    if not friend_safe:
                        raise NativeProcessQuarantinedError(
                            stage="driver.inspect_friend_cleanup",
                            native_code="DRIVER_UNSAFE_LIFECYCLE",
                        )
                    friend_after = self._probe(
                        account_id,
                        purpose="friend",
                        expected_db_storage_path=expected_db_storage_path,
                        expected_epoch=expected_epoch,
                        expected_friend_epoch=expected_friend_epoch,
                    )
                    if friend_after.identity_key != friend_identity.identity_key:
                        raise NativeIdentityError(
                            "好友自检期间微信进程绑定发生变化",
                            helper_code="process_binding_changed",
                            stage="driver.inspect_friend_recheck",
                            retryable=True,
                        )
                    friend_ready = True
                    with self._state_lock:
                        self._friend_bindings[account_id] = _CachedFriendBinding(
                            epoch=expected_epoch,
                            friend_epoch=expected_friend_epoch,
                            identity_key=friend_identity.identity_key,
                            native_account_id=friend_native_acct,
                        )
                except NativeIdentityError as exc:
                    # If general.db is not currently opened by WeChat, message send
                    # remains usable while can_accept_friend is reported False.
                    friend_ready = False
                    friend_detail = exc.detail

            final_caps = NativeCapabilities(
                can_quote=caps.can_quote,
                can_mention_members=caps.can_mention_members,
                can_send_group=caps.can_send_group,
                can_accept_friend=friend_ready,
                receipt_tracking=caps.receipt_tracking,
            )

            with self._state_lock:
                self._assert_epoch(expected_epoch)
                prev = self._cached_binding
                unchanged = (
                    prev is not None
                    and prev.epoch == expected_epoch
                    and prev.identity_key == identity.identity_key
                    and prev.native_account_id == native_acct
                    and prev.capabilities == final_caps
                    and prev.abi_recipe_id == bundle.recipe_id
                )
                if unchanged and prev is not None:
                    record = prev
                else:
                    record = _CachedBindingRecord(
                        epoch=expected_epoch,
                        identity_key=identity.identity_key,
                        process_key=identity.process_key,
                        native_account_id=native_acct,
                        capabilities=final_caps,
                        abi_recipe_id=bundle.recipe_id,
                        session_id=str(uuid.uuid4()),
                        generation=_canonical_json_sha256(
                            [identity.identity_key, secrets.token_hex(32)]
                        ),
                    )
                    self._cached_binding = record

            checked_at = self._wall_clock()
            verified = VerifiedNativeBinding(
                account_id=account_id,
                native_account_id=record.native_account_id,
                identity=after,
                capabilities=record.capabilities,
                abi_recipe_id=record.abi_recipe_id,
                session_id=record.session_id,
                generation=record.generation,
                checked_at=checked_at,
            )
            elapsed_ms = max(0.0, (self._clock() - started) * 1000.0)
            return DriverInspectResult(
                binding=verified,
                friend_ready=friend_ready,
                friend_detail=friend_detail,
                abi_recipe_id=bundle.recipe_id,
                duration_ms=elapsed_ms,
            )
        except NativeBridgeError:
            raise
        except _DriverInternalError as exc:
            raise self._map_internal_error(exc, stage="driver.inspect") from None
        finally:
            if friend_ctx is not None:
                self._cleanup_context(friend_ctx)
            if ctx is not None:
                self._cleanup_context(ctx)
            self._release_exclusive()

    # ------------------------------------------------------------------
    # Message Burst Lifecycle: open_burst / prepare / commit / poll_receipts / close_burst
    # ------------------------------------------------------------------
    def open_burst(
        self,
        account_id: str,
        *,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
    ) -> BurstHandle:
        """Open a short-lived exclusive burst session for a single recipient."""
        if not is_valid_identifier(account_id):
            raise NativeValidationError("无效的账号标识", stage="driver.open_burst")
        expected_epoch, _ = self._acquire_exclusive()
        bind_session: Optional[IdentityBindSession] = None
        ctx: Optional[_AttachedContext] = None
        try:
            bind_session = self._bind_session_factory(
                account_id,
                purpose="message",
                expected_db_storage_path=expected_db_storage_path,
            )

            def _cancel_check() -> None:
                self._assert_epoch(expected_epoch)

            identity = bind_session.probe(cancel_check=_cancel_check)
            self._assert_epoch(expected_epoch)
            self._assert_not_quarantined(identity)
            self._record_process_image(identity)

            bundle = self._compile_bundle(identity)
            ctx = self._open_context(
                identity,
                bundle,
                account_id=account_id,
                expected_native_account_id=expected_native_account_id,
                purpose="message",
                expected_epoch=expected_epoch,
            )
            caps = self._run_dry_probe(ctx, expected_epoch)
            after = bind_session.probe(cancel_check=_cancel_check)
            self._assert_epoch(expected_epoch)
            self._assert_not_quarantined(after)
            if after.identity_key != identity.identity_key:
                raise NativeIdentityError(
                    "建立发送会话期间微信进程或句柄绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="driver.open_burst_recheck",
                    retryable=True,
                )

            now_mono = self._clock()
            now_wall = self._wall_clock()
            send_deadline = now_mono + (float(self._send_lease_ms) / 1000.0)
            burst_id = str(uuid.uuid4())

            with self._state_lock:
                self._assert_epoch(expected_epoch)
                prev = self._cached_binding
                unchanged = (
                    prev is not None
                    and prev.epoch == expected_epoch
                    and prev.identity_key == identity.identity_key
                    and prev.native_account_id == ctx.native_account_id
                    and prev.capabilities.can_quote == caps.can_quote
                    and prev.capabilities.can_mention_members == caps.can_mention_members
                    and prev.capabilities.can_send_group == caps.can_send_group
                    and prev.abi_recipe_id == bundle.recipe_id
                )
                session_id = prev.session_id if unchanged and prev is not None else str(uuid.uuid4())
                generation = (
                    prev.generation
                    if unchanged and prev is not None
                    else _canonical_json_sha256([identity.identity_key, secrets.token_hex(32)])
                )
                self._cached_binding = _CachedBindingRecord(
                    epoch=expected_epoch,
                    identity_key=identity.identity_key,
                    process_key=identity.process_key,
                    native_account_id=ctx.native_account_id,
                    capabilities=caps,
                    abi_recipe_id=bundle.recipe_id,
                    session_id=session_id,
                    generation=generation,
                )

                verified = VerifiedNativeBinding(
                    account_id=account_id,
                    native_account_id=ctx.native_account_id,
                    identity=after,
                    capabilities=caps,
                    abi_recipe_id=bundle.recipe_id,
                    session_id=session_id,
                    generation=generation,
                    checked_at=now_wall,
                )
                handle = BurstHandle(
                    burst_id=burst_id,
                    account_id=account_id,
                    binding=verified,
                    receipt_tracking=ctx.receipt_supported,
                    send_deadline_monotonic=send_deadline,
                    opened_at=now_wall,
                )
                state = _BurstState(
                    handle=handle,
                    account_id=account_id,
                    expected_native_account_id=expected_native_account_id,
                    epoch=expected_epoch,
                    context=ctx,
                    bind_session=bind_session,
                    identity=after,
                    identity_key=identity.identity_key,
                    capabilities=caps,
                    session_id=session_id,
                    generation=generation,
                    send_deadline_monotonic=send_deadline,
                )
                self._bursts[burst_id] = state
                # Ownership transferred to burst state.
                ctx = None
                bind_session = None
                return handle
        except BaseException as exc:
            if ctx is not None:
                safe = self._cleanup_context(ctx)
                if not safe and not isinstance(exc, NativeProcessQuarantinedError):
                    if bind_session is not None:
                        bind_session.close()
                    raise NativeProcessQuarantinedError(
                        stage="driver.open_burst_cleanup",
                        native_code=ctx.cleanup_error_code or "DRIVER_UNSAFE_LIFECYCLE",
                    ) from None
            if bind_session is not None:
                bind_session.close()
            if isinstance(exc, NativeBridgeError):
                raise
            if isinstance(exc, _DriverInternalError):
                raise self._map_internal_error(exc, stage="driver.open_burst") from None
            raise NativeUnavailableError(
                "建立原生发送会话失败",
                stage="driver.open_burst",
                native_code="DRIVER_RPC_FAILED",
            ) from None
        finally:
            self._release_exclusive()

    def inspect_burst(self, burst: BurstHandle) -> VerifiedNativeBinding:
        """Re-verify handle binding and live in-memory account inside an active burst."""
        state = self._acquire_burst_busy(burst)
        failed = False
        try:
            self._assert_burst_lease(state, access="retained")
            identity = state.bind_session.probe(
                cancel_check=lambda: self._assert_burst_lease(state, access="retained")
            )
            self._assert_burst_lease(state, access="retained")
            self._assert_not_quarantined(identity)
            if identity.identity_key != state.identity_key:
                raise NativeIdentityError(
                    "微信进程或句柄绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="driver.inspect_burst",
                    retryable=True,
                )
            self._recheck_native_account(state.context)
            self._assert_burst_lease(state, access="retained")
            state.identity = identity
            return VerifiedNativeBinding(
                account_id=state.account_id,
                native_account_id=state.context.native_account_id,
                identity=identity,
                capabilities=state.capabilities,
                abi_recipe_id=state.context.bundle.recipe_id,
                session_id=state.session_id,
                generation=state.generation,
                checked_at=self._wall_clock(),
            )
        except BaseException as exc:
            failed = True
            if isinstance(exc, NativeBridgeError):
                raise
            if isinstance(exc, _DriverInternalError):
                raise self._map_internal_error(exc, stage="driver.inspect_burst") from None
            raise NativeAbiUnverifiedError(
                "原生会话复检失败",
                stage="driver.inspect_burst",
                native_code="DRIVER_RPC_FAILED",
            ) from None
        finally:
            self._release_exclusive()
            if failed:
                self.close_burst(burst)

    def prepare(
        self,
        burst: BurstHandle,
        *,
        operation_id: str,
        recipient: str,
        text: str,
        action: NativeSendAction | None = None,
        association_id: str | None = None,
    ) -> Optional[str]:
        """Validate, lock recipient & slot, invoke agent `prepare`, and re-verify identity."""
        state = self._acquire_burst_busy(burst)
        should_close_burst = False
        agent_prepared = False
        try:
            self._assert_burst_lease(state, access="retained")
            self._assert_burst_lease(state, access="send")

            if not state.accepting:
                raise NativeBusyError(
                    "当前发送会话已停止接收新消息",
                    stage="burst.prepare",
                    native_code="RUNTIME_WINDOW_FULL",
                    retryable=False,
                )
            if state.active_op is not None:
                raise NativeBusyError(
                    "当前发送会话已有未释放的提交槽位",
                    stage="burst.prepare",
                    native_code="RUNTIME_PREPARE_REUSED",
                    retryable=True,
                )
            if len(state.outstanding) >= MAX_OUTSTANDING_PER_BURST:
                raise NativeBusyError(
                    f"单次突发会话最多允许 {MAX_OUTSTANDING_PER_BURST} 条未结算消息",
                    stage="burst.window_full",
                    native_code="RUNTIME_WINDOW_FULL",
                    retryable=True,
                )
            if not is_valid_identifier(operation_id):
                raise NativeValidationError("无效的操作编号", stage="burst.prepare")
            with self._state_lock:
                if operation_id in self._consumed_operations:
                    raise NativeValidationError(
                        "操作编号已被使用，禁止重复提交",
                        stage="burst.prepare_reuse",
                        native_code="NATIVE_SUBMIT_REUSED",
                    )
                if len(self._consumed_operations) >= MAX_CONSUMED_OPERATIONS:
                    raise NativeValidationError(
                        "操作编号记录已达上限",
                        stage="burst.prepare_limit",
                        native_code="DISPATCH_OPERATION_LIMIT",
                    )

            validate_native_send_payload(recipient, text, action)

            # Enforce single recipient per burst
            if state.recipient is not None and state.recipient != recipient:
                raise NativeValidationError(
                    "单次原生突发发送会话仅允许发送给同一接收方",
                    stage="burst.single_recipient",
                    native_code="RUNTIME_BINDING_MISMATCH",
                )
            if not _action_supported(state.capabilities, recipient, action):
                raise NativeValidationError(
                    "当前原生通道能力不支持该会话或富文本操作",
                    stage="burst.capability",
                    native_code="RUNTIME_SUBMIT_UNAVAILABLE",
                )

            assoc_id: Optional[str] = None
            if state.context.receipt_supported:
                assoc_id = association_id if association_id is not None else str(uuid.uuid4())
                if not is_valid_identifier(assoc_id):
                    raise NativeValidationError("无效的回执关联编号", stage="burst.prepare")

            prepare_payload: dict[str, Any] = {
                "operationId": operation_id,
                "recipient": recipient,
                "text": text,
            }
            if assoc_id is not None:
                prepare_payload["associationId"] = assoc_id

            content_sha256: Optional[str] = None
            payload_digest: Optional[str] = None
            if action is not None and not action.is_empty:
                content_sha256 = compute_native_content_sha256(text, action)
                payload_digest = compute_payload_digest(state.account_id, recipient, text, action)
                prepare_payload["nativeAction"] = action.to_rpc_dict()
                prepare_payload["contentSha256"] = content_sha256
                prepare_payload["payloadDigest"] = payload_digest

            # Reserve operation_id and pin recipient before invoking agent prepare
            with self._state_lock:
                self._consumed_operations.add(operation_id)
            if state.recipient is None:
                state.recipient = recipient

            prep_res = self._rpc(state.context, "prepare", [prepare_payload])
            if not isinstance(prep_res, dict) or prep_res.get("ok") is not True:
                code = _sanitize_code(prep_res.get("code") if isinstance(prep_res, dict) else None)
                should_close_burst = True
                raise NativeAbiUnverifiedError(
                    "原生发送准备阶段失败",
                    stage="burst.prepare",
                    native_code=code or "RUNTIME_INVALID_REQUEST",
                )
            agent_prepared = True

            self._assert_burst_lease(state, access="send")

            # Re-verify OS handle binding + live in-memory account after prepare
            identity = state.bind_session.probe(
                cancel_check=lambda: self._assert_burst_lease(state, access="send")
            )
            self._assert_burst_lease(state, access="send")
            self._assert_not_quarantined(identity)
            if identity.identity_key != state.identity_key:
                should_close_burst = True
                raise NativeIdentityError(
                    "发送准备后微信进程句柄绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="burst.identity_recheck",
                    retryable=True,
                )
            state.identity = identity
            self._recheck_native_account(state.context)
            self._assert_burst_lease(state, access="send")

            op_state = _BurstOperationState(
                operation_id=operation_id,
                association_id=assoc_id,
                recipient=recipient,
                content_sha256=content_sha256,
                payload_digest=payload_digest,
            )
            state.active_op = op_state
            state.outstanding[operation_id] = op_state
            return assoc_id
        except _DriverInternalError as exc:
            if exc.code == "DRIVER_SEND_LEASE_EXPIRED":
                # Stop accepting new sends without destroying receipt polling for
                # already-committed operations in this burst.
                state.accepting = False
            else:
                should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.prepare") from None
        except NativeBridgeError:
            if agent_prepared:
                should_close_burst = True
            raise
        except Exception:
            should_close_burst = True
            raise NativeAbiUnverifiedError(
                "原生发送准备发生异常",
                stage="burst.prepare",
                native_code="DRIVER_RPC_FAILED",
            ) from None
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def commit(
        self,
        burst: BurstHandle,
        operation_id: str,
        *,
        before_commit_guard: Callable[[], Any] | None = None,
    ) -> DriverCommitResult:
        """Commit one prepared operation onto WeChat's UI thread (`submitOnce`)."""
        state = self._acquire_burst_busy(burst)
        commit_invoked = False
        should_close_burst = False
        op: Optional[_BurstOperationState] = None
        try:
            self._assert_burst_lease(state, access="retained")

            # Enforce one-shot submitOnce reuse rejection before touching RPC
            existing_op = state.outstanding.get(operation_id) or state.completed.get(operation_id)
            if existing_op is not None and existing_op.committed:
                raise NativeValidationError(
                    "该操作已执行提交，禁止重复调用 commit (submitOnce)",
                    stage="burst.commit_reuse",
                    native_code="NATIVE_SUBMIT_REUSED",
                )

            op = state.active_op
            if op is None or op.operation_id != operation_id:
                raise NativeValidationError(
                    "操作编号与当前已准备的操作不匹配",
                    stage="burst.commit_mismatch",
                    native_code="RUNTIME_OPERATION_MISMATCH",
                )

            self._assert_burst_lease(state, access="send")
            if not state.accepting:
                raise NativeBusyError(
                    "当前发送会话已停止接收提交",
                    stage="burst.commit",
                    native_code="RUNTIME_CANCELLED",
                    retryable=False,
                )

            # Optional synchronous guard (e.g. persist_submission to durable ledger)
            if before_commit_guard is not None:
                if not callable(before_commit_guard):
                    raise NativeValidationError("before_commit_guard 必须可调用", stage="burst.guard")
                guard_res = before_commit_guard()
                if inspect.isawaitable(guard_res):
                    if inspect.iscoroutine(guard_res):
                        guard_res.close()
                    should_close_burst = True
                    raise NativeValidationError(
                        "before_commit_guard 必须为同步回调，禁止返回协程",
                        stage="burst.guard",
                        native_code="DISPATCH_SYNC_ACTION_REQUIRED",
                    )

            self._assert_burst_lease(state, access="send")

            # Mark irreversible side-effect boundary & arm receipt lease (190_000 ms)
            op.committed = True
            op.receipt_deadline_monotonic = self._clock() + (float(self._receipt_lease_ms) / 1000.0)
            commit_invoked = True

            committed = self._rpc(
                state.context,
                "commit",
                [operation_id, state.context.check],
            )
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)

            if not isinstance(committed, dict):
                should_close_burst = True
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="outcome_unknown",
                    association_id=op.association_id,
                    native_code="DRIVER_INVALID_RESPONSE",
                    stage="commit_result",
                    entered=True,
                )

            status = committed.get("status")
            started = committed.get("started")
            val = committed.get("value")
            val_dict = val if isinstance(val, dict) else {}
            native_code = _sanitize_code(val_dict.get("code") or committed.get("code"))

            if status == "not_started" and started is False:
                should_close_burst = True
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="not_attempted",
                    association_id=None,
                    native_code=native_code,
                    stage="commit_result",
                    entered=False,
                    cleanup="owner_released",
                )

            if (
                status == "completed"
                and started is True
                and val_dict.get("phase") == "call_completed"
                and val_dict.get("entered") is True
                and val_dict.get("cleanup") == "owner_released"
            ):
                post_status = self._rpc(state.context, "status", [])
                self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
                diag = post_status.get("diagnostics") if isinstance(post_status, dict) else None
                if (
                    not isinstance(post_status, dict)
                    or not isinstance(diag, dict)
                    or post_status.get("running") is not False
                    or post_status.get("pending") is not False
                    or post_status.get("poisoned") is not False
                    or post_status.get("nativePinned") is not False
                    or diag.get("safeToUnload") is not True
                    or diag.get("poisoned") is not False
                ):
                    should_close_burst = True
                    return DriverCommitResult(
                        operation_id=operation_id,
                        submission="outcome_unknown",
                        association_id=op.association_id,
                        native_code="DRIVER_UNSAFE_LIFECYCLE",
                        stage="commit_post_status",
                        entered=True,
                        cleanup="retained",
                    )
                op.completed = True
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="call_completed",
                    association_id=op.association_id,
                    native_code="DISPATCH_COMPLETED",
                    stage="commit_result",
                    entered=True,
                    cleanup="owner_released",
                )

            # Explicit pre-entry failure inside dispatch closure (`entered is False`)
            if (
                status == "completed"
                and started is True
                and val_dict.get("phase") == "not_attempted"
                and val_dict.get("entered") is False
            ):
                should_close_burst = True
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="not_attempted",
                    association_id=None,
                    native_code=native_code,
                    stage="commit_result",
                    entered=False,
                    cleanup=(
                        val_dict.get("cleanup")
                        if val_dict.get("cleanup") in ("owner_released", "retained")
                        else None
                    ),
                )

            should_close_burst = True
            return DriverCommitResult(
                operation_id=operation_id,
                submission="outcome_unknown",
                association_id=op.association_id,
                native_code=native_code or "RUNTIME_SUBMIT_RESULT_UNKNOWN",
                stage="commit_result",
                entered=True,
                cleanup=(
                    val_dict.get("cleanup")
                    if val_dict.get("cleanup") in ("owner_released", "retained")
                    else "retained"
                ),
            )
        except NativeBridgeError:
            if not commit_invoked:
                # Guard or validation failed before commit RPC; clear dangling prepared op
                if op is not None and not op.committed:
                    state.outstanding.pop(op.operation_id, None)
                    if state.active_op is op:
                        state.active_op = None
                    should_close_burst = True
                raise
            should_close_burst = True
            return DriverCommitResult(
                operation_id=operation_id,
                submission="outcome_unknown",
                association_id=op.association_id if op is not None else None,
                native_code="RUNTIME_SUBMIT_RESULT_UNKNOWN",
                stage="commit",
                entered=True,
            )
        except _DriverInternalError as exc:
            if commit_invoked:
                should_close_burst = True
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="outcome_unknown",
                    association_id=op.association_id if op is not None else None,
                    native_code=_sanitize_code(exc.code) or "DRIVER_RPC_FAILED",
                    stage="commit",
                    entered=True,
                )
            if exc.code == "DRIVER_SEND_LEASE_EXPIRED":
                state.accepting = False
                if op is not None and not op.committed:
                    state.outstanding.pop(op.operation_id, None)
                    if state.active_op is op:
                        state.active_op = None
            else:
                should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.commit") from None
        except Exception:
            should_close_burst = True
            if commit_invoked:
                return DriverCommitResult(
                    operation_id=operation_id,
                    submission="outcome_unknown",
                    association_id=op.association_id if op is not None else None,
                    native_code="DRIVER_RPC_FAILED",
                    stage="commit",
                    entered=True,
                )
            raise
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def submit_in_burst(
        self,
        burst: BurstHandle,
        *,
        operation_id: str,
        recipient: str,
        text: str,
        action: NativeSendAction | None = None,
        association_id: str | None = None,
        before_commit_guard: Callable[[], Any] | None = None,
    ) -> DriverCommitResult:
        """Convenience wrapper executing `prepare` followed immediately by `commit`."""
        self.prepare(
            burst,
            operation_id=operation_id,
            recipient=recipient,
            text=text,
            action=action,
            association_id=association_id,
        )
        return self.commit(
            burst,
            operation_id,
            before_commit_guard=before_commit_guard,
        )

    def poll_receipts(
        self,
        burst: BurstHandle,
        operation_id: str,
    ) -> list[NativeReceiptEvent]:
        """Read and strictly validate observed receipt events for a committed operation."""
        state = self._acquire_burst_busy(burst)
        should_close_burst = False
        try:
            self._assert_burst_lease(state, access="retained")
            op = state.outstanding.get(operation_id) or state.completed.get(operation_id)
            if not is_valid_identifier(operation_id) or op is None or not op.completed:
                raise NativeValidationError("无效的回执轮询操作编号", stage="burst.receipts")
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if not op.association_id:
                return []

            res = self._rpc(state.context, "receiptEvents", [operation_id])
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if (
                not isinstance(res, dict)
                or res.get("ok") is not True
                or not isinstance(res.get("events"), list)
                or len(res["events"]) > 64
            ):
                should_close_burst = True
                raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

            expected_profile_id = state.context.bundle.profile.get("id")
            parsed_events: list[NativeReceiptEvent] = []
            for raw_item in res["events"]:
                event = _copy_receipt_data(raw_item)
                if not isinstance(event, dict):
                    raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

                kind = event.get("kind")
                expected_keys = {
                    "version",
                    "operationId",
                    "associationId",
                    "sequence",
                    "kind",
                    "observedAt",
                    "observedTickMs",
                    "clock",
                    "correlation",
                    "evidence",
                }
                if kind == "local_queued":
                    expected_keys.update({"queuedAt", "queuedTickMs"})
                elif kind == "business_result":
                    expected_keys.add("outcome")
                else:
                    raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

                if op.content_sha256 is not None:
                    expected_keys.update({"contentSha256", "payloadDigest"})

                if set(event.keys()) != expected_keys:
                    raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

                seq = event.get("sequence")
                observed_at = event.get("observedAt")
                observed_tick = event.get("observedTickMs")
                corr = event.get("correlation")
                evid = event.get("evidence")
                if (
                    event.get("version") != 1
                    or event.get("operationId") != operation_id
                    or event.get("associationId") != op.association_id
                    or type(seq) is not int
                    or seq <= 0
                    or event.get("clock") != "GetTickCount64"
                    or not isinstance(observed_at, (int, float))
                    or isinstance(observed_at, bool)
                    or observed_at <= 0
                    or not isinstance(observed_tick, (int, float))
                    or isinstance(observed_tick, bool)
                    or observed_tick < 0
                    or not isinstance(corr, dict)
                    or corr.get("modelId") != f"{op.association_id}.model"
                    or not isinstance(evid, dict)
                    or evid.get("profileId") != expected_profile_id
                    or evid.get("originalObjectMatched") is not True
                    or evid.get("jobMatched") is not True
                    or evid.get("modelMatched") is not True
                ):
                    raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

                if op.content_sha256 is not None:
                    if (
                        event.get("contentSha256") != op.content_sha256
                        or event.get("payloadDigest") != op.payload_digest
                    ):
                        raise _DriverInternalError("DRIVER_RECEIPT_INVALID")

                queued_at: Optional[float] = None
                queued_tick: Optional[int] = None
                outcome: Optional[Literal["accepted", "rejected", "unknown"]] = None

                if kind == "local_queued":
                    qa = event.get("queuedAt")
                    qt = event.get("queuedTickMs")
                    if (
                        evid.get("source") != "native_send_queue"
                        or evid.get("queueRetained") is not True
                        or not isinstance(qa, (int, float))
                        or isinstance(qa, bool)
                        or qa <= 0
                        or not isinstance(qt, (int, float))
                        or isinstance(qt, bool)
                        or qt < 0
                    ):
                        raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
                    queued_at = float(qa)
                    queued_tick = int(qt)
                else:
                    out_val = event.get("outcome")
                    if (
                        evid.get("source") != "native_business_response"
                        or out_val not in ("accepted", "rejected", "unknown")
                    ):
                        raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
                    outcome = out_val

                cred_sha = _canonical_json_sha256(event)
                prev_hash = op.event_hashes.get(seq)
                if prev_hash is not None and prev_hash != cred_sha:
                    raise _DriverInternalError("DRIVER_RECEIPT_INVALID")
                op.event_hashes[seq] = cred_sha
                if kind == "local_queued":
                    op.queued_credentials[cred_sha] = event

                local_id_raw = corr.get("localIdRaw")
                create_time_raw = corr.get("createTimeRaw")
                server_msg_id = corr.get("serverMessageId")
                base_code = evid.get("baseCode")
                item_code = evid.get("itemCode")

                parsed_events.append(
                    NativeReceiptEvent(
                        version=1,
                        operation_id=operation_id,
                        association_id=op.association_id,
                        sequence=seq,
                        kind=kind,
                        observed_at=float(observed_at),
                        observed_tick_ms=int(observed_tick),
                        clock="GetTickCount64",
                        outcome=outcome,
                        queued_at=queued_at,
                        queued_tick_ms=queued_tick,
                        local_id_raw=local_id_raw if type(local_id_raw) is int else None,
                        create_time_raw=create_time_raw if type(create_time_raw) is int else None,
                        server_message_id=server_msg_id if isinstance(server_msg_id, str) else None,
                        base_code=base_code if type(base_code) is int else None,
                        item_code=item_code if type(item_code) is int else None,
                        credential_sha256=cred_sha,
                        correlation=corr,
                        evidence=evid,
                    )
                )

            return parsed_events
        except _DriverInternalError as exc:
            if exc.code != "DRIVER_RECEIPT_LEASE_EXPIRED":
                should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.poll_receipts") from None
        except NativeBridgeError:
            raise
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def release_invocation(
        self,
        burst: BurstHandle,
        operation_id: str,
        *,
        association_id: str,
        credential_sha256: str,
    ) -> None:
        """Release the active commit slot after persisting an observed `local_queued` credential."""
        state = self._acquire_burst_busy(burst)
        should_close_burst = False
        try:
            self._assert_burst_lease(state, access="retained")
            op = state.outstanding.get(operation_id)
            if (
                op is None
                or not op.completed
                or op.association_id != association_id
                or not is_valid_sha256(credential_sha256)
                or credential_sha256 not in op.queued_credentials
            ):
                raise NativeValidationError("无效的队列凭证，无法释放提交槽位", stage="burst.release")
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if op.released:
                if op.release_digest != credential_sha256:
                    raise NativeValidationError("队列凭证摘要不一致", stage="burst.release")
                return
            if state.active_op is not op:
                raise NativeValidationError("待释放操作非当前活动槽位", stage="burst.release")

            res = self._rpc(
                state.context,
                "releaseInvocation",
                [
                    operation_id,
                    {
                        "associationId": association_id,
                        "credentialSha256": credential_sha256,
                        "durable": True,
                    },
                ],
            )
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if not isinstance(res, dict) or res.get("ok") is not True:
                should_close_burst = True
                code = _sanitize_code(res.get("code") if isinstance(res, dict) else None)
                raise NativeAbiUnverifiedError(
                    "释放原生提交槽位失败",
                    stage="burst.release",
                    native_code=code or "DRIVER_UNSAFE_LIFECYCLE",
                )
            op.released = True
            op.release_digest = credential_sha256
            state.active_op = None
        except _DriverInternalError as exc:
            if exc.code != "DRIVER_RECEIPT_LEASE_EXPIRED":
                should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.release") from None
        except NativeBridgeError:
            raise
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def settle_receipt(
        self,
        burst: BurstHandle,
        operation_id: str,
        *,
        association_id: str,
        outcome: Literal["accepted", "rejected", "unknown"],
    ) -> None:
        """Mark an unsettled burst operation terminal and free one of the 3 window slots."""
        state = self._acquire_burst_busy(burst)
        should_close_burst = False
        try:
            self._assert_burst_lease(state, access="retained")
            op = state.outstanding.get(operation_id) or state.completed.get(operation_id)
            if (
                op is None
                or not op.released
                or op.association_id != association_id
                or outcome not in ("accepted", "rejected", "unknown")
            ):
                raise NativeValidationError("无效的回执结算参数", stage="burst.settle")
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if op.settled:
                if op.settlement != outcome:
                    raise NativeValidationError("回执结算结果与历史记录冲突", stage="burst.settle")
                return

            if outcome != "accepted":
                state.accepting = False

            res = self._rpc(
                state.context,
                "settleReceipt",
                [operation_id, {"associationId": association_id, "outcome": outcome}],
            )
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if not isinstance(res, dict) or res.get("ok") is not True:
                should_close_burst = True
                code = _sanitize_code(res.get("code") if isinstance(res, dict) else None)
                raise NativeAbiUnverifiedError(
                    "结算原生回执失败",
                    stage="burst.settle",
                    native_code=code or "DRIVER_UNSAFE_LIFECYCLE",
                )
            op.settled = True
            op.settlement = outcome
            state.outstanding.pop(operation_id, None)
            state.completed[operation_id] = op
        except _DriverInternalError as exc:
            if exc.code != "DRIVER_RECEIPT_LEASE_EXPIRED":
                should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.settle") from None
        except NativeBridgeError:
            raise
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def acknowledge_burst(self, burst: BurstHandle, operation_id: str) -> None:
        """Acknowledge a completed operation when receipt tracking is not used."""
        state = self._acquire_burst_busy(burst)
        should_close_burst = False
        try:
            self._assert_burst_lease(state, access="retained")
            op = state.active_op
            if op is None or op.operation_id != operation_id or not op.completed:
                raise NativeValidationError("无效的确认操作编号", stage="burst.acknowledge")
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            res = self._rpc(state.context, "acknowledge", [operation_id])
            self._assert_burst_lease(state, access="receipt", operation_id=operation_id)
            if not isinstance(res, dict) or res.get("ok") is not True:
                should_close_burst = True
                code = _sanitize_code(res.get("code") if isinstance(res, dict) else None)
                raise NativeAbiUnverifiedError(
                    "原生确认操作失败",
                    stage="burst.acknowledge",
                    native_code=code or "DRIVER_UNSAFE_LIFECYCLE",
                )
            op.released = True
            op.settled = True
            state.outstanding.pop(operation_id, None)
            state.completed[operation_id] = op
            state.active_op = None
        except _DriverInternalError as exc:
            should_close_burst = True
            raise self._map_internal_error(exc, stage="burst.acknowledge") from None
        except NativeBridgeError:
            raise
        finally:
            self._release_exclusive()
            if should_close_burst:
                self.close_burst(burst)

    def close_burst(self, burst: BurstHandle) -> bool:
        """Close, safely drain, unload, detach, and tear down an active burst."""
        with self._state_lock:
            state = self._bursts.get(burst.burst_id)
            if state is None:
                return self._closed_burst_results.get(burst.burst_id, False)

        with state.close_lock:
            if state.cleaned_ok is not None:
                return state.cleaned_ok
            state.closed = True
            self._log_lifecycle(
                "burst_close",
                state.context,
                outstandingCount=len(state.outstanding),
                completedCount=len(state.completed),
            )
            safe = self._cleanup_context(state.context)
            helper_closed = state.bind_session.close()
            result = bool(safe and helper_closed)
            state.cleaned_ok = result
            with self._state_lock:
                self._bursts.pop(burst.burst_id, None)
                if len(self._closed_burst_results) >= 256:
                    self._closed_burst_results.clear()
                self._closed_burst_results[burst.burst_id] = result
            self._log_lifecycle(
                "burst_closed",
                state.context,
                safe=safe,
                helperClosed=helper_closed,
                cleanupStage=state.context.cleanup_stage,
                cleanupError=state.context.cleanup_error_code,
            )
            return result

    # ------------------------------------------------------------------
    # Friend Acceptance Lifecycle: inspect_friend / accept_friend
    # ------------------------------------------------------------------
    def inspect_friend(
        self,
        account_id: str,
        *,
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
    ) -> DriverFriendInspectResult:
        """Run a read-only native friend-request ABI self-test (`friendDry`)."""
        if not is_valid_identifier(account_id):
            raise NativeValidationError("无效的账号标识", stage="driver.inspect_friend")
        expected_epoch, expected_friend_epoch = self._acquire_exclusive()
        ctx: Optional[_AttachedContext] = None
        try:
            with self._state_lock:
                self._friend_bindings.pop(account_id, None)
            identity = self._probe(
                account_id,
                purpose="friend",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )
            bundle = self._compile_bundle(identity)
            ctx = self._open_context(
                identity,
                bundle,
                account_id=account_id,
                expected_native_account_id=expected_native_account_id,
                purpose="friend",
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )
            native_acct = ctx.native_account_id
            self._run_friend_dry_probe(ctx, expected_epoch, expected_friend_epoch)
            safe = self._cleanup_context(ctx)
            ctx = None
            if not safe:
                raise NativeProcessQuarantinedError(
                    stage="driver.inspect_friend_cleanup",
                    native_code="DRIVER_UNSAFE_LIFECYCLE",
                )
            after = self._probe(
                account_id,
                purpose="friend",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )
            if after.identity_key != identity.identity_key:
                raise NativeIdentityError(
                    "好友自检期间微信进程绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="driver.inspect_friend_recheck",
                    retryable=True,
                )
            with self._state_lock:
                self._assert_epoch(expected_epoch, expected_friend_epoch)
                self._friend_bindings[account_id] = _CachedFriendBinding(
                    epoch=expected_epoch,
                    friend_epoch=expected_friend_epoch,
                    identity_key=identity.identity_key,
                    native_account_id=native_acct,
                )
            return DriverFriendInspectResult(
                supported=True,
                ready=True,
                wechat_version=identity.module.version,
                account_id=account_id,
                native_account_id=native_acct,
                identity=after,
                abi_recipe_id=bundle.recipe_id,
                checked_at=self._wall_clock(),
            )
        except NativeBridgeError:
            raise
        except _DriverInternalError as exc:
            raise self._map_internal_error(exc, stage="driver.inspect_friend") from None
        finally:
            if ctx is not None:
                self._cleanup_context(ctx)
            self._release_exclusive()

    def _validate_friend_credential(
        self,
        credential: Any,
        *,
        username: str,
        fingerprint: str,
        received_at: int,
    ) -> FriendAcceptCredential:
        if not isinstance(credential, FriendAcceptCredential):
            raise NativeValidationError("好友凭证对象无效", stage="friend.guard")
        if (
            credential.username != username
            or credential.fingerprint != fingerprint
            or credential.received_at != received_at
            or not is_valid_identifier(credential.request_username)
            or not isinstance(credential.encrypted_username, str)
            or not credential.encrypted_username.strip()
            or len(credential.encrypted_username) > 1024
            or "\x00" in credential.encrypted_username
            or not isinstance(credential.ticket, str)
            or not credential.ticket.strip()
            or len(credential.ticket) > 8192
            or "\x00" in credential.ticket
            or type(credential.scene) is not int
            or credential.scene < 0
            or credential.scene > 0xFFFFFFFF
            or not isinstance(credential.remark, str)
            or len(credential.remark) > 8192
            or "\x00" in credential.remark
            or not isinstance(credential.labels, str)
            or len(credential.labels) > 8192
            or "\x00" in credential.labels
            or not isinstance(credential.verification, str)
            or len(credential.verification) > 2000
            or "\x00" in credential.verification
        ):
            raise NativeValidationError("好友凭证校验未通过", stage="friend.guard")
        return credential

    def accept_friend(
        self,
        account_id: str,
        *,
        operation_id: str,
        request_id: str,
        username: str,
        fingerprint: str,
        received_at: int,
        before_commit_guard: Callable[[], FriendAcceptCredential],
        expected_db_storage_path: str | None = None,
        expected_native_account_id: str | None = None,
    ) -> DriverFriendAcceptResult:
        """Execute native VerifyUser with server-side `before_commit_guard` re-read.

        `before_commit_guard` is invoked AFTER `friendSetup` + `friendDry` +
        `friendPrepare` and BEFORE `friendCommit`. If `before_commit_guard` raises
        or returns an invalid credential, `friendCommit` is NEVER called and this
        method cleans up safely and returns `state="not_attempted"`.
        """
        with self._state_lock:
            if operation_id in self._consumed_operations:
                return DriverFriendAcceptResult(
                    operation_id=operation_id,
                    request_id=request_id,
                    state="outcome_unknown",
                    error_code=ERR_FRIEND_OUTCOME_UNKNOWN,
                    native_code="FRIEND_NATIVE_OPERATION_REUSED",
                    stage="operation_reused",
                    entered=False,
                )

        if (
            not is_valid_identifier(operation_id)
            or not is_valid_identifier(account_id)
            or not is_valid_identifier(request_id)
            or not is_valid_identifier(username)
            or not is_valid_sha256(fingerprint)
            or type(received_at) is not int
            or received_at <= 0
            or not callable(before_commit_guard)
        ):
            raise NativeValidationError("好友通过请求参数无效", stage="friend.validate")

        expected_epoch, expected_friend_epoch = self._acquire_exclusive()
        ctx: Optional[_AttachedContext] = None
        committed = False
        entered = False
        state: Literal["server_accepted", "not_attempted", "outcome_unknown"] = "not_attempted"
        native_result: Optional[FriendNativeResult] = None
        error_code: Optional[str] = None
        native_code: Optional[str] = None
        stage = "friend.probe"
        credential: Optional[FriendAcceptCredential] = None
        try:
            with self._state_lock:
                if len(self._consumed_operations) >= MAX_CONSUMED_OPERATIONS:
                    raise NativeValidationError("操作编号记录已达上限", stage="friend.limit")

            identity = self._probe(
                account_id,
                purpose="friend",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )
            bundle = self._compile_bundle(identity)
            if not isinstance(bundle.profile.get("friend"), dict) or bundle.profile["friend"].get("version") != 1:
                raise NativeAbiUnsupportedError(
                    "当前微信版本暂不支持原生好友通过",
                    stage="friend.abi",
                )

            with self._state_lock:
                self._consumed_operations.add(operation_id)

            stage = "friend.open"
            ctx = self._open_context(
                identity,
                bundle,
                account_id=account_id,
                expected_native_account_id=expected_native_account_id,
                purpose="friend",
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )

            stage = "friend.dry"
            self._run_friend_dry_probe(ctx, expected_epoch, expected_friend_epoch)

            stage = "friend.prepare"
            prep_payload = {
                "operationId": operation_id,
                "accountId": account_id,
                "requestId": request_id,
                "username": username,
                "fingerprint": fingerprint,
                "receivedAt": received_at,
            }
            prep_res = self._rpc(ctx, "friendPrepare", [prep_payload])
            if not isinstance(prep_res, dict) or prep_res.get("ok") is not True:
                native_code = _sanitize_code(prep_res.get("code") if isinstance(prep_res, dict) else None)
                raise NativeAbiUnverifiedError(
                    "好友通过准备阶段失败",
                    stage="friend.prepare",
                    native_code=native_code or "FRIEND_RUNTIME_PREPARE_FAILED",
                )

            stage = "friend.identity_recheck"
            after_prepare = self._probe(
                account_id,
                purpose="friend",
                expected_db_storage_path=expected_db_storage_path,
                expected_epoch=expected_epoch,
                expected_friend_epoch=expected_friend_epoch,
            )
            if after_prepare.identity_key != identity.identity_key:
                raise NativeIdentityError(
                    "好友通过准备后微信进程绑定发生变化",
                    helper_code="process_binding_changed",
                    stage="friend.identity_recheck",
                    retryable=True,
                )

            # Server-side pre-commit guard: re-reads FMessageTable + contact.db
            # live and supplies the verified credential right before friendCommit.
            stage = "friend.guard"
            guard_aborted = False
            try:
                guard_output = before_commit_guard()
                if inspect.isawaitable(guard_output):
                    if inspect.iscoroutine(guard_output):
                        guard_output.close()
                    raise NativeValidationError("好友提交前守卫必须为同步回调", stage="friend.guard")
                credential = self._validate_friend_credential(
                    guard_output,
                    username=username,
                    fingerprint=fingerprint,
                    received_at=received_at,
                )
            except NativeBridgeError as guard_exc:
                state = "not_attempted"
                error_code = guard_exc.code
                native_code = guard_exc.native_code
                entered = False
                guard_aborted = True
            except Exception:
                state = "not_attempted"
                error_code = ERR_NATIVE_INVALID_REQUEST
                entered = False
                guard_aborted = True

            if not guard_aborted:
                self._assert_epoch(expected_epoch, expected_friend_epoch)

                # Final handle proof after DB guard read before entering VerifyUser
                stage = "friend.final_identity"
                final_identity = self._probe(
                    account_id,
                    purpose="friend",
                    expected_db_storage_path=expected_db_storage_path,
                    expected_epoch=expected_epoch,
                    expected_friend_epoch=expected_friend_epoch,
                )
                if final_identity.identity_key != identity.identity_key:
                    state = "not_attempted"
                    error_code = ERR_NATIVE_ACCOUNT_CHANGED
                    entered = False
                    guard_aborted = True

            if not guard_aborted and credential is not None:
                stage = "friend.commit"
                committed = True
                state = "outcome_unknown"
                cred_rpc = credential.to_rpc_dict()
                credential = None
                submit_res = self._rpc(
                    ctx,
                    "friendCommit",
                    [operation_id, cred_rpc, ctx.check],
                )
                cred_rpc.clear()
                self._assert_epoch(expected_epoch, expected_friend_epoch)

                if not isinstance(submit_res, dict):
                    entered = True
                    error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                    native_code = "DRIVER_INVALID_RESPONSE"
                elif submit_res.get("status") == "not_started" and submit_res.get("started") is False:
                    state = "not_attempted"
                    entered = False
                    native_code = _sanitize_code(submit_res.get("code"))
                elif (
                    submit_res.get("status") == "completed"
                    and submit_res.get("started") is True
                    and isinstance(submit_res.get("value"), dict)
                    and submit_res["value"].get("entered") is True
                ):
                    entered = True
                    stage = "friend.poll_status"
                    deadline = self._clock() + max(0.1, self._friend_completion_timeout_s)
                    while True:
                        self._assert_epoch(expected_epoch, expected_friend_epoch)
                        progress = self._rpc(ctx, "friendStatus", [])
                        self._assert_epoch(expected_epoch, expected_friend_epoch)
                        if not isinstance(progress, dict) or progress.get("operationId") != operation_id:
                            native_code = "DRIVER_INVALID_RESPONSE"
                            error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                            state = "outcome_unknown"
                            break
                        if progress.get("completed") is True:
                            obs = progress.get("result")
                            if (
                                isinstance(obs, dict)
                                and obs.get("state") in ("server_accepted", "outcome_unknown")
                                and obs.get("successByte") in (0, 1)
                                and type(obs.get("errorCode")) is int
                                and -2147483648 <= obs["errorCode"] <= 2147483647
                                and obs["state"]
                                == ("server_accepted" if obs["successByte"] == 1 else "outcome_unknown")
                            ):
                                native_result = FriendNativeResult(
                                    success_byte=obs["successByte"],
                                    error_code=obs["errorCode"],
                                    state=obs["state"],
                                )
                                state = obs["state"]
                                if state == "outcome_unknown":
                                    error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                                break
                            native_code = "DRIVER_INVALID_RESPONSE"
                            error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                            state = "outcome_unknown"
                            break
                        diag = progress.get("diagnostics")
                        if isinstance(diag, dict) and diag.get("poisoned") is True:
                            error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                            native_code = "FRIEND_NATIVE_POISONED"
                            state = "outcome_unknown"
                            break
                        if self._clock() >= deadline:
                            error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                            native_code = "DRIVER_RPC_TIMEOUT"
                            state = "outcome_unknown"
                            break
                        self._sleep(self._friend_poll_interval_s)
                else:
                    entered = True
                    val_dict = submit_res.get("value") if isinstance(submit_res.get("value"), dict) else {}
                    native_code = _sanitize_code(val_dict.get("code") or submit_res.get("code"))
                    error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                    state = "outcome_unknown"
        except NativeBridgeError as exc:
            if committed:
                state = "outcome_unknown"
                entered = True
                error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                native_code = exc.native_code
            else:
                raise
        except _DriverInternalError as exc:
            native_code = _sanitize_code(exc.code)
            if committed:
                state = "outcome_unknown"
                entered = True
                error_code = ERR_FRIEND_OUTCOME_UNKNOWN
            else:
                raise self._map_internal_error(exc, stage=stage) from None
        except Exception:
            if committed:
                state = "outcome_unknown"
                entered = True
                error_code = ERR_FRIEND_OUTCOME_UNKNOWN
                native_code = "DRIVER_RPC_FAILED"
            else:
                raise NativeAbiUnverifiedError(
                    "好友通过准备阶段发生异常",
                    stage=stage,
                    native_code="DRIVER_RPC_FAILED",
                ) from None
        finally:
            credential = None
            safe = True
            if ctx is not None:
                safe = self._cleanup_context(ctx)
            with self._state_lock:
                epoch_changed = self._epoch != expected_epoch or self._friend_epoch != expected_friend_epoch
            self._release_exclusive()
            if not safe or epoch_changed:
                if committed:
                    state = "outcome_unknown"
                    entered = True
                    error_code = ERR_FRIEND_OUTCOME_UNKNOWN if epoch_changed else ERR_NATIVE_PROCESS_QUARANTINED
                elif not safe:
                    error_code = ERR_NATIVE_PROCESS_QUARANTINED

        return DriverFriendAcceptResult(
            operation_id=operation_id,
            request_id=request_id,
            state=state,
            native_result=native_result,
            error_code=error_code,
            native_code=native_code,
            stage=stage,
            entered=entered,
        )

    # ------------------------------------------------------------------
    # Epoch Invalidation & Shutdown Cleanup
    # ------------------------------------------------------------------
    def invalidate(self) -> None:
        """Invalidate all cached bindings/epochs and safely drain active sessions."""
        with self._state_lock:
            self._epoch += 1
            self._friend_epoch += 1
            self._cached_binding = None
            self._friend_bindings.clear()
            active_burst_handles = [state.handle for state in self._bursts.values()]
            active_contexts = list(self._contexts)
            self._log_lifecycle(
                "driver_invalidate",
                None,
                epoch=self._epoch,
                burstCount=len(active_burst_handles),
                contextCount=len(active_contexts),
                busy=self._busy,
            )

        for handle in active_burst_handles:
            try:
                self.close_burst(handle)
            except Exception:
                pass

        for ctx in active_contexts:
            for cancellable in list(ctx.cancellables):
                self._cancel_quietly(cancellable)
            try:
                self._cleanup_context(ctx)
            except Exception:
                pass

    def invalidate_friend(self) -> None:
        """Invalidate friend bindings/epoch and safely drain active friend contexts."""
        with self._state_lock:
            self._friend_epoch += 1
            self._friend_bindings.clear()
            friend_contexts = [ctx for ctx in self._contexts if ctx.purpose == "friend"]

        for ctx in friend_contexts:
            for cancellable in list(ctx.cancellables):
                self._cancel_quietly(cancellable)
            try:
                self._cleanup_context(ctx)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Process-Wide Singleton
# ---------------------------------------------------------------------------
_DEFAULT_DRIVER_LOCK = threading.Lock()
_DEFAULT_DRIVER: Optional[NativeFridaDriver] = None


def get_native_driver() -> NativeFridaDriver:
    """Return the process-wide shared `NativeFridaDriver` instance."""
    global _DEFAULT_DRIVER
    if _DEFAULT_DRIVER is None:
        with _DEFAULT_DRIVER_LOCK:
            if _DEFAULT_DRIVER is None:
                _DEFAULT_DRIVER = NativeFridaDriver()
    return _DEFAULT_DRIVER


__all__ = [
    "DETACH_TIMEOUT_S",
    "DRAIN_POLL_INTERVAL_S",
    "DRAIN_TIMEOUT_S",
    "FRIEND_COMPLETION_TIMEOUT_S",
    "MAX_CONSUMED_OPERATIONS",
    "MAX_OUTSTANDING_PER_BURST",
    "RECEIPT_LEASE_MS",
    "RPC_TIMEOUT_S",
    "SEND_LEASE_MS",
    "TEARDOWN_RPC_TIMEOUT_S",
    "UNLOAD_TIMEOUT_S",
    "BurstHandle",
    "DriverCommitResult",
    "DriverFriendAcceptResult",
    "DriverFriendInspectResult",
    "DriverInspectResult",
    "NativeFridaDriver",
    "blocked_processes",
    "get_blocked_processes",
    "get_native_driver",
    "get_retained_context_count",
    "is_process_quarantined",
    "retained_contexts",
]

