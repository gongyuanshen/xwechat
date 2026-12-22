from __future__ import annotations

import base64
import contextlib
import contextvars
import hashlib
import hmac
import inspect
import json
import secrets
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterator, Mapping, Sequence

from fastapi.encoders import jsonable_encoder

from ..mcp_clients import McpClientScope
from .errors import (
    JSONRPC_INVALID_PARAMS,
    JSONRPC_INVALID_REQUEST,
    JSONRPC_METHOD_NOT_FOUND,
    McpError,
)


ToolHandler = Callable[[dict[str, Any], "McpToolContext"], Any | Awaitable[Any]]
_MAX_SAFE_JSON_INTEGER = (1 << 53) - 1
_CURSOR_VERSION = 1
_CURSOR_HMAC_KEY = secrets.token_bytes(32)
_ACTIVE_MCP_CONTEXT: contextvars.ContextVar["McpToolContext | None"] = contextvars.ContextVar(
    "xwechat_active_mcp_context",
    default=None,
)


def _stringify_unsafe_integers(value: Any) -> Any:
    if isinstance(value, int) and abs(value) > _MAX_SAFE_JSON_INTEGER:
        return str(value)
    if isinstance(value, dict):
        return {key: _stringify_unsafe_integers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_stringify_unsafe_integers(item) for item in value]
    return value


def _scope_digest(query_scope: Any) -> str:
    canonical = json.dumps(query_scope, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    pad = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + pad).encode("ascii"))


@contextlib.contextmanager
def bind_mcp_context(context: "McpToolContext") -> Iterator["McpToolContext"]:
    token = _ACTIVE_MCP_CONTEXT.set(context)
    try:
        yield context
    finally:
        _ACTIVE_MCP_CONTEXT.reset(token)


