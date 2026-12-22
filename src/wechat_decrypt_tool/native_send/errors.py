"""Strong-typed exception hierarchy and fixed error codes for native_send.

Adheres to AGENTS.md and Spec Section 7.2: fail-fast, fixed protocol codes,
no silent degradation, and no sensitive data in diagnostic payloads.
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------------------
# Fixed Error Codes (Spec Section 7.2)
# ---------------------------------------------------------------------------
ERR_NATIVE_UNAVAILABLE = "WECHAT_NATIVE_UNAVAILABLE"
ERR_NATIVE_IDENTITY_FAILED = "WECHAT_NATIVE_IDENTITY_FAILED"
ERR_NATIVE_ACCOUNT_CHANGED = "WECHAT_NATIVE_ACCOUNT_CHANGED"
ERR_NATIVE_ABI_UNSUPPORTED = "WECHAT_NATIVE_ABI_UNSUPPORTED"
ERR_NATIVE_ABI_UNVERIFIED = "WECHAT_NATIVE_ABI_UNVERIFIED"
ERR_NATIVE_PROCESS_QUARANTINED = "WECHAT_NATIVE_PROCESS_QUARANTINED"
ERR_NATIVE_BUSY = "WECHAT_NATIVE_BUSY"
ERR_NATIVE_ATTACHMENT_UNSUPPORTED = "WECHAT_NATIVE_ATTACHMENT_UNSUPPORTED"
ERR_NATIVE_SEND_REJECTED = "WECHAT_NATIVE_SEND_REJECTED"
ERR_NATIVE_SEND_UNKNOWN = "WECHAT_NATIVE_SEND_UNKNOWN"
ERR_FRIEND_REQUEST_CHANGED = "WECHAT_FRIEND_REQUEST_CHANGED"
ERR_FRIEND_OUTCOME_UNKNOWN = "WECHAT_FRIEND_OUTCOME_UNKNOWN"
ERR_NATIVE_INVALID_REQUEST = "WECHAT_NATIVE_INVALID_REQUEST"
ERR_NATIVE_OPERATION_NOT_FOUND = "WECHAT_NATIVE_OPERATION_NOT_FOUND"
ERR_NATIVE_OPERATION_NOT_REVIEWABLE = "WECHAT_NATIVE_OPERATION_NOT_REVIEWABLE"

NATIVE_ERROR_CODES: frozenset[str] = frozenset(
    {
        ERR_NATIVE_UNAVAILABLE,
        ERR_NATIVE_IDENTITY_FAILED,
        ERR_NATIVE_ACCOUNT_CHANGED,
        ERR_NATIVE_ABI_UNSUPPORTED,
        ERR_NATIVE_ABI_UNVERIFIED,
        ERR_NATIVE_PROCESS_QUARANTINED,
        ERR_NATIVE_BUSY,
        ERR_NATIVE_ATTACHMENT_UNSUPPORTED,
        ERR_NATIVE_SEND_REJECTED,
        ERR_NATIVE_SEND_UNKNOWN,
        ERR_FRIEND_REQUEST_CHANGED,
        ERR_FRIEND_OUTCOME_UNKNOWN,
        ERR_NATIVE_INVALID_REQUEST,
        ERR_NATIVE_OPERATION_NOT_FOUND,
        ERR_NATIVE_OPERATION_NOT_REVIEWABLE,
    }
)

# Protocol-defined error codes emitted by identity_probe_worker.py.
# Only codes in this allowlist are ever preserved in diagnostics.
HELPER_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "account_identity_ambiguous",
        "account_invalid",
        "account_mismatch",
        "account_roots_ambiguous",
        "account_thread_ambiguous",
        "active_databases_changed",
        "active_databases_unverifiable",
        "candidate_binding_unverifiable",
        "database_families_incomplete",
        "database_file_unverifiable",
        "database_handle_changed",
        "database_purpose_invalid",
        "disk_handle_unverifiable",
        "file_alias_ambiguous",
        "file_handle_limit",
        "file_identity_unverifiable",
        "file_path_unverifiable",
        "file_type_unverifiable",
        "handle_layout_unverifiable",
        "handle_limit",
        "handle_query_failed",
        "handle_query_unstable",
        "handle_table_invalid",
        "handle_table_limit",
        "handle_unverifiable",
        "input_unverifiable",
        "invalid_request",
        "module_binding_changed",
        "module_enumeration_incomplete",
        "module_file_changed",
        "module_hash_mismatch",
        "module_limit",
        "module_not_found",
        "module_snapshot_failed",
        "module_unverifiable",
        "module_version_unsupported",
        "no_active_databases",
        "object_name_unverifiable",
        "platform_unsupported",
        "probe_purpose_mismatch",
        "probe_unverifiable",
        "process_access_denied",
        "process_binding_changed",
        "process_not_found",
        "process_unverifiable",
        "request_limit",
        "request_too_large",
        "scan_timeout",
        "unsupported_operation",
        "window_ambiguous",
        "window_limit",
        "window_thread_limit",
        "window_unverifiable",
    }
)

# Narrow set of transient OS handle-table races eligible for bounded retries
# within the 20s probe budget (Spec Section 4.1).
TRANSIENT_HELPER_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "active_databases_changed",
        "database_handle_changed",
        "handle_unverifiable",
        "scan_timeout",
        "database_families_incomplete",
        "disk_handle_unverifiable",
        "file_path_unverifiable",
        "file_type_unverifiable",
    }
)

_SAFE_STAGE_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")
_SAFE_NATIVE_CODE_RE = re.compile(r"^[A-Z0-9_]{1,64}$")


def is_transient_helper_failure(code: str | None) -> bool:
    """Return True iff *code* is a recognized transient handle-table race."""
    return isinstance(code, str) and code in TRANSIENT_HELPER_FAILURE_CODES


def _sanitize_helper_code(value: str | None) -> str | None:
    if isinstance(value, str) and value in HELPER_FAILURE_CODES:
        return value
    return None


def _sanitize_stage(value: str | None) -> str | None:
    if isinstance(value, str) and _SAFE_STAGE_RE.fullmatch(value):
        return value
    return None


def _sanitize_native_code(value: str | None) -> str | None:
    if isinstance(value, str) and _SAFE_NATIVE_CODE_RE.fullmatch(value):
        return value
    return None


# ---------------------------------------------------------------------------
# Base & Compatibility Exceptions
# ---------------------------------------------------------------------------
class WeChatBridgeError(Exception):
    """Base exception for WeChat send / native bridge errors."""

    code: str = "WECHAT_BRIDGE_ERROR"
    status_code: int = 500
    detail: str = "微信桌面桥接服务异常"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        if detail is not None:
            self.detail = detail
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        super().__init__(f"[{self.code}] {self.detail} (HTTP {self.status_code})")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "status_code": self.status_code,
            "detail": self.detail,
        }


class ControlledSendError(WeChatBridgeError):
    """Persistable boundary evidence; an intent is uncertain once submission starts."""

    def __init__(
        self,
        detail: str,
        *,
        code: str,
        status_code: int,
        stage: str,
        submission_intended: bool,
        submission_attempted: bool,
    ) -> None:
        super().__init__(detail, code=code, status_code=status_code)
        self.stage = stage
        self.submission_intended = bool(submission_intended)
        self.submission_attempted = bool(submission_attempted)

    def to_dict(self) -> dict[str, Any]:
        return {
            **super().to_dict(),
            "stage": self.stage,
            "submission_intended": self.submission_intended,
            "submission_attempted": self.submission_attempted,
        }


class WeChatRateLimitExceededError(WeChatBridgeError):
    code: str = "WECHAT_RATE_LIMIT_EXCEEDED"
    status_code: int = 429
    detail: str = "操作过于频繁或3秒内重复发送相同内容，已被风控拦截，请稍候重试"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail=detail if detail is not None else self.detail)


# ---------------------------------------------------------------------------
# Native-Hook Error Hierarchy (Spec Section 7.2)
# ---------------------------------------------------------------------------
class NativeBridgeError(WeChatBridgeError):
    """Base class for all native-hook send & friend-accept errors."""

    retryable: bool = False
    needs_review: bool = False
    submission_attempted: bool = False

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        helper_code: str | None = None,
        stage: str | None = None,
        native_code: str | None = None,
        retryable: bool | None = None,
        needs_review: bool | None = None,
        submission_attempted: bool | None = None,
    ) -> None:
        super().__init__(
            detail=detail if detail is not None else self.detail,
            code=code if code is not None else self.code,
            status_code=status_code if status_code is not None else self.status_code,
        )
        self.helper_code = _sanitize_helper_code(helper_code)
        self.stage = _sanitize_stage(stage)
        self.native_code = _sanitize_native_code(native_code)
        if retryable is not None:
            self.retryable = bool(retryable)
        if needs_review is not None:
            self.needs_review = bool(needs_review)
        if submission_attempted is not None:
            self.submission_attempted = bool(submission_attempted)

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        if self.helper_code is not None:
            payload["helper_code"] = self.helper_code
        if self.stage is not None:
            payload["stage"] = self.stage
        if self.native_code is not None:
            payload["native_code"] = self.native_code
        if self.needs_review:
            payload["needs_review"] = True
        return payload


class NativeUnavailableError(NativeBridgeError):
    code: str = ERR_NATIVE_UNAVAILABLE
    status_code: int = 503
    detail: str = "原生注入运行时不可用或完整性校验未通过"


class NativeManifestError(NativeUnavailableError):
    """Manifest SHA-256 verification failed for catalog or JS agents."""

    detail: str = "原生脚本或 ABI 配置文件完整性校验失败"


class NativeIdentityError(NativeBridgeError):
    code: str = ERR_NATIVE_IDENTITY_FAILED
    status_code: int = 409
    detail: str = "无法通过活动数据库句柄唯一绑定微信进程与当前账号"
    retryable: bool = True


class NativeAccountChangedError(NativeBridgeError):
    code: str = ERR_NATIVE_ACCOUNT_CHANGED
    status_code: int = 409
    detail: str = "当前微信实时登录账号与所选账号不一致，已中止操作"


class NativeAbiUnsupportedError(NativeBridgeError):
    code: str = ERR_NATIVE_ABI_UNSUPPORTED
    status_code: int = 422
    detail: str = "当前本地微信版本暂未被原生 ABI 规则支持"


class NativeAbiUnverifiedError(NativeBridgeError):
    code: str = ERR_NATIVE_ABI_UNVERIFIED
    status_code: int = 500
    detail: str = "微信原生 ABI 匹配结果不唯一或干跑自检未通过"


class NativeProcessQuarantinedError(NativeBridgeError):
    code: str = ERR_NATIVE_PROCESS_QUARANTINED
    status_code: int = 409
    detail: str = "上次原生清理未安全完成，当前微信进程已隔离，请重启微信后再试"


class NativeBusyError(NativeBridgeError):
    code: str = ERR_NATIVE_BUSY
    status_code: int = 409
    detail: str = "原生操作队列正忙，请稍后重试"
    retryable: bool = True


class NativeAttachmentUnsupportedError(NativeBridgeError):
    code: str = ERR_NATIVE_ATTACHMENT_UNSUPPORTED
    status_code: int = 422
    detail: str = "当前原生注入版本暂不支持发送图片或文件"


class NativeSendRejectedError(NativeBridgeError):
    code: str = ERR_NATIVE_SEND_REJECTED
    status_code: int = 409
    detail: str = "微信服务端拒绝了本次消息发送"


class NativeSendUnknownError(NativeBridgeError):
    code: str = ERR_NATIVE_SEND_UNKNOWN
    status_code: int = 504
    detail: str = "消息已进入原生提交阶段但结果不确定，已禁止自动重发，请人工核对"
    needs_review: bool = True
    submission_attempted: bool = True


class NativeFriendRequestChangedError(NativeBridgeError):
    code: str = ERR_FRIEND_REQUEST_CHANGED
    status_code: int = 409
    detail: str = "好友验证记录已不存在、已被处理或校验指纹已变化"


class NativeFriendOutcomeUnknownError(NativeBridgeError):
    code: str = ERR_FRIEND_OUTCOME_UNKNOWN
    status_code: int = 504
    detail: str = "好友通过请求已进入原生提交阶段但结果不确定，已禁止自动重试，请人工核对"
    needs_review: bool = True
    submission_attempted: bool = True


class NativeValidationError(NativeBridgeError):
    code: str = ERR_NATIVE_INVALID_REQUEST
    status_code: int = 400
    detail: str = "原生发送请求参数无效或包含被禁止的操作"


class NativeOperationNotFoundError(NativeBridgeError):
    code: str = ERR_NATIVE_OPERATION_NOT_FOUND
    status_code: int = 404
    detail: str = "未找到对应的消息发送操作记录"


class NativeOperationNotReviewableError(NativeBridgeError):
    code: str = ERR_NATIVE_OPERATION_NOT_REVIEWABLE
    status_code: int = 409
    detail: str = "该操作当前不处于待核实状态，无法执行人工核销"


__all__ = [
    "ERR_FRIEND_OUTCOME_UNKNOWN",
    "ERR_FRIEND_REQUEST_CHANGED",
    "ERR_NATIVE_ABI_UNSUPPORTED",
    "ERR_NATIVE_ABI_UNVERIFIED",
    "ERR_NATIVE_ACCOUNT_CHANGED",
    "ERR_NATIVE_ATTACHMENT_UNSUPPORTED",
    "ERR_NATIVE_BUSY",
    "ERR_NATIVE_IDENTITY_FAILED",
    "ERR_NATIVE_INVALID_REQUEST",
    "ERR_NATIVE_OPERATION_NOT_FOUND",
    "ERR_NATIVE_OPERATION_NOT_REVIEWABLE",
    "ERR_NATIVE_PROCESS_QUARANTINED",
    "ERR_NATIVE_SEND_REJECTED",
    "ERR_NATIVE_SEND_UNKNOWN",
    "ERR_NATIVE_UNAVAILABLE",
    "HELPER_FAILURE_CODES",
    "NATIVE_ERROR_CODES",
    "TRANSIENT_HELPER_FAILURE_CODES",
    "ControlledSendError",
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
    "NativeOperationNotFoundError",
    "NativeOperationNotReviewableError",
    "NativeProcessQuarantinedError",
    "NativeSendRejectedError",
    "NativeSendUnknownError",
    "NativeUnavailableError",
    "NativeValidationError",
    "WeChatBridgeError",
    "WeChatRateLimitExceededError",
    "is_transient_helper_failure",
]
