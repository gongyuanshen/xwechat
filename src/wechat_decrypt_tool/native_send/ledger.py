"""Durable SQLite intent ledger for native message sends and friend accepts.

Implements Spec Section 4.5:
- WAL + synchronous=FULL SQLite persistence before commit()
- Explicit finite state machines for message_intents and friend_operations
- Startup crash recovery: submitted -> outcome_unknown (INTERRUPTED_AFTER_SUBMIT, needs_review=1),
  queued -> not_attempted (INTERRUPTED_BEFORE_SUBMIT)
- Hard guarantee: outcome_unknown / needs_review intents are NEVER auto-resent
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Iterator, Optional
import uuid

from ..app_paths import get_output_dir
from .errors import (
    NativeBusyError,
    NativeFriendOutcomeUnknownError,
    NativeFriendRequestChangedError,
    NativeOperationNotFoundError,
    NativeOperationNotReviewableError,
    NativeSendRejectedError,
    NativeSendUnknownError,
    NativeValidationError,
)
from .models import (
    MESSAGE_LEDGER_STATUSES,
    ConfirmationKind,
    FriendLedgerEntry,
    FriendLedgerStatus,
    MessageLedgerEntry,
    MessageLedgerStatus,
    MessageReviewResolution,
    validate_intent_id,
    validate_review_note,
)

MAX_BOUNDED_RETRIES = 2
TRANSIENT_RETRY_DELAYS_S: tuple[float, ...] = (4.0, 10.0)

_MESSAGE_TRANSITIONS: dict[MessageLedgerStatus, frozenset[MessageLedgerStatus]] = {
    "queued": frozenset({"not_attempted", "submitted"}),
    "not_attempted": frozenset({"queued"}),
    "submitted": frozenset({"server_accepted", "rejected", "local_outgoing_observed", "outcome_unknown"}),
    "server_accepted": frozenset({"local_outgoing_observed"}),
    "rejected": frozenset(),
    "local_outgoing_observed": frozenset(),
    "outcome_unknown": frozenset({"needs_review", "reviewed_sent", "reviewed_not_sent"}),
    "needs_review": frozenset({"reviewed_sent", "reviewed_not_sent"}),
    "reviewed_sent": frozenset(),
    "reviewed_not_sent": frozenset(),
}

_FRIEND_TRANSITIONS: dict[FriendLedgerStatus, frozenset[FriendLedgerStatus]] = {
    "queued": frozenset({"not_attempted", "submitted"}),
    "not_attempted": frozenset(),
    "submitted": frozenset({"server_accepted", "confirmed_contact", "outcome_unknown"}),
    "server_accepted": frozenset({"confirmed_contact"}),
    "confirmed_contact": frozenset(),
    "outcome_unknown": frozenset({"needs_review", "confirmed_contact"}),
    "needs_review": frozenset({"confirmed_contact"}),
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS message_intents (
    operation_id TEXT PRIMARY KEY,
    intent_id TEXT NOT NULL,
    account TEXT NOT NULL,
    recipient TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    attempted INTEGER NOT NULL DEFAULT 0,
    needs_review INTEGER NOT NULL DEFAULT 0,
    confirmation TEXT,
    local_id_raw INTEGER,
    server_message_id TEXT,
    error_code TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    UNIQUE(account, intent_id)
);

CREATE INDEX IF NOT EXISTS idx_msg_intents_account_status
    ON message_intents(account, status, updated_at);
CREATE INDEX IF NOT EXISTS idx_msg_intents_review
    ON message_intents(account, needs_review, updated_at);

CREATE TABLE IF NOT EXISTS friend_operations (
    operation_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    account TEXT NOT NULL,
    username TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    attempted INTEGER NOT NULL DEFAULT 0,
    needs_review INTEGER NOT NULL DEFAULT 0,
    native_success_byte INTEGER,
    native_error_code INTEGER,
    error_code TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_friend_ops_account_req
    ON friend_operations(account, request_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_friend_ops_account_user
    ON friend_operations(account, username, updated_at);
CREATE INDEX IF NOT EXISTS idx_friend_ops_status
    ON friend_operations(status, updated_at);
"""

# Sensitive keys that must never be persisted into ledger metadata.
_FORBIDDEN_METADATA_KEYS = frozenset(
    {"content", "text", "body", "ticket", "encrypt_user_name", "encrypted_username", "encryptedUsername"}
)


