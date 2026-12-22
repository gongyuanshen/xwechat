"""Thin compatibility facade delegating WeChat sending to `native_send.service`.

All legacy UIA, Win32 clipboard, SetForegroundWindow, geometry cache, and
minimized-silent paths have been removed per docs/native-hook-send-design.md.
Image and file sending fail fast with HTTP 422 (`WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED`).
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import logging
import sys
import time
from typing import Any, Awaitable, Callable, NoReturn, Optional

import psutil

from .native_send.driver import get_blocked_processes
from .native_send.errors import (
    ControlledSendError,
    ERR_NATIVE_ACCOUNT_CHANGED,
    ERR_NATIVE_ATTACHMENT_UNSUPPORTED,
    ERR_NATIVE_PROCESS_QUARANTINED,
    NativeAbiUnsupportedError,
    NativeAbiUnverifiedError,
    NativeAccountChangedError,
    NativeAttachmentUnsupportedError,
    NativeBridgeError,
    NativeBusyError,
    NativeFriendOutcomeUnknownError,
    NativeFriendRequestChangedError,
    NativeIdentityError,
    NativeManifestError,
    NativeProcessQuarantinedError,
    NativeSendRejectedError,
    NativeSendUnknownError,
    NativeUnavailableError,
    NativeValidationError,
    WeChatBridgeError,
    WeChatRateLimitExceededError,
)
from .native_send.models import (
    NativeChannelStatus,
    NativeProbeReport,
    NativeSendAction,
    NativeSendReceipt,
    validate_send_receipt,
)
from .native_send.service import (
    NativeSendService,
    NativeSequenceReceipt,
    get_native_send_service,
    resolve_expected_native_account_id,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Compatibility Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class WeChatWindowBinding:
    """Process / window / native identity binding for AutoReplyService."""

    pid: int
    process_created_at: float
    hwnd: int
    tid: int = 0
    module_sha256: str = ""
    native_account_id: str = ""
    wechat_version: str = ""


@dataclass
class SendReceipt:
    success: bool
    session_title: str
    content_length: int
    duration_ms: float
    timestamp: float
    operation_id: str = ""
    confirmation: str = "server_accepted"
    server_message_id: Optional[str] = None


@dataclass
class ControlledTextReceipt:
    account: str
    session_id: str
    target_name: str
    run_id: str
    status: str
    evidence: dict[str, Any]
    duration_ms: float
    timestamp: float
    operation_id: str = ""
    server_message_id: Optional[str] = None
    segments: list[dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False
    interruption_reason: Optional[str] = None


@dataclass
class WeChatStatus:
    running: bool
    pid: Optional[int]
    window_found: bool
    hwnd: Optional[int]
    locked: bool
    native: NativeChannelStatus = field(default_factory=lambda: NativeChannelStatus(ready=False))


# ---------------------------------------------------------------------------
# Thin Facade Delegating to NativeSendService
# ---------------------------------------------------------------------------
class WeChatBridge:
    """Thin facade delegating text sending and status probes to `NativeSendService`."""

    def __init__(self, service: Optional[NativeSendService] = None) -> None:
        self._service = service

    @property
    def service(self) -> NativeSendService:
        return self._service if self._service is not None else get_native_send_service()

    def probe_status(self, account: Optional[str] = None) -> NativeProbeReport:
        """Non-injecting status snapshot (process, window, lock, quarantine, cached ABI)."""
        return self.service.probe_status(account=account)

    async def probe_native(
        self,
        account: Optional[str] = None,
        *,
        include_friend: bool = True,
    ) -> NativeProbeReport:
        """Read-only native self-test (`dryProbe` + optional `friendDry`, zero sends)."""
        return await self.service.probe_native(account=account, include_friend=include_friend)

    def list_send_windows(self, account: Optional[str] = None) -> list[WeChatWindowBinding]:
        """Enumerate running WeChat main windows/processes for binding (zero UIA)."""
        items = self.service.list_native_bindings(account=account)
        return [
            WeChatWindowBinding(
                pid=int(item["pid"]),
                process_created_at=float(item["process_created_at"]),
                hwnd=int(item["hwnd"]),
                tid=int(item.get("tid") or 0),
                module_sha256=str(item.get("module_sha256") or ""),
                native_account_id=str(item.get("native_account_id") or ""),
                wechat_version=str(item.get("wechat_version") or ""),
            )
            for item in items
        ]

    def validate_window_binding(
        self,
        binding: WeChatWindowBinding,
        *,
        account: Optional[str] = None,
    ) -> None:
        """Validate bound WeChat process identity and quarantine status without UIA."""
        if not isinstance(binding, WeChatWindowBinding) or binding.pid <= 0 or binding.process_created_at <= 0:
            raise NativeValidationError("微信进程绑定参数无效")

        # Fail fast if bound PID has been quarantined due to failed drain
        for blocked_pid, _ in get_blocked_processes():
            if blocked_pid == binding.pid:
                raise NativeProcessQuarantinedError(stage="bridge.validate_binding")

        if account and binding.native_account_id:
            expected_native = resolve_expected_native_account_id(account)
            if expected_native and binding.native_account_id != expected_native:
                raise NativeAccountChangedError(stage="bridge.validate_binding")

        try:
            proc = psutil.Process(binding.pid)
            name = (proc.name() or "").lower()
            created = float(proc.create_time())
        except (psutil.Error, OSError) as exc:
            raise WeChatBridgeError(
                "绑定的微信进程已退出或不可访问，请重新确认账号并启用",
                code="WECHAT_WINDOW_BINDING_CHANGED",
                status_code=409,
            ) from exc

        if name not in ("weixin.exe", "wechat.exe") or abs(created - float(binding.process_created_at)) > 1.0:
            raise WeChatBridgeError(
                "绑定的微信进程已发生变化，请重新确认账号并启用",
                code="WECHAT_WINDOW_BINDING_CHANGED",
                status_code=409,
            )

        if binding.hwnd > 0 and sys.platform == "win32" and hasattr(ctypes, "windll"):
            user32 = ctypes.windll.user32
            if not user32.IsWindow(binding.hwnd):
                raise WeChatBridgeError(
                    "绑定的微信主窗口已关闭，请重新确认账号并启用",
                    code="WECHAT_WINDOW_BINDING_CHANGED",
                    status_code=409,
                )
            proc_id = ctypes.c_ulong(0)
            tid = int(user32.GetWindowThreadProcessId(binding.hwnd, ctypes.byref(proc_id)))
            if int(proc_id.value) != binding.pid or (binding.tid > 0 and tid != binding.tid):
                raise WeChatBridgeError(
                    "绑定的微信窗口线程或进程已变化，请重新确认账号并启用",
                    code="WECHAT_WINDOW_BINDING_CHANGED",
                    status_code=409,
                )

    async def send_message(
        self,
        *,
        account: str,
        username: str,
        content: str,
        display_name: Optional[str] = None,
        intent_id: Optional[str] = None,
        action: Optional[NativeSendAction] = None,
    ) -> NativeSendReceipt:
        """Delegate text (and optional quote/mentions) sending directly to NativeSendService."""
        _ = display_name
        return await self.service.send_text(
            account=account,
            username=username,
            content=content,
            intent_id=intent_id,
            action=action,
        )

    async def send_image(self, *args: Any, **kwargs: Any) -> NoReturn:
        """Explicitly unsupported in native-hook edition (HTTP 422, zero fallback)."""
        raise NativeAttachmentUnsupportedError()

    async def send_file(self, *args: Any, **kwargs: Any) -> NoReturn:
        """Explicitly unsupported in native-hook edition (HTTP 422, zero fallback)."""
        raise NativeAttachmentUnsupportedError()

    async def send_controlled_text(
        self,
        *,
        account: str,
        session_id: str,
        target_name: str,
        content: str,
        run_id: str,
        binding: WeChatWindowBinding,
        verify_before_submit: Callable[[], None],
        persist_submission: Callable[[], None],
        check_before_send: Optional[Callable[[], Awaitable[None]]] = None,
        intent_id: Optional[str] = None,
        action: Optional[NativeSendAction] = None,
        segments: Optional[list[str]] = None,
        check_interruption: Optional[Callable[[int, list[NativeSendReceipt]], Awaitable[Optional[str]]]] = None,
    ) -> ControlledTextReceipt:
        """Delegate controlled auto-reply sending directly to NativeSendService by exact `session_id`."""
        started = time.monotonic()
        fields = (account, session_id, target_name, content, run_id)
        if any(not isinstance(v, str) or not v.strip() for v in fields):
            raise NativeValidationError("受控发送需要账号、会话 ID、名称、正文和运行代次")
        if not callable(verify_before_submit) or not callable(persist_submission):
            raise NativeValidationError("受控发送缺少必要校验或持久化回调")

        expected_native = (
            binding.native_account_id
            if isinstance(binding, WeChatWindowBinding) and binding.native_account_id
            else resolve_expected_native_account_id(account)
        )

        def _combined_verify() -> None:
            verify_before_submit()
            if isinstance(binding, WeChatWindowBinding):
                self.validate_window_binding(binding, account=account)

        # Multi-line sequence burst when multiple lines provided
        if segments is not None and len(segments) > 1:
            claimed_once = [False]

            def _claim_first(seg_idx: int, _op_id: str) -> None:
                if seg_idx == 0 and not claimed_once[0]:
                    persist_submission()
                    claimed_once[0] = True

            intent_prefix = intent_id or f"ar-{run_id}-{session_id}"
            seq_receipt: NativeSequenceReceipt = await self.service.send_sequence(
                account=account,
                username=session_id,
                segments=segments,
                intent_prefix=intent_prefix,
                first_action=action,
                expected_native_account_id=expected_native,
                verify_before_submit=_combined_verify,
                persist_submission_callback=_claim_first,
                check_before_send=check_before_send,
                check_interruption=check_interruption,
            )
            if not isinstance(seq_receipt, NativeSequenceReceipt) or not isinstance(seq_receipt.sent_segments, tuple):
                raise NativeSendUnknownError("未收到有效的分段回执，请人工核对", stage="receipt.sequence")
            sent = seq_receipt.sent_segments
            count = len(sent)
            if (
                seq_receipt.account != account or seq_receipt.session != session_id
                or seq_receipt.total_segments != len(segments) or not 0 < count <= len(segments)
                or seq_receipt.completed is not (count == len(segments))
                or seq_receipt.interrupted is not (count < len(segments))
                or seq_receipt.remaining_segments != tuple(segments[count:])
            ):
                raise NativeSendUnknownError("分段回执与本批任务不一致，请人工核对", stage="receipt.sequence")
            confirmed_ids = set()
            for index, part in enumerate(sent):
                try:
                    validate_send_receipt(
                        part, account=account, session=session_id, content=segments[index],
                        intent_id=f"{intent_prefix}:{index}",
                    )
                    if part.operation_id in confirmed_ids:
                        raise NativeSendUnknownError("分段回执操作 ID 重复，请人工核对", stage="receipt.sequence")
                except NativeSendUnknownError as exc:
                    # Retain only the verified prefix for manual review, never the disputed operation.
                    exc.sent_segments = sent[:index]
                    raise
                confirmed_ids.add(part.operation_id)
            segment_evidence = [
                {
                    "operation_id": r.operation_id,
                    "confirmation": r.confirmation,
                    "server_message_id": r.server_message_id,
                    "local_id": r.local_id,
                    "content_length": r.content_length,
                }
                for r in sent
            ]
            status_val = seq_receipt.confirmation
            last_receipt = sent[-1]
            return ControlledTextReceipt(
                account=account,
                session_id=session_id,
                target_name=target_name,
                run_id=run_id,
                status=status_val,
                evidence={
                    "status": status_val,
                    "mode": "native_hook",
                    "segments": segment_evidence,
                    "total_segments": seq_receipt.total_segments,
                    "sent_count": count,
                    "interrupted": seq_receipt.interrupted,
                    "interruption_reason": seq_receipt.interruption_reason,
                },
                duration_ms=round((time.monotonic() - started) * 1000.0, 2),
                timestamp=time.time(),
                operation_id=last_receipt.operation_id,
                server_message_id=last_receipt.server_message_id,
                segments=segment_evidence,
                interrupted=seq_receipt.interrupted,
                interruption_reason=seq_receipt.interruption_reason,
            )

        single_text = segments[0] if segments else content
        receipt: NativeSendReceipt = await self.service.send_text(
            account=account,
            username=session_id,
            content=single_text,
            intent_id=intent_id,
            action=action,
            expected_native_account_id=expected_native,
            verify_before_submit=_combined_verify,
            persist_submission_callback=persist_submission,
            check_before_send=check_before_send,
        )
        validate_send_receipt(receipt, account=account, session=session_id, content=single_text, intent_id=intent_id)
        return ControlledTextReceipt(
            account=account,
            session_id=session_id,
            target_name=target_name,
            run_id=run_id,
            status=receipt.confirmation,
            evidence={
                "status": receipt.confirmation,
                "mode": "native_hook",
                "operation_id": receipt.operation_id,
                "server_message_id": receipt.server_message_id,
                "local_id": receipt.local_id,
                **receipt.evidence,
            },
            duration_ms=receipt.duration_ms,
            timestamp=receipt.timestamp,
            operation_id=receipt.operation_id,
            server_message_id=receipt.server_message_id,
            segments=[
                {
                    "operation_id": receipt.operation_id,
                    "confirmation": receipt.confirmation,
                    "server_message_id": receipt.server_message_id,
                    "local_id": receipt.local_id,
                    "content_length": receipt.content_length,
                }
            ],
        )


__all__ = [
    "ControlledSendError",
    "ControlledTextReceipt",
    "ERR_NATIVE_ACCOUNT_CHANGED",
    "ERR_NATIVE_ATTACHMENT_UNSUPPORTED",
    "ERR_NATIVE_PROCESS_QUARANTINED",
    "NativeAbiUnsupportedError",
    "NativeAbiUnverifiedError",
    "NativeAccountChangedError",
    "NativeAttachmentUnsupportedError",
    "NativeBridgeError",
    "NativeBusyError",
    "NativeFriendOutcomeUnknownError",
    "NativeFriendRequestChangedError",
    "NativeIdentityError",
    "NativeManifestError",
    "NativeProcessQuarantinedError",
    "NativeSendRejectedError",
    "NativeSendUnknownError",
    "NativeUnavailableError",
    "NativeValidationError",
    "SendReceipt",
    "WeChatBridge",
    "WeChatBridgeError",
    "WeChatRateLimitExceededError",
    "WeChatStatus",
    "WeChatWindowBinding",
]