@dataclass(frozen=True)
class McpToolContext:
    request: Any
    client_scope: McpClientScope | None = None

    @property
    def base_url(self) -> str:
        return str(self.request.base_url).rstrip("/")

    def _require_scope(self) -> McpClientScope:
        if self.client_scope is None:
            raise McpError(
                JSONRPC_INVALID_REQUEST,
                "Missing MCP client authorization scope.",
                {"code": "mcp_scope_missing"},
            )
        return self.client_scope

    @property
    def client_id(self) -> str:
        return self._require_scope().client_id

    @property
    def client_name(self) -> str:
        return self._require_scope().client_name

    @property
    def scope_revision(self) -> int:
        return int(self._require_scope().scope_revision)

    @property
    def credential_tag(self) -> str:
        return str(getattr(self._require_scope(), "credential_tag", "") or "")

    @property
    def allowed_accounts(self) -> tuple[str, ...]:
        return self._require_scope().allowed_accounts

    @property
    def allowed_conversations(self) -> Mapping[str, frozenset[str]]:
        return self._require_scope().allowed_conversations

    @property
    def all_conversations_accounts(self) -> frozenset[str]:
        return self._require_scope().all_conversations_accounts

    @property
    def allowed_tools(self) -> frozenset[str]:
        return self._require_scope().allowed_tools

    @property
    def is_legacy(self) -> bool:
        return bool(self._require_scope().is_legacy)

    def require_tool_allowed(self, tool_name: str) -> None:
        scope = self._require_scope()
        name = str(tool_name or "").strip()
        if name not in scope.allowed_tools:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"Tool '{name}' is not authorized for MCP client '{scope.client_name}'.",
                {
                    "code": "mcp_tool_forbidden",
                    "tool": name,
                    "clientId": scope.client_id,
                    "scopeRevision": scope.scope_revision,
                },
            )

    def filter_allowed_accounts(self, accounts: Sequence[str]) -> list[str]:
        scope = self._require_scope()
        if scope.is_legacy:
            return list(accounts)
        allowed = set(scope.allowed_accounts)
        return [acc for acc in accounts if acc in allowed]

    def resolve_allowed_account(self, account: str | None) -> str:
        from ..chat_helpers import _list_decrypted_accounts, _resolve_account_dir

        scope = self._require_scope()
        requested = str(account or "").strip()
        if scope.is_legacy:
            return _resolve_account_dir(requested or None).name

        allowed_set = set(scope.allowed_accounts)
        if requested:
            if requested not in allowed_set:
                raise McpError(
                    JSONRPC_INVALID_PARAMS,
                    f"Account '{requested}' is outside this MCP client's authorized scope.",
                    {
                        "code": "mcp_account_forbidden",
                        "account": requested,
                        "clientId": scope.client_id,
                    },
                )
            resolved = _resolve_account_dir(requested).name
            if resolved not in allowed_set:
                raise McpError(
                    JSONRPC_INVALID_PARAMS,
                    f"Account '{resolved}' is outside this MCP client's authorized scope.",
                    {
                        "code": "mcp_account_forbidden",
                        "account": resolved,
                        "clientId": scope.client_id,
                    },
                )
            return resolved

        if not scope.allowed_accounts:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "No accounts are authorized for this MCP client.",
                {"code": "mcp_account_forbidden", "clientId": scope.client_id},
            )

        available = set(_list_decrypted_accounts())
        candidate = next((acc for acc in scope.allowed_accounts if acc in available), scope.allowed_accounts[0])
        resolved = _resolve_account_dir(candidate).name
        if resolved not in allowed_set:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"Account '{resolved}' is outside this MCP client's authorized scope.",
                {
                    "code": "mcp_account_forbidden",
                    "account": resolved,
                    "clientId": scope.client_id,
                },
            )
        return resolved

    def is_all_conversations_allowed(self, account: str) -> bool:
        scope = self._require_scope()
        if scope.is_legacy:
            return True
        acc = str(account or "").strip()
        return acc in set(scope.allowed_accounts) and acc in scope.all_conversations_accounts

    def allowed_conversations_for(self, account: str) -> frozenset[str] | None:
        """Return frozenset of allowed conversation usernames, or None for full-account scope."""

        scope = self._require_scope()
        if scope.is_legacy:
            return None
        acc = str(account or "").strip()
        if not acc or acc not in set(scope.allowed_accounts):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"Account '{acc}' is outside this MCP client's authorized scope.",
                {
                    "code": "mcp_account_forbidden",
                    "account": acc,
                    "clientId": scope.client_id,
                },
            )
        if acc in scope.all_conversations_accounts:
            return None
        return scope.allowed_conversations.get(acc, frozenset())

    def require_conversation_allowed(self, account: str, username: str | None) -> str:
        allowed = self.allowed_conversations_for(account)
        conv = str(username or "").strip()
        if not conv:
            raise ValueError("username is required.")
        if allowed is not None and conv not in allowed:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"Conversation '{conv}' is outside this MCP client's authorized scope.",
                {
                    "code": "mcp_conversation_forbidden",
                    "account": account,
                    "username": conv,
                    "clientId": self.client_id,
                },
            )
        return conv

    def require_account_wide_scope(self, account: str, *, feature: str) -> str:
        allowed = self.allowed_conversations_for(account)
        if allowed is not None:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"{feature} requires full conversation scope for account '{account}'.",
                {
                    "code": "mcp_scope_restricted",
                    "account": account,
                    "feature": feature,
                    "clientId": self.client_id,
                },
            )
        return account

    def seal_cursor(self, payload: dict[str, Any], *, query_scope: Any = None) -> str:
        scope = self._require_scope()
        envelope = {
            "v": _CURSOR_VERSION,
            "cid": scope.client_id,
            "rev": int(scope.scope_revision),
            "ct": str(getattr(scope, "credential_tag", "") or ""),
            "qs": _scope_digest(query_scope),
            "p": dict(payload),
        }
        body_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        body_b64 = _b64url_encode(body_bytes)
        sig = hmac.new(_CURSOR_HMAC_KEY, body_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{body_b64}.{_b64url_encode(sig)}"

    def open_cursor(self, cursor: str, *, query_scope: Any = None) -> dict[str, Any]:
        scope = self._require_scope()
        if not isinstance(cursor, str) or "." not in cursor:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Invalid pagination cursor.",
                {"code": "mcp_cursor_invalid"},
            )
        parts = cursor.strip().split(".")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Invalid pagination cursor.",
                {"code": "mcp_cursor_invalid"},
            )
        body_b64, sig_b64 = parts
        expected_sig = _b64url_encode(
            hmac.new(_CURSOR_HMAC_KEY, body_b64.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(expected_sig, sig_b64):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Invalid or tampered pagination cursor.",
                {"code": "mcp_cursor_invalid"},
            )
        try:
            data = json.loads(_b64url_decode(body_b64).decode("utf-8"))
        except Exception as exc:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Malformed pagination cursor.",
                {"code": "mcp_cursor_invalid"},
            ) from exc

        if not isinstance(data, dict) or data.get("v") != _CURSOR_VERSION:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Unsupported pagination cursor.",
                {"code": "mcp_cursor_invalid"},
            )
        if data.get("cid") != scope.client_id:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Pagination cursor belongs to a different MCP client.",
                {"code": "mcp_cursor_invalid"},
            )
        expected_ct = str(getattr(scope, "credential_tag", "") or "")
        cursor_ct = data.get("ct", "")
        if not isinstance(cursor_ct, str) or not hmac.compare_digest(cursor_ct, expected_ct):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Pagination cursor has expired because client credentials changed.",
                {"code": "mcp_cursor_expired"},
            )
        if data.get("rev") != int(scope.scope_revision):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Pagination cursor has expired because client permissions changed.",
                {"code": "mcp_cursor_expired"},
            )
        if data.get("qs") != _scope_digest(query_scope):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Pagination cursor does not match the current query scope.",
                {"code": "mcp_cursor_mismatch"},
            )
        payload = data.get("p")
        if not isinstance(payload, dict):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Malformed pagination cursor payload.",
                {"code": "mcp_cursor_invalid"},
            )
        return dict(payload)


