"""Per-client read-only MCP credentials, scope persistence, and authentication."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import re
import secrets
import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Collection, Mapping

from .runtime_settings import (
    MCP_LEGACY_STATUS_ACTIVE,
    MCP_LEGACY_STATUS_DISABLED,
    MCP_LEGACY_STATUS_MIGRATED,
    RuntimeSettingsError,
    VALID_MCP_LEGACY_STATUSES,
    read_effective_mcp_token,
    read_mcp_clients_raw,
    write_mcp_clients_raw,
)

CLIENT_STATUS_ACTIVE = "active"
CLIENT_STATUS_REVOKED = "revoked"
VALID_CLIENT_STATUSES = frozenset({CLIENT_STATUS_ACTIVE, CLIENT_STATUS_REVOKED})

LEGACY_CLIENT_ID = "__legacy_shared__"
LEGACY_CLIENT_NAME = "Legacy Shared Token"

_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CLIENT_TOKEN_PREFIX = "xmcp_"
_MAX_NAME_LEN = 100
_MAX_IDENTIFIER_LEN = 256
_UNSET = object()

_STORE_LOCK = threading.RLock()


class McpClientValidationError(ValueError):
    """Raised when an admin request provides invalid MCP client scope parameters."""


class McpClientNotFoundError(KeyError):
    """Raised when an MCP client_id does not exist."""


class McpClientConflictError(RuntimeError):
    """Raised when an MCP client state transition is disallowed (e.g. editing a revoked client)."""


@dataclass(frozen=True)
class McpClientScope:
    """Resolved immutable authorization scope attached to an MCP request context."""

    client_id: str
    client_name: str
    scope_revision: int
    allowed_accounts: tuple[str, ...]
    allowed_conversations: Mapping[str, frozenset[str]]
    all_conversations_accounts: frozenset[str]
    allowed_tools: frozenset[str]
    is_legacy: bool = False
    credential_tag: str = ""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def hash_mcp_client_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _credential_tag_for_hash(token_hash: str) -> str:
    return hashlib.sha256(f"xwechat-mcp-cred:{token_hash}".encode("utf-8")).hexdigest()[:16]


def mask_mcp_client_token(raw_token: str) -> str:
    text = str(raw_token or "").strip()
    if len(text) <= 12:
        return f"{text[:4]}..." if text else ""
    return f"{text[:10]}...{text[-4:]}"


def generate_mcp_client_token() -> str:
    return f"{_CLIENT_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def _get_readonly_tool_pool(allowed_tool_pool: Collection[str] | None = None) -> set[str]:
    if allowed_tool_pool is not None:
        return {str(name).strip() for name in allowed_tool_pool if str(name).strip()}
    from .mcp.tools import MCP_REGISTRY

    return set(MCP_REGISTRY.readonly_tool_names())


def _get_readonly_tools_metadata() -> list[dict[str, Any]]:
    from .mcp.tools import MCP_REGISTRY

    return MCP_REGISTRY.readonly_tools_metadata()


def _list_available_accounts() -> list[str]:
    from .chat_helpers import _list_decrypted_accounts

    try:
        return list(_list_decrypted_accounts())
    except Exception:
        return []


def _validate_client_name(value: Any, *, exc_type: type[Exception]) -> str:
    if not isinstance(value, str):
        raise exc_type("客户端名称必须是字符串。")
    cleaned = value.strip()
    if not cleaned:
        raise exc_type("客户端名称不能为空。")
    if len(cleaned) > _MAX_NAME_LEN:
        raise exc_type(f"客户端名称长度不能超过 {_MAX_NAME_LEN} 个字符。")
    if _has_control_chars(cleaned):
        raise exc_type("客户端名称不能包含控制字符。")
    return cleaned


def _validate_string_list(
    value: Any,
    *,
    field: str,
    exc_type: type[Exception],
    max_item_len: int = _MAX_IDENTIFIER_LEN,
) -> list[str]:
    if not isinstance(value, list):
        raise exc_type(f"字段 '{field}' 必须是字符串数组。")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise exc_type(f"字段 '{field}' 包含非字符串项。")
        cleaned = item.strip()
        if not cleaned:
            raise exc_type(f"字段 '{field}' 不能包含空字符串。")
        if len(cleaned) > max_item_len or _has_control_chars(cleaned):
            raise exc_type(f"字段 '{field}' 包含无效标识: {cleaned!r}。")
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _validate_scope_fields(
    *,
    allowed_accounts: Any,
    allowed_conversations: Any,
    all_conversations_accounts: Any,
    allowed_tools: Any,
    exc_type: type[Exception],
    readonly_tool_pool: set[str],
    default_tools_when_none: bool = False,
) -> tuple[list[str], dict[str, list[str]], list[str], list[str]]:
    accounts = _validate_string_list(allowed_accounts, field="allowed_accounts", exc_type=exc_type)
    account_set = set(accounts)

    if all_conversations_accounts is None:
        all_conv_accounts: list[str] = []
    else:
        all_conv_accounts = _validate_string_list(
            all_conversations_accounts,
            field="all_conversations_accounts",
            exc_type=exc_type,
        )
    for acc in all_conv_accounts:
        if acc not in account_set:
            raise exc_type(f"all_conversations_accounts 中的账号 '{acc}' 未包含在 allowed_accounts 中。")

    if allowed_conversations is None:
        conv_map: dict[str, list[str]] = {}
    else:
        if not isinstance(allowed_conversations, dict):
            raise exc_type("字段 'allowed_conversations' 必须是按账号映射的对象。")
        conv_map = {}
        for raw_acc, raw_convs in allowed_conversations.items():
            if not isinstance(raw_acc, str) or not raw_acc.strip() or _has_control_chars(raw_acc):
                raise exc_type("字段 'allowed_conversations' 包含无效账号键。")
            acc = raw_acc.strip()
            if acc not in account_set:
                raise exc_type(f"allowed_conversations 中的账号 '{acc}' 未包含在 allowed_accounts 中。")
            conv_list = _validate_string_list(
                raw_convs,
                field=f"allowed_conversations.{acc}",
                exc_type=exc_type,
            )
            if conv_list:
                conv_map[acc] = conv_list

    if allowed_tools is None and default_tools_when_none:
        tools = sorted(readonly_tool_pool)
    else:
        tools = _validate_string_list(allowed_tools, field="allowed_tools", exc_type=exc_type)
        disallowed = [tool for tool in tools if tool not in readonly_tool_pool]
        if disallowed:
            raise exc_type(
                "仅允许授予已注册的只读 MCP 工具，禁止发送、写入或未知工具: " + ", ".join(disallowed)
            )

    return accounts, conv_map, all_conv_accounts, tools


def _validate_persisted_client(raw: dict[str, Any], *, readonly_tool_pool: set[str]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise RuntimeSettingsError("Invalid MCP client entry: expected a JSON object.")

    client_id = raw.get("client_id")
    if not isinstance(client_id, str) or not _CLIENT_ID_RE.fullmatch(client_id.strip()):
        raise RuntimeSettingsError(f"Invalid MCP client_id in runtime settings: {client_id!r}.")
    client_id = client_id.strip()

    name = _validate_client_name(raw.get("name"), exc_type=RuntimeSettingsError)

    token_hash = raw.get("token_hash")
    if not isinstance(token_hash, str) or not _SHA256_HEX_RE.fullmatch(token_hash.strip().lower()):
        raise RuntimeSettingsError(f"Invalid MCP client token_hash for client '{client_id}'.")
    token_hash = token_hash.strip().lower()

    token_prefix = raw.get("token_prefix")
    if (
        not isinstance(token_prefix, str)
        or not token_prefix.strip()
        or len(token_prefix.strip()) > 32
        or _has_control_chars(token_prefix)
    ):
        raise RuntimeSettingsError(f"Invalid MCP client token_prefix for client '{client_id}'.")
    token_prefix = token_prefix.strip()

    scope_revision = raw.get("scope_revision")
    if isinstance(scope_revision, bool) or not isinstance(scope_revision, int) or scope_revision < 1:
        raise RuntimeSettingsError(f"Invalid MCP client scope_revision for client '{client_id}': {scope_revision!r}.")

    status = raw.get("status")
    if not isinstance(status, str) or status.strip() not in VALID_CLIENT_STATUSES:
        raise RuntimeSettingsError(f"Invalid MCP client status for client '{client_id}': {status!r}.")
    status = status.strip()

    accounts, conv_map, all_conv_accounts, tools = _validate_scope_fields(
        allowed_accounts=raw.get("allowed_accounts"),
        allowed_conversations=raw.get("allowed_conversations", {}),
        all_conversations_accounts=raw.get("all_conversations_accounts", []),
        allowed_tools=raw.get("allowed_tools"),
        exc_type=RuntimeSettingsError,
        readonly_tool_pool=readonly_tool_pool,
        default_tools_when_none=False,
    )

    created_at = raw.get("created_at")
    if not isinstance(created_at, str) or not created_at.strip() or _has_control_chars(created_at):
        raise RuntimeSettingsError(f"Invalid created_at for MCP client '{client_id}'.")
    updated_at = raw.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at.strip() or _has_control_chars(updated_at):
        raise RuntimeSettingsError(f"Invalid updated_at for MCP client '{client_id}'.")

    revoked_at = raw.get("revoked_at")
    if revoked_at is not None and (not isinstance(revoked_at, str) or not revoked_at.strip() or _has_control_chars(revoked_at)):
        raise RuntimeSettingsError(f"Invalid revoked_at for MCP client '{client_id}'.")

    migrated_from_legacy = raw.get("migrated_from_legacy", False)
    if not isinstance(migrated_from_legacy, bool):
        raise RuntimeSettingsError(f"Invalid migrated_from_legacy for MCP client '{client_id}'.")

    return {
        "client_id": client_id,
        "name": name,
        "token_hash": token_hash,
        "token_prefix": token_prefix,
        "scope_revision": scope_revision,
        "status": status,
        "allowed_accounts": accounts,
        "allowed_conversations": conv_map,
        "all_conversations_accounts": all_conv_accounts,
        "allowed_tools": tools,
        "created_at": created_at.strip(),
        "updated_at": updated_at.strip(),
        "revoked_at": revoked_at.strip() if isinstance(revoked_at, str) else None,
        "migrated_from_legacy": migrated_from_legacy,
    }


def _load_validated_state(*, allowed_tool_pool: Collection[str] | None = None) -> tuple[list[dict[str, Any]], str]:
    raw_clients, raw_legacy_status = read_mcp_clients_raw()
    readonly_tool_pool = _get_readonly_tool_pool(allowed_tool_pool)

    legacy_status = MCP_LEGACY_STATUS_ACTIVE if raw_legacy_status is None else raw_legacy_status
    if legacy_status not in VALID_MCP_LEGACY_STATUSES:
        raise RuntimeSettingsError(f"Invalid MCP legacy shared token status: {legacy_status!r}.")

    clients: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_hashes: set[str] = set()
    for entry in raw_clients or []:
        validated = _validate_persisted_client(entry, readonly_tool_pool=readonly_tool_pool)
        if validated["client_id"] in seen_ids:
            raise RuntimeSettingsError(f"Duplicate MCP client_id in runtime settings: {validated['client_id']!r}.")
        if validated["token_hash"] in seen_hashes:
            raise RuntimeSettingsError("Duplicate MCP client token_hash in runtime settings.")
        seen_ids.add(validated["client_id"])
        seen_hashes.add(validated["token_hash"])
        clients.append(validated)

    return clients, legacy_status


def _build_effective_scope(record: dict[str, Any]) -> dict[str, Any]:
    allowed_accounts: list[str] = list(record["allowed_accounts"])
    allowed_conversations: dict[str, list[str]] = dict(record["allowed_conversations"])
    all_conv_set = set(record["all_conversations_accounts"])
    allowed_tools: list[str] = list(record["allowed_tools"])

    account_scopes: list[dict[str, Any]] = []
    explicit_conversation_count = 0
    for acc in allowed_accounts:
        if acc in all_conv_set:
            account_scopes.append({"account": acc, "mode": "all", "conversations": []})
        else:
            convs = list(allowed_conversations.get(acc, []))
            explicit_conversation_count += len(convs)
            account_scopes.append({"account": acc, "mode": "selected", "conversations": convs})

    packages = sorted(
        {
            ".".join(tool.split(".")[:2]) if tool.startswith("wechat.") and tool.count(".") >= 2 else "core"
            for tool in allowed_tools
        }
    )

    if not allowed_accounts:
        conv_desc = "未授权任何账号"
    elif len(all_conv_set) == len(allowed_accounts):
        conv_desc = f"{len(allowed_accounts)} 个账号（全部会话）"
    elif all_conv_set:
        conv_desc = (
            f"{len(allowed_accounts)} 个账号（{len(all_conv_set)} 个全部会话，"
            f"{explicit_conversation_count} 个指定会话）"
        )
    else:
        conv_desc = f"{len(allowed_accounts)} 个账号 · {explicit_conversation_count} 个指定会话"

    summary = f"{conv_desc} · {len(allowed_tools)} 个只读工具"

    return {
        "read_only": True,
        "account_count": len(allowed_accounts),
        "all_conversations_account_count": len(all_conv_set),
        "conversation_count": explicit_conversation_count,
        "tool_count": len(allowed_tools),
        "packages": packages,
        "account_scopes": account_scopes,
        "summary": summary,
    }


def _to_public_client(record: dict[str, Any]) -> dict[str, Any]:
    effective_scope = _build_effective_scope(record)
    return {
        "client_id": record["client_id"],
        "name": record["name"],
        "token_prefix": record["token_prefix"],
        "scope_revision": record["scope_revision"],
        "status": record["status"],
        "allowed_accounts": list(record["allowed_accounts"]),
        "allowed_conversations": {k: list(v) for k, v in record["allowed_conversations"].items()},
        "all_conversations_accounts": list(record["all_conversations_accounts"]),
        "allowed_tools": list(record["allowed_tools"]),
        "effective_scope": effective_scope,
        "created_at": record["created_at"],
        "updated_at": record["updated_at"],
        "revoked_at": record["revoked_at"],
        "migrated_from_legacy": bool(record["migrated_from_legacy"]),
    }


def _record_to_scope(record: dict[str, Any]) -> McpClientScope:
    conv_mapping = MappingProxyType(
        {acc: frozenset(convs) for acc, convs in record["allowed_conversations"].items()}
    )
    return McpClientScope(
        client_id=record["client_id"],
        client_name=record["name"],
        scope_revision=int(record["scope_revision"]),
        allowed_accounts=tuple(record["allowed_accounts"]),
        allowed_conversations=conv_mapping,
        all_conversations_accounts=frozenset(record["all_conversations_accounts"]),
        allowed_tools=frozenset(record["allowed_tools"]),
        is_legacy=False,
        credential_tag=_credential_tag_for_hash(record["token_hash"]),
    )


def _legacy_token_active(clients: list[dict[str, Any]], legacy_status: str) -> bool:
    return legacy_status == MCP_LEGACY_STATUS_ACTIVE and len(clients) == 0


def is_legacy_shared_token_active() -> bool:
    with _STORE_LOCK:
        clients, legacy_status = _load_validated_state()
        return _legacy_token_active(clients, legacy_status)


def list_mcp_clients_state() -> dict[str, Any]:
    with _STORE_LOCK:
        clients, legacy_status = _load_validated_state()
        legacy_token, legacy_source = read_effective_mcp_token()
        legacy_active = _legacy_token_active(clients, legacy_status)
        available_tools = _get_readonly_tools_metadata()
        available_accounts = _list_available_accounts()
        return {
            "status": "success",
            "clients": [_to_public_client(item) for item in clients],
            "legacy_shared_token_status": legacy_status,
            "legacy_token_active": legacy_active,
            "legacy_token_present": bool(legacy_token),
            "legacy_token_source": legacy_source,
            "available_tools": available_tools,
            "available_accounts": available_accounts,
        }


def create_mcp_client(
    *,
    name: Any,
    allowed_accounts: Any,
    allowed_conversations: Any = None,
    all_conversations_accounts: Any = None,
    allowed_tools: Any = None,
    allowed_tool_pool: Collection[str] | None = None,
    migrated_from_legacy: bool = False,
) -> dict[str, Any]:
    with _STORE_LOCK:
        readonly_tool_pool = _get_readonly_tool_pool(allowed_tool_pool)
        clients, legacy_status = _load_validated_state(allowed_tool_pool=readonly_tool_pool)

        clean_name = _validate_client_name(name, exc_type=McpClientValidationError)
        accounts, conv_map, all_conv_accounts, tools = _validate_scope_fields(
            allowed_accounts=allowed_accounts,
            allowed_conversations=allowed_conversations,
            all_conversations_accounts=all_conversations_accounts,
            allowed_tools=allowed_tools,
            exc_type=McpClientValidationError,
            readonly_tool_pool=readonly_tool_pool,
            default_tools_when_none=True,
        )

        existing_ids = {item["client_id"] for item in clients}
        client_id = f"mcpc_{secrets.token_hex(8)}"
        while client_id in existing_ids:
            client_id = f"mcpc_{secrets.token_hex(8)}"

        raw_token = generate_mcp_client_token()
        now = _now_iso()
        record = {
            "client_id": client_id,
            "name": clean_name,
            "token_hash": hash_mcp_client_token(raw_token),
            "token_prefix": mask_mcp_client_token(raw_token),
            "scope_revision": 1,
            "status": CLIENT_STATUS_ACTIVE,
            "allowed_accounts": accounts,
            "allowed_conversations": conv_map,
            "all_conversations_accounts": all_conv_accounts,
            "allowed_tools": tools,
            "created_at": now,
            "updated_at": now,
            "revoked_at": None,
            "migrated_from_legacy": bool(migrated_from_legacy),
        }

        next_clients = [*clients, record]
        next_legacy_status = MCP_LEGACY_STATUS_MIGRATED if migrated_from_legacy else legacy_status
        write_mcp_clients_raw(
            next_clients,
            next_legacy_status,
            clear_legacy_token=bool(migrated_from_legacy),
        )
        return {
            "status": "success",
            "client": _to_public_client(record),
            "token": raw_token,
            "legacy_shared_token_status": next_legacy_status,
            "legacy_token_active": _legacy_token_active(next_clients, next_legacy_status),
        }


def update_mcp_client(
    client_id: str,
    *,
    name: Any = _UNSET,
    allowed_accounts: Any = _UNSET,
    allowed_conversations: Any = _UNSET,
    all_conversations_accounts: Any = _UNSET,
    allowed_tools: Any = _UNSET,
    allowed_tool_pool: Collection[str] | None = None,
) -> dict[str, Any]:
    with _STORE_LOCK:
        readonly_tool_pool = _get_readonly_tool_pool(allowed_tool_pool)
        clients, legacy_status = _load_validated_state(allowed_tool_pool=readonly_tool_pool)

        target_id = str(client_id or "").strip()
        index = next((idx for idx, item in enumerate(clients) if item["client_id"] == target_id), None)
        if index is None:
            raise McpClientNotFoundError(f"MCP 客户端 '{target_id}' 不存在。")

        current = clients[index]
        if current["status"] != CLIENT_STATUS_ACTIVE:
            raise McpClientConflictError("已撤销的 MCP 客户端不可编辑，请创建新的客户端凭据。")

        next_name = current["name"] if name is _UNSET else _validate_client_name(name, exc_type=McpClientValidationError)
        next_accounts_in = current["allowed_accounts"] if allowed_accounts is _UNSET else allowed_accounts
        next_convs_in = current["allowed_conversations"] if allowed_conversations is _UNSET else allowed_conversations
        next_all_convs_in = (
            current["all_conversations_accounts"]
            if all_conversations_accounts is _UNSET
            else all_conversations_accounts
        )
        next_tools_in = current["allowed_tools"] if allowed_tools is _UNSET else allowed_tools

        accounts, conv_map, all_conv_accounts, tools = _validate_scope_fields(
            allowed_accounts=next_accounts_in,
            allowed_conversations=next_convs_in,
            all_conversations_accounts=next_all_convs_in,
            allowed_tools=next_tools_in,
            exc_type=McpClientValidationError,
            readonly_tool_pool=readonly_tool_pool,
            default_tools_when_none=False,
        )

        updated = {
            **current,
            "name": next_name,
            "allowed_accounts": accounts,
            "allowed_conversations": conv_map,
            "all_conversations_accounts": all_conv_accounts,
            "allowed_tools": tools,
            "scope_revision": int(current["scope_revision"]) + 1,
            "updated_at": _now_iso(),
        }
        next_clients = [*clients]
        next_clients[index] = updated
        write_mcp_clients_raw(next_clients, legacy_status)
        return {
            "status": "success",
            "client": _to_public_client(updated),
            "legacy_shared_token_status": legacy_status,
            "legacy_token_active": _legacy_token_active(next_clients, legacy_status),
        }


def get_active_mcp_client(client_id: str) -> dict[str, Any]:
    """Return one active MCP client's public metadata, raising explicit errors otherwise."""

    with _STORE_LOCK:
        clients, _ = _load_validated_state()
        target_id = str(client_id or "").strip()
        record = next((item for item in clients if item["client_id"] == target_id), None)
        if record is None:
            raise McpClientNotFoundError(f"MCP 客户端 '{target_id}' 不存在。")
        if record["status"] != CLIENT_STATUS_ACTIVE:
            raise McpClientConflictError("已撤销的 MCP 客户端不可生成配置片段。")
        return _to_public_client(record)


