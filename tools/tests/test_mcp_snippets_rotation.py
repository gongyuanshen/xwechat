"""Tests for Batch 8 Item 39: read-only MCP config snippets & single-client token rotation."""

from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime
from hashlib import md5, sha256
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from wechat_decrypt_tool import runtime_settings as rs
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_status
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.mcp.errors import McpError
from wechat_decrypt_tool.mcp.registry import McpToolContext
from wechat_decrypt_tool.mcp.snippets import (
    SNIPPET_TARGETS,
    build_loopback_mcp_endpoint,
    build_mcp_client_config_objects,
    mask_mcp_snippet_token,
    validate_loopback_mcp_endpoint,
)
from wechat_decrypt_tool.mcp.tools import MCP_REGISTRY
from wechat_decrypt_tool.mcp_clients import McpClientScope

LEGACY_TOKEN = "legacy-shared-mcp-token-0123456789abcdef0123456789"
ACCOUNT_ONE = "wxid_acct_one"
ACCOUNT_TWO = "wxid_acct_two"
CHAT_A = "wxid_alice"
CHAT_B = "wxid_bob"
CHAT_C = "wxid_charlie"
SHARED_KEYWORD = "rotationkeyword"
SECRET_A = "alicesecret39"
SECRET_B = "bobsecret39"
YEAR = 2025


