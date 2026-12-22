"""Read-only MCP client configuration snippet generation (loopback-only)."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from ..access_control import is_loopback_hostname
from ..runtime_settings import LOOPBACK_BACKEND_HOST

DEFAULT_MCP_SERVER_NAME = "xwechat"

SNIPPET_TARGET_META: dict[str, dict[str, str]] = {
    "claude_desktop": {
        "id": "claude_desktop",
        "label": "Claude Desktop",
        "config_file": "claude_desktop_config.json",
    },
    "cursor": {
        "id": "cursor",
        "label": "Cursor",
        "config_file": "~/.cursor/mcp.json",
    },
    "codex": {
        "id": "codex",
        "label": "Codex",
        "config_file": "~/.codex/config.toml (JSON)",
    },
}

SNIPPET_TARGETS: tuple[str, ...] = tuple(SNIPPET_TARGET_META.keys())


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def build_loopback_mcp_endpoint(port: int) -> str:
    """Return the canonical local loopback MCP endpoint URL for the given port."""

    if isinstance(port, bool) or not isinstance(port, int) or port < 1 or port > 65535:
        raise ValueError(f"Invalid backend port for MCP config snippet: {port!r}.")
    return f"http://{LOOPBACK_BACKEND_HOST}:{port}/mcp"


def validate_loopback_mcp_endpoint(endpoint: str) -> str:
    """Validate that an MCP endpoint URL strictly targets a local loopback host."""

    text = str(endpoint or "").strip()
    if not text or _has_control_chars(text):
        raise ValueError("MCP snippet endpoint must be a valid local loopback URL.")

    parsed = urlsplit(text)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("MCP snippet endpoint must use http or https.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("MCP snippet endpoint must not embed credentials in URL.")
    if parsed.query or parsed.fragment:
        raise ValueError("MCP snippet endpoint must not contain query or fragment parameters.")
    if not parsed.hostname or not is_loopback_hostname(parsed.hostname):
        raise ValueError(f"MCP snippet endpoint must use a local loopback host, got: {parsed.hostname!r}.")
    if parsed.path != "/mcp":
        raise ValueError("MCP snippet endpoint path must be '/mcp'.")
    return text


def mask_mcp_snippet_token(token_or_prefix: str | None) -> str:
    """Return a redacted preview token (e.g. 'xmcp_****9999') that never reveals the secret."""

    text = str(token_or_prefix or "").strip()
    if not text:
        return "xmcp_****"
    if "****" in text:
        return text

    scheme_prefix = ""
    if "_" in text:
        head = text.split("_", 1)[0]
        if head and head.isalnum() and len(head) <= 10:
            scheme_prefix = f"{head}_"

    if "..." in text:
        _, tail = text.split("...", 1)
        tail = tail.strip()
        if tail:
            return f"{scheme_prefix}****{tail[-4:]}"
        return f"{scheme_prefix}****"

    if len(text) <= len(scheme_prefix) + 6:
        return f"{scheme_prefix}****"
    return f"{scheme_prefix}****{text[-4:]}"


def build_mcp_client_config_objects(
    *,
    endpoint: str,
    token: str,
    server_name: str = DEFAULT_MCP_SERVER_NAME,
) -> dict[str, dict[str, Any]]:
    """Build standard JSON config objects for Claude Desktop, Cursor, and Codex.

    Each snippet contains ONLY the local loopback MCP endpoint and that single
    client's exclusive Bearer token.
    """

    safe_endpoint = validate_loopback_mcp_endpoint(endpoint)
    safe_token = str(token or "").strip()
    if not safe_token or _has_control_chars(safe_token):
        raise ValueError("MCP client token is required and must not contain control characters.")
    safe_server = str(server_name or "").strip() or DEFAULT_MCP_SERVER_NAME
    if _has_control_chars(safe_server):
        raise ValueError("MCP server name must not contain control characters.")

    auth_value = f"Bearer {safe_token}"

    return {
        "claude_desktop": {
            "mcpServers": {
                safe_server: {
                    "command": "npx",
                    "args": [
                        "-y",
                        "mcp-remote",
                        safe_endpoint,
                        "--header",
                        f"Authorization: {auth_value}",
                    ],
                }
            }
        },
        "cursor": {
            "mcpServers": {
                safe_server: {
                    "url": safe_endpoint,
                    "headers": {
                        "Authorization": auth_value,
                    },
                }
            }
        },
        "codex": {
            "mcp_servers": {
                safe_server: {
                    "url": safe_endpoint,
                    "http_headers": {
                        "Authorization": auth_value,
                    },
                }
            }
        },
    }


def build_mcp_client_snippets_payload(
    *,
    client: dict[str, Any],
    port: int,
    raw_token: str | None = None,
    server_name: str = DEFAULT_MCP_SERVER_NAME,
) -> dict[str, Any]:
    """Build masked preview (and optional one-time copyable) JSON snippets for one client."""

    endpoint = build_loopback_mcp_endpoint(port)
    clean_raw_token = str(raw_token or "").strip() if raw_token is not None else ""
    masked_token = mask_mcp_snippet_token(clean_raw_token or str(client.get("token_prefix") or ""))

    masked_objects = build_mcp_client_config_objects(
        endpoint=endpoint,
        token=masked_token,
        server_name=server_name,
    )
    full_objects = (
        build_mcp_client_config_objects(
            endpoint=endpoint,
            token=clean_raw_token,
            server_name=server_name,
        )
        if clean_raw_token
        else None
    )

    snippets: dict[str, dict[str, Any]] = {}
    for target_id, meta in SNIPPET_TARGET_META.items():
        entry: dict[str, Any] = {
            "id": meta["id"],
            "label": meta["label"],
            "config_file": meta["config_file"],
            "masked_json": json.dumps(masked_objects[target_id], ensure_ascii=False, indent=2),
        }
        if full_objects is not None:
            entry["json"] = json.dumps(full_objects[target_id], ensure_ascii=False, indent=2)
        snippets[target_id] = entry

    return {
        "endpoint": endpoint,
        "loopback_only": True,
        "read_only": True,
        "client_id": str(client.get("client_id") or ""),
        "client_name": str(client.get("name") or ""),
        "scope_revision": int(client.get("scope_revision") or 1),
        "masked_token": masked_token,
        "has_secret": bool(clean_raw_token),
        "requires_rotation_for_secret": not bool(clean_raw_token),
        "snippets": snippets,
    }