def rotate_mcp_client_token(client_id: str) -> dict[str, Any]:
    """Rotate one active MCP client's token while preserving its read-only scope.

    Increments scope_revision and replaces token_hash so the old token and all
    pagination cursors previously issued to this client fail immediately,
    without affecting any other authorized MCP client or their cursors.
    """

    with _STORE_LOCK:
        clients, legacy_status = _load_validated_state()
        target_id = str(client_id or "").strip()
        index = next((idx for idx, item in enumerate(clients) if item["client_id"] == target_id), None)
        if index is None:
            raise McpClientNotFoundError(f"MCP 客户端 '{target_id}' 不存在。")

        current = clients[index]
        if current["status"] != CLIENT_STATUS_ACTIVE:
            raise McpClientConflictError("已撤销的 MCP 客户端不可轮换凭据，请创建新的客户端凭据。")

        used_hashes = {item["token_hash"] for item in clients}
        raw_token = generate_mcp_client_token()
        new_hash = hash_mcp_client_token(raw_token)
        while new_hash in used_hashes:
            raw_token = generate_mcp_client_token()
            new_hash = hash_mcp_client_token(raw_token)

        previous_revision = int(current["scope_revision"])
        rotated = {
            **current,
            "token_hash": new_hash,
            "token_prefix": mask_mcp_client_token(raw_token),
            "scope_revision": previous_revision + 1,
            "updated_at": _now_iso(),
        }
        next_clients = [*clients]
        next_clients[index] = rotated
        write_mcp_clients_raw(next_clients, legacy_status)
        return {
            "status": "success",
            "client": _to_public_client(rotated),
            "token": raw_token,
            "previous_scope_revision": previous_revision,
            "legacy_shared_token_status": legacy_status,
            "legacy_token_active": _legacy_token_active(next_clients, legacy_status),
        }