def _create_account_fixture(databases_root: Path, account: str, chats: list[dict[str, Any]]) -> Path:
    account_dir = databases_root / account
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(json.dumps({"username": account}), encoding="utf-8")
    (account_dir / "_source.json").write_text(json.dumps({"import_mode": "manual_import"}), encoding="utf-8")

    base_ts = int(datetime(YEAR, 10, 2, 10, 0, 0).timestamp())

    with closing(sqlite3.connect(account_dir / "contact.db")) as db, db:
        db.execute(
            """
            CREATE TABLE contact (
                username TEXT PRIMARY KEY,
                local_type INTEGER DEFAULT 1,
                alias TEXT DEFAULT '',
                remark TEXT DEFAULT '',
                nick_name TEXT DEFAULT '',
                big_head_url TEXT DEFAULT '',
                small_head_url TEXT DEFAULT '',
                flag INTEGER DEFAULT 0
            )
            """
        )
        db.execute(
            "INSERT INTO contact (username, local_type, alias, remark, nick_name) VALUES (?, 1, '', '', ?)",
            (account, f"Self {account}"),
        )
        for chat in chats:
            db.execute(
                "INSERT INTO contact (username, local_type, alias, remark, nick_name) VALUES (?, 1, ?, ?, ?)",
                (chat["username"], chat.get("alias", ""), chat.get("remark", ""), chat["name"]),
            )

    with closing(sqlite3.connect(account_dir / "session.db")) as db, db:
        db.execute(
            """
            CREATE TABLE SessionTable (
                username TEXT PRIMARY KEY,
                unread_count INTEGER DEFAULT 0,
                is_hidden INTEGER DEFAULT 0,
                summary TEXT DEFAULT '',
                draft TEXT DEFAULT '',
                last_timestamp INTEGER DEFAULT 0,
                sort_timestamp INTEGER DEFAULT 0,
                last_msg_type INTEGER DEFAULT 1,
                last_msg_sub_type INTEGER DEFAULT 0
            )
            """
        )
        for idx, chat in enumerate(chats):
            ts = base_ts + (idx + 1) * 3600
            db.execute(
                """
                INSERT INTO SessionTable
                (username, unread_count, is_hidden, summary, draft, last_timestamp, sort_timestamp, last_msg_type, last_msg_sub_type)
                VALUES (?, 0, 0, ?, '', ?, ?, 1, 0)
                """,
                (chat["username"], chat["summary"], ts, ts),
            )

    with closing(sqlite3.connect(account_dir / "message_0.db")) as db, db:
        db.execute("CREATE TABLE Name2Id (user_name TEXT)")
        db.execute("INSERT INTO Name2Id (user_name) VALUES (?)", (account,))
        for chat in chats:
            db.execute("INSERT INTO Name2Id (user_name) VALUES (?)", (chat["username"],))
            sender_rowid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
            table = "Msg_" + md5(chat["username"].encode("utf-8")).hexdigest()
            db.execute(
                f"""
                CREATE TABLE {table} (
                    local_id INTEGER PRIMARY KEY,
                    server_id INTEGER,
                    local_type INTEGER,
                    sort_seq INTEGER,
                    real_sender_id INTEGER,
                    create_time INTEGER,
                    message_content TEXT,
                    compress_content BLOB
                )
                """
            )
            for msg_idx, msg in enumerate(chat["messages"], start=1):
                db.execute(
                    f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        msg_idx,
                        int(msg["server_id"]),
                        int(msg.get("local_type", 1)),
                        msg_idx,
                        1 if msg.get("is_self") else sender_rowid,
                        int(msg.get("create_time", base_ts + msg_idx * 60)),
                        msg["content"],
                    ),
                )

    _build_worker(account_dir, rebuild=True)
    status = get_chat_search_index_status(account_dir)["index"]
    assert status["ready"], status
    return account_dir


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    output_dir = tmp_path / "output"
    data_dir = tmp_path / "data"
    env_file = tmp_path / ".env"
    databases_dir = output_dir / "databases"
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    databases_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("WECHAT_TOOL_OUTPUT_DIR", str(output_dir))
    monkeypatch.setenv("WECHAT_TOOL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("WECHAT_TOOL_ENV_FILE", str(env_file))
    monkeypatch.setenv("WECHAT_TOOL_MCP_TOKEN", LEGACY_TOKEN)
    monkeypatch.delenv("WECHAT_TOOL_ALLOW_REMOTE_CALLS", raising=False)
    monkeypatch.delenv("WECHAT_TOOL_PORT", raising=False)
    monkeypatch.delenv("WECHAT_TOOL_HOST", raising=False)

    base_ts = int(datetime(YEAR, 10, 2, 10, 0, 0).timestamp())

    _create_account_fixture(
        databases_dir,
        ACCOUNT_ONE,
        [
            {
                "username": CHAT_A,
                "name": "Alice Zhang",
                "summary": f"{SHARED_KEYWORD} {SECRET_A}",
                "messages": [
                    {"server_id": 1001, "content": f"a1 {SHARED_KEYWORD} {SECRET_A}", "create_time": base_ts + 10},
                    {"server_id": 1002, "content": f"a2 {SHARED_KEYWORD} {SECRET_A}", "create_time": base_ts + 20},
                    {"server_id": 1003, "content": f"a3 {SHARED_KEYWORD} {SECRET_A}", "create_time": base_ts + 30},
                    {"server_id": 1004, "content": f"a4 {SHARED_KEYWORD} {SECRET_A}", "create_time": base_ts + 40},
                ],
            },
            {
                "username": CHAT_B,
                "name": "Bob Li",
                "summary": f"{SHARED_KEYWORD} {SECRET_B}",
                "messages": [
                    {"server_id": 2001, "content": f"b1 {SHARED_KEYWORD} {SECRET_B}", "create_time": base_ts + 110},
                    {"server_id": 2002, "content": f"b2 {SHARED_KEYWORD} {SECRET_B}", "create_time": base_ts + 120},
                    {"server_id": 2003, "content": f"b3 {SHARED_KEYWORD} {SECRET_B}", "create_time": base_ts + 130},
                    {"server_id": 2004, "content": f"b4 {SHARED_KEYWORD} {SECRET_B}", "create_time": base_ts + 140},
                    {"server_id": 2005, "content": f"b5 {SHARED_KEYWORD} {SECRET_B}", "create_time": base_ts + 150},
                ],
            },
        ],
    )

    _create_account_fixture(
        databases_dir,
        ACCOUNT_TWO,
        [
            {
                "username": CHAT_C,
                "name": "Charlie Wang",
                "summary": "account two only",
                "messages": [
                    {"server_id": 3001, "content": f"c1 {SHARED_KEYWORD} charlie39", "create_time": base_ts + 300},
                ],
            }
        ],
    )

    yield {
        "output_dir": output_dir,
        "data_dir": data_dir,
        "env_file": env_file,
        "settings_path": output_dir / rs.RUNTIME_SETTINGS_FILENAME,
    }

    os.environ.pop("WECHAT_TOOL_MCP_TOKEN", None)


def _req(
    method: str,
    path: str,
    *,
    client_ip: str = "127.0.0.1",
    host: str = "127.0.0.1:10392",
    headers: dict[str, str] | None = None,
    json_body: Any = None,
) -> httpx.Response:
    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, client=(client_ip, 54321))
        async with httpx.AsyncClient(transport=transport, base_url=f"http://{host}") as client:
            return await client.request(method, path, headers=headers, json=json_body)

    return asyncio.run(_run())


