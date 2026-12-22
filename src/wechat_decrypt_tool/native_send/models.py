"""Immutable domain models and entry-boundary validators for native_send."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Literal, Optional

from .errors import NativeSendUnknownError, NativeValidationError

# ---------------------------------------------------------------------------
# Protocol & Validation Constants
# ---------------------------------------------------------------------------
IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,255}$")
SHA256_HEX_RE = re.compile(r"^[a-f0-9]{64}$")
DECIMAL_U64_RE = re.compile(r"^[1-9][0-9]{0,19}$")
HEX_POINTER_RE = re.compile(r"^0x[0-9a-f]{1,16}$")
QT_WINDOW_CLASS_RE = re.compile(r"^Qt[0-9]{3,8}QWindowIcon$")
WECHAT4_VERSION_RE = re.compile(r"^4\.(?:0|[1-9]\d{0,4})\.(?:0|[1-9]\d{0,4})\.(?:0|[1-9]\d{0,4})$")
_WINDOWS_DRIVE_ABS_RE = re.compile(r"^[A-Za-z]:\\")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

MAX_U64 = (1 << 64) - 1
MAX_MESSAGE_CHARS = 10_000
MAX_MESSAGE_UTF8_BYTES = 65_536
MAX_MENTIONS = 20
MAX_QUOTE_TEXT_CHARS = 12_000
MAX_DISPLAY_NAME_CHARS = 200
MAX_DISPLAY_NAME_UTF8_BYTES = 800
MAX_MENTIONS_CSV_UTF8_BYTES = 8_192
MAX_INTENT_ID_CHARS = 128
MAX_REVIEW_NOTE_CHARS = 500
MAX_FRIEND_REMARK_CHARS = 128
MAX_FRIEND_REMARK_UTF8_BYTES = 512
MAX_FRIEND_LABELS = 20
MAX_FRIEND_LABEL_CHARS = 64
MAX_FRIEND_LABELS_CSV_UTF8_BYTES = 1_024

ProbePurpose = Literal["message", "friend"]
ProbeKind = Literal[
    "active-database-handles-candidate",
    "active-friend-database-handles-candidate",
]
AbiStatusKind = Literal["supported", "unsupported", "unverified", "unavailable", "unknown"]
ReceiptOutputKind = Literal["register", "frame_pointer", "frame_address"]
ConfirmationKind = Literal["local_queued", "server_accepted", "local_outgoing_observed"]
DriverSubmissionOutcome = Literal["not_attempted", "call_completed", "outcome_unknown"]
MessageReviewResolution = Literal["observed_sent", "confirmed_not_sent"]
MessageLedgerStatus = Literal[
    "queued",
    "not_attempted",
    "submitted",
    "server_accepted",
    "rejected",
    "local_outgoing_observed",
    "outcome_unknown",
    "needs_review",
    "reviewed_sent",
    "reviewed_not_sent",
]
MESSAGE_LEDGER_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "not_attempted",
        "submitted",
        "server_accepted",
        "rejected",
        "local_outgoing_observed",
        "outcome_unknown",
        "needs_review",
        "reviewed_sent",
        "reviewed_not_sent",
    }
)
FriendLedgerStatus = Literal[
    "queued",
    "not_attempted",
    "submitted",
    "server_accepted",
    "confirmed_contact",
    "outcome_unknown",
    "needs_review",
]
FriendAcceptState = Literal[
    "server_accepted",
    "confirmed_contact",
    "not_attempted",
    "outcome_unknown",
]


# ---------------------------------------------------------------------------
# Entry-Boundary Validators & Canonical Hash Helpers
# ---------------------------------------------------------------------------
def is_valid_identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(IDENTIFIER_RE.fullmatch(value))


def is_valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_HEX_RE.fullmatch(value))


def is_valid_decimal_u64(value: Any) -> bool:
    if not isinstance(value, str) or not DECIMAL_U64_RE.fullmatch(value):
        return False
    return int(value) <= MAX_U64


def is_valid_hex_pointer(value: Any) -> bool:
    if not isinstance(value, str) or not HEX_POINTER_RE.fullmatch(value):
        return False
    return int(value, 16) > 0


def is_valid_window_class(value: Any) -> bool:
    if not isinstance(value, str) or "\r" in value or "\n" in value:
        return False
    return value == "mmui::MainWindow" or bool(QT_WINDOW_CLASS_RE.fullmatch(value))


def is_valid_wechat4_version(value: Any) -> bool:
    if not isinstance(value, str) or not WECHAT4_VERSION_RE.fullmatch(value):
        return False
    return all(int(part) <= 65535 for part in value.split("."))


def is_chatroom(recipient: str) -> bool:
    return isinstance(recipient, str) and recipient.lower().endswith("@chatroom")


def normalize_windows_path(value: str) -> str:
    """Validate and canonicalize a Windows drive-absolute path (lowercase)."""
    if not isinstance(value, str) or not value or len(value) > 32767:
        raise NativeValidationError("无效的 Windows 路径")
    if _CTRL_CHAR_RE.search(value):
        raise NativeValidationError("路径包含非法控制字符")
    normalized = value.replace("/", "\\")
    if normalized.startswith("\\\\?\\"):
        normalized = normalized[4:]
    if not _WINDOWS_DRIVE_ABS_RE.match(normalized):
        raise NativeValidationError("路径必须为 Windows 绝对盘符路径")
    if ":" in normalized[2:]:
        raise NativeValidationError("路径包含非法盘符分隔符")
    parts = [p for p in normalized.split("\\") if p != ""]
    if any(part in {".", ".."} for part in parts):
        raise NativeValidationError("路径不允许包含相对遍历段")
    return normalized.lower()


def normalize_message_text(text: str) -> str:
    return re.sub(r"\r\n?", "\n", text)


def validate_intent_id(intent_id: Any) -> Optional[str]:
    """Validate optional client-supplied idempotency intent_id."""
    if intent_id is None:
        return None
    if not isinstance(intent_id, str):
        raise NativeValidationError("intent_id 必须为字符串")
    cleaned = intent_id.strip()
    if not cleaned:
        raise NativeValidationError("intent_id 不能为空或纯空白字符")
    if len(cleaned) > MAX_INTENT_ID_CHARS or not is_valid_identifier(cleaned):
        raise NativeValidationError("intent_id 格式无效或超出长度限制")
    return cleaned


def validate_review_note(note: Any) -> str:
    """Validate optional manual-review note (trimmed, bounded, no control chars)."""
    if note is None:
        return ""
    if not isinstance(note, str):
        raise NativeValidationError("核销备注必须为字符串")
    if _CTRL_CHAR_RE.search(note):
        raise NativeValidationError("核销备注不能包含控制字符")
    cleaned = note.strip()
    if len(cleaned) > MAX_REVIEW_NOTE_CHARS:
        raise NativeValidationError(f"核销备注长度不能超过 {MAX_REVIEW_NOTE_CHARS} 个字符")
    return cleaned


def validate_friend_remark(remark: Any) -> str:
    """Validate optional friend remark (trimmed, bounded length, no control chars)."""
    if remark is None:
        return ""
    if not isinstance(remark, str):
        raise NativeValidationError("好友备注必须为字符串")
    if _CTRL_CHAR_RE.search(remark):
        raise NativeValidationError("好友备注不能包含控制字符")
    cleaned = remark.strip()
    if (
        len(cleaned) > MAX_FRIEND_REMARK_CHARS
        or len(cleaned.encode("utf-8")) > MAX_FRIEND_REMARK_UTF8_BYTES
    ):
        raise NativeValidationError(f"好友备注长度不能超过 {MAX_FRIEND_REMARK_CHARS} 个字符")
    return cleaned


def validate_friend_labels(labels: Any) -> tuple[str, ...]:
    """Validate and deduplicate optional friend label list preserving order."""
    if labels is None:
        return ()
    if not isinstance(labels, (list, tuple)):
        raise NativeValidationError("好友标签必须为字符串列表")
    deduped: list[str] = []
    seen: set[str] = set()
    for item in labels:
        if not isinstance(item, str):
            raise NativeValidationError("好友标签项必须为字符串")
        if _CTRL_CHAR_RE.search(item):
            raise NativeValidationError("好友标签不能包含控制字符")
        cleaned = item.strip()
        if not cleaned:
            raise NativeValidationError("好友标签项不能为空")
        if "," in cleaned:
            raise NativeValidationError("单个好友标签不能包含逗号")
        if len(cleaned) > MAX_FRIEND_LABEL_CHARS:
            raise NativeValidationError(f"单个好友标签长度不能超过 {MAX_FRIEND_LABEL_CHARS} 个字符")
        if cleaned in seen:
            continue
        seen.add(cleaned)
        deduped.append(cleaned)
    if len(deduped) > MAX_FRIEND_LABELS:
        raise NativeValidationError(f"最多只能选择 {MAX_FRIEND_LABELS} 个好友标签")
    if len(",".join(deduped).encode("utf-8")) > MAX_FRIEND_LABELS_CSV_UTF8_BYTES:
        raise NativeValidationError("好友标签总长度超出限制")
    return tuple(deduped)


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# Identity Probe & Native Binding Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NativeModuleInfo:
    name: str
    version: str
    file_sha256: str
    base_address: str
    image_size: int
    module_path: str

    def normalized_path(self) -> str:
        return normalize_windows_path(self.module_path)


@dataclass(frozen=True)
class HandleIdentityBinding:
    protocol: int
    probe_kind: ProbeKind
    account_id: str
    active_database_handles_matched: bool
    native_login_verified: bool
    send_ready: bool
    process_id: int
    process_started_at_utc_filetime: str
    window_handle: str
    window_thread_id: int
    window_class: str
    module: NativeModuleInfo
    binding_sha256: str
    probed_at_utc: str

    @property
    def process_key(self) -> str:
        return f"{self.process_id}/{self.process_started_at_utc_filetime}"

    @property
    def hwnd_int(self) -> int:
        if self.window_handle.startswith(("0x", "0X")):
            return int(self.window_handle, 16)
        return int(self.window_handle)

    @property
    def identity_key(self) -> str:
        return _sha256_json(
            [
                self.account_id,
                self.process_id,
                self.process_started_at_utc_filetime,
                self.window_handle,
                self.window_thread_id,
                self.window_class,
                self.probe_kind,
                self.binding_sha256,
                self.module.base_address,
                self.module.image_size,
                self.module.normalized_path(),
                self.module.file_sha256,
            ]
        )


@dataclass(frozen=True)
class NativeCapabilities:
    can_quote: bool = False
    can_mention_members: bool = False
    can_send_group: bool = False
    can_accept_friend: bool = False
    receipt_tracking: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "can_quote": self.can_quote,
            "can_mention_members": self.can_mention_members,
            "can_send_group": self.can_send_group,
            "can_accept_friend": self.can_accept_friend,
            "receipt_tracking": self.receipt_tracking,
        }


@dataclass(frozen=True)
class VerifiedNativeBinding:
    account_id: str
    native_account_id: str
    identity: HandleIdentityBinding
    capabilities: NativeCapabilities
    abi_recipe_id: str
    session_id: str
    generation: str
    checked_at: float

    @property
    def pid(self) -> int:
        return self.identity.process_id

    @property
    def process_started_at(self) -> str:
        return self.identity.process_started_at_utc_filetime

    @property
    def process_key(self) -> str:
        return self.identity.process_key

    @property
    def hwnd(self) -> int:
        return self.identity.hwnd_int

    @property
    def tid(self) -> int:
        return self.identity.window_thread_id

    @property
    def module_sha256(self) -> str:
        return self.identity.module.file_sha256

    @property
    def wechat_version(self) -> str:
        return self.identity.module.version


# ---------------------------------------------------------------------------
# PE Structural ABI & Catalog Compilation Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PeImageIdentity:
    sha256: str
    size: int
    timestamp: int
    size_of_image: int
    arch: str = "x64"


@dataclass(frozen=True)
class ReceiptContextLayout:
    handler_job_pair_frame_offset: int
    output_kind: ReceiptOutputKind
    output_register: Optional[str] = None
    output_offset: Optional[int] = None


@dataclass(frozen=True)
class AbiResolutionResult:
    ok: bool
    reason: Optional[str] = None
    recipe_id: Optional[str] = None
    identity: Optional[PeImageIdentity] = None
    anchors: dict[str, int] = field(default_factory=dict)
    layout: dict[str, Any] = field(default_factory=dict)
    relocations: dict[int, int] = field(default_factory=dict)
    unresolved: tuple[str, ...] = ()
    version_matching: bool = False
    native_executed: bool = False
    elapsed_ms: float = 0.0


@dataclass(frozen=True)
class CompiledAgentBundle:
    version: str
    file_sha256: str
    recipe_id: str
    profile: dict[str, Any]
    agent_source: str
    agent_sources: dict[str, str] = field(default_factory=dict)
    anchors: dict[str, int] = field(default_factory=dict)
    receipt_context: Optional[ReceiptContextLayout] = None
    message_layout: dict[str, int] = field(default_factory=dict)
    timestamp: int = 0
    size_of_image: int = 0
    capabilities: NativeCapabilities = field(default_factory=NativeCapabilities)


CompiledDriverBundle = CompiledAgentBundle


# ---------------------------------------------------------------------------
# Native Message Actions (Quote & Mentions)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NativeQuoteAction:
    message_key: str
    server_id: str
    local_id: int
    create_time: int
    local_type: int
    author_id: str
    display_name: str
    text: str
    fingerprint: str

    def to_rpc_dict(self) -> dict[str, Any]:
        return {
            "messageKey": self.message_key,
            "serverId": self.server_id,
            "localId": self.local_id,
            "createTime": self.create_time,
            "localType": self.local_type,
            "authorId": self.author_id,
            "displayName": self.display_name,
            "text": normalize_message_text(self.text),
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class NativeMentionTarget:
    member_id: str
    display_name: str

    def to_rpc_dict(self) -> dict[str, str]:
        return {
            "memberId": self.member_id,
            "displayName": self.display_name,
        }


@dataclass(frozen=True)
class NativeSendAction:
    quote: Optional[NativeQuoteAction] = None
    mentions: tuple[NativeMentionTarget, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.quote is None and not self.mentions

    def to_rpc_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.quote is not None:
            out["quote"] = self.quote.to_rpc_dict()
        if self.mentions:
            out["mentions"] = [m.to_rpc_dict() for m in self.mentions]
        return out


def compute_native_content_sha256(
    text: str, action: NativeSendAction | None = None
) -> str:
    quote_part = None
    mention_ids: list[str] = []
    if action is not None:
        if action.quote is not None:
            quote_part = {
                "serverId": action.quote.server_id,
                "localType": action.quote.local_type,
                "authorId": action.quote.author_id,
                "text": normalize_message_text(action.quote.text),
            }
        if action.mentions:
            mention_ids = sorted(m.member_id for m in action.mentions)
    return _sha256_json(
        [
            "wechat-native-content-v1",
            normalize_message_text(text),
            quote_part,
            mention_ids,
        ]
    )


def compute_payload_digest(
    account: str,
    recipient: str,
    text: str,
    action: NativeSendAction | None = None,
) -> str:
    return _sha256_json(
        [
            "wechat-native-payload-v1",
            account,
            recipient,
            normalize_message_text(text),
            action.to_rpc_dict() if action and not action.is_empty else None,
        ]
    )


def validate_native_send_payload(
    recipient: str,
    text: str,
    action: NativeSendAction | None = None,
) -> None:
    """Validate recipient, text, quote, and @mentions at the entry boundary."""
    if not is_valid_identifier(recipient):
        raise NativeValidationError("无效的目标会话标识")
    if not isinstance(text, str) or not text.strip():
        raise NativeValidationError("发送文本不能为空")
    if "\x00" in text:
        raise NativeValidationError("发送文本包含非法空字节")
    if len(text) > MAX_MESSAGE_CHARS or len(text.encode("utf-8")) > MAX_MESSAGE_UTF8_BYTES:
        raise NativeValidationError("发送文本超出长度限制")

    if action is None or action.is_empty:
        return

    group = is_chatroom(recipient)

    if action.quote is not None and action.mentions:
        raise NativeValidationError("不支持同时使用引用回复与群 @提醒")

    if action.quote is not None:
        if group:
            raise NativeValidationError("原生引用回复仅支持私聊会话")
        q = action.quote
        if not q.message_key or len(q.message_key) > 1024 or "\x00" in q.message_key or not q.message_key.strip():
            raise NativeValidationError("引用消息 message_key 无效")
        if not is_valid_decimal_u64(q.server_id):
            raise NativeValidationError("引用消息 server_id 无效")
        if not isinstance(q.local_id, int) or q.local_id <= 0:
            raise NativeValidationError("引用消息 local_id 无效")
        if not isinstance(q.create_time, int) or q.create_time <= 0:
            raise NativeValidationError("引用消息 create_time 无效")
        if not isinstance(q.local_type, int) or q.local_type != 1:
            raise NativeValidationError("当前仅支持引用纯文本消息")
        if not is_valid_identifier(q.author_id) or is_chatroom(q.author_id):
            raise NativeValidationError("引用消息作者标识无效")
        if (
            not q.display_name
            or not q.display_name.strip()
            or len(q.display_name) > MAX_DISPLAY_NAME_CHARS
            or "\x00" in q.display_name
        ):
            raise NativeValidationError("引用消息展示名无效")
        if (
            not q.text
            or not q.text.strip()
            or len(q.text) > MAX_QUOTE_TEXT_CHARS
            or "\x00" in q.text
        ):
            raise NativeValidationError("引用消息正文无效")
        if not is_valid_sha256(q.fingerprint):
            raise NativeValidationError("引用消息指纹无效")

    if action.mentions:
        if not group:
            raise NativeValidationError("群 @提醒仅支持群聊会话")
        if len(action.mentions) > MAX_MENTIONS:
            raise NativeValidationError(f"单条消息最多 @ {MAX_MENTIONS} 位群成员")
        seen: set[str] = set()
        prefix_parts: list[str] = []
        ids: list[str] = []
        for item in action.mentions:
            mid = item.member_id
            if isinstance(mid, str) and mid.lower() == "notify@all":
                raise NativeValidationError("禁止使用 @所有人 (notify@all)")
            if not is_valid_identifier(mid) or is_chatroom(mid):
                raise NativeValidationError("群 @成员标识无效")
            if mid in seen:
                raise NativeValidationError("群 @成员列表存在重复项")
            dname = item.display_name
            if (
                not isinstance(dname, str)
                or not dname.strip()
                or len(dname) > MAX_DISPLAY_NAME_CHARS
                or "\x00" in dname
                or len(dname.encode("utf-8")) > MAX_DISPLAY_NAME_UTF8_BYTES
            ):
                raise NativeValidationError("群 @成员展示名无效")
            seen.add(mid)
            ids.append(mid)
            prefix_parts.append(f"@{dname}\u2005")
        if len(",".join(ids).encode("utf-8")) > MAX_MENTIONS_CSV_UTF8_BYTES:
            raise NativeValidationError("群 @成员数据超出长度限制")
        expected_prefix = "".join(prefix_parts)
        if not text.startswith(expected_prefix) or not text[len(expected_prefix) :].strip():
            raise NativeValidationError("群 @消息正文必须以对应的 @成员名+U+2005 前缀开头并包含正文")


# ---------------------------------------------------------------------------
# Receipts & Ledger Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NativeReceiptEvent:
    version: int
    operation_id: str
    association_id: str
    sequence: int
    kind: Literal["local_queued", "business_result"]
    observed_at: float
    observed_tick_ms: int
    clock: str = "GetTickCount64"
    outcome: Optional[Literal["accepted", "rejected", "unknown"]] = None
    queued_at: Optional[float] = None
    queued_tick_ms: Optional[int] = None
    local_id_raw: Optional[int] = None
    create_time_raw: Optional[int] = None
    server_message_id: Optional[str] = None
    base_code: Optional[int] = None
    item_code: Optional[int] = None
    credential_sha256: str = ""
    correlation: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NativeSendReceipt:
    success: bool
    account: str
    session: str
    operation_id: str
    intent_id: str
    content_length: int
    duration_ms: float
    timestamp: float
    confirmation: ConfirmationKind
    server_message_id: Optional[str] = None
    local_id: Optional[int] = None
    status: MessageLedgerStatus = "server_accepted"
    evidence: dict[str, Any] = field(default_factory=dict)


def validate_send_receipt(
    receipt: NativeSendReceipt, *, account: str, session: str, content: str, intent_id: Optional[str]
) -> None:
    """Only a terminal result for this intent can clear a draft or confirm a segment."""
    if (
        not isinstance(receipt, NativeSendReceipt) or receipt.success is not True
        or receipt.account != account or receipt.session != session
        or not is_valid_identifier(receipt.operation_id) or not is_valid_identifier(receipt.intent_id)
        or (intent_id is not None and receipt.intent_id != intent_id)
        or receipt.content_length != len(content)
        or receipt.status not in ("server_accepted", "local_outgoing_observed")
        or receipt.confirmation != receipt.status
        or not isinstance(receipt.evidence, dict)
        or ("status" in receipt.evidence and receipt.evidence["status"] != receipt.status)
        or receipt.evidence.get("needs_review") or receipt.evidence.get("error_code")
    ):
        raise NativeSendUnknownError("回执与本次发送不一致，请人工核对", stage="receipt.validate")


@dataclass(frozen=True)
class MessageLedgerEntry:
    operation_id: str
    intent_id: str
    account: str
    recipient: str
    content_sha256: str
    status: MessageLedgerStatus
    attempted: bool
    needs_review: bool
    confirmation: Optional[ConfirmationKind] = None
    local_id_raw: Optional[int] = None
    server_message_id: Optional[str] = None
    error_code: Optional[str] = None
    retry_count: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_api_dict(self) -> dict[str, Any]:
        raw_resolution = self.metadata.get("review_resolution")
        review_resolution = (
            raw_resolution
            if raw_resolution in ("observed_sent", "confirmed_not_sent")
            else None
        )
        raw_note = self.metadata.get("review_note")
        review_note = str(raw_note) if isinstance(raw_note, str) else ""
        raw_reviewed_at = self.metadata.get("reviewed_at")
        reviewed_at = (
            float(raw_reviewed_at)
            if isinstance(raw_reviewed_at, (int, float))
            else None
        )
        return {
            "operation_id": self.operation_id,
            "intent_id": self.intent_id,
            "account": self.account,
            "username": self.recipient,
            "status": self.status,
            "attempted": self.attempted,
            "needs_review": self.needs_review,
            "confirmation": self.confirmation,
            "local_id": self.local_id_raw,
            "server_message_id": self.server_message_id,
            "error_code": self.error_code,
            "retry_count": self.retry_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "review_resolution": review_resolution,
            "review_note": review_note,
            "reviewed_at": reviewed_at,
        }


# ---------------------------------------------------------------------------
# Friend Verification Models (Spec Section 4.5 & 7.1)
# ---------------------------------------------------------------------------
def compute_friend_request_id(
    account: str,
    row_id: int,
    username: str,
    encrypt_username: str,
    timestamp: int,
) -> str:
    return "friend-" + _sha256_json(
        [account, int(row_id), username, encrypt_username, int(timestamp)]
    )


def compute_friend_fingerprint(
    request_id: str,
    username: str,
    nickname: str,
    verification: str,
    ticket: str,
    scene: int,
    remark: str = "",
    label_ids: str = "",
) -> str:
    ticket_hash = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
    return _sha256_json(
        [
            request_id,
            username,
            nickname,
            verification,
            ticket_hash,
            int(scene),
            remark,
            label_ids,
        ]
    )


@dataclass(frozen=True)
class FriendVerificationItem:
    """Public friend verification item (never exposes raw ticket or encrypt_user_name)."""

    request_id: str
    fingerprint: str
    account: str
    row_id: int
    username: str
    nickname: str
    verification: str
    scene: int
    received_at: int
    remark: str = ""
    labels: str = ""
    status: str = "pending"
    is_friend: bool = False
    expired: Optional[bool] = None


@dataclass(frozen=True)
class FriendAcceptCredential:
    """Server-side-only live credential passed directly to friendCommit."""

    username: str
    request_username: str
    encrypted_username: str
    ticket: str
    scene: int
    remark: str
    labels: str
    verification: str
    received_at: int
    fingerprint: str

    def __repr__(self) -> str:
        return (
            f"FriendAcceptCredential(scene={self.scene}, "
            f"received_at={self.received_at}, fingerprint={self.fingerprint[:12]}...)"
        )

    def to_rpc_dict(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "requestUsername": self.request_username,
            "encryptedUsername": self.encrypted_username,
            "ticket": self.ticket,
            "scene": self.scene,
            "remark": self.remark,
            "labels": self.labels,
            "verification": self.verification,
            "receivedAt": self.received_at,
            "fingerprint": self.fingerprint,
        }


@dataclass(frozen=True)
class FriendNativeResult:
    success_byte: int
    error_code: int
    state: Literal["server_accepted", "outcome_unknown"]


@dataclass(frozen=True)
class FriendAcceptReceipt:
    operation_id: str
    request_id: str
    account: str
    username: str
    state: FriendAcceptState
    error_code: Optional[str] = None
    detail: Optional[str] = None
    needs_review: bool = False
    native_result: Optional[FriendNativeResult] = None
    duration_ms: float = 0.0
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "operation_id": self.operation_id,
            "request_id": self.request_id,
            "username": self.username,
            "state": self.state,
        }
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        if self.detail is not None:
            payload["detail"] = self.detail
        return payload


@dataclass(frozen=True)
class FriendLedgerEntry:
    operation_id: str
    request_id: str
    account: str
    username: str
    fingerprint: str
    status: FriendLedgerStatus
    attempted: bool
    needs_review: bool
    native_success_byte: Optional[int] = None
    native_error_code: Optional[int] = None
    error_code: Optional[str] = None
    created_at: float = 0.0
    updated_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Probe Status Models (Spec Section 7.1)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class NativeChannelStatus:
    ready: bool
    wechat_version: Optional[str] = None
    abi_status: AbiStatusKind = "unknown"
    account_matched: Optional[bool] = None
    quarantined: bool = False
    can_quote: bool = False
    can_mention_members: bool = False
    can_send_group: bool = False
    can_accept_friend: bool = False
    detail: str = ""
    error_code: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "wechat_version": self.wechat_version,
            "abi_status": self.abi_status,
            "account_matched": self.account_matched,
            "quarantined": self.quarantined,
            "can_quote": self.can_quote,
            "can_mention_members": self.can_mention_members,
            "can_send_group": self.can_send_group,
            "can_accept_friend": self.can_accept_friend,
            "detail": self.detail,
            "error_code": self.error_code,
        }


@dataclass(frozen=True)
class NativeProbeReport:
    running: bool
    pid: Optional[int] = None
    window_found: bool = False
    hwnd: Optional[int] = None
    locked: bool = False
    native: NativeChannelStatus = field(default_factory=lambda: NativeChannelStatus(ready=False))
    abi_recipe_id: Optional[str] = None
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "pid": self.pid,
            "window_found": self.window_found,
            "hwnd": self.hwnd,
            "locked": self.locked,
            "native": self.native.to_dict(),
        }


__all__ = [
    "DECIMAL_U64_RE",
    "HEX_POINTER_RE",
    "IDENTIFIER_RE",
    "MAX_DISPLAY_NAME_CHARS",
    "MAX_DISPLAY_NAME_UTF8_BYTES",
    "MAX_FRIEND_LABELS",
    "MAX_FRIEND_LABELS_CSV_UTF8_BYTES",
    "MAX_FRIEND_LABEL_CHARS",
    "MAX_FRIEND_REMARK_CHARS",
    "MAX_FRIEND_REMARK_UTF8_BYTES",
    "MAX_INTENT_ID_CHARS",
    "MAX_MENTIONS",
    "MAX_MENTIONS_CSV_UTF8_BYTES",
    "MAX_MESSAGE_CHARS",
    "MAX_MESSAGE_UTF8_BYTES",
    "MAX_QUOTE_TEXT_CHARS",
    "MAX_REVIEW_NOTE_CHARS",
    "MAX_U64",
    "MESSAGE_LEDGER_STATUSES",
    "QT_WINDOW_CLASS_RE",
    "SHA256_HEX_RE",
    "WECHAT4_VERSION_RE",
    "AbiResolutionResult",
    "AbiStatusKind",
    "CompiledAgentBundle",
    "CompiledDriverBundle",
    "ConfirmationKind",
    "DriverSubmissionOutcome",
    "FriendAcceptCredential",
    "FriendAcceptReceipt",
    "FriendAcceptState",
    "FriendLedgerEntry",
    "FriendLedgerStatus",
    "FriendNativeResult",
    "FriendVerificationItem",
    "HandleIdentityBinding",
    "MessageLedgerEntry",
    "MessageLedgerStatus",
    "MessageReviewResolution",
    "NativeCapabilities",
    "NativeChannelStatus",
    "NativeMentionTarget",
    "NativeModuleInfo",
    "NativeProbeReport",
    "NativeQuoteAction",
    "NativeReceiptEvent",
    "NativeSendAction",
    "NativeSendReceipt",
    "PeImageIdentity",
    "ProbeKind",
    "ProbePurpose",
    "ReceiptContextLayout",
    "ReceiptOutputKind",
    "VerifiedNativeBinding",
    "compute_friend_fingerprint",
    "compute_friend_request_id",
    "compute_native_content_sha256",
    "compute_payload_digest",
    "is_chatroom",
    "is_valid_decimal_u64",
    "is_valid_hex_pointer",
    "is_valid_identifier",
    "is_valid_sha256",
    "is_valid_wechat4_version",
    "is_valid_window_class",
    "normalize_message_text",
    "normalize_windows_path",
    "validate_friend_labels",
    "validate_friend_remark",
    "validate_intent_id",
    "validate_native_send_payload",
    "validate_review_note",
    "validate_send_receipt",
]