def revoke_mcp_client(client_id: str) -> dict[str, Any]:
    with _STORE_LOCK:
        clients, legacy_status = _load_validated_state()
        target_id = str(client_id or "").strip()
        index = next((idx for idx, item in enumerate(clients) if item["client_id"] == target_id), None)
        if index is None:
            raise McpClientNotFoundError(f"MCP 客户端 '{target_id}' 不存在。")

        current = clients[index]
        now = _now_iso()
        if current["status"] == CLIENT_STATUS_REVOKED:
            return {
                "status": "success",
                "already_revoked": True,
                "client": _to_public_client(current),
                "legacy_shared_token_status": legacy_status,
                "legacy_token_active": _legacy_token_active(clients, legacy_status),
            }

        revoked = {
            **current,
            "status": CLIENT_STATUS_REVOKED,
            "scope_revision": int(current["scope_revision"]) + 1,
            "updated_at": now,
            "revoked_at": now,
        }
        next_clients = [*clients]
        next_clients[index] = revoked
        write_mcp_clients_raw(next_clients, legacy_status)
        return {
            "status": "success",
            "already_revoked": False,
            "client": _to_public_client(revoked),
            "legacy_shared_token_status": legacy_status,
            "legacy_token_active": _legacy_token_active(next_clients, legacy_status),
        }