def _create_client_via_admin(
    name: str,
    *,
    allowed_accounts: list[str],
    allowed_conversations: dict[str, list[str]] | None = None,
    all_conversations_accounts: list[str] | None = None,
    allowed_tools: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "allowed_accounts": allowed_accounts,
    }
    if allowed_conversations is not None:
        payload["allowed_conversations"] = allowed_conversations
    if all_conversations_accounts is not None:
        payload["all_conversations_accounts"] = all_conversations_accounts
    if allowed_tools is not None:
        payload["allowed_tools"] = allowed_tools
    resp = _req("POST", "/api/admin/mcp-clients", json_body=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _extract_snippet_url_and_auth(target: str, snippet_json: str) -> tuple[str, str]:
    parsed = json.loads(snippet_json)
    if target == "claude_desktop":
        server = parsed["mcpServers"]["xwechat"]
        assert server["command"] == "npx"
        args = server["args"]
        assert args[:2] == ["-y", "mcp-remote"]
        url = args[2]
        assert args[3] == "--header"
        assert args[4].startswith("Authorization: ")
        auth = args[4][len("Authorization: ") :]
        return url, auth
    if target == "cursor":
        server = parsed["mcpServers"]["xwechat"]
        return server["url"], server["headers"]["Authorization"]
    if target == "codex":
        server = parsed["mcp_servers"]["xwechat"]
        return server["url"], server["http_headers"]["Authorization"]
    raise AssertionError(f"Unexpected target: {target}")


# ---------------------------------------------------------------------------
# 1. Single-client rotation invalidates ONLY that client's old token & cursors
# ---------------------------------------------------------------------------


def test_single_client_rotation_invalidates_only_client_a_token_and_cursors(isolated_env: dict[str, Path]) -> None:
    allowed_subset = [
        "wechat.core.list_accounts",
        "wechat.core.list_tools",
        "wechat.chat.list_sessions",
        "wechat.chat.get_messages",
        "wechat.chat.search_messages",
    ]
    created_a = _create_client_via_admin(
        "Client A",
        allowed_accounts=[ACCOUNT_ONE],
        allowed_conversations={ACCOUNT_ONE: [CHAT_A]},
        allowed_tools=allowed_subset,
    )
    created_b = _create_client_via_admin(
        "Client B",
        allowed_accounts=[ACCOUNT_ONE],
        allowed_conversations={ACCOUNT_ONE: [CHAT_B]},
        allowed_tools=allowed_subset,
    )
    client_a = created_a["client"]
    old_token_a = created_a["token"]
    client_b = created_b["client"]
    token_b = created_b["token"]

    async def _run_rotation_flow() -> None:
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 54321))
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as conn_a,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as conn_b,
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:10392") as admin_conn,
        ):
            old_headers_a = {"Authorization": f"Bearer {old_token_a}"}
            headers_b = {"Authorization": f"Bearer {token_b}"}

            # Capture active pagination cursors for BOTH Client A and Client B before rotation
            async def _capture_cursors(conn: httpx.AsyncClient, headers: dict[str, str], chat: str) -> dict[str, str]:
                tl = (
                    await conn.post(
                        "/mcp",
                        headers=headers,
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"limit": 2}},
                    )
                ).json()["result"]
                cat = (
                    await conn.post(
                        "/mcp",
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "tools/call",
                            "params": {"name": "wechat.core.list_tools", "arguments": {"limit": 2}},
                        },
                    )
                ).json()["result"]["structuredContent"]
                msgs = (
                    await conn.post(
                        "/mcp",
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {
                                "name": "wechat.chat.get_messages",
                                "arguments": {"account": ACCOUNT_ONE, "username": chat, "limit": 2},
                            },
                        },
                    )
                ).json()["result"]["structuredContent"]
                search = (
                    await conn.post(
                        "/mcp",
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {
                                "name": "wechat.chat.search_messages",
                                "arguments": {"account": ACCOUNT_ONE, "query": SHARED_KEYWORD, "limit": 2},
                            },
                        },
                    )
                ).json()["result"]["structuredContent"]
                cursors = {
                    "tools_list": tl["nextCursor"],
                    "core_list_tools": cat["nextCursor"],
                    "messages": msgs["nextCursor"],
                    "search": search["nextCursor"],
                }
                assert all(isinstance(v, str) and "." in v for v in cursors.values()), cursors
                return cursors

            cursors_a = await _capture_cursors(conn_a, old_headers_a, CHAT_A)
            cursors_b = await _capture_cursors(conn_b, headers_b, CHAT_B)

            # Rotate ONLY Client A
            rot_resp = await admin_conn.post(f"/api/admin/mcp-clients/{client_a['client_id']}/rotate")
            assert rot_resp.status_code == 200, rot_resp.text
            rot_data = rot_resp.json()
            assert rot_data["status"] == "success"
            assert rot_data["previous_scope_revision"] == 1
            new_token_a = rot_data["token"]
            assert new_token_a and new_token_a != old_token_a and new_token_a != token_b
            rotated_client_a = rot_data["client"]
            assert rotated_client_a["client_id"] == client_a["client_id"]
            assert rotated_client_a["name"] == client_a["name"]
            assert rotated_client_a["scope_revision"] == 2
            assert rotated_client_a["status"] == "active"
            assert rotated_client_a["allowed_accounts"] == client_a["allowed_accounts"]
            assert rotated_client_a["allowed_conversations"] == client_a["allowed_conversations"]
            assert rotated_client_a["all_conversations_accounts"] == client_a["all_conversations_accounts"]
            assert rotated_client_a["allowed_tools"] == client_a["allowed_tools"]
            assert rotated_client_a["effective_scope"] == client_a["effective_scope"]
            assert rotated_client_a["token_prefix"] != client_a["token_prefix"]

            # Persisted settings store ONLY SHA-256 hash of new token, never raw token or old hash
            raw_settings = isolated_env["settings_path"].read_text(encoding="utf-8")
            assert old_token_a not in raw_settings
            assert new_token_a not in raw_settings
            assert token_b not in raw_settings
            assert sha256(old_token_a.encode("utf-8")).hexdigest() not in raw_settings
            assert sha256(new_token_a.encode("utf-8")).hexdigest() in raw_settings
            assert sha256(token_b.encode("utf-8")).hexdigest() in raw_settings

            # Client A's old token is IMMEDIATELY rejected on reused conn_a across all routes & auth headers
            assert (
                await conn_a.post(
                    "/mcp",
                    headers=old_headers_a,
                    json={"jsonrpc": "2.0", "id": 10, "method": "ping"},
                )
            ).status_code == 401
            assert (await conn_a.get("/mcp", headers=old_headers_a)).status_code == 401
            assert (await conn_a.get("/mcp/skill", headers={"X-MCP-Token": old_token_a})).status_code == 401
            assert (await conn_a.get(f"/mcp/skill/bundle?token={old_token_a}")).status_code == 401

            # Extract connection details from rotated Cursor snippet (loopback URL + Bearer new token)
            snippets = rot_data["config_snippets"]["snippets"]
            cursor_url, cursor_auth = _extract_snippet_url_and_auth("cursor", snippets["cursor"]["json"])
            assert cursor_url == "http://127.0.0.1:10392/mcp"
            assert cursor_auth == f"Bearer {new_token_a}"
            new_headers_a = {"Authorization": cursor_auth}

            # Every old cursor of Client A is IMMEDIATELY rejected even with Client A's NEW token
            for req_id, method, params in (
                (11, "tools/list", {"limit": 2, "cursor": cursors_a["tools_list"]}),
                (
                    12,
                    "tools/call",
                    {"name": "wechat.core.list_tools", "arguments": {"limit": 2, "cursor": cursors_a["core_list_tools"]}},
                ),
                (
                    13,
                    "tools/call",
                    {
                        "name": "wechat.chat.get_messages",
                        "arguments": {
                            "account": ACCOUNT_ONE,
                            "username": CHAT_A,
                            "limit": 2,
                            "cursor": cursors_a["messages"],
                        },
                    },
                ),
                (
                    14,
                    "tools/call",
                    {
                        "name": "wechat.chat.search_messages",
                        "arguments": {
                            "account": ACCOUNT_ONE,
                            "query": SHARED_KEYWORD,
                            "limit": 2,
                            "cursor": cursors_a["search"],
                        },
                    },
                ),
            ):
                stale = (
                    await conn_a.post(
                        "/mcp",
                        headers=new_headers_a,
                        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                    )
                ).json()
                assert stale["error"]["data"]["code"] == "mcp_cursor_expired", stale

            # Client A's new token connects cleanly and preserves EXACT read-only scope (Chat A only, subset tools)
            a_sessions = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 15,
                        "method": "tools/call",
                        "params": {"name": "wechat.chat.list_sessions", "arguments": {"account": ACCOUNT_ONE}},
                    },
                )
            ).json()["result"]["structuredContent"]
            assert [s["username"] for s in a_sessions["sessions"]] == [CHAT_A]
            assert SECRET_B not in json.dumps(a_sessions)

            # Client A still blocked from Chat B, Account Two, and unauthorized tools
            a_chat_b = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 16,
                        "method": "tools/call",
                        "params": {
                            "name": "wechat.chat.get_messages",
                            "arguments": {"account": ACCOUNT_ONE, "username": CHAT_B},
                        },
                    },
                )
            ).json()
            assert a_chat_b["error"]["data"]["code"] == "mcp_conversation_forbidden"

            a_acct2 = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 17,
                        "method": "tools/call",
                        "params": {"name": "wechat.chat.list_sessions", "arguments": {"account": ACCOUNT_TWO}},
                    },
                )
            ).json()
            assert a_acct2["error"]["data"]["code"] == "mcp_account_forbidden"

            a_bad_tool = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 18,
                        "method": "tools/call",
                        "params": {"name": "wechat.contacts.list_contacts", "arguments": {"account": ACCOUNT_ONE}},
                    },
                )
            ).json()
            assert a_bad_tool["error"]["data"]["code"] == "mcp_tool_forbidden"

            # Fresh pagination with Client A's NEW token works cleanly
            a_search_p1 = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 19,
                        "method": "tools/call",
                        "params": {
                            "name": "wechat.chat.search_messages",
                            "arguments": {"account": ACCOUNT_ONE, "query": SHARED_KEYWORD, "limit": 2},
                        },
                    },
                )
            ).json()["result"]["structuredContent"]
            a_search_p2 = (
                await conn_a.post(
                    "/mcp",
                    headers=new_headers_a,
                    json={
                        "jsonrpc": "2.0",
                        "id": 20,
                        "method": "tools/call",
                        "params": {
                            "name": "wechat.chat.search_messages",
                            "arguments": {
                                "account": ACCOUNT_ONE,
                                "query": SHARED_KEYWORD,
                                "limit": 2,
                                "cursor": a_search_p1["nextCursor"],
                            },
                        },
                    },
                )
            ).json()["result"]["structuredContent"]
            assert a_search_p2["total"] == 4
            assert len(a_search_p2["hits"]) == 2
            assert all(h["username"] == CHAT_A for h in a_search_p2["hits"])

            # Client B's token AND ALL 4 pre-rotation cursors continue working WITHOUT ANY disruption!
            b_tl_p2 = (
                await conn_b.post(
                    "/mcp",
                    headers=headers_b,
                    json={"jsonrpc": "2.0", "id": 21, "method": "tools/list", "params": {"limit": 2, "cursor": cursors_b["tools_list"]}},
                )
            ).json()["result"]
            assert len(b_tl_p2["tools"]) == 2

            b_cat_p2 = (
                await conn_b.post(
                    "/mcp",
                    headers=headers_b,
                    json={
                        "jsonrpc": "2.0",
                        "id": 22,
                        "method": "tools/call",
                        "params": {"name": "wechat.core.list_tools", "arguments": {"limit": 2, "cursor": cursors_b["core_list_tools"]}},
                    },
                )
            ).json()["result"]["structuredContent"]
            assert len(b_cat_p2["tools"]) == 2

            b_msg_p2 = (
                await conn_b.post(
                    "/mcp",
                    headers=headers_b,
                    json={
                        "jsonrpc": "2.0",
                        "id": 23,
                        "method": "tools/call",
                        "params": {
                            "name": "wechat.chat.get_messages",
                            "arguments": {
                                "account": ACCOUNT_ONE,
                                "username": CHAT_B,
                                "limit": 2,
                                "cursor": cursors_b["messages"],
                            },
                        },
                    },
                )
            ).json()["result"]["structuredContent"]
            assert len(b_msg_p2["messages"]) == 2

            b_search_p2 = (
                await conn_b.post(
                    "/mcp",
                    headers=headers_b,
                    json={
                        "jsonrpc": "2.0",
                        "id": 24,
                        "method": "tools/call",
                        "params": {
                            "name": "wechat.chat.search_messages",
                            "arguments": {
                                "account": ACCOUNT_ONE,
                                "query": SHARED_KEYWORD,
                                "limit": 2,
                                "cursor": cursors_b["search"],
                            },
                        },
                    },
                )
            ).json()["result"]["structuredContent"]
            assert b_search_p2["total"] == 5
            assert len(b_search_p2["hits"]) == 2
            assert all(h["username"] == CHAT_B for h in b_search_p2["hits"])

            # Verify admin list reflects Client A rev=2 and Client B untouched rev=1, with zero secrets exposed
            admin_state = (await admin_conn.get("/api/admin/mcp-clients")).json()
            by_id = {item["client_id"]: item for item in admin_state["clients"]}
            assert by_id[client_a["client_id"]]["scope_revision"] == 2
            assert by_id[client_b["client_id"]]["scope_revision"] == 1
            for item in admin_state["clients"]:
                assert "token" not in item
                assert "token_hash" not in item

    asyncio.run(_run_rotation_flow())


