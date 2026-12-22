from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlencode

from fastapi import HTTPException, Request

from .. import __version__ as APP_VERSION
from ..account_identity import resolve_account_username, resolve_message_self_rowid
from ..anti_revoke import get_revoked_messages_map
from ..chat_accounts import resolve_chat_account_context
from ..chat_helpers import (
    _build_fts_query,
    _decode_message_content,
    _decode_sqlite_text,
    _iter_message_db_paths,
    _list_decrypted_accounts,
    _make_search_tokens,
    _make_snippet,
    _parse_app_message,
    _quote_ident,
    _resolve_account_dir,
    _resolve_msg_table_name,
)
from ..chat_search_index import (
    get_chat_search_index_db_path,
    get_chat_search_index_status,
    start_chat_search_index_build,
)
from ..database_filters import list_countable_database_names
from ..snapshot_registry import resolve_account_database_dir
from ..sqlite_diagnostics import open_sqlite_readonly
from ..wrapped.exclusions import report_scope
from .errors import JSONRPC_INVALID_PARAMS, McpError
from .registry import (
    McpTool,
    McpToolContext,
    McpToolRegistry,
    array_schema,
    bool_schema,
    int_schema,
    object_schema,
    string_schema,
)


MCP_REGISTRY = McpToolRegistry()
DEFAULT_CHAT_SOURCE = "auto"
CHAT_SOURCE_VALUES = ["auto", "decrypted"]
WECHAT_PAY_USERNAME = "gh_3dfda90e39d6"
SNAPSHOT_SEARCH_FRESHNESS = {
    "kind": "snapshot",
    "latestRealtimeIncluded": False,
    "message": "Chat search uses the explicit legacy decrypted FTS snapshot.",
}


def _chat_router():
    from ..routers import chat

    return chat


def _contacts_router():
    from ..routers import chat_contacts

    return chat_contacts


def _sns_router():
    from ..routers import sns

    return sns


def _biz_router():
    from ..routers import biz

    return biz


def _chat_media_router():
    from ..routers import chat_media

    return chat_media


def _wrapped_service():
    from ..wrapped import service

    return service


def _register(
    name: str,
    description: str,
    input_schema: dict[str, Any],
    handler: Callable[[dict[str, Any], McpToolContext], Any],
    *,
    package: str,
    read_only: bool = True,
    destructive: bool = False,
) -> None:
    if not read_only or destructive:
        raise ValueError(f"MCP only permits read-only non-destructive tools; rejected {name!r}.")
    MCP_REGISTRY.register(
        McpTool(
            name=name,
            description=description,
            input_schema=input_schema,
            handler=handler,
            package=package,
            annotations={
                "package": package,
                "readOnlyHint": True,
                "destructiveHint": False,
            },
        )
    )


def _str(args: dict[str, Any], key: str, default: str = "") -> str:
    value = args.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def _opt_str(args: dict[str, Any], key: str) -> Optional[str]:
    value = _str(args, key)
    return value or None


def _chat_source(args: dict[str, Any]) -> str:
    return _opt_str(args, "source") or DEFAULT_CHAT_SOURCE


def _int(args: dict[str, Any], key: str, default: int = 0, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        value = int(args.get(key, default))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{key} must be an integer.") from exc
    if minimum is not None and value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return value


def _opt_int(args: dict[str, Any], key: str) -> Optional[int]:
    value = args.get(key)
    if value is None or value == "":
        return None
    return int(value)


def _bool(args: dict[str, Any], key: str, default: bool = False) -> bool:
    value = args.get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"{key} must be a boolean.")


def _list_str(args: dict[str, Any], key: str) -> list[str]:
    value = args.get(key)
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []


def _csv(args: dict[str, Any], key: str) -> Optional[str]:
    items = _list_str(args, key)
    return ",".join(items) if items else _opt_str(args, key)


