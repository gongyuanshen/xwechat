"""Per-account local reusable conversation sets stored in AIStore.

Local chat sets are user-curated lists of conversation IDs (private chats and
@chatroom groups) saved strictly per account for reuse across Chat Agent,
batch summary/rules, and chat export. They never create or modify WeChat groups,
and callers freeze explicit conversation IDs onto created tasks/threads/exports
so later edits or deletions never retroactively alter existing jobs or scopes.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

from ..chat_accounts import _safe_account_name
from .storage import AIStore

KIND = "chat_set"
MAX_NAME_LENGTH = 48
MAX_USERNAMES = 2000
MAX_USERNAME_LENGTH = 256
_RECORD_KEYS = frozenset({"id", "account", "name", "usernames", "revision", "updated"})


class ChatSetError(ValueError):
    """Base error for local saved chat sets."""


class ChatSetValidationError(ChatSetError):
    """Invalid request payload or identifier."""


class ChatSetNotFoundError(ChatSetError):
    """Requested saved chat set does not exist for this account."""


class ChatSetConflictError(ChatSetError):
    """Optimistic concurrency conflict or account lifecycle block."""


class ChatSetCorruptError(ChatSetError):
    """Persisted chat set record is corrupt or unreadable."""


def _has_control_char(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_account(account: Any, *, exc_type: type[ChatSetError] = ChatSetValidationError) -> str:
    if not isinstance(account, str) or not account or account != account.strip():
        raise exc_type("账号标识无效")
    if _has_control_char(account) or _safe_account_name(account) != account:
        raise exc_type("账号标识无效")
    return account


def _validate_set_id(set_id: Any, *, exc_type: type[ChatSetError] = ChatSetValidationError) -> str:
    if (
        not isinstance(set_id, str)
        or not set_id
        or len(set_id) > 128
        or set_id != set_id.strip()
        or _has_control_char(set_id)
        or any(ch.isspace() or ch in ("/", "\\", "\x00") for ch in set_id)
        or set_id in {".", ".."}
    ):
        raise exc_type("会话组合标识无效")
    return set_id


def _normalize_name(name: Any, *, allow_trim: bool, exc_type: type[ChatSetError] = ChatSetValidationError) -> str:
    if not isinstance(name, str):
        raise exc_type("组合名称必须为文本")
    cleaned = name.strip() if allow_trim else name
    if not allow_trim and cleaned != name.strip():
        raise exc_type("组合名称格式无效")
    if not cleaned:
        raise exc_type("组合名称不能为空")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise exc_type(f"组合名称不能超过 {MAX_NAME_LENGTH} 个字符")
    if _has_control_char(cleaned):
        raise exc_type("组合名称不能包含控制字符")
    return cleaned


def _validate_username(username: Any, *, exc_type: type[ChatSetError] = ChatSetValidationError) -> str:
    if not isinstance(username, str) or not username:
        raise exc_type("会话 ID 必须为非空文本")
    if len(username) > MAX_USERNAME_LENGTH:
        raise exc_type("会话 ID 长度超出限制")
    if _has_control_char(username) or any(ch.isspace() for ch in username):
        raise exc_type("会话 ID 不能包含空白或控制字符")
    if any(ch in ("/", "\\", "\x00") for ch in username) or username in {".", ".."}:
        raise exc_type("会话 ID 包含非法字符")
    if "@" in username:
        local, sep, domain = username.partition("@")
        if not local or not domain or "@" in domain:
            raise exc_type("会话 ID 格式无效")
    return username


def _normalize_usernames(
    usernames: Any,
    *,
    allow_duplicates: bool,
    exc_type: type[ChatSetError] = ChatSetValidationError,
) -> list[str]:
    if not isinstance(usernames, list):
        raise exc_type("会话成员列表格式无效")
    if not usernames:
        raise exc_type("请至少选择 1 个有效会话")
    if len(usernames) > MAX_USERNAMES:
        raise exc_type(f"单个会话组合最多包含 {MAX_USERNAMES} 个会话")
    validated = [_validate_username(item, exc_type=exc_type) for item in usernames]
    deduped = list(dict.fromkeys(validated))
    if not allow_duplicates and len(deduped) != len(validated):
        raise exc_type("已保存会话组合包含重复会话 ID")
    return deduped


def _validate_revision(revision: Any, *, exc_type: type[ChatSetError] = ChatSetValidationError) -> int:
    if type(revision) is not int or revision < 1:
        raise exc_type("会话组合版本号无效")
    return revision


def _validate_updated(updated: Any, *, exc_type: type[ChatSetError] = ChatSetCorruptError) -> float:
    if type(updated) is int:
        if updated < 0:
            raise exc_type("会话组合更新时间无效")
        return float(updated)
    if type(updated) is float and math.isfinite(updated) and updated >= 0:
        return updated
    raise exc_type("会话组合更新时间无效")


def _parse_json_object(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise ChatSetCorruptError("本地会话组合存储记录损坏")

    def _reject_constant(token: str) -> None:
        raise ChatSetCorruptError(f"本地会话组合包含无效数值：{token}")

    try:
        parsed = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, TypeError) as exc:
        raise ChatSetCorruptError("本地会话组合存储数据已损坏，无法解析") from exc
    if not isinstance(parsed, dict):
        raise ChatSetCorruptError("本地会话组合存储结构无效")
    return parsed


def _decode_row(row: Any, expected_account: str) -> dict[str, Any]:
    try:
        parsed = _parse_json_object(row["body"])
        if set(parsed.keys()) != _RECORD_KEYS:
            raise ChatSetCorruptError("存储字段不完整或包含异常字段")
        set_id = _validate_set_id(parsed["id"], exc_type=ChatSetCorruptError)
        if set_id != row["id"]:
            raise ChatSetCorruptError("记录标识不一致")
        account = _validate_account(parsed["account"], exc_type=ChatSetCorruptError)
        if account != row["account"] or account != expected_account:
            raise ChatSetCorruptError("账号归属不一致")
        name = _normalize_name(parsed["name"], allow_trim=False, exc_type=ChatSetCorruptError)
        usernames = _normalize_usernames(parsed["usernames"], allow_duplicates=False, exc_type=ChatSetCorruptError)
        revision = _validate_revision(parsed["revision"], exc_type=ChatSetCorruptError)
        updated = _validate_updated(parsed["updated"], exc_type=ChatSetCorruptError)
    except ChatSetCorruptError as exc:
        detail = str(exc)
        if not detail.startswith("本地会话组合存储数据已损坏"):
            raise ChatSetCorruptError(f"本地会话组合存储数据已损坏：{detail}") from None
        raise
    return {
        "id": set_id,
        "account": account,
        "name": name,
        "usernames": usernames,
        "revision": revision,
        "updated": updated,
    }


class ChatSetCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    account: str
    name: str
    usernames: list[str]

    @model_validator(mode="after")
    def _validate_fields(self):
        self.account = _validate_account(self.account)
        self.name = _normalize_name(self.name, allow_trim=True)
        self.usernames = _normalize_usernames(self.usernames, allow_duplicates=True)
        return self


class ChatSetUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    account: str
    name: str | None = None
    usernames: list[str] | None = None
    revision: int | None = None

    @model_validator(mode="after")
    def _validate_fields(self):
        self.account = _validate_account(self.account)
        if self.name is None and self.usernames is None:
            raise ChatSetValidationError("请提供需要更新的组合名称或会话列表")
        if self.name is not None:
            self.name = _normalize_name(self.name, allow_trim=True)
        if self.usernames is not None:
            self.usernames = _normalize_usernames(self.usernames, allow_duplicates=True)
        if self.revision is not None:
            self.revision = _validate_revision(self.revision)
        return self


def list_chat_sets(store: AIStore, account: str) -> list[dict[str, Any]]:
    """Return all saved chat sets owned by `account`. Raises on any corrupt record."""
    owner = _validate_account(account)
    with store.connection() as db:
        rows = db.execute(
            "SELECT id, account, body, updated FROM records WHERE kind=? AND account=? ORDER BY updated DESC, id ASC",
            (KIND, owner),
        ).fetchall()
    return [_decode_row(row, owner) for row in rows]


def get_chat_set(store: AIStore, account: str, set_id: str) -> dict[str, Any]:
    """Return one saved chat set owned by `account`."""
    owner = _validate_account(account)
    key = _validate_set_id(set_id)
    with store.connection() as db:
        row = db.execute(
            "SELECT id, account, body, updated FROM records WHERE kind=? AND account=? AND id=?",
            (KIND, owner, key),
        ).fetchone()
    if row is None:
        raise ChatSetNotFoundError("会话组合不存在")
    return _decode_row(row, owner)


def create_chat_set(
    store: AIStore,
    account: str,
    *,
    name: str,
    usernames: list[str],
) -> dict[str, Any]:
    """Create a per-account local chat set with deduplicated conversation IDs."""
    owner = _validate_account(account)
    cleaned_name = _normalize_name(name, allow_trim=True)
    cleaned_usernames = _normalize_usernames(usernames, allow_duplicates=True)
    set_id = uuid.uuid4().hex
    now = time.time()
    record = {
        "id": set_id,
        "account": owner,
        "name": cleaned_name,
        "usernames": cleaned_usernames,
        "revision": 1,
        "updated": now,
    }
    encoded = json.dumps(record, ensure_ascii=False, allow_nan=False)
    with store.transaction() as db:
        if owner in store.revoked_accounts:
            raise ChatSetConflictError("账号数据正在清理，无法保存会话组合")
        db.execute(
            "INSERT INTO records(kind, id, account, body, updated) VALUES(?,?,?,?,?)",
            (KIND, set_id, owner, encoded, now),
        )
    return {**record, "usernames": list(cleaned_usernames)}


def update_chat_set(
    store: AIStore,
    account: str,
    set_id: str,
    *,
    name: str | None = None,
    usernames: list[str] | None = None,
    revision: int | None = None,
) -> dict[str, Any]:
    """Rename and/or update members of an existing per-account local chat set."""
    owner = _validate_account(account)
    key = _validate_set_id(set_id)
    if name is None and usernames is None:
        raise ChatSetValidationError("请提供需要更新的组合名称或会话列表")
    cleaned_name = _normalize_name(name, allow_trim=True) if name is not None else None
    cleaned_usernames = _normalize_usernames(usernames, allow_duplicates=True) if usernames is not None else None
    expected_revision = _validate_revision(revision) if revision is not None else None

    with store.transaction() as db:
        if owner in store.revoked_accounts:
            raise ChatSetConflictError("账号数据正在清理，无法更新会话组合")
        row = db.execute(
            "SELECT id, account, body, updated FROM records WHERE kind=? AND account=? AND id=?",
            (KIND, owner, key),
        ).fetchone()
        if row is None:
            raise ChatSetNotFoundError("会话组合不存在")
        existing = _decode_row(row, owner)
        if expected_revision is not None and existing["revision"] != expected_revision:
            raise ChatSetConflictError("会话组合已被更新，请刷新后重试")
        now = max(time.time(), existing["updated"] + 1e-6)
        updated_record = {
            "id": key,
            "account": owner,
            "name": cleaned_name if cleaned_name is not None else existing["name"],
            "usernames": cleaned_usernames if cleaned_usernames is not None else list(existing["usernames"]),
            "revision": existing["revision"] + 1,
            "updated": now,
        }
        encoded = json.dumps(updated_record, ensure_ascii=False, allow_nan=False)
        db.execute(
            "UPDATE records SET body=?, updated=? WHERE kind=? AND account=? AND id=?",
            (encoded, now, KIND, owner, key),
        )
    return {**updated_record, "usernames": list(updated_record["usernames"])}


def delete_chat_set(store: AIStore, account: str, set_id: str) -> dict[str, Any]:
    """Delete a local chat set owned by `account`. Never alters existing jobs or threads."""
    owner = _validate_account(account)
    key = _validate_set_id(set_id)
    with store.transaction() as db:
        row = db.execute(
            "SELECT id, account, body, updated FROM records WHERE kind=? AND account=? AND id=?",
            (KIND, owner, key),
        ).fetchone()
        if row is None:
            raise ChatSetNotFoundError("会话组合不存在")
        # Reject corrupt stored records explicitly rather than silently discarding them.
        _decode_row(row, owner)
        db.execute(
            "DELETE FROM records WHERE kind=? AND account=? AND id=?",
            (KIND, owner, key),
        )
    return {"status": "success", "deleted": True, "id": key}