def test_cursor_rejects_credential_tag_change_even_if_revision_unchanged() -> None:
    req = type("Req", (), {"base_url": "http://127.0.0.1:10392/"})()
    scope_old = McpClientScope(
        client_id="mcpc_tagcheck",
        client_name="Tag Client",
        scope_revision=3,
        allowed_accounts=(ACCOUNT_ONE,),
        allowed_conversations={},
        all_conversations_accounts=frozenset({ACCOUNT_ONE}),
        allowed_tools=frozenset({"wechat.chat.list_sessions"}),
        credential_tag="1111222233334444",
    )
    scope_rotated = McpClientScope(
        client_id="mcpc_tagcheck",
        client_name="Tag Client",
        scope_revision=3,
        allowed_accounts=(ACCOUNT_ONE,),
        allowed_conversations={},
        all_conversations_accounts=frozenset({ACCOUNT_ONE}),
        allowed_tools=frozenset({"wechat.chat.list_sessions"}),
        credential_tag="aaaa555566667777",
    )
    old_cursor = McpToolContext(request=req, client_scope=scope_old).seal_cursor(
        {"offset": 20},
        query_scope={"op": "sessions"},
    )
    with pytest.raises(McpError) as exc_info:
        McpToolContext(request=req, client_scope=scope_rotated).open_cursor(
            old_cursor,
            query_scope={"op": "sessions"},
        )
    assert exc_info.value.data["code"] == "mcp_cursor_expired"