def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    if not isinstance(metadata, dict):
        raise NativeValidationError("ledger metadata 必须为字典")
    clean: dict[str, Any] = {}
    for k, v in metadata.items():
        if not isinstance(k, str) or k in _FORBIDDEN_METADATA_KEYS:
            raise NativeValidationError(f"ledger metadata 包含禁止字段: {k}")
        clean[k] = v
    return clean


def _load_metadata(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("Corrupt ledger metadata JSON: expected object")
    return data


def _row_to_message_entry(row: sqlite3.Row) -> MessageLedgerEntry:
    # A completed intent can be replayed without another submission. Never infer
    # a missing confirmation from the status column alone.
    if row["status"] in ("server_accepted", "local_outgoing_observed") and (
        row["confirmation"] != row["status"] or row["attempted"] != 1 or row["needs_review"] != 0
    ):
        raise NativeSendUnknownError("发送账本的状态与回执不一致，请人工核对", stage="ledger.read")
    return MessageLedgerEntry(
        operation_id=row["operation_id"],
        intent_id=row["intent_id"],
        account=row["account"],
        recipient=row["recipient"],
        content_sha256=row["content_sha256"],
        status=row["status"],
        attempted=bool(row["attempted"]),
        needs_review=bool(row["needs_review"]),
        confirmation=row["confirmation"],
        local_id_raw=row["local_id_raw"],
        server_message_id=row["server_message_id"],
        error_code=row["error_code"],
        retry_count=int(row["retry_count"]),
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        metadata=_load_metadata(row["metadata_json"]),
    )


def _row_to_friend_entry(row: sqlite3.Row) -> FriendLedgerEntry:
    return FriendLedgerEntry(
        operation_id=row["operation_id"],
        request_id=row["request_id"],
        account=row["account"],
        username=row["username"],
        fingerprint=row["fingerprint"],
        status=row["status"],
        attempted=bool(row["attempted"]),
        needs_review=bool(row["needs_review"]),
        native_success_byte=row["native_success_byte"],
        native_error_code=row["native_error_code"],
        error_code=row["error_code"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        metadata=_load_metadata(row["metadata_json"]),
    )


@dataclass(frozen=True)
class MessageReserveResult:
    entry: MessageLedgerEntry
    created: bool
    already_completed: bool = False


class NativeIntentLedger:
    """Durable SQLite intent ledger for message sends and friend-accept operations."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        if db_path is None:
            root = get_output_dir() / "native_send"
            root.mkdir(parents=True, exist_ok=True)
            self.path = root / "ledger.sqlite3"
        else:
            self.path = Path(db_path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connection() as db:
            db.executescript(_SCHEMA_SQL)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA foreign_keys=ON")
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # Startup Crash Recovery (Spec Section 4.5)
    # ------------------------------------------------------------------
    def recover_on_startup(self) -> dict[str, int]:
        """Move interrupted submitted->outcome_unknown (needs_review=1) and queued->not_attempted."""
        now = time.time()
        with self._connection() as db:
            msg_unknown = db.execute(
                """
                UPDATE message_intents
                SET status = 'outcome_unknown',
                    needs_review = 1,
                    error_code = 'INTERRUPTED_AFTER_SUBMIT',
                    updated_at = ?
                WHERE status = 'submitted'
                """,
                (now,),
            ).rowcount
            msg_not_attempted = db.execute(
                """
                UPDATE message_intents
                SET status = 'not_attempted',
                    error_code = 'INTERRUPTED_BEFORE_SUBMIT',
                    updated_at = ?
                WHERE status = 'queued'
                """,
                (now,),
            ).rowcount
            friend_unknown = db.execute(
                """
                UPDATE friend_operations
                SET status = 'outcome_unknown',
                    needs_review = 1,
                    error_code = 'INTERRUPTED_AFTER_SUBMIT',
                    updated_at = ?
                WHERE status = 'submitted'
                """,
                (now,),
            ).rowcount
            friend_not_attempted = db.execute(
                """
                UPDATE friend_operations
                SET status = 'not_attempted',
                    error_code = 'INTERRUPTED_BEFORE_SUBMIT',
                    updated_at = ?
                WHERE status = 'queued'
                """,
                (now,),
            ).rowcount
        return {
            "messages_outcome_unknown": int(msg_unknown),
            "messages_not_attempted": int(msg_not_attempted),
            "friends_outcome_unknown": int(friend_unknown),
            "friends_not_attempted": int(friend_not_attempted),
        }

    # ------------------------------------------------------------------
    # Message Intent Operations
    # ------------------------------------------------------------------
    def reserve_message_intent(
        self,
        *,
        account: str,
        recipient: str,
        content_sha256: str,
        intent_id: str | None = None,
        operation_id: str | None = None,
        allow_retry: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> MessageReserveResult:
        """Reserve a message send intent in status='queued'.

        - Existing outcome_unknown / needs_review -> ALWAYS raises NativeSendUnknownError (NEVER auto-resent).
        - Existing queued / submitted -> raises NativeBusyError.
        - Existing server_accepted / local_outgoing_observed -> returns already_completed=True.
        - Existing rejected -> raises NativeSendRejectedError.
        - Existing not_attempted -> transitions to queued only if allow_retry=True and retry_count < MAX_BOUNDED_RETRIES.
        """
        resolved_intent_id = (
            validate_intent_id(intent_id)
            if intent_id is not None
            else str(uuid.uuid4())
        )
        assert resolved_intent_id is not None
        resolved_op_id = (operation_id or "").strip() or str(uuid.uuid4())
        clean_meta = _sanitize_metadata(metadata)
        now = time.time()

        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE account = ? AND intent_id = ?",
                (account, resolved_intent_id),
            ).fetchone()

            if row is not None:
                existing = _row_to_message_entry(row)
                if existing.status in ("outcome_unknown", "needs_review") or existing.needs_review:
                    raise NativeSendUnknownError(
                        "该消息意图上次已进入提交阶段且结果不确定，已禁止自动重发，请人工核对",
                        stage="ledger.reserve",
                    )
                if existing.recipient != recipient or existing.content_sha256 != content_sha256:
                    raise NativeValidationError(
                        "发送意图编号已绑定到其他会话或消息内容，禁止复用同一 intent_id"
                    )
                if existing.status in ("queued", "submitted"):
                    raise NativeBusyError(
                        "该消息意图正在执行中，请勿重复提交",
                        stage="ledger.reserve",
                    )
                if existing.status in ("server_accepted", "local_outgoing_observed"):
                    return MessageReserveResult(
                        entry=existing, created=False, already_completed=True
                    )
                if existing.status == "rejected":
                    raise NativeSendRejectedError(
                        "该消息意图已被微信服务端拒绝，不能复用原意图重发",
                        stage="ledger.reserve",
                    )
                if existing.status == "reviewed_sent":
                    raise NativeValidationError(
                        "该消息意图已人工核实为已发出，请勿重复使用同一 intent_id"
                    )
                if existing.status == "reviewed_not_sent":
                    raise NativeValidationError(
                        "该消息意图已人工核实为未发出，请使用新的 intent_id 手动重新发送"
                    )
                if existing.status == "not_attempted":
                    if not allow_retry:
                        raise NativeValidationError(
                            "该消息意图处于未尝试状态，需通过受限重试流程重新入队"
                        )
                    if existing.retry_count >= MAX_BOUNDED_RETRIES:
                        raise NativeValidationError(
                            f"该消息意图已达到最大受限重试次数（{MAX_BOUNDED_RETRIES} 次）"
                        )
                    if existing.attempted:
                        raise NativeSendUnknownError(
                            "该消息意图存在提交痕迹，禁止重试",
                            stage="ledger.reserve",
                        )
                    merged_meta = {**existing.metadata, **clean_meta}
                    db.execute(
                        """
                        UPDATE message_intents
                        SET operation_id = ?,
                            status = 'queued',
                            error_code = NULL,
                            retry_count = retry_count + 1,
                            updated_at = ?,
                            metadata_json = ?
                        WHERE account = ? AND intent_id = ? AND status = 'not_attempted' AND attempted = 0
                        """,
                        (
                            resolved_op_id,
                            now,
                            json.dumps(merged_meta, ensure_ascii=False),
                            account,
                            resolved_intent_id,
                        ),
                    )
                    updated = db.execute(
                        "SELECT * FROM message_intents WHERE operation_id = ?",
                        (resolved_op_id,),
                    ).fetchone()
                    return MessageReserveResult(
                        entry=_row_to_message_entry(updated),
                        created=False,
                        already_completed=False,
                    )
                raise RuntimeError(f"Unexpected message ledger status: {existing.status}")

            db.execute(
                """
                INSERT INTO message_intents (
                    operation_id, intent_id, account, recipient, content_sha256,
                    status, attempted, needs_review, confirmation,
                    local_id_raw, server_message_id, error_code, retry_count,
                    created_at, updated_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, 'queued', 0, 0, NULL, NULL, NULL, NULL, 0, ?, ?, ?)
                """,
                (
                    resolved_op_id,
                    resolved_intent_id,
                    account,
                    recipient,
                    content_sha256,
                    now,
                    now,
                    json.dumps(clean_meta, ensure_ascii=False),
                ),
            )
            created_row = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (resolved_op_id,),
            ).fetchone()
            return MessageReserveResult(
                entry=_row_to_message_entry(created_row),
                created=True,
                already_completed=False,
            )

    def _transition_message(
        self,
        operation_id: str,
        target_status: MessageLedgerStatus,
        *,
        attempted: Optional[bool] = None,
        needs_review: Optional[bool] = None,
        confirmation: Optional[ConfirmationKind] = None,
        local_id_raw: Optional[int] = None,
        server_message_id: Optional[str] = None,
        error_code: Optional[str] = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        clean_update = _sanitize_metadata(metadata_update)
        now = time.time()
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown message operation_id: {operation_id}")
            current = _row_to_message_entry(row)
            allowed = _MESSAGE_TRANSITIONS.get(current.status, frozenset())
            if target_status not in allowed:
                raise NativeValidationError(
                    f"非法的消息账本状态迁移: {current.status} -> {target_status}"
                )
            new_attempted = current.attempted if attempted is None else (current.attempted or attempted)
            new_review = current.needs_review if needs_review is None else (current.needs_review or needs_review)
            new_confirmation = confirmation if confirmation is not None else current.confirmation
            new_local_id = local_id_raw if local_id_raw is not None else current.local_id_raw
            new_server_id = server_message_id if server_message_id is not None else current.server_message_id
            new_error = error_code if error_code is not None else current.error_code
            merged_meta = {**current.metadata, **clean_update} if clean_update else current.metadata

            db.execute(
                """
                UPDATE message_intents
                SET status = ?,
                    attempted = ?,
                    needs_review = ?,
                    confirmation = ?,
                    local_id_raw = ?,
                    server_message_id = ?,
                    error_code = ?,
                    updated_at = ?,
                    metadata_json = ?
                WHERE operation_id = ?
                """,
                (
                    target_status,
                    int(new_attempted),
                    int(new_review),
                    new_confirmation,
                    new_local_id,
                    new_server_id,
                    new_error,
                    now,
                    json.dumps(merged_meta, ensure_ascii=False),
                    operation_id,
                ),
            )
            updated = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return _row_to_message_entry(updated)

    def persist_submission(
        self,
        operation_id: str,
        *,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        """Persist queued -> submitted (attempted=True) durably BEFORE calling commit()."""
        return self._transition_message(
            operation_id,
            "submitted",
            attempted=True,
            metadata_update=metadata_update,
        )

    def record_local_queued(
        self,
        operation_id: str,
        *,
        local_id_raw: Optional[int] = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        """Record local_queued receipt evidence while remaining in status='submitted'."""
        clean_update = _sanitize_metadata(metadata_update)
        now = time.time()
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown message operation_id: {operation_id}")
            current = _row_to_message_entry(row)
            if current.status != "submitted":
                raise NativeValidationError(
                    f"仅 submitted 状态允许记录 local_queued（当前: {current.status}）"
                )
            merged_meta = {**current.metadata, **clean_update} if clean_update else current.metadata
            db.execute(
                """
                UPDATE message_intents
                SET confirmation = COALESCE(confirmation, 'local_queued'),
                    local_id_raw = COALESCE(?, local_id_raw),
                    updated_at = ?,
                    metadata_json = ?
                WHERE operation_id = ?
                """,
                (
                    local_id_raw,
                    now,
                    json.dumps(merged_meta, ensure_ascii=False),
                    operation_id,
                ),
            )
            updated = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return _row_to_message_entry(updated)

    def mark_message_not_attempted(
        self,
        operation_id: str,
        *,
        error_code: str | None = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "not_attempted",
            error_code=error_code,
            metadata_update=metadata_update,
        )

    def requeue_message_for_retry(
        self,
        account: str,
        intent_id: str,
        *,
        new_operation_id: str | None = None,
    ) -> MessageLedgerEntry:
        """Transition not_attempted -> queued (max 2 bounded retries) with a fresh operation_id."""
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE account = ? AND intent_id = ?",
                (account, intent_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown message intent_id: {intent_id}")
            existing = _row_to_message_entry(row)
        res = self.reserve_message_intent(
            account=existing.account,
            recipient=existing.recipient,
            content_sha256=existing.content_sha256,
            intent_id=existing.intent_id,
            operation_id=new_operation_id,
            allow_retry=True,
        )
        return res.entry

    def mark_message_server_accepted(
        self,
        operation_id: str,
        *,
        server_message_id: str | None = None,
        local_id_raw: int | None = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "server_accepted",
            confirmation="server_accepted",
            server_message_id=server_message_id,
            local_id_raw=local_id_raw,
            metadata_update=metadata_update,
        )

    def mark_message_rejected(
        self,
        operation_id: str,
        *,
        error_code: str = "WECHAT_NATIVE_SEND_REJECTED",
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "rejected",
            error_code=error_code,
            metadata_update=metadata_update,
        )

    def mark_message_local_outgoing_observed(
        self,
        operation_id: str,
        *,
        server_message_id: str | None = None,
        local_id_raw: int | None = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "local_outgoing_observed",
            confirmation="local_outgoing_observed",
            server_message_id=server_message_id,
            local_id_raw=local_id_raw,
            metadata_update=metadata_update,
        )

    def mark_message_outcome_unknown(
        self,
        operation_id: str,
        *,
        error_code: str = "WECHAT_NATIVE_SEND_UNKNOWN",
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "outcome_unknown",
            attempted=True,
            needs_review=True,
            error_code=error_code,
            metadata_update=metadata_update,
        )

    def mark_message_needs_review(
        self,
        operation_id: str,
        *,
        metadata_update: dict[str, Any] | None = None,
    ) -> MessageLedgerEntry:
        return self._transition_message(
            operation_id,
            "needs_review",
            needs_review=True,
            metadata_update=metadata_update,
        )

    def get_message(self, operation_id: str) -> Optional[MessageLedgerEntry]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return _row_to_message_entry(row) if row is not None else None

    def get_message_by_intent(self, account: str, intent_id: str) -> Optional[MessageLedgerEntry]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE account = ? AND intent_id = ?",
                (account, intent_id),
            ).fetchone()
            return _row_to_message_entry(row) if row is not None else None

    def excludes_submission(self, account: str, intent_id: str) -> bool:
        """Check the single intent and every segment of a multiline send."""
        with self._connection() as db:
            return db.execute("""
                SELECT 1 FROM message_intents WHERE account=?
                AND (intent_id=? OR substr(intent_id,1,?)=?)
                AND (attempted<>0 OR needs_review<>0 OR status<>'not_attempted') LIMIT 1
            """, (account, intent_id, len(intent_id) + 1, intent_id + ':')).fetchone() is None

    def list_messages_needing_review(
        self, account: str | None = None, *, limit: int = 100
    ) -> list[MessageLedgerEntry]:
        with self._connection() as db:
            if account is None:
                rows = db.execute(
                    "SELECT * FROM message_intents WHERE needs_review = 1 ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM message_intents WHERE account = ? AND needs_review = 1 ORDER BY updated_at DESC LIMIT ?",
                    (account, limit),
                ).fetchall()
            return [_row_to_message_entry(r) for r in rows]

    def list_message_operations(
        self,
        *,
        account: str | None = None,
        recipient: str | None = None,
        intent_id: str | None = None,
        needs_review: bool | None = None,
        statuses: tuple[MessageLedgerStatus, ...] | None = None,
        limit: int = 50,
    ) -> tuple[list[MessageLedgerEntry], int, int]:
        """List message send operations with filtering and pending-review scope count."""
        clamped_limit = max(1, min(200, int(limit)))
        where_parts: list[str] = []
        params: list[Any] = []
        scope_parts: list[str] = ["needs_review = 1"]
        scope_params: list[Any] = []

        if account is not None:
            acct = account.strip()
            if acct:
                where_parts.append("account = ?")
                params.append(acct)
                scope_parts.append("account = ?")
                scope_params.append(acct)
        if recipient is not None:
            rec = recipient.strip()
            if rec:
                where_parts.append("recipient = ?")
                params.append(rec)
                scope_parts.append("recipient = ?")
                scope_params.append(rec)
        if intent_id is not None:
            iid = intent_id.strip()
            if iid:
                where_parts.append("intent_id = ?")
                params.append(iid)
        if needs_review is not None:
            where_parts.append("needs_review = ?")
            params.append(1 if needs_review else 0)
        if statuses:
            for st in statuses:
                if st not in MESSAGE_LEDGER_STATUSES:
                    raise NativeValidationError(f"无效的操作状态筛选值: {st}")
            placeholders = ",".join("?" for _ in statuses)
            where_parts.append(f"status IN ({placeholders})")
            params.extend(statuses)

        where_sql = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""
        scope_sql = " WHERE " + " AND ".join(scope_parts)

        with self._connection() as db:
            total = int(
                db.execute(f"SELECT COUNT(*) FROM message_intents{where_sql}", params).fetchone()[0]
                or 0
            )
            needs_review_count = int(
                db.execute(
                    f"SELECT COUNT(*) FROM message_intents{scope_sql}", scope_params
                ).fetchone()[0]
                or 0
            )
            rows = db.execute(
                f"SELECT * FROM message_intents{where_sql} "
                "ORDER BY updated_at DESC, created_at DESC, rowid DESC LIMIT ?",
                [*params, clamped_limit],
            ).fetchall()
            return ([_row_to_message_entry(r) for r in rows], total, needs_review_count)

    def review_message_operation(
        self,
        operation_id: str,
        *,
        resolution: MessageReviewResolution,
        note: str = "",
    ) -> MessageLedgerEntry:
        """Manually archive a needs_review message operation (NEVER triggers resend)."""
        op_id = str(operation_id or "").strip()
        if not op_id:
            raise NativeValidationError("operation_id 不能为空")
        if resolution not in ("observed_sent", "confirmed_not_sent"):
            raise NativeValidationError("无效的人工核销结论，仅支持 observed_sent 或 confirmed_not_sent")
        clean_note = validate_review_note(note)
        target_status: MessageLedgerStatus = (
            "reviewed_sent" if resolution == "observed_sent" else "reviewed_not_sent"
        )
        now = time.time()

        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (op_id,),
            ).fetchone()
            if row is None:
                raise NativeOperationNotFoundError("未找到对应的消息发送操作记录")
            current = _row_to_message_entry(row)
            if not current.needs_review or current.status not in ("outcome_unknown", "needs_review"):
                raise NativeOperationNotReviewableError(
                    f"该操作当前状态为 {current.status}，不处于待核实状态，无法执行人工核销"
                )
            merged_meta = {
                **current.metadata,
                "review_resolution": resolution,
                "review_note": clean_note,
                "reviewed_at": now,
            }
            db.execute(
                """
                UPDATE message_intents
                SET status = ?,
                    needs_review = 0,
                    updated_at = ?,
                    metadata_json = ?
                WHERE operation_id = ? AND needs_review = 1
                """,
                (
                    target_status,
                    now,
                    json.dumps(merged_meta, ensure_ascii=False),
                    op_id,
                ),
            )
            updated = db.execute(
                "SELECT * FROM message_intents WHERE operation_id = ?",
                (op_id,),
            ).fetchone()
            return _row_to_message_entry(updated)

    # ------------------------------------------------------------------
    # Friend Acceptance Operations (Spec Section 4.5)
    # ------------------------------------------------------------------
    def reserve_friend_operation(
        self,
        *,
        account: str,
        request_id: str,
        username: str,
        fingerprint: str,
        operation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        """Reserve a friend-accept operation, blocking duplicate active/unknown ops for same request_id or username."""
        resolved_op_id = (operation_id or "").strip() or str(uuid.uuid4())
        clean_meta = _sanitize_metadata(metadata)
        now = time.time()

        with self._connection() as db:
            # Check duplicate operation_id first
            by_op = db.execute(
                "SELECT * FROM friend_operations WHERE operation_id = ?",
                (resolved_op_id,),
            ).fetchone()
            if by_op is not None:
                existing_op = _row_to_friend_entry(by_op)
                if existing_op.status in ("outcome_unknown", "needs_review") or existing_op.needs_review:
                    raise NativeFriendOutcomeUnknownError(stage="ledger.friend_reserve")
                if existing_op.status in ("queued", "submitted"):
                    raise NativeBusyError("该好友通过请求正在处理中", stage="ledger.friend_reserve")
                raise NativeFriendRequestChangedError(
                    "操作编号已被使用，请勿重复提交", stage="ledger.friend_reserve"
                )

            # Check active or uncertain operations for the same (account, request_id) OR (account, username)
            conflicts = db.execute(
                """
                SELECT * FROM friend_operations
                WHERE account = ? AND (request_id = ? OR username = ?)
                ORDER BY updated_at DESC
                """,
                (account, request_id, username),
            ).fetchall()
            for row in conflicts:
                entry = _row_to_friend_entry(row)
                if entry.status in ("outcome_unknown", "needs_review") or entry.needs_review:
                    raise NativeFriendOutcomeUnknownError(
                        "该好友请求已进入原生提交阶段且结果不确定，请通过通讯录同步核对结果，禁止重复调用通过验证",
                        stage="ledger.friend_reserve",
                    )
                if entry.status in ("queued", "submitted"):
                    raise NativeBusyError(
                        "该好友通过请求正在处理中，请稍候",
                        stage="ledger.friend_reserve",
                    )
                if entry.request_id == request_id and entry.status in ("server_accepted", "confirmed_contact"):
                    raise NativeFriendRequestChangedError(
                        "该好友验证请求已完成通过，请勿重复提交",
                        stage="ledger.friend_reserve",
                    )

            db.execute(
                """
                INSERT INTO friend_operations (
                    operation_id, request_id, account, username, fingerprint,
                    status, attempted, needs_review,
                    native_success_byte, native_error_code, error_code,
                    created_at, updated_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, 'queued', 0, 0, NULL, NULL, NULL, ?, ?, ?)
                """,
                (
                    resolved_op_id,
                    request_id,
                    account,
                    username,
                    fingerprint,
                    now,
                    now,
                    json.dumps(clean_meta, ensure_ascii=False),
                ),
            )
            created = db.execute(
                "SELECT * FROM friend_operations WHERE operation_id = ?",
                (resolved_op_id,),
            ).fetchone()
            return _row_to_friend_entry(created)

    def _transition_friend(
        self,
        operation_id: str,
        target_status: FriendLedgerStatus,
        *,
        attempted: Optional[bool] = None,
        needs_review: Optional[bool] = None,
        native_success_byte: Optional[int] = None,
        native_error_code: Optional[int] = None,
        error_code: Optional[str] = None,
        clear_needs_review: bool = False,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        clean_update = _sanitize_metadata(metadata_update)
        now = time.time()
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM friend_operations WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown friend operation_id: {operation_id}")
            current = _row_to_friend_entry(row)
            allowed = _FRIEND_TRANSITIONS.get(current.status, frozenset())
            if target_status not in allowed:
                raise NativeValidationError(
                    f"非法的好友操作状态迁移: {current.status} -> {target_status}"
                )
            new_attempted = current.attempted if attempted is None else (current.attempted or attempted)
            if clear_needs_review:
                new_review = False
            else:
                new_review = current.needs_review if needs_review is None else (current.needs_review or needs_review)
            new_succ = native_success_byte if native_success_byte is not None else current.native_success_byte
            new_native_err = native_error_code if native_error_code is not None else current.native_error_code
            new_error = error_code if error_code is not None else current.error_code
            merged_meta = {**current.metadata, **clean_update} if clean_update else current.metadata

            db.execute(
                """
                UPDATE friend_operations
                SET status = ?,
                    attempted = ?,
                    needs_review = ?,
                    native_success_byte = ?,
                    native_error_code = ?,
                    error_code = ?,
                    updated_at = ?,
                    metadata_json = ?
                WHERE operation_id = ?
                """,
                (
                    target_status,
                    int(new_attempted),
                    int(new_review),
                    new_succ,
                    new_native_err,
                    new_error,
                    now,
                    json.dumps(merged_meta, ensure_ascii=False),
                    operation_id,
                ),
            )
            updated = db.execute(
                "SELECT * FROM friend_operations WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return _row_to_friend_entry(updated)

    def persist_friend_submission(
        self,
        operation_id: str,
        *,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        """Persist queued -> submitted (attempted=True) durably before friendCommit."""
        return self._transition_friend(
            operation_id,
            "submitted",
            attempted=True,
            metadata_update=metadata_update,
        )

    def mark_friend_not_attempted(
        self,
        operation_id: str,
        *,
        error_code: str | None = None,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        return self._transition_friend(
            operation_id,
            "not_attempted",
            error_code=error_code,
            metadata_update=metadata_update,
        )

    def mark_friend_server_accepted(
        self,
        operation_id: str,
        *,
        native_success_byte: int = 1,
        native_error_code: int = 0,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        return self._transition_friend(
            operation_id,
            "server_accepted",
            native_success_byte=native_success_byte,
            native_error_code=native_error_code,
            metadata_update=metadata_update,
        )

    def mark_friend_confirmed_contact(
        self,
        operation_id: str,
        *,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        """Confirm via contact.db (also resolves outcome_unknown/needs_review without re-submitting)."""
        return self._transition_friend(
            operation_id,
            "confirmed_contact",
            clear_needs_review=True,
            metadata_update=metadata_update,
        )

    def mark_friend_outcome_unknown(
        self,
        operation_id: str,
        *,
        native_success_byte: int | None = None,
        native_error_code: int | None = None,
        error_code: str = "WECHAT_FRIEND_OUTCOME_UNKNOWN",
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        return self._transition_friend(
            operation_id,
            "outcome_unknown",
            attempted=True,
            needs_review=True,
            native_success_byte=native_success_byte,
            native_error_code=native_error_code,
            error_code=error_code,
            metadata_update=metadata_update,
        )

    def mark_friend_needs_review(
        self,
        operation_id: str,
        *,
        metadata_update: dict[str, Any] | None = None,
    ) -> FriendLedgerEntry:
        return self._transition_friend(
            operation_id,
            "needs_review",
            needs_review=True,
            metadata_update=metadata_update,
        )

    def get_friend_operation(self, operation_id: str) -> Optional[FriendLedgerEntry]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM friend_operations WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            return _row_to_friend_entry(row) if row is not None else None

    def get_latest_friend_operation(
        self,
        account: str,
        *,
        request_id: str | None = None,
        username: str | None = None,
    ) -> Optional[FriendLedgerEntry]:
        if not request_id and not username:
            raise NativeValidationError("查询好友操作需要 request_id 或 username")
        with self._connection() as db:
            if request_id and username:
                row = db.execute(
                    "SELECT * FROM friend_operations WHERE account = ? AND (request_id = ? OR username = ?) ORDER BY updated_at DESC LIMIT 1",
                    (account, request_id, username),
                ).fetchone()
            elif request_id:
                row = db.execute(
                    "SELECT * FROM friend_operations WHERE account = ? AND request_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (account, request_id),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM friend_operations WHERE account = ? AND username = ? ORDER BY updated_at DESC LIMIT 1",
                    (account, username),
                ).fetchone()
            return _row_to_friend_entry(row) if row is not None else None

    def list_friends_needing_review(
        self, account: str | None = None, *, limit: int = 100
    ) -> list[FriendLedgerEntry]:
        with self._connection() as db:
            if account is None:
                rows = db.execute(
                    "SELECT * FROM friend_operations WHERE needs_review = 1 ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM friend_operations WHERE account = ? AND needs_review = 1 ORDER BY updated_at DESC LIMIT ?",
                    (account, limit),
                ).fetchall()
            return [_row_to_friend_entry(r) for r in rows]


_DEFAULT_LEDGER_LOCK = threading.Lock()
_DEFAULT_LEDGER: Optional[NativeIntentLedger] = None


def get_native_ledger() -> NativeIntentLedger:
    global _DEFAULT_LEDGER
    with _DEFAULT_LEDGER_LOCK:
        if _DEFAULT_LEDGER is None:
            _DEFAULT_LEDGER = NativeIntentLedger()
        return _DEFAULT_LEDGER


__all__ = [
    "MAX_BOUNDED_RETRIES",
    "TRANSIENT_RETRY_DELAYS_S",
    "MessageReserveResult",
    "NativeIntentLedger",
    "get_native_ledger",
]