def disable_legacy_mcp_token() -> dict[str, Any]:
    with _STORE_LOCK:
        clients, _ = _load_validated_state()
        write_mcp_clients_raw(clients, MCP_LEGACY_STATUS_DISABLED, clear_legacy_token=True)
        return {
            "status": "success",
            "legacy_shared_token_status": MCP_LEGACY_STATUS_DISABLED,
            "legacy_token_active": False,
        }


def migrate_legacy_mcp_token(
    *,
    name: Any = None,
    allowed_accounts: Any = None,
    allowed_conversations: Any = None,
    all_conversations_accounts: Any = None,
    allowed_tools: Any = None,
    disable_only: bool = False,
    allowed_tool_pool: Collection[str] | None = None,
) -> dict[str, Any]:
    if disable_only:
        res = disable_legacy_mcp_token()
        return {**res, "client": None, "token": None}

    return create_mcp_client(
        name=name,
        allowed_accounts=allowed_accounts if allowed_accounts is not None else [],
        allowed_conversations=allowed_conversations,
        all_conversations_accounts=all_conversations_accounts,
        allowed_tools=allowed_tools,
        allowed_tool_pool=allowed_tool_pool,
        migrated_from_legacy=True,
    )


def authenticate_mcp_token(provided_token: str | None) -> McpClientScope | None:
    """Authenticate an MCP Bearer token and resolve its effective read-only scope.

    Always loads and validates runtime settings first so corrupt configuration
    propagates RuntimeSettingsError rather than falling back to open defaults.
    """

    with _STORE_LOCK:
        clients, legacy_status = _load_validated_state()
        legacy_active = _legacy_token_active(clients, legacy_status)

        # When legacy mode is still active (0 named clients & active_legacy),
        # validate any configured legacy token up front so invalid mcp_token
        # settings fail explicitly even on unauthenticated probes.
        legacy_expected: str | None = None
        if legacy_active:
            legacy_expected, _ = read_effective_mcp_token()

    token = str(provided_token or "").strip()
    if not token:
        return None

    if clients:
        provided_hash = hash_mcp_client_token(token)
        matched: dict[str, Any] | None = None
        for entry in clients:
            if hmac.compare_digest(entry["token_hash"], provided_hash):
                matched = entry
        if matched is None:
            return None
        if matched["status"] != CLIENT_STATUS_ACTIVE:
            return None
        return _record_to_scope(matched)

    if not legacy_active:
        return None

    if not legacy_expected or not hmac.compare_digest(token, legacy_expected):
        return None

    return McpClientScope(
        client_id=LEGACY_CLIENT_ID,
        client_name=LEGACY_CLIENT_NAME,
        scope_revision=0,
        allowed_accounts=(),
        allowed_conversations=MappingProxyType({}),
        all_conversations_accounts=frozenset(),
        allowed_tools=frozenset(_get_readonly_tool_pool()),
        is_legacy=True,
    )