# ---------------------------------------------------------------------------
# 2. Config snippet formats (Claude Desktop / Cursor / Codex) & loopback-only
# ---------------------------------------------------------------------------


def test_config_snippets_are_valid_json_loopback_only_and_masked_by_default(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Enable LAN bind host and custom port to verify snippets STILL force 127.0.0.1 with effective port
    rs.write_backend_host_setting("0.0.0.0")
    rs.write_backend_port_setting(18443)
    monkeypatch.setattr("wechat_decrypt_tool.routers.admin.get_lan_access_host", lambda default="127.0.0.1": "192.168.1.99")

    created_a = _create_client_via_admin(
        "Client A",
        allowed_accounts=[ACCOUNT_ONE],
        allowed_conversations={ACCOUNT_ONE: [CHAT_A]},
    )
    created_b = _create_client_via_admin(
        "Client B",
        allowed_accounts=[ACCOUNT_ONE],
        allowed_conversations={ACCOUNT_ONE: [CHAT_B]},
    )
    client_a = created_a["client"]
    token_a = created_a["token"]
    token_b = created_b["token"]

    # 1. GET /config-snippets returns ONLY masked JSON previews (never raw token or other clients' tokens)
    preview_resp = _req("GET", f"/api/admin/mcp-clients/{client_a['client_id']}/config-snippets")
    assert preview_resp.status_code == 200, preview_resp.text
    preview_body = preview_resp.json()
    preview_text = json.dumps(preview_body)
    assert token_a not in preview_text
    assert token_b not in preview_text
    assert LEGACY_TOKEN not in preview_text
    assert "192.168.1.99" not in preview_text
    assert "0.0.0.0" not in preview_text

    cfg_preview = preview_body["config_snippets"]
    assert cfg_preview["endpoint"] == "http://127.0.0.1:18443/mcp"
    assert cfg_preview["loopback_only"] is True
    assert cfg_preview["read_only"] is True
    assert cfg_preview["has_secret"] is False
    assert cfg_preview["requires_rotation_for_secret"] is True
    assert "****" in cfg_preview["masked_token"]

    for target in SNIPPET_TARGETS:
        entry = cfg_preview["snippets"][target]
        assert "json" not in entry
        url, auth = _extract_snippet_url_and_auth(target, entry["masked_json"])
        assert url == "http://127.0.0.1:18443/mcp"
        assert urlsplit(url).hostname == "127.0.0.1"
        assert auth.startswith("Bearer ")
        assert "****" in auth
        assert token_a not in auth

    # 2. POST /rotate returns BOTH masked preview AND copyable full JSON containing ONLY loopback URL + new token
    rot_resp = _req("POST", f"/api/admin/mcp-clients/{client_a['client_id']}/rotate")
    assert rot_resp.status_code == 200, rot_resp.text
    rot_data = rot_resp.json()
    new_token_a = rot_data["token"]
    rot_cfg = rot_data["config_snippets"]
    assert rot_cfg["endpoint"] == "http://127.0.0.1:18443/mcp"
    assert rot_cfg["has_secret"] is True
    assert rot_cfg["requires_rotation_for_secret"] is False
    assert token_b not in json.dumps(rot_cfg)
    assert token_a not in json.dumps(rot_cfg)
    assert LEGACY_TOKEN not in json.dumps(rot_cfg)
    assert "192.168.1.99" not in json.dumps(rot_cfg)

    for target in SNIPPET_TARGETS:
        entry = rot_cfg["snippets"][target]
        masked_url, masked_auth = _extract_snippet_url_and_auth(target, entry["masked_json"])
        full_url, full_auth = _extract_snippet_url_and_auth(target, entry["json"])
        assert masked_url == "http://127.0.0.1:18443/mcp"
        assert full_url == "http://127.0.0.1:18443/mcp"
        assert "****" in masked_auth
        assert new_token_a not in masked_auth
        assert full_auth == f"Bearer {new_token_a}"


def test_snippet_helpers_reject_non_loopback_and_invalid_inputs() -> None:
    assert build_loopback_mcp_endpoint(10392) == "http://127.0.0.1:10392/mcp"
    with pytest.raises(ValueError):
        build_loopback_mcp_endpoint(0)
    with pytest.raises(ValueError):
        build_loopback_mcp_endpoint(70000)

    for bad_endpoint in (
        "http://192.168.1.10:10392/mcp",
        "http://0.0.0.0:10392/mcp",
        "https://example.com/mcp",
        "http://user:pass@127.0.0.1:10392/mcp",
        "http://127.0.0.1:10392/mcp?token=abc",
        "http://127.0.0.1:10392/other",
    ):
        with pytest.raises(ValueError):
            validate_loopback_mcp_endpoint(bad_endpoint)
        with pytest.raises(ValueError):
            build_mcp_client_config_objects(endpoint=bad_endpoint, token="xmcp_secret_123456")

    assert mask_mcp_snippet_token("xmcp_abcdefghijklmnopqrstuvwxyz123456") == "xmcp_****3456"
    assert mask_mcp_snippet_token("xmcp_abcd1...9999") == "xmcp_****9999"
    assert mask_mcp_snippet_token("") == "xmcp_****"


# ---------------------------------------------------------------------------
# 3. Missing / revoked / corrupt records, strict local-only, app lock 423, read-only redline
# ---------------------------------------------------------------------------


def test_rotation_and_snippet_error_boundaries_local_only_and_app_lock_423(
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = _create_client_via_admin(
        "Boundary Client",
        allowed_accounts=[ACCOUNT_ONE],
        allowed_conversations={ACCOUNT_ONE: [CHAT_A]},
    )
    client_id = created["client"]["client_id"]
    token = created["token"]

    # Missing client -> 404
    assert _req("POST", "/api/admin/mcp-clients/mcpc_doesnotexist/rotate").status_code == 404
    assert _req("GET", "/api/admin/mcp-clients/mcpc_doesnotexist/config-snippets").status_code == 404

    # Strict local-only boundary even when WECHAT_TOOL_ALLOW_REMOTE_CALLS=1
    monkeypatch.setenv("WECHAT_TOOL_ALLOW_REMOTE_CALLS", "1")
    for method, path in (
        ("POST", f"/api/admin/mcp-clients/{client_id}/rotate"),
        ("GET", f"/api/admin/mcp-clients/{client_id}/config-snippets"),
    ):
        # Non-loopback client IP
        assert (
            _req(method, path, client_ip="192.168.1.50", host="127.0.0.1:10392").status_code == 403
        )
        # Non-loopback Host header
        assert (
            _req(method, path, client_ip="127.0.0.1", host="192.168.1.10:10392").status_code == 403
        )
        # Cross-site browser Origin header
        assert (
            _req(
                method,
                path,
                client_ip="127.0.0.1",
                host="127.0.0.1:10392",
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
    monkeypatch.delenv("WECHAT_TOOL_ALLOW_REMOTE_CALLS", raising=False)

    # App lock HTTP 423 blocks rotate, config-snippets, and /mcp without mutating token hash on disk
    before_settings = isolated_env["settings_path"].read_text(encoding="utf-8")
    vault = get_credential_vault()
    with monkeypatch.context() as mp:
        mp.setattr(vault, "authorize_request", lambda: (0, "APP_LOCK_LOCKED"))
        for method, path, headers in (
            ("POST", f"/api/admin/mcp-clients/{client_id}/rotate", None),
            ("GET", f"/api/admin/mcp-clients/{client_id}/config-snippets", None),
            ("POST", "/mcp", {"Authorization": f"Bearer {token}"}),
        ):
            locked_resp = _req(
                method,
                path,
                headers=headers,
                json_body={"jsonrpc": "2.0", "id": 1, "method": "ping"} if path == "/mcp" else None,
            )
            assert locked_resp.status_code == 423, locked_resp.text
            assert locked_resp.json()["code"] == "APP_LOCK_LOCKED"
            assert locked_resp.headers.get("cache-control") == "no-store"
    assert isolated_env["settings_path"].read_text(encoding="utf-8") == before_settings

    # Revoked client -> 409 on both rotate and config-snippets
    assert _req("POST", f"/api/admin/mcp-clients/{client_id}/revoke").status_code == 200
    assert _req("POST", f"/api/admin/mcp-clients/{client_id}/rotate").status_code == 409
    assert _req("GET", f"/api/admin/mcp-clients/{client_id}/config-snippets").status_code == 409

    # Corrupt runtime_settings.json -> explicit HTTP 500 RuntimeSettingsError
    isolated_env["settings_path"].write_text("{corrupt-json", encoding="utf-8")
    corrupt_rot = _req("POST", f"/api/admin/mcp-clients/{client_id}/rotate")
    assert corrupt_rot.status_code == 500
    assert corrupt_rot.json()["type"] == "RuntimeSettingsError"
    corrupt_snip = _req("GET", f"/api/admin/mcp-clients/{client_id}/config-snippets")
    assert corrupt_snip.status_code == 500
    assert corrupt_snip.json()["type"] == "RuntimeSettingsError"


def test_mcp_tool_inventory_remains_strictly_readonly_zero_write_tools() -> None:
    all_names = MCP_REGISTRY.tool_names()
    readonly_names = MCP_REGISTRY.readonly_tool_names()
    assert len(all_names) > 0
    assert all_names == readonly_names

    forbidden_verbs = {
        "send",
        "delete",
        "remove",
        "write",
        "create",
        "update",
        "post",
        "publish",
        "revoke",
        "propose",
        "draft",
        "edit",
        "modify",
        "rotate",
    }
    for name in all_names:
        action = name.rsplit(".", 1)[-1].lower()
        tokens = set(action.split("_"))
        assert not (tokens & forbidden_verbs), f"Unexpected write/send/propose tool registered: {name}"