def _clip_text(value: Any, max_chars: int = 800) -> str:
    text = str(value or "")
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def _clip_deep(value: Any, *, max_string: int = 1200, max_items: int = 80, depth: int = 0) -> Any:
    if depth > 8:
        return "<truncated>"
    if isinstance(value, str):
        return _clip_text(value, max_string)
    if isinstance(value, bytes):
        return f"<bytes {len(value)}>"
    if isinstance(value, dict):
        return {str(k): _clip_deep(v, max_string=max_string, max_items=max_items, depth=depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        out = [_clip_deep(v, max_string=max_string, max_items=max_items, depth=depth + 1) for v in list(value)[:max_items]]
        if len(value) > max_items:
            out.append({"truncated": True, "remaining": len(value) - max_items})
        return out
    return value


def _download_url(ctx: McpToolContext, path: str) -> str:
    base = ctx.base_url
    if not path.startswith("/"):
        path = "/" + path
    return f"{base}{path}" if base else path


class _JsonRequest:
    def __init__(self, payload: dict[str, Any], base_url: str = "http://127.0.0.1/") -> None:
        self._payload = payload
        self._base_url = base_url

    @property
    def base_url(self) -> str:
        return self._base_url

    async def json(self) -> dict[str, Any]:
        return self._payload


def _request(ctx: McpToolContext, payload: dict[str, Any] | None = None) -> Request | _JsonRequest:
    if payload is None:
        return ctx.request
    return _JsonRequest(payload, base_url=(ctx.base_url + "/") if ctx.base_url else "http://127.0.0.1/")


def _account_arg(args: dict[str, Any]) -> Optional[str]:
    return _opt_str(args, "account")


def _resolve_offset(args: dict[str, Any], ctx: McpToolContext, *, query_scope: dict[str, Any]) -> int:
    cursor = _opt_str(args, "cursor")
    if cursor:
        decoded = ctx.open_cursor(cursor, query_scope=query_scope)
        raw_offset = decoded.get("offset")
        if isinstance(raw_offset, bool) or not isinstance(raw_offset, int) or raw_offset < 0:
            raise McpError(JSONRPC_INVALID_PARAMS, "Invalid pagination cursor.", {"code": "mcp_cursor_invalid"})
        return raw_offset
    return _int(args, "offset", 0, minimum=0)


def _seal_next_cursor(
    ctx: McpToolContext,
    *,
    has_more: bool,
    next_offset: int,
    query_scope: dict[str, Any],
) -> Optional[str]:
    if not has_more:
        return None
    return ctx.seal_cursor({"offset": int(next_offset)}, query_scope=query_scope)


def _sql_in_clause(column: str, values: Sequence[str], *, chunk_size: int = 400) -> tuple[str, list[str]]:
    unique = list(dict.fromkeys(str(v) for v in values if str(v)))
    if not unique:
        return "1 = 0", []
    chunks = [unique[i : i + chunk_size] for i in range(0, len(unique), chunk_size)]
    clauses: list[str] = []
    params: list[str] = []
    for chunk in chunks:
        placeholders = ",".join(["?"] * len(chunk))
        clauses.append(f"{column} IN ({placeholders})")
        params.extend(chunk)
    if len(clauses) == 1:
        return clauses[0], params
    return "(" + " OR ".join(clauses) + ")", params


def _safe_index_summary(index: dict[str, Any], *, redact_global: bool) -> dict[str, Any]:
    if not redact_global:
        return index
    return {
        "exists": bool(index.get("exists")),
        "ready": bool(index.get("ready")),
        "upToDate": bool(index.get("upToDate")),
        "source": index.get("source"),
    }


def _resolve_allowed_table_names_in_conn(conn: sqlite3.Connection, allowed_conversations: Sequence[str]) -> list[str]:
    tables: list[str] = []
    seen: set[str] = set()
    for conv in sorted(set(allowed_conversations)):
        table_name = _resolve_msg_table_name(conn, conv)
        if not table_name:
            continue
        key = table_name.lower()
        if key not in seen:
            seen.add(key)
            tables.append(table_name)
    return tables


def _verify_message_id_belongs_to_username(account_dir: Path, username: str, message_id: str) -> None:
    parts = str(message_id or "").split(":", 2)
    if len(parts) != 3:
        raise HTTPException(status_code=400, detail="Invalid message_id.")
    db_stem = str(parts[0] or "").strip()
    table_name_in = str(parts[1] or "").strip()
    try:
        local_id = int(parts[2] or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid message_id.") from exc
    if not db_stem or not table_name_in or local_id <= 0:
        raise HTTPException(status_code=400, detail="Invalid message_id.")

    db_path = next((p for p in _iter_message_db_paths(account_dir) if p.stem == db_stem), None)
    if db_path is None:
        raise HTTPException(status_code=404, detail="Message database not found.")

    conn = open_sqlite_readonly(db_path)
    try:
        conn.text_factory = bytes
        expected_table = _resolve_msg_table_name(conn, username)
    finally:
        conn.close()

    if not expected_table or expected_table.lower() != table_name_in.lower():
        raise McpError(
            JSONRPC_INVALID_PARAMS,
            "Message identifier does not belong to the requested conversation.",
            {"code": "mcp_conversation_forbidden", "username": username},
        )


def _verify_anchor_id_belongs_to_username(account_dir: Path, username: str, anchor_id: str) -> None:
    db_stem, table_name_in, _local_id = _chat_router()._parse_message_anchor_local_id(anchor_id)
    table_name = str(table_name_in or "").strip()
    if not table_name:
        return

    db_path = next((p for p in _iter_message_db_paths(account_dir) if p.stem == db_stem), None)
    if db_path is None:
        raise HTTPException(status_code=404, detail="Anchor database not found.")

    conn = open_sqlite_readonly(db_path)
    try:
        conn.text_factory = bytes
        expected_table = _resolve_msg_table_name(conn, username)
    finally:
        conn.close()

    if not expected_table or expected_table.lower() != table_name.lower():
        raise McpError(
            JSONRPC_INVALID_PARAMS,
            "Anchor identifier does not belong to the requested conversation.",
            {"code": "mcp_conversation_forbidden", "username": username},
        )


def _verify_server_id_in_conversations(
    account_dir: Path,
    server_id: int,
    allowed_conversations: Sequence[str],
) -> bool:
    if not allowed_conversations or server_id <= 0:
        return False
    for db_path in _iter_message_db_paths(account_dir):
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite_readonly(db_path)
            conn.text_factory = bytes
            for table_name in _resolve_allowed_table_names_in_conn(conn, allowed_conversations):
                quoted = _quote_ident(table_name)
                try:
                    row = conn.execute(
                        f"SELECT 1 FROM {quoted} WHERE server_id = ? LIMIT 1",
                        (int(server_id),),
                    ).fetchone()
                except Exception:
                    row = None
                if row is not None:
                    return True
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
    return False


def _verify_sns_post_in_conversations(
    account_dir: Path,
    post_id: str,
    allowed_conversations: frozenset[str],
) -> bool:
    text = str(post_id or "").strip()
    if not text or not text.isascii() or not text.isdigit() or len(text) > 20:
        return False
    tid = int(text)
    if tid >= 1 << 64:
        return False
    if tid >= 1 << 63:
        tid -= 1 << 64
    sns_db_path = resolve_account_database_dir(account_dir) / "sns.db"
    if not sns_db_path.exists():
        return False
    conn = open_sqlite_readonly(sns_db_path)
    try:
        row = conn.execute("SELECT user_name FROM SnsTimeLine WHERE tid = ? LIMIT 1", (tid,)).fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        return False
    return str(row[0]).strip() in allowed_conversations


def _status(_: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    accounts = ctx.filter_allowed_accounts(_list_decrypted_accounts())
    allowed_tools = sorted(name for name in MCP_REGISTRY.readonly_tool_names() if name in ctx.allowed_tools)
    warnings: list[str] = []
    if not accounts:
        warnings.append("No authorized chat accounts available for this MCP client.")
    return {
        "status": "success",
        "version": APP_VERSION,
        "dbReady": bool(accounts),
        "accounts": accounts,
        "defaultAccount": accounts[0] if accounts else None,
        "toolCount": len(allowed_tools),
        "packages": sorted(
            {
                tool.split(".")[1] if tool.startswith("wechat.") and "." in tool else "core"
                for tool in allowed_tools
            }
        ),
        "clientScope": {
            "clientId": ctx.client_id,
            "scopeRevision": ctx.scope_revision,
        },
        "warnings": warnings,
    }


def _list_accounts(_: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    accounts = ctx.filter_allowed_accounts(_list_decrypted_accounts())
    return {
        "status": "success" if accounts else "error",
        "accounts": accounts,
        "count": len(accounts),
        "total": len(accounts),
        "defaultAccount": accounts[0] if accounts else None,
        "message": "" if accounts else "No authorized chat accounts found for this MCP client.",
    }


def _get_account_info(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    account_ctx = resolve_chat_account_context(account)
    account_dir = account_ctx.account_dir
    db_files = list_countable_database_names(account_dir)
    return {
        "status": "success",
        "account": account_dir.name,
        "path": str(account_dir),
        "mode": account_ctx.mode,
        "defaultSource": "decrypted",
        "hasDecryptedDbs": bool(account_ctx.has_decrypted_dbs),
        "dbStoragePath": account_ctx.db_storage_path,
        "wxidDir": account_ctx.wxid_dir,
        "dbKeyPresent": bool(account_ctx.db_key_present),
        "databaseCount": len(db_files),
        "databases": db_files,
        "hasSnsDb": (resolve_account_database_dir(account_dir) / "sns.db").exists(),
        "messageDbCount": len(_iter_message_db_paths(account_dir)),
    }


def _list_contacts(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    keyword = _opt_str(args, "keyword") or _opt_str(args, "query")
    source = _chat_source(args)
    include_friends = _bool(args, "include_friends", True)
    include_groups = _bool(args, "include_groups", True)
    include_officials = _bool(args, "include_officials", True)
    limit = _int(args, "limit", 50, minimum=1, maximum=200)

    query_scope = {
        "op": "wechat.contacts.list_contacts",
        "account": account,
        "source": source,
        "keyword": keyword or "",
        "include_friends": include_friends,
        "include_groups": include_groups,
        "include_officials": include_officials,
    }
    offset = _resolve_offset(args, ctx, query_scope=query_scope)

    contacts_mod = _contacts_router()
    if allowed_convs is not None and len(allowed_convs) == 0:
        return {
            "status": "success",
            "account": account,
            "source": "decrypted",
            "total": 0,
            "counts": contacts_mod._build_counts([]),
            "contacts": [],
            "offset": offset,
            "limit": limit,
            "hasMore": False,
            "nextCursor": None,
        }

    account_dir = _resolve_account_dir(account)
    all_contacts, source_norm = contacts_mod._run_contacts_read(
        source=source,
        read=lambda source_active: contacts_mod._collect_contacts_for_account(
            account_dir=account_dir,
            base_url=ctx.base_url,
            keyword=keyword,
            include_friends=True,
            include_groups=True,
            include_enterprise_friends=True,
            include_enterprise_groups=True,
            include_officials=True,
            include_official_subscriptions=True,
            include_official_services=True,
            include_former_friends=True,
            include_blocked=True,
            source=source_active,
        ),
    )

    if allowed_convs is not None:
        all_contacts = [
            item
            for item in all_contacts
            if str(item.get("username") or "").strip() in allowed_convs
        ]

    contacts = contacts_mod._filter_contacts_by_type(
        all_contacts,
        include_friends=include_friends,
        include_groups=include_groups,
        include_enterprise_friends=None,
        include_enterprise_groups=None,
        include_officials=include_officials,
        include_official_subscriptions=None,
        include_official_services=None,
        include_former_friends=False,
        include_blocked=False,
    )
    total = len(contacts)
    page = contacts[offset : offset + limit]
    has_more = offset + limit < total
    return {
        "status": "success",
        "account": account_dir.name,
        "source": source_norm,
        "total": total,
        "counts": contacts_mod._build_counts(all_contacts),
        "contacts": _clip_deep(page),
        "offset": offset,
        "limit": limit,
        "hasMore": has_more,
        "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
    }


def _resolve_contact(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query")
    if not query:
        raise ValueError("query is required.")
    limit = _int(args, "limit", 10, minimum=1, maximum=50)
    base = _list_contacts({**args, "keyword": query, "offset": 0, "cursor": None, "limit": 200}, ctx)
    candidates = []
    q_lower = query.lower()
    for item in list(base.get("contacts") or []):
        hay = " ".join(str(item.get(k) or "") for k in ("username", "remark", "nickname", "name", "displayName", "alias")).lower()
        score = 0
        if q_lower in hay:
            score += 60
        if hay.startswith(q_lower):
            score += 20
        if str(item.get("username") or "") == query:
            score += 30
        candidates.append({**item, "confidence": min(100, score or 20)})
    candidates.sort(key=lambda x: int(x.get("confidence") or 0), reverse=True)
    candidates = candidates[:limit]
    return {"status": "success", "query": query, "count": len(candidates), "candidates": _clip_deep(candidates, max_items=50)}


def _load_scoped_session_items(
    *,
    account_dir: Path,
    allowed_convs: frozenset[str],
    include_hidden: bool,
    include_official: bool,
    preview: str,
    source: str,
    base_url: str,
) -> tuple[str, list[dict[str, Any]]]:
    chat = _chat_router()
    source_norm = chat._normalize_chat_source(source)
    if not allowed_convs:
        return source_norm, []

    database_dir = resolve_account_database_dir(account_dir)
    contact_db_path = database_dir / "contact.db"
    head_image_db_path = database_dir / "head_image.db"
    session_db_path = database_dir / "session.db"

    where_sql, where_params = _sql_in_clause("username", sorted(allowed_convs))
    sconn = open_sqlite_readonly(session_db_path)
    sconn.row_factory = sqlite3.Row
    try:
        try:
            rows = sconn.execute(
                f"""
                SELECT
                    username,
                    unread_count,
                    is_hidden,
                    summary,
                    draft,
                    last_timestamp,
                    sort_timestamp,
                    last_msg_locald_id,
                    last_msg_type,
                    last_msg_sub_type,
                    last_msg_sender,
                    last_sender_display_name
                FROM SessionTable
                WHERE {where_sql}
                ORDER BY sort_timestamp DESC
                """,
                where_params,
            ).fetchall()
        except sqlite3.OperationalError:
            rows = sconn.execute(
                f"""
                SELECT
                    username,
                    unread_count,
                    is_hidden,
                    summary,
                    draft,
                    last_timestamp,
                    sort_timestamp,
                    last_msg_type,
                    last_msg_sub_type
                FROM SessionTable
                WHERE {where_sql}
                ORDER BY sort_timestamp DESC
                """,
                where_params,
            ).fetchall()
    finally:
        sconn.close()

    filtered: list[Any] = []
    for r in rows:
        username = str(chat._session_row_get(r, "username", "") or "").strip()
        if not username or username not in allowed_convs:
            continue
        if not include_hidden and int((chat._session_row_get(r, "is_hidden", 0) or 0)) == 1:
            continue
        if not chat._should_keep_session(username, include_official=include_official):
            continue
        filtered.append(r)

    if not filtered:
        return source_norm, []

    raw_usernames = [str(chat._session_row_get(r, "username", "") or "").strip() for r in filtered]
    session_last_meta = chat._load_session_last_message_meta(account_dir, raw_usernames)
    top_flags = chat._load_contact_top_flags(contact_db_path, raw_usernames)

    def _to_int(v: Any) -> int:
        try:
            return int(v or 0)
        except Exception:
            return 0

    def _session_sort_key(row: Any) -> tuple[int, int, int, int]:
        uname = str(chat._session_row_get(row, "username", "") or "").strip()
        sort_ts = _to_int(chat._session_row_get(row, "sort_timestamp", 0))
        last_ts = _to_int(chat._session_row_get(row, "last_timestamp", 0))
        latest_meta = session_last_meta.get(uname) or {}
        msg_ts = _to_int(latest_meta.get("create_time"))
        msg_sort_seq = _to_int(latest_meta.get("sort_seq"))
        msg_local_id = _to_int(latest_meta.get("local_id"))
        return (
            1 if bool(top_flags.get(uname, False)) else 0,
            max(sort_ts, last_ts, msg_ts),
            max(msg_sort_seq, sort_ts, last_ts),
            msg_local_id,
        )

    filtered.sort(key=_session_sort_key, reverse=True)
    usernames = [str(chat._session_row_get(r, "username", "") or "").strip() for r in filtered]

    enterprise_groups: set[str] = set()
    group_usernames = [u for u in usernames if u.endswith("@chatroom")]
    if group_usernames and contact_db_path.exists():
        grp_where, grp_params = _sql_in_clause("username_", group_usernames)
        try:
            gconn = open_sqlite_readonly(contact_db_path)
            gconn.row_factory = sqlite3.Row
            try:
                grows = gconn.execute(
                    f"SELECT username_ AS username FROM chat_room_info_detail "
                    f"WHERE (chat_room_status_ & 131072) != 0 AND {grp_where}",
                    grp_params,
                ).fetchall()
            finally:
                gconn.close()
            enterprise_groups = {str(chat._session_row_get(row, "username", "") or "") for row in grows}
        except Exception:
            enterprise_groups = set()

    contact_rows = chat._load_contact_rows(contact_db_path, usernames)
    enterprise_contacts = chat._load_enterprise_contact_info(contact_db_path, usernames)
    local_avatar_usernames = chat._query_head_image_usernames(head_image_db_path, usernames)

    preview_mode = str(preview or "").strip().lower()
    if preview_mode not in {"latest", "index", "session", "db", "none"}:
        preview_mode = "latest"
    if preview_mode == "index":
        preview_mode = "latest"

    last_previews: dict[str, str] = {}
    if preview_mode in {"latest", "db"} and usernames:
        legacy = chat._load_latest_message_previews(account_dir, usernames)
        for u, v in legacy.items():
            if v:
                last_previews[u] = v

    group_sender_display_names = chat._build_group_sender_display_name_map(contact_db_path, last_previews)

    sessions: list[dict[str, Any]] = []
    for r in filtered:
        username = str(r["username"] or "").strip()
        latest_meta = session_last_meta.get(username) or {}
        latest_meta_ts = _to_int(latest_meta.get("create_time"))
        row_sort_ts = _to_int(chat._session_row_get(r, "sort_timestamp", 0))
        row_last_ts = _to_int(chat._session_row_get(r, "last_timestamp", 0))
        latest_meta_preview = str(latest_meta.get("preview") or "").strip()
        c_row = contact_rows.get(username)
        display_name = chat._pick_display_name(c_row, username)
        avatar_url = base_url + chat._avatar_url_unified(
            account_dir=account_dir,
            username=username,
            local_avatar_usernames=local_avatar_usernames,
        )

        last_message = ""
        if preview_mode == "session":
            draft_text = re.sub(r"\s+", " ", _decode_sqlite_text(r["draft"]).strip()).strip()
            if draft_text:
                last_message = f"[草稿] {draft_text}"
            else:
                summary_text = re.sub(r"\s+", " ", _decode_sqlite_text(r["summary"]).strip()).strip()
                last_message = summary_text or chat._infer_last_message_brief(r["last_msg_type"], r["last_msg_sub_type"])
        elif preview_mode in {"latest", "db"}:
            if str(last_previews.get(username) or "").strip():
                last_message = str(last_previews.get(username) or "").strip()
            else:
                summary_text = re.sub(r"\s+", " ", _decode_sqlite_text(r["summary"]).strip()).strip()
                last_message = summary_text or chat._infer_last_message_brief(r["last_msg_type"], r["last_msg_sub_type"])

        if (
            preview_mode != "none"
            and latest_meta_preview
            and latest_meta_ts >= max(row_sort_ts, row_last_ts)
            and (latest_meta_ts > max(row_sort_ts, row_last_ts) or not str(last_message or "").strip())
            and not str(last_message or "").startswith("[草稿]")
        ):
            last_message = latest_meta_preview

        if preview_mode != "none" and not str(last_message or "").startswith("[草稿]"):
            last_msg_type = _to_int(r["last_msg_type"])
            last_msg_sub_type = _to_int(r["last_msg_sub_type"])
            if last_msg_type == 81604378673 or (last_msg_type == 49 and last_msg_sub_type == 19):
                last_message = "[聊天记录]"
            elif last_msg_type == 48:
                text = re.sub(r"\s+", " ", str(last_message or "").strip()).strip()
                text = re.sub(r"^\[location\]", "", text, flags=re.IGNORECASE).strip()
                text = re.sub(r"^\[位置\]", "", text).strip()
                last_message = f"[位置]{text}" if text else "[位置]"

        last_message = chat._normalize_session_preview_text(
            last_message,
            is_group=bool(username.endswith("@chatroom")),
            sender_display_names=group_sender_display_names,
        )

        last_time = chat._format_session_time(max(row_sort_ts, row_last_ts, latest_meta_ts))
        sessions.append(
            {
                "id": username,
                "username": username,
                "name": display_name,
                "avatar": avatar_url,
                "lastMessage": last_message,
                "lastMessageTime": last_time,
                "unreadCount": int(r["unread_count"] or 0),
                "isGroup": bool(username.endswith("@chatroom")),
                "isEnterpriseGroup": username in enterprise_groups,
                "enterpriseName": enterprise_contacts.get(username, {}).get("enterpriseName", ""),
                "isTop": bool(top_flags.get(username, False)),
            }
        )

    return source_norm, sessions


def _list_sessions(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    include_hidden = _bool(args, "include_hidden", False)
    include_official = _bool(args, "include_official", False)
    preview = _str(args, "preview", "latest") or "latest"
    source = _chat_source(args)
    query = (_opt_str(args, "query") or _opt_str(args, "keyword") or "").lower()
    limit = _int(args, "limit", 50, minimum=1, maximum=200)

    query_scope = {
        "op": "wechat.chat.list_sessions",
        "account": account,
        "source": source,
        "query": query,
        "include_hidden": include_hidden,
        "include_official": include_official,
        "preview": preview,
    }
    offset = _resolve_offset(args, ctx, query_scope=query_scope)

    if allowed_convs is not None:
        account_dir = _resolve_account_dir(account)
        source_norm, items = _load_scoped_session_items(
            account_dir=account_dir,
            allowed_convs=allowed_convs,
            include_hidden=include_hidden,
            include_official=include_official,
            preview=preview,
            source=source,
            base_url=ctx.base_url,
        )
        base_meta: dict[str, Any] = {
            "status": "success",
            "account": account_dir.name,
            "source": source_norm,
        }
    else:
        result = _chat_router().list_chat_sessions(
            _request(ctx),
            account=account,
            limit=2000,
            include_hidden=include_hidden,
            include_official=include_official,
            preview=preview,
            source=source,
        )
        items = list(result.get("sessions") or result.get("items") or [])
        base_meta = {k: v for k, v in result.items() if k not in {"sessions", "items", "total"}}

    if query:
        items = [
            item
            for item in items
            if query in " ".join(str(item.get(k) or "") for k in ("username", "name", "remark", "nickname", "displayName", "lastMessage")).lower()
        ]

    total = len(items)
    page = items[offset : offset + limit]
    has_more = offset + limit < total
    return {
        **base_meta,
        "total": total,
        "sessions": _clip_deep(page),
        "offset": offset,
        "limit": limit,
        "hasMore": has_more,
        "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
    }


def _resolve_session(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query")
    if not query:
        raise ValueError("query is required.")
    limit = _int(args, "limit", 10, minimum=1, maximum=50)
    result = _list_sessions({**args, "query": query, "offset": 0, "cursor": None, "limit": 200}, ctx)
    candidates = []
    q_lower = query.lower()
    for item in list(result.get("sessions") or []):
        hay = " ".join(str(item.get(k) or "") for k in ("username", "name", "remark", "nickname", "displayName", "lastMessage")).lower()
        score = 20
        if q_lower in hay:
            score += 60
        if str(item.get("username") or "") == query:
            score += 30
        candidates.append({**item, "confidence": min(100, score)})
    candidates.sort(key=lambda x: int(x.get("confidence") or 0), reverse=True)
    candidates = candidates[:limit]
    return {"status": "success", "query": query, "count": len(candidates), "candidates": _clip_deep(candidates, max_items=50)}


def _list_messages(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username") or _str(args, "session_id"))
    limit = _int(args, "limit", 30, minimum=1, maximum=100)
    order = _str(args, "order", "asc") or "asc"
    render_types = _opt_str(args, "render_types")
    source = _chat_source(args)

    query_scope = {
        "op": "wechat.chat.get_messages",
        "account": account,
        "username": username,
        "order": order,
        "render_types": render_types or "",
        "source": source,
    }
    offset = _resolve_offset(args, ctx, query_scope=query_scope)

    result = _chat_router().list_chat_messages(
        _request(ctx),
        username=username,
        account=account,
        limit=limit,
        offset=offset,
        order=order,
        render_types=render_types,
        source=source,
    )
    has_more = bool(result.get("hasMore")) if isinstance(result, dict) else False
    if isinstance(result, dict):
        result = {
            **result,
            "offset": offset,
            "limit": limit,
            "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
        }
    return _clip_deep(result, max_items=120)


def _search_messages_scoped_fts(
    *,
    ctx: McpToolContext,
    account: str,
    q: str,
    requested_username: Optional[str],
    scoped_usernames: list[str],
    sender: Optional[str],
    session_type: Optional[str],
    limit: int,
    offset: int,
    start_time: Optional[int],
    end_time: Optional[int],
    render_types: Optional[str],
    include_hidden: bool,
    include_official: bool,
    source: str,
    query_scope: dict[str, Any],
) -> dict[str, Any]:
    chat = _chat_router()
    chat._normalize_chat_source(source)
    tokens = _make_search_tokens(q)
    session_type_norm = chat._normalize_session_type(session_type)
    account_dir = _resolve_account_dir(account)
    database_dir = resolve_account_database_dir(account_dir)
    contact_db_path = database_dir / "contact.db"
    head_image_db_path = database_dir / "head_image.db"
    base_url = ctx.base_url
    scope = "conversation" if requested_username else "global"

    if not scoped_usernames:
        return {
            "status": "success",
            "account": account_dir.name,
            "scope": scope,
            "username": requested_username,
            "q": q,
            "tokens": tokens,
            "offset": int(offset),
            "limit": int(limit),
            "baseUrl": base_url,
            "total": 0,
            "totalExact": True,
            "hasMore": False,
            "nextCursor": None,
            "hits": [],
            "source": "decrypted_index",
            "freshness": dict(SNAPSHOT_SEARCH_FRESHNESS),
        }

    index_status = get_chat_search_index_status(account_dir, source="decrypted")
    index = dict(index_status.get("index") or {})
    build = dict(index.get("build") or {})
    index_exists = bool(index.get("exists"))
    index_ready = bool(index.get("ready"))
    build_status = str(build.get("status") or "").strip()

    if (not index_ready) and build_status not in {"building", "error"}:
        start_chat_search_index_build(account_dir, rebuild=bool(index_exists), source="decrypted")
        index_status = get_chat_search_index_status(account_dir, source="decrypted")
        index = dict(index_status.get("index") or {})
        build = dict(index.get("build") or {})
        build_status = str(build.get("status") or "").strip()
        index_ready = bool(index.get("ready"))

    safe_index = _safe_index_summary(index, redact_global=True)
    if build_status == "error":
        return {
            "status": "index_error",
            "account": account_dir.name,
            "q": q,
            "tokens": tokens,
            "scope": scope,
            "username": requested_username,
            "offset": int(offset),
            "limit": int(limit),
            "baseUrl": base_url,
            "total": 0,
            "totalExact": True,
            "hasMore": False,
            "nextCursor": None,
            "hits": [],
            "index": safe_index,
            "message": str(build.get("error") or "Search index build failed."),
        }

    if not index_ready:
        return {
            "status": "index_building",
            "account": account_dir.name,
            "q": q,
            "tokens": tokens,
            "scope": scope,
            "username": requested_username,
            "offset": int(offset),
            "limit": int(limit),
            "baseUrl": base_url,
            "total": 0,
            "totalExact": True,
            "hasMore": False,
            "nextCursor": None,
            "hits": [],
            "index": safe_index,
            "message": "Search index is building. Please retry in a moment.",
        }

    fts_query = _build_fts_query(q)
    if tokens and not fts_query:
        raise HTTPException(status_code=400, detail="Missing q.")

    start_ts = max(0, int(start_time)) if start_time is not None else None
    end_ts = max(0, int(end_time)) if end_time is not None else None
    want_types: Optional[set[str]] = None
    if render_types is not None:
        parts = [p.strip() for p in str(render_types or "").split(",") if p.strip()]
        want_types = {p for p in parts if p} or None

    index_db_path = get_chat_search_index_db_path(account_dir)
    conn = open_sqlite_readonly(index_db_path)
    conn.row_factory = sqlite3.Row
    index_query_mode = "fts"
    try:
        single_char_token = chat._single_char_recent_probe_token(q, tokens)
        if not tokens or chat._should_use_single_char_recent_probe(conn, single_char_token):
            index_query_mode = "single_char_recent_probe" if tokens else "type_filter"
            in_sql, in_params = _sql_in_clause("m.username", scoped_usernames)
            where_parts: list[str] = [in_sql]
            params: list[Any] = list(in_params)
            if tokens:
                where_parts.append("instr(m.text, ?) > 0")
                params.append(single_char_token)
            if session_type_norm == "group":
                where_parts.append("m.username LIKE ?")
                params.append("%@chatroom")
            elif session_type_norm == "single":
                where_parts.append("m.username NOT LIKE ?")
                params.append("%@chatroom")
            if sender:
                where_parts.append("m.sender_username = ?")
                params.append(sender)
            if want_types is not None:
                types_sorted = sorted(want_types)
                where_parts.append(f"m.render_type IN ({','.join(['?'] * len(types_sorted))})")
                params.extend(types_sorted)
            if start_ts is not None:
                where_parts.append("m.create_time >= ?")
                params.append(start_ts)
            if end_ts is not None:
                where_parts.append("m.create_time <= ?")
                params.append(end_ts)
            if not include_hidden:
                where_parts.append("m.is_hidden = 0")
            if not include_official:
                where_parts.append("m.is_official = 0")

            where_sql = " AND ".join(where_parts)
            total = int(
                (
                    conn.execute(
                        f"SELECT COUNT(*) FROM message_meta m JOIN message_fts f ON f.rowid = m.rowid WHERE {where_sql}",
                        params,
                    ).fetchone()
                    or [0]
                )[0]
                or 0
            )
            rows = conn.execute(
                f"""
                SELECT
                    f.username,
                    f.db_stem,
                    f.table_name,
                    f.local_id,
                    f.payload_json,
                    f.render_type,
                    f.create_time,
                    f.sort_seq,
                    f.server_id,
                    f.local_type,
                    f.sender_username
                FROM message_meta m
                JOIN message_fts f ON f.rowid = m.rowid
                WHERE {where_sql}
                ORDER BY
                    m.create_time DESC,
                    m.sort_seq DESC,
                    m.local_id DESC, m.rowid DESC
                LIMIT ? OFFSET ?
                """,
                params + [int(limit), int(offset)],
            ).fetchall()
        else:
            in_sql, in_params = _sql_in_clause("username", scoped_usernames)
            where_parts = ["message_fts MATCH ?", in_sql]
            params = [fts_query, *in_params]
            if session_type_norm == "group":
                where_parts.append("username LIKE ?")
                params.append("%@chatroom")
            elif session_type_norm == "single":
                where_parts.append("username NOT LIKE ?")
                params.append("%@chatroom")
            if sender:
                where_parts.append("sender_username = ?")
                params.append(sender)
            if want_types is not None:
                types_sorted = sorted(want_types)
                where_parts.append(f"render_type IN ({','.join(['?'] * len(types_sorted))})")
                params.extend(types_sorted)
            if start_ts is not None:
                where_parts.append("CAST(create_time AS INTEGER) >= ?")
                params.append(start_ts)
            if end_ts is not None:
                where_parts.append("CAST(create_time AS INTEGER) <= ?")
                params.append(end_ts)
            if not include_hidden:
                where_parts.append("CAST(is_hidden AS INTEGER) = 0")
            if not include_official:
                where_parts.append("CAST(is_official AS INTEGER) = 0")

            where_sql = " AND ".join(where_parts)
            total = int(
                (conn.execute(f"SELECT COUNT(*) FROM message_fts WHERE {where_sql}", params).fetchone() or [0])[0] or 0
            )
            rows = conn.execute(
                f"""
                SELECT
                    username,
                    db_stem,
                    table_name,
                    local_id,
                    payload_json,
                    render_type,
                    create_time,
                    sort_seq,
                    server_id,
                    local_type,
                    sender_username
                FROM message_fts
                WHERE {where_sql}
                ORDER BY
                    CAST(create_time AS INTEGER) DESC,
                    CAST(sort_seq AS INTEGER) DESC,
                    CAST(local_id AS INTEGER) DESC, rowid DESC
                LIMIT ? OFFSET ?
                """,
                params + [int(limit), int(offset)],
            ).fetchall()
    finally:
        conn.close()

    scoped_set = set(scoped_usernames)
    db_paths = _iter_message_db_paths(account_dir)
    stem_to_path = {p.stem: p for p in db_paths}
    groups: dict[tuple[Path, str, str], list[int]] = {}
    ordered_keys: list[tuple[Any, str, str, int]] = []
    hit_by_key: dict[tuple[Any, str, str, int], dict[str, Any]] = {}

    for r in rows:
        conv_username = str(r["username"] or "").strip()
        if conv_username not in scoped_set:
            continue
        db_stem = str(r["db_stem"] or "").strip()
        table_name = str(r["table_name"] or "").strip()
        local_id = int(r["local_id"] or 0)
        if not conv_username or not db_stem or not table_name or local_id <= 0:
            continue
        db_path = stem_to_path.get(db_stem)
        if db_path is None:
            payload_str = str(r["payload_json"] if "payload_json" in r.keys() else "")
            if payload_str:
                try:
                    payload_hit = json.loads(payload_str)
                    payload_hit.setdefault("conversationUsername", conv_username)
                    payload_hit.setdefault("username", conv_username)
                    snippet_src = (
                        str(payload_hit.get("content") or "").strip()
                        or str(payload_hit.get("title") or "").strip()
                    )
                    payload_hit["snippet"] = _make_snippet(snippet_src, tokens)
                    key4 = (Path(db_stem), table_name, conv_username, local_id)
                    hit_by_key[key4] = payload_hit
                    ordered_keys.append(key4)
                except Exception:
                    pass
            continue
        key4 = (db_path, table_name, conv_username, local_id)
        groups.setdefault((db_path, table_name, conv_username), []).append(local_id)
        ordered_keys.append(key4)

    self_username = resolve_account_username(account_dir)
    for (db_path, table_name, conv_username), local_ids in groups.items():
        uniq_local_ids = list(dict.fromkeys(int(x) for x in local_ids if int(x) > 0))
        if not uniq_local_ids:
            continue
        msg_conn = open_sqlite_readonly(db_path)
        msg_conn.row_factory = sqlite3.Row
        msg_conn.text_factory = bytes
        try:
            my_rowid, matched_self_username = resolve_message_self_rowid(msg_conn, account_dir)
            db_self_username = matched_self_username or self_username
            placeholders = ",".join(["?"] * len(uniq_local_ids))
            quoted_table = _quote_ident(table_name)
            sql_with_join = (
                "SELECT m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, "
                "m.message_content, m.compress_content, n.user_name AS sender_username "
                f"FROM {quoted_table} m LEFT JOIN Name2Id n ON m.real_sender_id = n.rowid "
                f"WHERE m.local_id IN ({placeholders})"
            )
            sql_no_join = (
                "SELECT m.local_id, m.server_id, m.local_type, m.sort_seq, m.real_sender_id, m.create_time, "
                "m.message_content, m.compress_content, '' AS sender_username "
                f"FROM {quoted_table} m WHERE m.local_id IN ({placeholders})"
            )
            try:
                try:
                    msg_rows = msg_conn.execute(sql_with_join, uniq_local_ids).fetchall()
                except Exception:
                    msg_rows = msg_conn.execute(sql_no_join, uniq_local_ids).fetchall()
            except Exception:
                continue

            is_group = bool(conv_username.endswith("@chatroom"))
            for rr in msg_rows:
                lid = int(rr["local_id"] or 0)
                if lid <= 0:
                    continue
                try:
                    hit = chat._row_to_search_hit(
                        rr,
                        db_path=db_path,
                        table_name=table_name,
                        username=conv_username,
                        account_dir=account_dir,
                        is_group=is_group,
                        my_rowid=my_rowid,
                        self_username=db_self_username,
                    )
                except Exception:
                    continue
                hay_items = [
                    str(hit.get("content") or ""),
                    str(hit.get("title") or ""),
                    str(hit.get("url") or ""),
                    str(hit.get("quoteTitle") or ""),
                    str(hit.get("quoteContent") or ""),
                    str(hit.get("amount") or ""),
                ]
                snippet_src = (
                    str(hit.get("content") or "").strip()
                    or str(hit.get("title") or "").strip()
                    or "\n".join(x for x in hay_items if x.strip())
                )
                hit["snippet"] = _make_snippet(snippet_src, tokens)
                hit_by_key[(db_path, table_name, conv_username, lid)] = hit
        finally:
            msg_conn.close()

    hits = [hit_by_key[k] for k in ordered_keys if k in hit_by_key]
    if hits:
        system_usernames = [
            str(chat._extract_chatroom_top_message_metadata(str(x.get("_rawText") or "")).get("operatorUsername") or "").strip()
            for x in hits
            if int(x.get("type") or 0) == 10000
        ]
        uniq_contacts = list(
            dict.fromkeys(
                [str(x.get("username") or "") for x in hits]
                + [str(x.get("senderUsername") or "") for x in hits]
                + system_usernames
            )
        )
        contact_rows = chat._load_contact_rows(contact_db_path, uniq_contacts)
        local_avatar_usernames = chat._query_head_image_usernames(head_image_db_path, uniq_contacts)
        group_senders_by_room: dict[str, list[str]] = {}
        for h in hits:
            cu = str(h.get("username") or "").strip()
            su = str(h.get("senderUsername") or "").strip()
            if cu.endswith("@chatroom") and su:
                group_senders_by_room.setdefault(cu, []).append(su)
        group_nickname_cache = {
            cu: chat._load_group_nickname_map(
                account_dir=account_dir,
                contact_db_path=contact_db_path,
                chatroom_id=cu,
                sender_usernames=senders,
            )
            for cu, senders in group_senders_by_room.items()
        }
        for h in hits:
            cu = str(h.get("username") or "").strip()
            su = str(h.get("senderUsername") or "").strip()
            h["conversationName"] = chat._pick_display_name(contact_rows.get(cu), cu) if cu else ""
            h["conversationAvatar"] = base_url + chat._avatar_url_unified(
                account_dir=account_dir,
                username=cu,
                local_avatar_usernames=local_avatar_usernames,
            )
            if su:
                h["senderDisplayName"] = chat._resolve_sender_display_name(
                    sender_username=su,
                    sender_contact_rows=contact_rows,
                    group_nicknames=group_nickname_cache.get(cu, {}),
                )
                h["senderAvatar"] = base_url + chat._avatar_url_unified(
                    account_dir=account_dir,
                    username=su,
                    local_avatar_usernames=local_avatar_usernames,
                )
            chat._postprocess_special_message_content(message=h, sender_contact_rows=contact_rows)

        rev_map = get_revoked_messages_map(account_dir, requested_username)
        for h in hits:
            h["isRevoked"] = False
            h.pop("revokeTime", None)
            if int(h.get("type") or 0) == 10000 or h.get("renderType") == "system":
                continue
            sid = str(h.get("serverIdStr") or h.get("serverId") or "").strip()
            lid = int(h.get("localId") or 0)
            conv = str(h.get("conversationUsername") or h.get("username") or requested_username or "").strip()
            m = None
            if sid and sid != "0":
                m = rev_map.get(f"server:{sid}")
            elif lid > 0 and conv:
                source_db, source_table = str(h.get("db") or ""), str(h.get("table") or "")
                if source_db and source_table:
                    m = rev_map.get(f"local:{conv}:{source_db}:{source_table}:{lid}")
                elif not source_db and not source_table:
                    m = rev_map.get(f"local:{conv}:{lid}")
                if m is not None and str(m.get("server_id") or "0").strip() != "0":
                    m = None
            if m is not None:
                h["isRevoked"] = True
                h["revokeTime"] = int(m.get("revoke_time") or h.get("createTime") or 0)

    has_more = (int(offset) + len(hits)) < int(total)
    return {
        "status": "success",
        "account": account_dir.name,
        "scope": scope,
        "username": requested_username,
        "q": q,
        "tokens": tokens,
        "offset": int(offset),
        "limit": int(limit),
        "baseUrl": base_url,
        "total": int(total),
        "totalExact": True,
        "hasMore": has_more,
        "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=int(offset) + int(limit), query_scope=query_scope),
        "index": safe_index,
        "indexQueryMode": index_query_mode,
        "hits": hits,
        "source": "decrypted_index",
        "freshness": dict(SNAPSHOT_SEARCH_FRESHNESS),
    }


async def _search_messages(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query") or _str(args, "q")
    if not query:
        raise ValueError("query is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    requested_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    allowed_convs = ctx.allowed_conversations_for(account)
    if requested_username:
        requested_username = ctx.require_conversation_allowed(account, requested_username)

    sender = _opt_str(args, "sender")
    session_type = _opt_str(args, "session_type")
    limit = _int(args, "limit", 20, minimum=1, maximum=100)
    start_time = _opt_int(args, "start_time")
    end_time = _opt_int(args, "end_time")
    render_types = _opt_str(args, "render_types")
    include_hidden = _bool(args, "include_hidden", False)
    include_official = _bool(args, "include_official", False)
    source = _chat_source(args)

    query_scope = {
        "op": "wechat.chat.search_messages",
        "account": account,
        "q": query,
        "username": requested_username or "",
        "sender": sender or "",
        "session_type": session_type or "",
        "start_time": start_time,
        "end_time": end_time,
        "render_types": render_types or "",
        "include_hidden": include_hidden,
        "include_official": include_official,
        "source": source,
    }
    offset = _resolve_offset(args, ctx, query_scope=query_scope)

    if allowed_convs is not None:
        scoped_usernames = [requested_username] if requested_username else sorted(allowed_convs)
        result = _search_messages_scoped_fts(
            ctx=ctx,
            account=account,
            q=query,
            requested_username=requested_username,
            scoped_usernames=scoped_usernames,
            sender=sender,
            session_type=session_type,
            limit=limit,
            offset=offset,
            start_time=start_time,
            end_time=end_time,
            render_types=render_types,
            include_hidden=include_hidden,
            include_official=include_official,
            source=source,
            query_scope=query_scope,
        )
        return _clip_deep(result, max_items=80)

    result = await _chat_router().search_chat_messages(
        _request(ctx),
        q=query,
        account=account,
        username=requested_username,
        sender=sender,
        session_type=session_type,
        limit=limit,
        offset=offset,
        start_time=start_time,
        end_time=end_time,
        render_types=render_types,
        include_hidden=include_hidden,
        include_official=include_official,
        source=source,
    )
    if isinstance(result, dict):
        result.setdefault("source", "decrypted_index")
        if str(result.get("source") or "") == "decrypted_index":
            result.setdefault("freshness", dict(SNAPSHOT_SEARCH_FRESHNESS))
        has_more = bool(result.get("hasMore"))
        result["nextCursor"] = _seal_next_cursor(
            ctx,
            has_more=has_more,
            next_offset=offset + limit,
            query_scope=query_scope,
        )
    return _clip_deep(result, max_items=80)


async def _search_index_senders(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    requested_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    allowed_convs = ctx.allowed_conversations_for(account)
    if requested_username:
        requested_username = ctx.require_conversation_allowed(account, requested_username)

    session_type = _opt_str(args, "session_type")
    message_q = _opt_str(args, "message_q") or _opt_str(args, "query")
    limit = _int(args, "limit", 200, minimum=1, maximum=2000)
    sender_q = _opt_str(args, "sender_q") or _opt_str(args, "q")
    start_time = _opt_int(args, "start_time")
    end_time = _opt_int(args, "end_time")
    render_types = _opt_str(args, "render_types")
    include_hidden = _bool(args, "include_hidden", False)
    include_official = _bool(args, "include_official", False)
    source = _chat_source(args)

    if allowed_convs is not None:
        scoped_usernames = [requested_username] if requested_username else sorted(allowed_convs)
        account_dir = _resolve_account_dir(account)
        scope = "conversation" if requested_username else "global"
        if not scoped_usernames:
            return {
                "status": "success",
                "account": account_dir.name,
                "username": requested_username,
                "scope": scope,
                "senders": [],
                "source": "decrypted_index",
                "freshness": dict(SNAPSHOT_SEARCH_FRESHNESS),
            }

        chat = _chat_router()
        source_requested = chat._normalize_chat_source(source)
        session_type_norm = chat._normalize_session_type(session_type)
        index_status = get_chat_search_index_status(account_dir, source=source_requested)
        index = dict(index_status.get("index") or {})
        build = dict(index.get("build") or {})
        index_exists = bool(index.get("exists"))
        index_ready = bool(index.get("ready"))
        build_status = str(build.get("status") or "").strip()

        if (not index_ready) and build_status not in {"building", "error"}:
            start_chat_search_index_build(account_dir, rebuild=bool(index_exists), source=source_requested)
            index_status = get_chat_search_index_status(account_dir, source=source_requested)
            index = dict(index_status.get("index") or {})
            build = dict(index.get("build") or {})
            build_status = str(build.get("status") or "").strip()
            index_ready = bool(index.get("ready"))

        safe_index = _safe_index_summary(index, redact_global=True)
        if build_status == "error":
            return {
                "status": "index_error",
                "account": account_dir.name,
                "username": requested_username,
                "scope": scope,
                "senders": [],
                "index": safe_index,
                "message": str(build.get("error") or "Search index build failed."),
            }
        if not index_ready:
            return {
                "status": "index_building",
                "account": account_dir.name,
                "username": requested_username,
                "scope": scope,
                "senders": [],
                "index": safe_index,
                "message": "Search index is building. Please retry in a moment.",
            }

        index_db_path = get_chat_search_index_db_path(account_dir)
        conn = open_sqlite_readonly(index_db_path)
        conn.row_factory = sqlite3.Row
        try:
            in_sql, in_params = _sql_in_clause("username", scoped_usernames)
            where_parts: list[str] = ["sender_username <> ''", in_sql]
            params: list[Any] = list(in_params)
            if message_q is not None:
                fts_query = _build_fts_query(message_q)
                if fts_query:
                    where_parts.insert(0, "message_fts MATCH ?")
                    params.insert(0, fts_query)
            if session_type_norm == "group":
                where_parts.append("username LIKE ?")
                params.append("%@chatroom")
            elif session_type_norm == "single":
                where_parts.append("username NOT LIKE ?")
                params.append("%@chatroom")
            if sender_q is not None:
                where_parts.append("sender_username LIKE ?")
                params.append(f"%{sender_q}%")
            if render_types is not None:
                parts = [p.strip() for p in str(render_types or "").split(",") if p.strip()]
                if parts:
                    types_sorted = sorted(set(parts))
                    where_parts.append(f"render_type IN ({','.join(['?'] * len(types_sorted))})")
                    params.extend(types_sorted)
            if start_time is not None:
                where_parts.append("CAST(create_time AS INTEGER) >= ?")
                params.append(max(0, int(start_time)))
            if end_time is not None:
                where_parts.append("CAST(create_time AS INTEGER) <= ?")
                params.append(max(0, int(end_time)))
            if not include_hidden:
                where_parts.append("CAST(is_hidden AS INTEGER) = 0")
            if not include_official:
                where_parts.append("CAST(is_official AS INTEGER) = 0")

            where_sql = " AND ".join(where_parts)
            rows = conn.execute(
                f"""
                SELECT sender_username AS sender_username, COUNT(*) AS c
                FROM message_fts
                WHERE {where_sql}
                GROUP BY sender_username
                ORDER BY c DESC, sender_username ASC
                LIMIT ?
                """,
                params + [int(limit)],
            ).fetchall()
        finally:
            conn.close()

        sender_usernames = [str(r["sender_username"] or "").strip() for r in rows if r and r["sender_username"]]
        database_dir = resolve_account_database_dir(account_dir)
        contact_rows = chat._load_contact_rows(database_dir / "contact.db", sender_usernames)
        local_sender_avatars = chat._query_head_image_usernames(database_dir / "head_image.db", sender_usernames)
        senders = []
        for r in rows:
            su = str(r["sender_username"] or "").strip()
            if not su:
                continue
            row = contact_rows.get(su)
            senders.append(
                {
                    "username": su,
                    "displayName": chat._pick_display_name(row, su) if row is not None else su,
                    "avatar": chat._avatar_url_unified(
                        account_dir=account_dir,
                        username=su,
                        local_avatar_usernames=local_sender_avatars,
                    ),
                    "count": int(r["c"] or 0),
                }
            )
        return _clip_deep(
            {
                "status": "success",
                "account": account_dir.name,
                "username": requested_username,
                "scope": scope,
                "senders": senders,
                "index": safe_index,
                "source": "decrypted_index",
                "freshness": dict(SNAPSHOT_SEARCH_FRESHNESS),
            },
            max_items=120,
        )

    result = await _chat_router().chat_search_index_senders(
        account=account,
        username=requested_username,
        session_type=session_type,
        message_q=message_q,
        limit=limit,
        q=sender_q,
        start_time=start_time,
        end_time=end_time,
        render_types=render_types,
        include_hidden=include_hidden,
        include_official=include_official,
        source=source,
    )
    if isinstance(result, dict):
        result.setdefault("source", "decrypted_index")
        if str(result.get("source") or "") == "decrypted_index":
            result.setdefault("freshness", dict(SNAPSHOT_SEARCH_FRESHNESS))
    return _clip_deep(result, max_items=120)


async def _messages_around(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username") or _str(args, "session_id"))
    anchor_id = _str(args, "anchor_id") or _str(args, "message_id")
    if not anchor_id:
        raise ValueError("username and anchor_id are required.")
    _verify_anchor_id_belongs_to_username(_resolve_account_dir(account), username, anchor_id)
    return await _chat_router().get_chat_messages_around(
        _request(ctx),
        username=username,
        anchor_id=anchor_id,
        account=account,
        before=_int(args, "before", 10, minimum=0, maximum=50),
        after=_int(args, "after", 10, minimum=0, maximum=50),
        source=_chat_source(args),
    )


def _message_anchor(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username"))
    return _chat_router().get_chat_message_anchor(
        username=username,
        kind=_str(args, "kind", "day"),
        account=account,
        date=_opt_str(args, "date"),
        source=_chat_source(args),
    )


def _message_daily_counts(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username"))
    return _chat_router().get_chat_message_daily_counts(
        username=username,
        year=_int(args, "year"),
        month=_int(args, "month"),
        account=account,
        source=_chat_source(args),
    )


def _message_raw(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username"))
    message_id = _str(args, "message_id")
    if not message_id:
        raise ValueError("message_id is required.")
    account_dir = _resolve_account_dir(account)
    _verify_message_id_belongs_to_username(account_dir, username, message_id)
    return _clip_deep(
        _chat_router().get_chat_message_raw(
            account=account,
            username=username,
            message_id=message_id,
        ),
        max_string=1600,
        max_items=120,
    )


def _resolve_appmsg_in_scoped_tables(
    *,
    account_dir: Path,
    server_id: int,
    allowed_conversations: Sequence[str],
    base_url: str,
    require_chat_history: bool,
) -> dict[str, Any]:
    found_appmsg = False
    for db_path in _iter_message_db_paths(account_dir):
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite_readonly(db_path)
            conn.row_factory = sqlite3.Row
            conn.text_factory = bytes
            for table_name in _resolve_allowed_table_names_in_conn(conn, allowed_conversations):
                quoted = _quote_ident(table_name)
                try:
                    row = conn.execute(
                        f"""
                        SELECT local_id, server_id, local_type, create_time, message_content, compress_content
                        FROM {quoted}
                        WHERE server_id = ? AND (local_type & 4294967295) = 49
                        LIMIT 1
                        """,
                        (int(server_id),),
                    ).fetchone()
                except Exception:
                    row = None
                if row is None:
                    continue
                found_appmsg = True
                raw_text = _decode_message_content(row["compress_content"], row["message_content"]).strip()
                if not raw_text:
                    continue
                parsed = _parse_app_message(raw_text)
                if not isinstance(parsed, dict):
                    continue
                if require_chat_history:
                    if str(parsed.get("renderType") or "") != "chatHistory":
                        continue
                    record_item = str(parsed.get("recordItem") or "").strip()
                    if not record_item:
                        continue
                    return {
                        "status": "success",
                        "serverId": int(server_id),
                        "title": str(parsed.get("title") or "").strip(),
                        "content": str(parsed.get("content") or "").strip(),
                        "recordItem": record_item,
                        "baseUrl": base_url,
                    }
                return {
                    "status": "success",
                    "serverId": int(server_id),
                    "renderType": str(parsed.get("renderType") or "text"),
                    "title": str(parsed.get("title") or "").strip(),
                    "content": str(parsed.get("content") or "").strip(),
                    "url": str(parsed.get("url") or "").strip(),
                    "thumbUrl": str(parsed.get("thumbUrl") or "").strip(),
                    "coverUrl": str(parsed.get("coverUrl") or "").strip(),
                    "from": str(parsed.get("from") or "").strip(),
                    "fromUsername": str(parsed.get("fromUsername") or "").strip(),
                    "linkType": str(parsed.get("linkType") or "").strip(),
                    "linkStyle": str(parsed.get("linkStyle") or "").strip(),
                    "objectId": str(parsed.get("objectId") or "").strip(),
                    "objectNonceId": str(parsed.get("objectNonceId") or "").strip(),
                    "size": str(parsed.get("size") or "").strip(),
                    "baseUrl": base_url,
                }
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    if found_appmsg:
        detail = "Target message is not a chat history." if require_chat_history else "App message decode failed."
        raise HTTPException(status_code=404, detail=detail)
    raise HTTPException(status_code=404, detail="Message not found for server_id.")


async def _resolve_chat_history(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    server_id = _opt_int(args, "server_id")
    if not server_id:
        raise ValueError("server_id is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    req_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if req_username:
        req_username = ctx.require_conversation_allowed(account, req_username)
    if allowed_convs is not None:
        targets = [req_username] if req_username else sorted(allowed_convs)
        return _resolve_appmsg_in_scoped_tables(
            account_dir=_resolve_account_dir(account),
            server_id=max(1, int(server_id)),
            allowed_conversations=targets,
            base_url=ctx.base_url,
            require_chat_history=True,
        )
    return await _chat_router().resolve_nested_chat_history(
        _request(ctx),
        server_id=max(1, int(server_id)),
        account=account,
    )


async def _resolve_app_message(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    server_id = _opt_int(args, "server_id")
    if not server_id:
        raise ValueError("server_id is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    req_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if req_username:
        req_username = ctx.require_conversation_allowed(account, req_username)
    if allowed_convs is not None:
        targets = [req_username] if req_username else sorted(allowed_convs)
        return _resolve_appmsg_in_scoped_tables(
            account_dir=_resolve_account_dir(account),
            server_id=max(1, int(server_id)),
            allowed_conversations=targets,
            base_url=ctx.base_url,
            require_chat_history=False,
        )
    return await _chat_router().resolve_app_message(
        _request(ctx),
        server_id=max(1, int(server_id)),
        account=account,
    )


def _sns_self_info(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    ctx.require_account_wide_scope(account, feature="wechat.moments.get_self_info")
    return _sns_router().api_sns_self_info(account=account, source="auto")


def _sns_timeline(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    requested_users = _list_str(args, "usernames")
    keyword = _opt_str(args, "keyword") or _opt_str(args, "query")
    limit = _int(args, "limit", 10, minimum=1, maximum=50)

    if allowed_convs is not None:
        if requested_users:
            for u in requested_users:
                ctx.require_conversation_allowed(account, u)
            effective_users = requested_users
        else:
            effective_users = sorted(allowed_convs)
    else:
        effective_users = requested_users

    query_scope = {
        "op": "wechat.moments.list_timeline",
        "account": account,
        "usernames": sorted(effective_users),
        "keyword": keyword or "",
    }
    offset = _resolve_offset(args, ctx, query_scope=query_scope)

    if allowed_convs is not None and not effective_users:
        return {
            "status": "success",
            "account": account,
            "timeline": [],
            "count": 0,
            "offset": offset,
            "limit": limit,
            "hasMore": False,
            "nextCursor": None,
        }

    result = _sns_router().list_sns_timeline(
        account=account,
        limit=limit,
        offset=offset,
        usernames=",".join(effective_users) if effective_users else None,
        keyword=keyword,
        source="auto",
    )
    if isinstance(result, dict):
        has_more = bool(result.get("hasMore"))
        result = {
            **result,
            "offset": offset,
            "limit": limit,
            "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
        }
    return _clip_deep(result, max_items=80)


def _sns_users(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    keyword = _opt_str(args, "keyword") or _opt_str(args, "query")
    limit = _int(args, "limit", 50, minimum=1, maximum=500)
    if allowed_convs is not None and len(allowed_convs) == 0:
        return {"items": [], "count": 0, "limit": limit}

    result = _sns_router().list_sns_users(
        account=account,
        keyword=keyword,
        limit=5000 if allowed_convs is not None else limit,
    )
    if allowed_convs is not None and isinstance(result, dict):
        items = [
            item
            for item in list(result.get("items") or [])
            if str(item.get("username") or "").strip() in allowed_convs
        ]
        page = items[:limit]
        result = {**result, "items": page, "count": len(page), "total": len(items), "limit": limit}
    return _clip_deep(result, max_items=100)


def _sns_media_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    post_id = _opt_str(args, "post_id") or _opt_str(args, "tid")
    if allowed_convs is not None:
        if not post_id or not _verify_sns_post_in_conversations(_resolve_account_dir(account), post_id, allowed_convs):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Moments media resource is outside this MCP client's authorized scope.",
                {"code": "mcp_conversation_forbidden", "account": account},
            )
    params = {
        k: v
        for k, v in {
            "account": account,
            "post_id": post_id,
            "media_id": _opt_str(args, "media_id"),
            "create_time": _opt_int(args, "create_time"),
            "width": _opt_int(args, "width"),
            "height": _opt_int(args, "height"),
            "total_size": _opt_int(args, "total_size"),
            "idx": _opt_int(args, "idx"),
            "post_type": _opt_int(args, "post_type"),
            "media_type": _opt_int(args, "media_type"),
            "md5": _opt_str(args, "md5"),
            "token": _opt_str(args, "token"),
            "url": _opt_str(args, "url"),
            "key": _opt_str(args, "key"),
        }.items()
        if v not in (None, "")
    }
    query = urlencode(params)
    return {"status": "success", "url": _download_url(ctx, f"/api/sns/media?{query}"), "params": params}


def _sns_article_thumb_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    _ = ctx.client_id
    url = _str(args, "url")
    if not url:
        raise ValueError("url is required.")
    query = urlencode({"url": url})
    return {"status": "success", "url": _download_url(ctx, f"/api/sns/article_thumb?{query}"), "params": {"url": url}}


def _sns_video_remote_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    ctx.require_account_wide_scope(account, feature="wechat.moments.get_remote_video_url")
    params = {
        k: v
        for k, v in {
            "account": account,
            "url": _opt_str(args, "url"),
            "token": _opt_str(args, "token"),
            "key": _opt_str(args, "key"),
        }.items()
        if v not in (None, "")
    }
    query = urlencode(params)
    return {"status": "success", "url": _download_url(ctx, f"/api/sns/video_remote?{query}"), "params": params}


def _sns_video_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    post_id = _opt_str(args, "post_id") or _opt_str(args, "tid")
    if allowed_convs is not None:
        if not post_id or not _verify_sns_post_in_conversations(_resolve_account_dir(account), post_id, allowed_convs):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Moments video resource is outside this MCP client's authorized scope.",
                {"code": "mcp_conversation_forbidden", "account": account},
            )
    params = {
        k: v
        for k, v in {
            "account": account,
            "post_id": post_id,
            "media_id": _opt_str(args, "media_id"),
        }.items()
        if v not in (None, "")
    }
    query = urlencode(params)
    return {"status": "success", "url": _download_url(ctx, f"/api/sns/video?{query}"), "params": params}


def _biz_accounts(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    if allowed_convs is not None and len(allowed_convs) == 0:
        return {"status": "success", "source": "decrypted", "total": 0, "data": []}
    result = _biz_router().get_biz_account_list(account=account)
    if allowed_convs is not None and isinstance(result, dict):
        filtered = [
            item
            for item in list(result.get("data") or [])
            if str(item.get("username") or "").strip() in allowed_convs
        ]
        result = {**result, "total": len(filtered), "data": filtered}
    return _clip_deep(result, max_items=100)


def _biz_messages(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username"))
    limit = _int(args, "limit", 30, minimum=1, maximum=100)
    query_scope = {"op": "wechat.biz.get_messages", "account": account, "username": username}
    offset = _resolve_offset(args, ctx, query_scope=query_scope)
    result = _biz_router().get_biz_messages(
        username=username,
        account=account,
        limit=limit,
        offset=offset,
    )
    if isinstance(result, dict):
        has_more = bool(result.get("hasMore") or result.get("has_more"))
        result = {
            **result,
            "offset": offset,
            "limit": limit,
            "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
        }
    return _clip_deep(result, max_items=100)


def _pay_records(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    ctx.require_conversation_allowed(account, WECHAT_PAY_USERNAME)
    limit = _int(args, "limit", 30, minimum=1, maximum=100)
    query_scope = {"op": "wechat.biz.get_pay_records", "account": account}
    offset = _resolve_offset(args, ctx, query_scope=query_scope)
    result = _biz_router().get_wechat_pay_records(
        account=account,
        limit=limit,
        offset=offset,
    )
    if isinstance(result, dict):
        has_more = bool(result.get("hasMore") or result.get("has_more"))
        result = {
            **result,
            "offset": offset,
            "limit": limit,
            "nextCursor": _seal_next_cursor(ctx, has_more=has_more, next_offset=offset + limit, query_scope=query_scope),
        }
    return _clip_deep(result, max_items=100)


def _resolve_wrapped_account_dir(args: dict[str, Any], ctx: McpToolContext | None, *, feature: str) -> Path:
    if ctx is not None:
        account = ctx.resolve_allowed_account(_account_arg(args))
        ctx.require_account_wide_scope(account, feature=feature)
        return _resolve_account_dir(account)
    return _resolve_account_dir(_account_arg(args))


def _wrapped_meta(args: dict[str, Any], ctx: McpToolContext | None) -> dict[str, Any]:
    svc = _wrapped_service()
    account_dir = _resolve_wrapped_account_dir(args, ctx, feature="wechat.analytics.get_wrapped_meta")
    with report_scope(account_dir) as settings:
        year = _wrapped_cache_year(account_dir, _opt_int(args, "year"), svc)
        return {
            **settings.identity(),
            "status": "success",
            "account": account_dir.name,
            "year": year,
            "scope": "global",
            "cacheOnly": True,
            "availableYears": _wrapped_available_cache_years(account_dir, svc),
            "cards": [dict(c) for c in svc._WRAPPED_CARD_MANIFEST],
        }


def _wrapped_card(args: dict[str, Any], ctx: McpToolContext | None) -> dict[str, Any]:
    svc = _wrapped_service()
    account_dir = _resolve_wrapped_account_dir(args, ctx, feature="wechat.analytics.get_wrapped_card")
    with report_scope(account_dir) as settings:
        year = _wrapped_cache_year(account_dir, _opt_int(args, "year"), svc)
        card_id = _int(args, "card_id", minimum=0)
        card = _read_wrapped_card_cache(account_dir, year, card_id, svc)
        if card is None:
            return _wrapped_cache_missing(account_dir, year, f"card {card_id}", svc)
        return _clip_deep({**card, **settings.identity()}, max_items=80)


def _wrapped_annual(args: dict[str, Any], ctx: McpToolContext | None) -> dict[str, Any]:
    svc = _wrapped_service()
    account_dir = _resolve_wrapped_account_dir(args, ctx, feature="wechat.analytics.get_wrapped_annual")
    with report_scope(account_dir) as settings:
        year = _wrapped_cache_year(account_dir, _opt_int(args, "year"), svc)
        payload = _read_json_file(_wrapped_full_cache_path(account_dir, year, svc))
        if not isinstance(payload, dict):
            return _wrapped_cache_missing(account_dir, year, "annual wrapped data", svc)
        payload = {**payload, **settings.identity(), "cached": True, "cacheOnly": True, "availableYears": _wrapped_available_cache_years(account_dir, svc)}
        return _clip_deep(payload, max_items=80)


def _wrapped_cache_dir_readonly(account_dir: Any) -> Any:
    from ..wrapped.storage import wrapped_cache_root

    return wrapped_cache_root(account_dir)


def _wrapped_full_cache_path(account_dir: Any, year: int, svc: Any) -> Any:
    version = svc._CACHE_VERSION
    upto = svc._IMPLEMENTED_UPTO_ID
    return _wrapped_cache_dir_readonly(account_dir) / f"global_{int(year)}_upto_{upto}_v{version}.json"


def _wrapped_card_cache_path(account_dir: Any, year: int, card_id: int, svc: Any) -> Any:
    version = svc._CACHE_VERSION
    return _wrapped_cache_dir_readonly(account_dir) / f"global_{int(year)}_card_{int(card_id)}_v{version}.json"


def _read_json_file(path: Any) -> Any:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot read Wrapped cache {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"Wrapped cache {path} must contain a JSON object")
    return value


def _wrapped_available_cache_years(account_dir: Any, svc: Any) -> list[int]:
    cache_dir = _wrapped_cache_dir_readonly(account_dir)
    if not cache_dir.exists() or not cache_dir.is_dir():
        return []
    version = svc._CACHE_VERSION
    upto = svc._IMPLEMENTED_UPTO_ID
    years: set[int] = set()
    patterns = [
        f"global_*_upto_{upto}_v{version}.json",
        f"global_*_card_*_v{version}.json",
    ]
    for pattern in patterns:
        for path in cache_dir.glob(pattern):
            parts = str(path.stem or "").split("_")
            if len(parts) < 2:
                continue
            try:
                year = int(parts[1])
            except ValueError:
                continue
            if year > 0:
                years.add(year)
    return sorted(years, reverse=True)


def _wrapped_cache_year(account_dir: Any, requested_year: Optional[int], svc: Any) -> int:
    years = _wrapped_available_cache_years(account_dir, svc)
    year = int(requested_year or svc._default_year())
    if years and year not in years:
        return int(years[0])
    return year


def _read_wrapped_card_cache(account_dir: Any, year: int, card_id: int, svc: Any) -> dict[str, Any] | None:
    card_payload = _read_json_file(_wrapped_card_cache_path(account_dir, year, card_id, svc))
    if isinstance(card_payload, dict):
        return card_payload
    annual_payload = _read_json_file(_wrapped_full_cache_path(account_dir, year, svc))
    if isinstance(annual_payload, dict):
        for card in annual_payload.get("cards") or []:
            if not isinstance(card, dict):
                continue
            try:
                if int(card.get("id", -1)) == int(card_id):
                    return card
            except Exception:
                continue
    return None


def _wrapped_cache_missing(account_dir: Any, year: int, target: str, svc: Any) -> dict[str, Any]:
    return {
        "status": "error",
        "message": "Wrapped cache not found. Open the app to generate it first.",
        "account": account_dir.name,
        "year": int(year),
        "target": target,
        "cacheOnly": True,
        "availableYears": _wrapped_available_cache_years(account_dir, svc),
    }


def _media_url(path: str, args: dict[str, Any], ctx: McpToolContext, keys: list[str]) -> dict[str, Any]:
    if "msg_svr_id" in args and "server_id" not in args:
        args = {**args, "server_id": args.get("msg_svr_id")}
    params = {key: args[key] for key in keys if key in args and args[key] not in (None, "")}
    query = urlencode(params)
    return {"status": "success", "url": _download_url(ctx, f"{path}?{query}"), "params": params}


def _url_result(ctx: McpToolContext, path: str, params: dict[str, Any] | None = None, *, kind: str = "url") -> dict[str, Any]:
    clean = {k: v for k, v in dict(params or {}).items() if v not in (None, "")}
    query = urlencode(clean)
    suffix = f"?{query}" if query else ""
    return {"status": "success", kind: _download_url(ctx, f"{path}{suffix}"), "params": clean}


def _require_scoped_chat_media(args: dict[str, Any], ctx: McpToolContext, *, verify_server_id: bool = True) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if allowed_convs is not None:
        if not username:
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "username is required for conversation-scoped MCP clients when accessing chat media.",
                {"code": "mcp_conversation_forbidden", "account": account},
            )
        username = ctx.require_conversation_allowed(account, username)
        if verify_server_id:
            server_id = _opt_int(args, "server_id") or _opt_int(args, "msg_svr_id")
            if server_id and not _verify_server_id_in_conversations(_resolve_account_dir(account), int(server_id), [username]):
                raise McpError(
                    JSONRPC_INVALID_PARAMS,
                    "Requested media server_id does not belong to an authorized conversation.",
                    {"code": "mcp_conversation_forbidden", "account": account, "username": username},
                )
    elif username:
        username = ctx.require_conversation_allowed(account, username)
    out = {**args, "account": account}
    if username:
        out["username"] = username
    return out


def _decrypted_media_resource_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    ctx.require_account_wide_scope(account, feature="wechat.media.get_decrypted_resource_url")
    md5 = _str(args, "md5").lower()
    if len(md5) != 32:
        raise ValueError("md5 must be 32 characters.")
    return _url_result(ctx, f"/api/media/resource/{md5}", {"account": account}, kind="url")


def _chat_proxy_image_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    _ = ctx.client_id
    url = _str(args, "url")
    if not url:
        raise ValueError("url is required.")
    return _url_result(ctx, "/api/chat/media/proxy_image", {"url": url}, kind="url")


def _chat_favicon_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    _ = ctx.client_id
    url = _str(args, "url")
    if not url:
        raise ValueError("url is required.")
    return _url_result(ctx, "/api/chat/media/favicon", {"url": url}, kind="url")


def _biz_proxy_image_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    _ = ctx.client_id
    url = _str(args, "url")
    if not url:
        raise ValueError("url is required.")
    return _url_result(ctx, "/api/biz/proxy_image", {"url": url}, kind="url")


def _safe_call(label: str, func: Callable[[], Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "data": func()}
    except McpError:
        raise
    except Exception as exc:
        return {"ok": False, "error": str(exc), "section": label}


async def _mobile_home_snapshot(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    session_limit = _int(args, "session_limit", 20, minimum=1, maximum=80)
    moments_limit = _int(args, "moments_limit", 6, minimum=0, maximum=30)
    include_moments = _bool(args, "include_moments", True)
    include_official = _bool(args, "include_official", False)
    include_hidden = _bool(args, "include_hidden", False)

    status = _status({}, ctx)
    payload: dict[str, Any] = {
        "status": "success",
        "service": status,
        "accounts": _list_accounts({}, ctx),
        "accountInfo": None,
        "sessions": None,
        "moments": None,
        "warnings": [],
    }

    account_info = _safe_call("accountInfo", lambda: _get_account_info({"account": account}, ctx))
    if account_info["ok"]:
        payload["accountInfo"] = account_info["data"]
    else:
        payload["warnings"].append(account_info)

    sessions = _safe_call(
        "sessions",
        lambda: _list_sessions(
            {
                "account": account,
                "limit": session_limit,
                "offset": 0,
                "include_hidden": include_hidden,
                "include_official": include_official,
                "preview": _str(args, "preview", "latest") or "latest",
                "source": _chat_source(args),
            },
            ctx,
        ),
    )
    if sessions["ok"]:
        payload["sessions"] = sessions["data"]
    else:
        payload["warnings"].append(sessions)

    if include_moments and moments_limit > 0:
        moments = _safe_call("moments", lambda: _sns_timeline({"account": account, "limit": moments_limit, "offset": 0}, ctx))
        if moments["ok"]:
            payload["moments"] = moments["data"]
        else:
            payload["warnings"].append(moments)

    return _clip_deep(payload, max_items=120)


async def _mobile_search_context(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query") or _str(args, "q")
    if not query:
        raise ValueError("query is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    chat_source = _chat_source(args)
    limit = _int(args, "limit", 10, minimum=1, maximum=50)
    include_moments = _bool(args, "include_moments", True)
    include_contacts = _bool(args, "include_contacts", True)

    payload: dict[str, Any] = {
        "status": "success",
        "query": query,
        "messages": None,
        "sessions": None,
        "contacts": None,
        "moments": None,
        "warnings": [],
    }

    try:
        payload["messages"] = await _search_messages(
            {
                "account": account,
                "query": query,
                "limit": limit,
                "offset": _int(args, "offset", 0, minimum=0),
                "cursor": _opt_str(args, "cursor"),
                "source": chat_source,
            },
            ctx,
        )
    except McpError:
        raise
    except Exception as exc:
        payload["warnings"].append({"ok": False, "error": str(exc), "section": "messages"})

    sessions = _safe_call("sessions", lambda: _resolve_session({"account": account, "query": query, "limit": limit, "source": chat_source}, ctx))
    if sessions["ok"]:
        payload["sessions"] = sessions["data"]
    else:
        payload["warnings"].append(sessions)

    if include_contacts:
        contacts = _safe_call("contacts", lambda: _resolve_contact({"account": account, "query": query, "limit": limit}, ctx))
        if contacts["ok"]:
            payload["contacts"] = contacts["data"]
        else:
            payload["warnings"].append(contacts)

    if include_moments:
        moments = _safe_call("moments", lambda: _sns_timeline({"account": account, "query": query, "limit": limit, "offset": 0}, ctx))
        if moments["ok"]:
            payload["moments"] = moments["data"]
        else:
            payload["warnings"].append(moments)

    return _clip_deep(payload, max_items=120)


async def _mobile_session_bundle(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username") or _str(args, "session_id"))
    chat_source = _chat_source(args)
    limit = _int(args, "limit", 30, minimum=1, maximum=100)
    offset = _int(args, "offset", 0, minimum=0)

    payload: dict[str, Any] = {
        "status": "success",
        "account": account,
        "username": username,
        "session": None,
        "messages": None,
        "dailyCounts": None,
        "warnings": [],
    }

    session = _safe_call("session", lambda: _resolve_session({"account": account, "query": username, "limit": 5, "source": chat_source}, ctx))
    if session["ok"]:
        payload["session"] = session["data"]
    else:
        payload["warnings"].append(session)

    messages = _safe_call(
        "messages",
        lambda: _list_messages(
            {
                "account": account,
                "username": username,
                "limit": limit,
                "offset": offset,
                "cursor": _opt_str(args, "cursor"),
                "order": _str(args, "order", "desc") or "desc",
                "render_types": _opt_str(args, "render_types"),
                "source": chat_source,
            },
            ctx,
        ),
    )
    if messages["ok"]:
        payload["messages"] = messages["data"]
    else:
        payload["warnings"].append(messages)

    if args.get("year") not in (None, "") and args.get("month") not in (None, ""):
        daily = _safe_call(
            "dailyCounts",
            lambda: _message_daily_counts(
                {"account": account, "username": username, "year": _int(args, "year"), "month": _int(args, "month"), "source": chat_source},
                ctx,
            ),
        )
        if daily["ok"]:
            payload["dailyCounts"] = daily["data"]
        else:
            payload["warnings"].append(daily)

    return _clip_deep(payload, max_items=140)


def _mobile_message_media_bundle(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if username:
        username = ctx.require_conversation_allowed(account, username)
    server_id = _opt_int(args, "server_id") or _opt_int(args, "msg_svr_id")
    md5 = _opt_str(args, "md5")
    file_id = _opt_str(args, "file_id")
    emoji_url = _opt_str(args, "emoji_url")
    aes_key = _opt_str(args, "aes_key")
    link_url = _opt_str(args, "url") or _opt_str(args, "link_url")

    urls: dict[str, Any] = {}
    warnings: list[dict[str, Any]] = []

    def add(name: str, func: Callable[[], Any]) -> None:
        result = _safe_call(name, func)
        if result["ok"]:
            urls[name] = result["data"]
        else:
            warnings.append(result)

    if username:
        add("avatar", lambda: _avatar_url({"account": account, "username": username}, ctx))
    if md5 or file_id or server_id:
        add("image", lambda: _chat_image_url({"account": account, "username": username, "md5": md5, "file_id": file_id, "server_id": server_id}, ctx))
    if md5 or file_id:
        add("video", lambda: _chat_video_url({"account": account, "username": username, "md5": md5, "file_id": file_id}, ctx))
        add("videoThumb", lambda: _chat_video_thumb_url({"account": account, "username": username, "md5": md5, "file_id": file_id}, ctx))
    if server_id:
        add("voice", lambda: _chat_voice_url({"account": account, "username": username, "server_id": server_id}, ctx))
    if md5 or emoji_url:
        add("emoji", lambda: _chat_emoji_url({"account": account, "username": username, "md5": md5, "emoji_url": emoji_url, "aes_key": aes_key}, ctx))
    if link_url:
        add("proxyImage", lambda: _chat_proxy_image_url({"url": link_url}, ctx))
        add("favicon", lambda: _chat_favicon_url({"url": link_url}, ctx))

    return {
        "status": "success",
        "account": account,
        "username": username,
        "serverId": server_id,
        "md5": md5,
        "urls": urls,
        "warnings": warnings,
    }


def _first_list(payload: Any, keys: tuple[str, ...] = ("results", "messages", "items", "sessions", "contacts", "posts", "timeline", "data")) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            nested = _first_list(value, keys)
            if nested:
                return nested
    return []


def _candidate_display(item: dict[str, Any]) -> str:
    for key in ("displayName", "name", "remark", "nickname", "nickName", "nick", "alias", "username"):
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


async def _mobile_overview(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    snapshot = await _mobile_home_snapshot(
        {
            **args,
            "account": account,
            "session_limit": _int(args, "session_limit", 8, minimum=1, maximum=30),
            "moments_limit": _int(args, "moments_limit", 0, minimum=0, maximum=10),
            "include_moments": _bool(args, "include_moments", False),
        },
        ctx,
    )
    accounts_payload = snapshot.get("accounts") or {}
    accounts = list(accounts_payload.get("accounts") or [])
    suggested = [
        tool
        for tool in (
            "wechat.mobile.resolve_target",
            "wechat.mobile.search_chat",
            "wechat.mobile.get_chat_context",
            "wechat.mobile.get_media_links",
        )
        if tool in ctx.allowed_tools
    ]
    return _clip_deep(
        {
            "status": "success",
            "ok": True,
            "ready": bool(snapshot.get("service", {}).get("dbReady")),
            "defaultAccount": snapshot.get("service", {}).get("defaultAccount"),
            "accounts": accounts,
            "health": {
                "service": snapshot.get("service"),
                "accountInfo": snapshot.get("accountInfo"),
            },
            "suggestedTools": suggested,
            "warnings": snapshot.get("warnings") or [],
        },
        max_items=80,
    )


def _mobile_resolve_target(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query")
    if not query:
        raise ValueError("query is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    chat_source = _chat_source(args)
    target_type = (_str(args, "target_type", "auto") or "auto").lower()
    limit = _int(args, "limit", 8, minimum=1, maximum=20)
    candidates: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def extend(kind: str, result: dict[str, Any]) -> None:
        for idx, item in enumerate(_first_list(result, ("candidates", "users", "accounts", "sessions", "contacts", "items"))[:limit]):
            if not isinstance(item, dict):
                continue
            username = str(item.get("username") or item.get("id") or item.get("userName") or "").strip()
            display = _candidate_display(item)
            confidence = int(item.get("confidence") or max(20, 80 - idx * 8))
            candidates.append(
                {
                    "kind": kind,
                    "id": username or display,
                    "username": username,
                    "displayName": display,
                    "aliases": [v for v in [item.get("alias"), item.get("remark"), item.get("nickname")] if v],
                    "confidence": min(100, confidence),
                    "evidence": _clip_deep(item, max_string=220, max_items=12),
                }
            )

    tasks = []
    if target_type in {"auto", "contact"}:
        tasks.append(("contact", lambda: _resolve_contact({"account": account, "query": query, "limit": limit}, ctx)))
    if target_type in {"auto", "session"}:
        tasks.append(("session", lambda: _resolve_session({"account": account, "query": query, "limit": limit, "source": chat_source}, ctx)))
    if target_type in {"auto", "moments_user"}:
        tasks.append(("moments_user", lambda: _sns_users({"account": account, "keyword": query, "limit": limit}, ctx)))
    if target_type in {"auto", "biz"}:
        tasks.append(("biz", lambda: _biz_accounts({"account": account}, ctx)))

    for kind, func in tasks:
        result = _safe_call(kind, func)
        if result["ok"]:
            extend(kind, result["data"])
        else:
            warnings.append(result)

    if target_type in {"auto", "biz"} and query:
        q = query.lower()
        candidates = [
            c
            for c in candidates
            if c["kind"] != "biz" or q in " ".join(str(v or "") for v in [c.get("username"), c.get("displayName"), c.get("evidence")]).lower()
        ]

    candidates.sort(key=lambda x: int(x.get("confidence") or 0), reverse=True)
    candidates = candidates[:limit]
    best = candidates[0] if candidates else None
    ambiguous = len(candidates) > 1 and best is not None and int(best.get("confidence") or 0) - int(candidates[1].get("confidence") or 0) < 15
    return {"status": "success", "ok": True, "query": query, "targetType": target_type, "count": len(candidates), "best": best, "ambiguous": ambiguous, "candidates": candidates, "warnings": warnings}


async def _mobile_search_chat(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    query = _str(args, "query") or _str(args, "q")
    if not query:
        raise ValueError("query is required.")
    account = ctx.resolve_allowed_account(_account_arg(args))
    requested_username = _opt_str(args, "username")
    if requested_username:
        requested_username = ctx.require_conversation_allowed(account, requested_username)
    limit = _int(args, "limit", 12, minimum=1, maximum=50)
    context_mode = (_str(args, "context_mode", "none") or "none").lower()
    search_payload = await _search_messages(
        {
            "account": account,
            "query": query,
            "username": requested_username,
            "sender": _opt_str(args, "sender"),
            "session_type": _opt_str(args, "session_type"),
            "start_time": _opt_int(args, "start_time"),
            "end_time": _opt_int(args, "end_time"),
            "render_types": _opt_str(args, "render_types"),
            "include_hidden": _bool(args, "include_hidden", False),
            "include_official": _bool(args, "include_official", False),
            "limit": limit,
            "offset": _int(args, "offset", 0, minimum=0),
            "cursor": _opt_str(args, "cursor"),
            "source": _chat_source(args),
        },
        ctx,
    )
    hits = list(search_payload.get("hits") or []) if isinstance(search_payload, dict) else _first_list(search_payload)
    offset = int(search_payload.get("offset") or 0) if isinstance(search_payload, dict) else 0
    total = int(search_payload.get("total") or len(hits)) if isinstance(search_payload, dict) else len(hits)
    has_more = bool(search_payload.get("hasMore")) if isinstance(search_payload, dict) else False
    next_cursor = search_payload.get("nextCursor") if isinstance(search_payload, dict) else None

    contexts: list[Any] = []
    warnings: list[dict[str, Any]] = []
    if context_mode in {"top_hits", "selected"}:
        selected = hits[: min(3, len(hits))]
        if context_mode == "selected" and args.get("anchor_id"):
            selected = [{"username": requested_username, "message_id": _str(args, "anchor_id")}]
        for item in selected:
            if not isinstance(item, dict):
                continue
            username = str(item.get("username") or item.get("session") or item.get("talker") or requested_username or "").strip()
            anchor_id = str(item.get("message_id") or item.get("msg_id") or item.get("id") or item.get("local_id") or item.get("anchor_id") or "").strip()
            if not username or not anchor_id:
                continue
            try:
                contexts.append(
                    await _messages_around(
                        {
                            "account": account,
                            "username": username,
                            "anchor_id": anchor_id,
                            "before": _int(args, "before", 3, minimum=0, maximum=5),
                            "after": _int(args, "after", 3, minimum=0, maximum=5),
                            "source": _chat_source(args),
                        },
                        ctx,
                    )
                )
            except McpError:
                raise
            except Exception as exc:
                warnings.append({"section": "context", "ok": False, "error": str(exc), "username": username, "anchorId": anchor_id})
    return _clip_deep(
        {
            "status": "success",
            "ok": True,
            "account": account,
            "query": query,
            "limit": limit,
            "offset": offset,
            "total": total,
            "hasMore": has_more,
            "nextCursor": next_cursor,
            "hits": hits,
            "raw": search_payload,
            "contexts": contexts,
            "warnings": warnings,
        },
        max_items=120,
    )


async def _mobile_get_chat_context(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = _str(args, "username") or _str(args, "session_id")
    target = _str(args, "target")
    chat_source = _chat_source(args)
    if not username and target:
        resolved = _mobile_resolve_target({"account": account, "query": target, "target_type": "session", "limit": 1, "source": chat_source}, ctx)
        best = resolved.get("best") or {}
        username = str(best.get("username") or best.get("id") or "").strip()
    if not username:
        raise ValueError("username or target is required.")
    username = ctx.require_conversation_allowed(account, username)

    mode = (_str(args, "mode", "recent") or "recent").lower()
    anchor = None
    if mode == "around":
        messages = await _messages_around(
            {
                "account": account,
                "username": username,
                "anchor_id": _str(args, "anchor_id") or _str(args, "message_id"),
                "before": _int(args, "before", 8, minimum=0, maximum=30),
                "after": _int(args, "after", 8, minimum=0, maximum=30),
                "source": chat_source,
            },
            ctx,
        )
    elif mode == "day":
        anchor = _message_anchor({"account": account, "username": username, "kind": "day", "date": _str(args, "date"), "source": chat_source}, ctx)
        anchor_id = str(anchor.get("anchorId") or anchor.get("anchor_id") or anchor.get("message_id") or anchor.get("id") or "").strip()
        if anchor_id:
            messages = await _messages_around({"account": account, "username": username, "anchor_id": anchor_id, "before": 0, "after": _int(args, "limit", 30, minimum=1, maximum=60), "source": chat_source}, ctx)
        else:
            messages = {"status": "success", "messages": []}
    else:
        messages = _list_messages(
            {
                "account": account,
                "username": username,
                "limit": _int(args, "limit", 30, minimum=1, maximum=100),
                "offset": _int(args, "offset", 0, minimum=0),
                "cursor": _opt_str(args, "cursor"),
                "order": _str(args, "order", "desc") or "desc",
                "render_types": _opt_str(args, "render_types"),
                "source": chat_source,
            },
            ctx,
        )
    return _clip_deep(
        {
            "status": "success",
            "ok": True,
            "account": account,
            "username": username,
            "mode": mode,
            "session": _resolve_session({"account": account, "query": username, "limit": 1, "source": chat_source}, ctx),
            "anchor": anchor,
            "messages": messages,
        },
        max_items=120,
    )


def _mobile_search_moments(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    query = _opt_str(args, "query") or _opt_str(args, "q")
    usernames = _list_str(args, "usernames")
    poster = _opt_str(args, "poster")
    warnings: list[dict[str, Any]] = []
    if poster and not usernames:
        resolved = _safe_call("poster", lambda: _mobile_resolve_target({"account": account, "query": poster, "target_type": "moments_user", "limit": 5}, ctx))
        if resolved["ok"]:
            usernames = [str(c.get("username") or c.get("id") or "").strip() for c in (resolved["data"].get("candidates") or []) if str(c.get("username") or c.get("id") or "").strip()]
        else:
            warnings.append(resolved)
        if not usernames:
            return {
                "status": "success",
                "ok": True,
                "account": account,
                "query": query,
                "usernames": [],
                "posts": [],
                "raw": {"status": "success", "timeline": [], "hasMore": False, "nextCursor": None},
                "warnings": warnings,
            }
    result = _sns_timeline(
        {
            "account": account,
            "query": query,
            "usernames": usernames,
            "limit": _int(args, "limit", 10, minimum=1, maximum=30),
            "offset": _int(args, "offset", 0, minimum=0),
            "cursor": _opt_str(args, "cursor"),
        },
        ctx,
    )
    return _clip_deep(
        {
            "status": "success",
            "ok": True,
            "account": account,
            "query": query,
            "usernames": usernames,
            "posts": _first_list(result),
            "hasMore": bool(result.get("hasMore")) if isinstance(result, dict) else False,
            "nextCursor": result.get("nextCursor") if isinstance(result, dict) else None,
            "raw": result,
            "warnings": warnings,
        },
        max_items=100,
    )


def _mobile_get_media_links(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    req_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if req_username:
        req_username = ctx.require_conversation_allowed(account, req_username)
    scoped_args = {**args, "account": account}
    if req_username:
        scoped_args["username"] = req_username

    kind = (_str(args, "kind", "auto") or "auto").lower()
    resources: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def add(source: str, func: Callable[[], dict[str, Any]]) -> None:
        result = _safe_call(source, func)
        if result["ok"]:
            resources.append({"kind": source, **dict(result["data"])})
        else:
            warnings.append(result)

    if kind in {"auto", "avatar"} and req_username:
        add("avatar", lambda: _avatar_url(scoped_args, ctx))
    has_chat_image_id = bool(_opt_str(args, "md5") or _opt_str(args, "file_id") or _opt_int(args, "server_id") or _opt_int(args, "msg_svr_id"))
    has_chat_file_id = bool(_opt_str(args, "md5") or _opt_str(args, "file_id"))
    has_voice_id = bool(_opt_int(args, "server_id") or _opt_int(args, "msg_svr_id"))
    has_emoji_id = bool(_opt_str(args, "md5") or _opt_str(args, "emoji_url"))
    if kind in {"chat_image", "image"} or (kind == "auto" and has_chat_image_id):
        add("chat_image", lambda: _chat_image_url(scoped_args, ctx))
    if kind in {"emoji", "chat_emoji"} or (kind == "auto" and has_emoji_id):
        add("chat_emoji", lambda: _chat_emoji_url(scoped_args, ctx))
    if kind in {"video_thumb", "chat_video_thumb"} or (kind == "auto" and has_chat_file_id):
        add("chat_video_thumb", lambda: _chat_video_thumb_url(scoped_args, ctx))
    if kind in {"video", "chat_video"} or (kind == "auto" and has_chat_file_id):
        add("chat_video", lambda: _chat_video_url(scoped_args, ctx))
    if kind in {"voice", "chat_voice"} or (kind == "auto" and has_voice_id):
        add("chat_voice", lambda: _chat_voice_url(scoped_args, ctx))
    if kind in {"moments", "moments_image"}:
        add("moments_image", lambda: _sns_media_url(scoped_args, ctx))
    if kind in {"moments_video", "remote_video"}:
        add("moments_video", lambda: _sns_video_remote_url(scoped_args, ctx) if _opt_str(args, "url") else _sns_video_url(scoped_args, ctx))
    if kind in {"favicon"}:
        add("favicon", lambda: _chat_favicon_url(scoped_args, ctx))
    if kind in {"proxy_image"}:
        add("proxy_image", lambda: _chat_proxy_image_url(scoped_args, ctx))

    return {"status": "success", "ok": True, "account": account, "kind": kind, "count": len(resources), "resources": resources[: _int(args, "max_items", 20, minimum=1, maximum=20)], "warnings": warnings}


def _mobile_get_analytics(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    metric = (_str(args, "metric", "digest") or "digest").lower()
    account = ctx.resolve_allowed_account(_account_arg(args))
    if metric == "card":
        data = _wrapped_card({**args, "account": account}, ctx)
    elif metric == "daily_counts":
        data = _message_daily_counts({**args, "account": account}, ctx)
    elif metric == "pay":
        data = _pay_records(
            {
                "account": account,
                "limit": _int(args, "limit", 20, minimum=1, maximum=100),
                "offset": _int(args, "offset", 0, minimum=0),
                "cursor": _opt_str(args, "cursor"),
            },
            ctx,
        )
    else:
        data = _wrapped_meta({"account": account, "year": _opt_int(args, "year")}, ctx)
    return _clip_deep({"status": "success", "ok": True, "account": account, "metric": metric, "basis": {"year": _opt_int(args, "year"), "username": _opt_str(args, "username"), "month": _opt_int(args, "month")}, "data": data}, max_items=100)


def _avatar_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    username = ctx.require_conversation_allowed(account, _str(args, "username") or _str(args, "session_id"))
    return _media_url("/api/chat/avatar", {"account": account, "username": username}, ctx, ["username", "account"])


def _chat_image_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    scoped = _require_scoped_chat_media(args, ctx, verify_server_id=True)
    # 默认比较本地候选图片的实际尺寸，避免旧缩略图缓存遮住已下载的大图。
    scoped = {"prefer_live": True, **scoped}
    return _media_url(
        "/api/chat/media/image",
        scoped,
        ctx,
        [
            "md5", "file_id", "server_id", "account", "username",
            "src_create_time", "file_size", "record_index", "record_index_path", "record_attach",
            "deep_scan", "prefer_live",
        ],
    )


def _chat_emoji_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    scoped = _require_scoped_chat_media(args, ctx, verify_server_id=False)
    return _media_url("/api/chat/media/emoji", scoped, ctx, ["md5", "account", "username", "emoji_url", "aes_key"])


def _chat_video_thumb_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    scoped = _require_scoped_chat_media(args, ctx, verify_server_id=False)
    return _media_url("/api/chat/media/video_thumb", scoped, ctx, ["md5", "file_id", "account", "username", "deep_scan"])


def _chat_video_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    scoped = _require_scoped_chat_media(args, ctx, verify_server_id=False)
    return _media_url("/api/chat/media/video", scoped, ctx, ["md5", "file_id", "account", "username", "deep_scan"])


def _chat_voice_url(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    account = ctx.resolve_allowed_account(_account_arg(args))
    allowed_convs = ctx.allowed_conversations_for(account)
    server_id = _opt_int(args, "server_id") or _opt_int(args, "msg_svr_id")
    if not server_id:
        raise ValueError("server_id is required.")
    req_username = _opt_str(args, "username") or _opt_str(args, "session_id")
    if req_username:
        req_username = ctx.require_conversation_allowed(account, req_username)
    if allowed_convs is not None:
        targets = [req_username] if req_username else sorted(allowed_convs)
        if not _verify_server_id_in_conversations(_resolve_account_dir(account), int(server_id), targets):
            raise McpError(
                JSONRPC_INVALID_PARAMS,
                "Requested voice server_id does not belong to an authorized conversation.",
                {"code": "mcp_conversation_forbidden", "account": account},
            )
    return _media_url("/api/chat/media/voice", {"account": account, "server_id": int(server_id)}, ctx, ["server_id", "account"])


def _tools_catalog(args: dict[str, Any], ctx: McpToolContext) -> dict[str, Any]:
    package = _opt_str(args, "package")
    tools = MCP_REGISTRY.list_tools(context=ctx)["tools"]
    if package:
        tools = [t for t in tools if str((t.get("annotations") or {}).get("package") or "") == package]

    query_scope = {"op": "wechat.core.list_tools", "package": package or ""}
    cursor_raw = _opt_str(args, "cursor")
    if cursor_raw:
        decoded = ctx.open_cursor(cursor_raw, query_scope=query_scope)
        start = int(decoded.get("offset", -1))
        if start < 0 or start > len(tools):
            raise McpError(JSONRPC_INVALID_PARAMS, "Invalid cursor.", {"code": "mcp_cursor_invalid"})
    else:
        start = 0

    limit_raw = args.get("limit")
    limit = None if limit_raw in (None, "") else _int(args, "limit", 100, minimum=1, maximum=100)
    page = tools[start:] if limit is None else tools[start : start + limit]
    has_more = limit is not None and (start + limit) < len(tools)
    payload: dict[str, Any] = {"status": "success", "count": len(page), "total": len(tools), "tools": page}
    if has_more:
        payload["nextCursor"] = ctx.seal_cursor({"offset": start + limit}, query_scope=query_scope)
    return payload


COMMON_ACCOUNT = {"account": string_schema("Optional chat account name.")}
CHAT_SOURCE = {
    "source": string_schema(
        "Chat data source. auto and decrypted both read the selected decrypted snapshot.",
        enum=CHAT_SOURCE_VALUES,
        default=DEFAULT_CHAT_SOURCE,
    )
}
PAGING = {
    "limit": int_schema("Maximum records to return.", minimum=1, maximum=200),
    "offset": int_schema("Pagination offset.", minimum=0),
    "cursor": string_schema("Opaque pagination cursor bound to client scope."),
}


def _install_tools() -> None:
    _register("wechat.core.get_status", "Return MCP service readiness, account availability, and package list.", object_schema(), _status, package="wechat.core")
    _register("wechat.core.list_tools", "List WeChat MCP tools, optionally filtered by package.", object_schema({"package": string_schema("Optional package name."), "cursor": string_schema("Optional scope-bound pagination cursor."), "limit": int_schema("Maximum tools to return.", minimum=1, maximum=100)}), _tools_catalog, package="wechat.core")
    _register("wechat.core.list_accounts", "List WeChat chat accounts available to xwechat.", object_schema(), _list_accounts, package="wechat.core")
    _register("wechat.core.get_account_info", "Return database and account metadata for one chat account.", object_schema(COMMON_ACCOUNT), _get_account_info, package="wechat.core")

    _register("wechat.contacts.list_contacts", "List contacts, groups, and official accounts with optional fuzzy keyword filtering. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **PAGING, **CHAT_SOURCE, "keyword": string_schema("Optional fuzzy keyword."), "include_friends": bool_schema("Include friends.", default=True), "include_groups": bool_schema("Include groups.", default=True), "include_officials": bool_schema("Include official accounts.", default=True)}), _list_contacts, package="wechat.contacts")
    _register("wechat.contacts.resolve_contact", "Resolve a fuzzy person/group/official-account clue to contact candidates.", object_schema({**COMMON_ACCOUNT, "query": string_schema("Fuzzy contact clue."), "limit": int_schema("Maximum candidates.", minimum=1, maximum=50)}, required=["query"]), _resolve_contact, package="wechat.contacts")

    _register("wechat.chat.list_sessions", "List chat sessions with preview and optional fuzzy filtering. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **PAGING, **CHAT_SOURCE, "query": string_schema("Optional fuzzy session keyword."), "include_hidden": bool_schema("Include hidden sessions.", default=False), "include_official": bool_schema("Include official account sessions.", default=False), "preview": string_schema("Preview mode.")}), _list_sessions, package="wechat.chat")
    _register("wechat.chat.resolve_session", "Resolve a fuzzy clue to chat session candidates. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "query": string_schema("Fuzzy session clue."), "limit": int_schema("Maximum candidates.", minimum=1, maximum=50)}, required=["query"]), _resolve_session, package="wechat.chat")
    _register("wechat.chat.get_messages", "Read one chat session page. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **PAGING, **CHAT_SOURCE, "username": string_schema("Session username."), "order": string_schema("asc or desc."), "render_types": string_schema("Optional comma-separated render type filter.")}, required=["username"]), _list_messages, package="wechat.chat")
    _register("wechat.chat.search_messages", "Search messages globally or within one session. Uses the search index of the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **PAGING, **CHAT_SOURCE, "query": string_schema("Message keyword query."), "username": string_schema("Optional session username."), "sender": string_schema("Optional sender username."), "session_type": string_schema("group or single."), "start_time": int_schema("Optional Unix seconds start.", minimum=0), "end_time": int_schema("Optional Unix seconds end.", minimum=0), "render_types": string_schema("Optional comma-separated render type filter."), "include_hidden": bool_schema("Include hidden sessions.", default=False), "include_official": bool_schema("Include official sessions.", default=False)}, required=["query"]), _search_messages, package="wechat.chat")
    _register("wechat.chat.list_search_senders", "List sender facets from the chat search index. Uses the search index of the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Optional session username."), "session_type": string_schema("group or single."), "message_q": string_schema("Optional message keyword filter."), "sender_q": string_schema("Optional sender keyword filter."), "limit": int_schema("Maximum senders.", minimum=1, maximum=2000), "start_time": int_schema("Optional Unix seconds start.", minimum=0), "end_time": int_schema("Optional Unix seconds end.", minimum=0), "render_types": string_schema("Optional comma-separated render type filter."), "include_hidden": bool_schema("Include hidden sessions.", default=False), "include_official": bool_schema("Include official sessions.", default=False)}), _search_index_senders, package="wechat.chat")
    _register("wechat.chat.get_message_around", "Return context around a message anchor id. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Session username."), "anchor_id": string_schema("Message anchor id."), "before": int_schema("Messages before anchor.", minimum=0, maximum=50), "after": int_schema("Messages after anchor.", minimum=0, maximum=50)}, required=["username", "anchor_id"]), _messages_around, package="wechat.chat")
    _register("wechat.chat.get_message_anchor", "Get a session anchor for a day or first message. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Session username."), "kind": string_schema("day or first."), "date": string_schema("YYYY-MM-DD when kind=day.")}, required=["username", "kind"]), _message_anchor, package="wechat.chat")
    _register("wechat.chat.get_daily_message_counts", "Return daily message counts for one session month. Reads the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Session username."), "year": int_schema("Year."), "month": int_schema("Month.", minimum=1, maximum=12)}, required=["username", "year", "month"]), _message_daily_counts, package="wechat.chat")
    _register("wechat.chat.get_message_raw", "Return raw decrypted fields for one message. Use only for debugging or missing structured fields.", object_schema({**COMMON_ACCOUNT, "username": string_schema("Session username."), "message_id": string_schema("Message id.")}, required=["username", "message_id"]), _message_raw, package="wechat.chat")
    _register("wechat.chat.resolve_chat_history", "Resolve a merged-forward chat history AppMsg by server_id.", object_schema({**COMMON_ACCOUNT, "username": string_schema("Optional session username."), "server_id": string_schema("Message server id as an exact decimal string.")}, required=["server_id"]), _resolve_chat_history, package="wechat.chat")
    _register("wechat.chat.resolve_app_message", "Resolve an AppMsg/card/miniprogram message by server_id.", object_schema({**COMMON_ACCOUNT, "username": string_schema("Optional session username."), "server_id": string_schema("Message server id as an exact decimal string.")}, required=["server_id"]), _resolve_app_message, package="wechat.chat")

    _register("wechat.moments.get_self_info", "Return Moments self wxid and display name.", object_schema(COMMON_ACCOUNT), _sns_self_info, package="wechat.moments")
    _register("wechat.moments.list_timeline", "List Moments timeline by users, keyword, and pagination.", object_schema({**COMMON_ACCOUNT, **PAGING, "usernames": array_schema("Optional poster usernames.", string_schema("Username.")), "keyword": string_schema("Optional content keyword.")}), _sns_timeline, package="wechat.moments")
    _register("wechat.moments.search_moments", "Alias for timeline keyword/user search.", object_schema({**COMMON_ACCOUNT, **PAGING, "usernames": array_schema("Optional poster usernames.", string_schema("Username.")), "query": string_schema("Content keyword.")}), _sns_timeline, package="wechat.moments")
    _register("wechat.moments.list_users", "List Moments posters with post counts.", object_schema({**COMMON_ACCOUNT, "keyword": string_schema("Optional poster keyword."), "limit": int_schema("Maximum users.", minimum=1, maximum=500)}), _sns_users, package="wechat.moments")
    _register("wechat.moments.get_media_url", "Build a URL for a Moments image resource.", object_schema(additional_properties=True), _sns_media_url, package="wechat.media")
    _register("wechat.moments.get_article_thumb_url", "Build a URL for an official-article thumbnail image.", object_schema({"url": string_schema("Article URL.")}, required=["url"]), _sns_article_thumb_url, package="wechat.media")
    _register("wechat.moments.get_remote_video_url", "Build a URL for a remote Moments video/live-photo resource.", object_schema(additional_properties=True), _sns_video_remote_url, package="wechat.media")
    _register("wechat.moments.get_local_video_url", "Build a URL for a local cached Moments video resource.", object_schema({**COMMON_ACCOUNT, "post_id": string_schema("Moments post id."), "media_id": string_schema("Media id.")}, required=["post_id", "media_id"]), _sns_video_url, package="wechat.media")

    _register("wechat.biz.list_accounts", "List official account/service account message sources.", object_schema(COMMON_ACCOUNT), _biz_accounts, package="wechat.biz")
    _register("wechat.biz.get_messages", "Get official account messages.", object_schema({**COMMON_ACCOUNT, **PAGING, "username": string_schema("Official account username.")}, required=["username"]), _biz_messages, package="wechat.biz")
    _register("wechat.biz.get_pay_records", "Get WeChat Pay records from the pay official account.", object_schema({**COMMON_ACCOUNT, **PAGING}), _pay_records, package="wechat.biz")

    _register("wechat.analytics.get_wrapped_meta", "Return annual wrapped manifest.", object_schema({**COMMON_ACCOUNT, "year": int_schema("Optional year.")}), _wrapped_meta, package="wechat.analytics")
    _register("wechat.analytics.get_wrapped_card", "Return one annual wrapped card.", object_schema({**COMMON_ACCOUNT, "year": int_schema("Optional year."), "card_id": int_schema("Card id.", minimum=0)}, required=["card_id"]), _wrapped_card, package="wechat.analytics")
    _register("wechat.analytics.get_wrapped_annual", "Return full annual wrapped data. Prefer meta/card for mobile clients.", object_schema({**COMMON_ACCOUNT, "year": int_schema("Optional year.")}), _wrapped_annual, package="wechat.analytics")

    _register("wechat.media.get_avatar_url", "Build a URL for a contact avatar.", object_schema({**COMMON_ACCOUNT, "username": string_schema("Contact username.")}, required=["username"]), _avatar_url, package="wechat.media")
    _register(
        "wechat.media.get_chat_image_url",
        "获取本地聊天图片链接，默认优先本地较高清版本；本地文件缺失时返回错误。返回链接后需实际读取图片，本地可能仅有缩略图。",
        object_schema(
            {
                **COMMON_ACCOUNT,
                "md5": string_schema("图片 MD5。"),
                "file_id": string_schema("图片文件标识。"),
                "server_id": int_schema("原图片消息的服务端 ID，远程补图需要。"),
                "msg_svr_id": int_schema("server_id 的兼容别名。"),
                "username": string_schema("图片所属会话。"),
                "src_create_time": int_schema("原消息时间戳。"),
                "file_size": int_schema("原图片文件大小。", minimum=0),
                "record_index": int_schema("合并转发中的图片索引。", minimum=0),
                "record_index_path": string_schema("嵌套合并转发中的索引路径。"),
                "record_attach": string_schema("消息返回的附件定位信息。"),
                "deep_scan": bool_schema("允许扩大本地文件搜索范围。", default=False),
                "prefer_live": bool_schema("比较本地候选图片尺寸，优先较高清版本。", default=True),
            },
            additional_properties=True,
        ),
        _chat_image_url,
        package="wechat.media",
    )
    _register("wechat.media.get_chat_emoji_url", "Build a URL for a chat emoji message resource.", object_schema(additional_properties=True), _chat_emoji_url, package="wechat.media")
    _register("wechat.media.get_chat_video_thumb_url", "Build a URL for a chat video thumbnail.", object_schema(additional_properties=True), _chat_video_thumb_url, package="wechat.media")
    _register("wechat.media.get_chat_video_url", "Build a URL for a chat video resource.", object_schema(additional_properties=True), _chat_video_url, package="wechat.media")
    _register("wechat.media.get_chat_voice_url", "Build a URL for a chat voice file. This does not transcribe audio.", object_schema(additional_properties=True), _chat_voice_url, package="wechat.media")
    _register("wechat.media.get_decrypted_resource_url", "Build a URL for a previously decrypted resource by MD5.", object_schema({**COMMON_ACCOUNT, "md5": string_schema("32-character resource md5.")}, required=["md5"]), _decrypted_media_resource_url, package="wechat.media")
    _register("wechat.media.get_proxy_image_url", "Build a backend proxy URL for a remote chat image.", object_schema({"url": string_schema("Remote image URL.")}, required=["url"]), _chat_proxy_image_url, package="wechat.media")
    _register("wechat.media.get_favicon_url", "Build a backend URL for a web page favicon.", object_schema({"url": string_schema("Page URL.")}, required=["url"]), _chat_favicon_url, package="wechat.media")
    _register("wechat.biz.get_proxy_image_url", "Build a backend proxy URL for an official-account image.", object_schema({"url": string_schema("Remote image URL.")}, required=["url"]), _biz_proxy_image_url, package="wechat.biz")

    _register("wechat.mobile.get_overview", "Return a compact mobile overview and suggested next tools.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "session_limit": int_schema("Session count.", minimum=1, maximum=30), "moments_limit": int_schema("Moments count.", minimum=0, maximum=10), "include_moments": bool_schema("Include Moments preview.", default=False)}), _mobile_overview, package="wechat.mobile")
    _register("wechat.mobile.get_home_snapshot", "Return a mobile-friendly account/session/Moments readiness snapshot. Chat sessions use the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "session_limit": int_schema("Session count.", minimum=1, maximum=80), "moments_limit": int_schema("Moments count.", minimum=0, maximum=30), "include_moments": bool_schema("Include Moments preview.", default=True), "include_hidden": bool_schema("Include hidden sessions.", default=False), "include_official": bool_schema("Include official sessions.", default=False), "preview": string_schema("Session preview mode.")}), _mobile_home_snapshot, package="wechat.mobile")
    _register("wechat.mobile.resolve_target", "Resolve a fuzzy target to contacts, sessions, Moments users, or official accounts. Session lookup uses the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "query": string_schema("Target clue."), "target_type": string_schema("auto, contact, session, moments_user, or biz."), "limit": int_schema("Maximum candidates.", minimum=1, maximum=20)}, required=["query"]), _mobile_resolve_target, package="wechat.mobile")
    _register("wechat.mobile.search_context", "Search messages plus lightweight session/contact/Moments context for mobile UI. Message search uses the selected decrypted snapshot index.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "query": string_schema("Search text."), "limit": int_schema("Per-section result count.", minimum=1, maximum=50), "offset": int_schema("Message result offset.", minimum=0), "cursor": string_schema("Opaque pagination cursor bound to client scope."), "include_moments": bool_schema("Include Moments matches.", default=True), "include_contacts": bool_schema("Include contact matches.", default=True)}, required=["query"]), _mobile_search_context, package="wechat.mobile")
    _register("wechat.mobile.search_chat", "Search chat messages with optional small context windows. Uses the selected decrypted snapshot index.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "query": string_schema("Search text."), "username": string_schema("Optional session username."), "sender": string_schema("Optional sender username."), "session_type": string_schema("group or single."), "start_time": int_schema("Optional Unix seconds start.", minimum=0), "end_time": int_schema("Optional Unix seconds end.", minimum=0), "render_types": string_schema("Optional render types."), "limit": int_schema("Hit count.", minimum=1, maximum=50), "offset": int_schema("Offset cursor.", minimum=0), "cursor": string_schema("Opaque pagination cursor bound to client scope."), "context_mode": string_schema("none, top_hits, or selected."), "before": int_schema("Context messages before.", minimum=0, maximum=5), "after": int_schema("Context messages after.", minimum=0, maximum=5), "anchor_id": string_schema("Selected anchor id.")}, required=["query"]), _mobile_search_chat, package="wechat.mobile")
    _register("wechat.mobile.get_chat_context", "Return a compact chat context by recent page, anchor, or day. Recent mode uses the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Session username."), "target": string_schema("Optional fuzzy session clue."), "mode": string_schema("recent, around, or day."), "anchor_id": string_schema("Message anchor id."), "message_id": string_schema("Alias for anchor_id."), "date": string_schema("YYYY-MM-DD for day mode."), "limit": int_schema("Message count.", minimum=1, maximum=100), "offset": int_schema("Message offset.", minimum=0), "cursor": string_schema("Opaque pagination cursor bound to client scope."), "order": string_schema("asc or desc."), "render_types": string_schema("Optional render type filter."), "before": int_schema("Messages before anchor.", minimum=0, maximum=30), "after": int_schema("Messages after anchor.", minimum=0, maximum=30)}), _mobile_get_chat_context, package="wechat.mobile")
    _register("wechat.mobile.get_session_bundle", "Return one session's metadata, messages, and optional calendar counts for mobile UI. Messages use the selected decrypted snapshot.", object_schema({**COMMON_ACCOUNT, **CHAT_SOURCE, "username": string_schema("Session username."), "limit": int_schema("Message count.", minimum=1, maximum=100), "offset": int_schema("Message offset.", minimum=0), "cursor": string_schema("Opaque pagination cursor bound to client scope."), "order": string_schema("asc or desc."), "render_types": string_schema("Optional render type filter."), "year": int_schema("Optional year for daily counts."), "month": int_schema("Optional month for daily counts.", minimum=1, maximum=12)}, required=["username"]), _mobile_session_bundle, package="wechat.mobile")
    _register("wechat.mobile.search_moments", "Search Moments posts with compact media references.", object_schema({**COMMON_ACCOUNT, "query": string_schema("Content keyword."), "poster": string_schema("Optional poster clue."), "usernames": array_schema("Poster usernames.", string_schema("Username.")), "limit": int_schema("Post count.", minimum=1, maximum=30), "offset": int_schema("Offset cursor.", minimum=0), "cursor": string_schema("Opaque pagination cursor bound to client scope.")}), _mobile_search_moments, package="wechat.mobile")
    _register("wechat.mobile.get_media_links", "Return URL resources for chat, Moments, avatar, link, or emoji media.", object_schema(additional_properties=True), _mobile_get_media_links, package="wechat.mobile")
    _register("wechat.mobile.get_message_media_bundle", "Return likely media URLs for a message or link without fetching binary content.", object_schema(additional_properties=True), _mobile_message_media_bundle, package="wechat.mobile")
    _register("wechat.mobile.get_analytics", "Return compact analytics data by metric without loading full annual payloads. Chat daily-count analytics use the selected decrypted snapshot.", object_schema({**CHAT_SOURCE}, additional_properties=True), _mobile_get_analytics, package="wechat.mobile")


_install_tools()