@dataclass(frozen=True)
class McpTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    package: str = "wechat"
    annotations: dict[str, Any] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }
        if self.annotations:
            payload["annotations"] = self.annotations
        return payload


class _ScopedMcpToolRegistry:
    """Request-scoped facade so protocol.py passes context into list_tools seamlessly."""

    def __init__(self, registry: "McpToolRegistry", context: McpToolContext) -> None:
        self._registry = registry
        self._context = context

    def tool_names(self) -> list[str]:
        return [name for name in self._registry.readonly_tool_names() if name in self._context.allowed_tools]

    def list_tools(self, *, cursor: str | None = None, limit: int | None = None) -> dict[str, Any]:
        return self._registry.list_tools(cursor=cursor, limit=limit, context=self._context)

    def has_tool(self, name: str) -> bool:
        return self._registry.has_tool(name)

    async def call_tool(self, name: str, arguments: Any, context: McpToolContext) -> dict[str, Any]:
        return await self._registry.call_tool(name, arguments, context or self._context)


class McpToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, McpTool] = {}

    @staticmethod
    def is_tool_read_only(tool: McpTool) -> bool:
        annotations = tool.annotations
        return (
            isinstance(annotations, dict)
            and annotations.get("readOnlyHint") is True
            and annotations.get("destructiveHint") is not True
        )

    def register(self, tool: McpTool) -> None:
        if not tool.name:
            raise ValueError("Tool name is required.")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate MCP tool: {tool.name}")
        self._tools[tool.name] = tool

    def tool_names(self) -> list[str]:
        return sorted(self._tools)

    def readonly_tool_names(self) -> list[str]:
        return sorted(name for name, tool in self._tools.items() if self.is_tool_read_only(tool))

    def readonly_tools_metadata(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for name in self.readonly_tool_names():
            tool = self._tools[name]
            out.append(
                {
                    "name": tool.name,
                    "package": tool.package,
                    "description": tool.description,
                    "readOnly": True,
                }
            )
        return out

    def scoped(self, context: McpToolContext) -> _ScopedMcpToolRegistry:
        return _ScopedMcpToolRegistry(self, context)

    def list_tools(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        context: McpToolContext | None = None,
    ) -> dict[str, Any]:
        ctx = context if context is not None else _ACTIVE_MCP_CONTEXT.get()
        names = self.readonly_tool_names()
        if ctx is not None:
            names = [name for name in names if name in ctx.allowed_tools]

        start = 0
        if cursor is not None and str(cursor).strip():
            cursor_text = str(cursor).strip()
            if ctx is not None:
                decoded = ctx.open_cursor(cursor_text, query_scope={"op": "tools/list"})
                raw_offset = decoded.get("offset")
                if isinstance(raw_offset, bool) or not isinstance(raw_offset, int):
                    raise McpError(JSONRPC_INVALID_PARAMS, "Invalid cursor.", {"code": "mcp_cursor_invalid"})
                start = raw_offset
            else:
                try:
                    start = int(cursor_text)
                except Exception as exc:
                    raise ValueError("Invalid cursor.") from exc
            if start < 0 or start > len(names):
                raise McpError(JSONRPC_INVALID_PARAMS, "Invalid cursor.", {"code": "mcp_cursor_invalid"})

        if limit is None:
            page_names = names[start:]
            next_cursor = None
        else:
            page_size = max(1, min(100, int(limit)))
            page_names = names[start : start + page_size]
            next_index = start + page_size
            if next_index < len(names):
                next_cursor = (
                    ctx.seal_cursor({"offset": next_index}, query_scope={"op": "tools/list"})
                    if ctx is not None
                    else str(next_index)
                )
            else:
                next_cursor = None

        payload: dict[str, Any] = {
            "tools": [self._tools[name].to_public_dict() for name in page_names],
            "count": len(page_names),
            "total": len(names),
        }
        if next_cursor is not None:
            payload["nextCursor"] = next_cursor
        return payload

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    async def call_tool(self, name: str, arguments: Any, context: McpToolContext) -> dict[str, Any]:
        tool_name = str(name or "").strip()
        tool = self._tools.get(tool_name)
        if tool is None:
            raise McpError(JSONRPC_METHOD_NOT_FOUND, f"Unknown tool: {name}")
        if not self.is_tool_read_only(tool):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                f"Tool '{tool.name}' is not read-only and cannot be executed via MCP.",
                {"code": "mcp_tool_not_readonly", "tool": tool.name},
            )
        if not isinstance(context, McpToolContext):
            raise McpError(
                JSONRPC_INVALID_REQUEST,
                "Missing MCP tool context.",
                {"code": "mcp_scope_missing"},
            )
        context.require_tool_allowed(tool.name)

        if arguments is None:
            args: dict[str, Any] = {}
        elif isinstance(arguments, dict):
            args = dict(arguments)
        else:
            raise ValueError("Tool arguments must be an object.")

        result = tool.handler(args, context)
        if inspect.isawaitable(result):
            result = await result
        encoded = _stringify_unsafe_integers(jsonable_encoder(result))
        text = json.dumps(encoded, ensure_ascii=False, indent=2)
        is_error = isinstance(encoded, dict) and str(encoded.get("status") or "").lower() == "error"
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": encoded,
            "isError": is_error,
        }


def object_schema(
    properties: dict[str, Any] | None = None,
    *,
    required: list[str] | None = None,
    additional_properties: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": additional_properties,
    }
    if required:
        schema["required"] = required
    return schema


def string_schema(description: str, *, enum: list[str] | None = None, default: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", "description": description}
    if enum:
        out["enum"] = enum
    if default is not None:
        out["default"] = default
    return out


def int_schema(description: str, *, minimum: int | None = None, maximum: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "integer", "description": description}
    if minimum is not None:
        out["minimum"] = minimum
    if maximum is not None:
        out["maximum"] = maximum
    return out


def bool_schema(description: str, *, default: bool | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "boolean", "description": description}
    if default is not None:
        out["default"] = default
    return out


def array_schema(description: str, items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "description": description, "items": items}
