"""Authoritative WeChat contact label membership resolution for filtering and export.

Only reads verified membership sources from the local ``contact.db``:
1. ``contact.extra_buffer`` top-level protobuf field 30 (UTF-8 comma-separated integer label IDs)
2. Explicit ``label_id_list``, ``label_ids``, or ``label_list`` columns on ``contact``

Never infers current label membership from ``FMessageTable.label_ids_`` or ``stranger``.
Explicitly distinguishes ``empty_label`` (valid schema, 0 members), ``unsupported_schema``
(HTTP 422), and ``read_failed`` (HTTP 500).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

from .account_identity import resolve_account_username
from .chat_export_service import (
    _load_export_session_targets,
    build_chat_export_targets_preview,
)
from .chat_helpers import (
    _build_avatar_url,
    _pick_display_name,
    _should_keep_session,
)
from .snapshot_registry import account_work, resolve_account_database_dir, snapshot_generation
from .sqlite_diagnostics import is_usable_sqlite_db, open_sqlite_readonly

_EXPLICIT_LABEL_COLUMNS = ("label_id_list", "label_ids", "label_list")
_EXTRA_BUFFER_COLUMNS = ("extra_buffer", "extrabuffer")
_LABEL_ID_RE = re.compile(r"^\d+$")
_VALID_CHAT_TYPES = frozenset({"all", "singles", "groups"})

EXCLUDE_REASON_LABELS: dict[str, str] = {
    "group_chat": "群聊不参与按标签导出私聊",
    "self_account": "当前登录账号自身不可导出",
    "official_account": "公众号（未包含公众号会话）",
    "system_or_service": "系统或服务账号不可导出",
    "hidden_session": "隐藏会话（未包含隐藏会话）",
    "no_chat_history": "暂无可导出的本地私聊记录",
    "type_filtered": "已被会话类型筛选排除（按标签仅导出私聊）",
}


class ContactLabelError(RuntimeError):
    """Structured error for contact label membership and validation failures."""

    def __init__(self, code: str, status_code: int, message: str) -> None:
        super().__init__(message)
        self.code = str(code or "read_failed")
        self.status_code = int(status_code)
        self.message = str(message)

    def to_http_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


from .shared_utils import (
    decode_protobuf_varint as _decode_varint,
    quote_sql_ident as _quote_ident,
    safe_int as _safe_int,
)

def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace").replace("\x00", "").strip()
    return str(value).replace("\x00", "").strip()


def _canonical_label_id(raw: Any) -> str:
    text = _text(raw)
    if not text:
        return ""
    if _LABEL_ID_RE.fullmatch(text):
        return str(int(text))
    return text


def _encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("Varint must be non-negative")
    out = bytearray()
    while True:
        part = value & 0x7F
        value >>= 7
        if value:
            out.append(part | 0x80)
        else:
            out.append(part)
            return bytes(out)


def encode_extra_buffer_field30(label_ids: Iterable[str | int]) -> bytes:
    """Encode label IDs into top-level protobuf field 30 (wire_type=2, UTF-8 CSV)."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in label_ids:
        token = _canonical_label_id(raw)
        if not token:
            continue
        if not _LABEL_ID_RE.fullmatch(token):
            raise ValueError(f"Invalid integer contact label id: {raw!r}")
        if token not in seen:
            seen.add(token)
            tokens.append(token)
    payload = ",".join(tokens).encode("utf-8")
    tag = (30 << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def parse_label_id_csv(raw: Any, *, field_source: str) -> list[str]:
    """Parse comma-separated integer label IDs; reject unrecognized non-integer formats."""
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray, memoryview)):
        try:
            text = bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                f"{field_source} 不是有效的 UTF-8 文本，无法确认标签成员关系。",
            ) from exc
    elif isinstance(raw, bool):
        raise ContactLabelError(
            "unsupported_schema",
            422,
            f"{field_source} 包含布尔值，不符合已知标签成员结构。",
        )
    elif isinstance(raw, int):
        if raw < 0:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                f"{field_source} 包含无效的负数标签 ID。",
            )
        return [str(raw)]
    elif isinstance(raw, str):
        text = raw
    else:
        raise ContactLabelError(
            "unsupported_schema",
            422,
            f"{field_source} 数据类型不受支持，无法确认标签成员关系。",
        )

    if "\x00" in text:
        raise ContactLabelError(
            "unsupported_schema",
            422,
            f"{field_source} 包含空字节，不符合逗号分隔标签 ID 格式。",
        )

    out: list[str] = []
    seen: set[str] = set()
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        if not _LABEL_ID_RE.fullmatch(token):
            raise ContactLabelError(
                "unsupported_schema",
                422,
                f"{field_source} 包含非整数标签标识，属于未验证的标签成员结构。",
            )
        canonical = str(int(token))
        if canonical not in seen:
            seen.add(canonical)
            out.append(canonical)
    return out


def parse_extra_buffer_label_ids(extra_buffer: Any) -> list[str]:
    """Extract label IDs from top-level protobuf field 30 of ``contact.extra_buffer``."""
    if extra_buffer is None:
        return []
    if isinstance(extra_buffer, str):
        if extra_buffer == "":
            return []
        raise ContactLabelError(
            "unsupported_schema",
            422,
            "contact.extra_buffer 不是二进制 protobuf 数据，无法确认标签成员关系。",
        )
    if isinstance(extra_buffer, (bytes, bytearray, memoryview)):
        raw = bytes(extra_buffer)
    else:
        raise ContactLabelError(
            "unsupported_schema",
            422,
            "contact.extra_buffer 类型不受支持，无法确认标签成员关系。",
        )
    if not raw:
        return []

    out: list[str] = []
    seen: set[str] = set()
    idx = 0
    n = len(raw)
    while idx < n:
        tag, idx_next = _decode_varint(raw, idx)
        if tag is None or tag == 0:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact.extra_buffer 不是可识别的 top-level protobuf 结构。",
            )
        idx = idx_next
        field_no = tag >> 3
        wire_type = tag & 0x7
        if field_no <= 0:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact.extra_buffer 包含无效的 protobuf 字段编号。",
            )
        if wire_type == 0:
            if field_no == 30:
                raise ContactLabelError(
                    "unsupported_schema",
                    422,
                    "contact.extra_buffer field 30 的 wire type 不符合 UTF-8 字符串格式。",
                )
            val, idx_next = _decode_varint(raw, idx)
            if val is None:
                raise ContactLabelError(
                    "unsupported_schema",
                    422,
                    "contact.extra_buffer 包含截断的 protobuf varint 字段。",
                )
            idx = idx_next
        elif wire_type == 1:
            if field_no == 30 or idx + 8 > n:
                raise ContactLabelError(
                    "unsupported_schema",
                    422,
                    "contact.extra_buffer 包含损坏或不受支持的 64 位字段。",
                )
            idx += 8
        elif wire_type == 2:
            size, idx_next = _decode_varint(raw, idx)
            if size is None or size < 0 or idx_next + size > n:
                raise ContactLabelError(
                    "unsupported_schema",
                    422,
                    "contact.extra_buffer 包含截断的 length-delimited 字段。",
                )
            chunk = raw[idx_next : idx_next + size]
            idx = idx_next + size
            if field_no == 30:
                for lid in parse_label_id_csv(chunk, field_source="contact.extra_buffer field 30"):
                    if lid not in seen:
                        seen.add(lid)
                        out.append(lid)
        elif wire_type == 5:
            if field_no == 30 or idx + 4 > n:
                raise ContactLabelError(
                    "unsupported_schema",
                    422,
                    "contact.extra_buffer 包含损坏或不受支持的 32 位字段。",
                )
            idx += 4
        else:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                f"contact.extra_buffer 包含不受支持的 protobuf wire type ({wire_type})。",
            )
    return out


def read_contact_label_catalog(
    conn: sqlite3.Connection,
    *,
    require_label_table: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    """Read ``contact_label`` / ``contactlabel`` dictionary from ``contact.db``."""
    try:
        table_rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    except sqlite3.Error as exc:
        raise ContactLabelError("read_failed", 500, f"读取 contact.db 表结构失败: {exc}") from exc

    tables_by_lower = {
        _text(r[0]).lower(): _text(r[0])
        for r in table_rows
        if _text(r[0])
    }
    label_table = tables_by_lower.get("contact_label") or tables_by_lower.get("contactlabel")
    if not label_table:
        if require_label_table:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact.db 缺少 contact_label 表，无法验证标签定义与成员关系。",
            )
        if "contact" not in tables_by_lower:
            raise ContactLabelError(
                "unsupported_schema",
                400,
                "contact.db 缺少有效的联系人表结构，无法读取标签",
            )
        return [], {}, tables_by_lower

    quoted_table = _quote_ident(label_table)
    try:
        col_rows = conn.execute(f"PRAGMA table_info({quoted_table})").fetchall()
    except sqlite3.Error as exc:
        raise ContactLabelError("read_failed", 500, f"读取 {label_table} 表结构失败: {exc}") from exc

    cols_by_lower = {
        _text(r[1]).lower(): _text(r[1])
        for r in col_rows
        if len(r) > 1 and _text(r[1])
    }
    id_col = next(
        (cols_by_lower[c] for c in ("label_id_", "label_id", "labelid", "id") if c in cols_by_lower),
        None,
    )
    name_col = next(
        (cols_by_lower[c] for c in ("label_name_", "label_name", "labelname", "name") if c in cols_by_lower),
        None,
    )
    sort_col = next(
        (cols_by_lower[c] for c in ("sort_order_", "sort_order", "sortorder", "order") if c in cols_by_lower),
        None,
    )
    if not id_col or not name_col:
        raise ContactLabelError(
            "unsupported_schema",
            422 if require_label_table else 400,
            f"{label_table} 缺少必要的标签字段（id/name）",
        )

    quoted_id = _quote_ident(id_col)
    quoted_name = _quote_ident(name_col)
    if sort_col:
        quoted_sort = _quote_ident(sort_col)
        sql = (
            f"SELECT {quoted_id} AS label_id, {quoted_name} AS label_name, "
            f"COALESCE({quoted_sort}, 0) AS sort_order "
            f"FROM {quoted_table} "
            f"ORDER BY sort_order ASC, label_id ASC"
        )
    else:
        sql = (
            f"SELECT {quoted_id} AS label_id, {quoted_name} AS label_name, 0 AS sort_order "
            f"FROM {quoted_table} "
            f"ORDER BY label_id ASC"
        )

    try:
        rows = conn.execute(sql).fetchall()
    except sqlite3.Error as exc:
        raise ContactLabelError("read_failed", 500, f"读取联系人标签失败: {exc}") from exc

    labels: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    seen_ids: set[str] = set()
    for row in rows:
        lid = _text(row["label_id"])
        lname = _text(row["label_name"])
        if not lid or not lname or lid in seen_ids:
            continue
        seen_ids.add(lid)
        entry = {
            "id": lid,
            "name": lname,
            "sortOrder": _safe_int(row["sort_order"], 0),
        }
        labels.append(entry)
        by_id[lid] = entry
        canonical = _canonical_label_id(lid)
        if canonical and canonical not in by_id:
            by_id[canonical] = entry
    return labels, by_id, tables_by_lower


def compute_label_preview_version(
    *,
    account: str,
    snapshot_gen: str,
    label_id: str,
    include_hidden: bool,
    include_official: bool,
    q: str,
    chat_type: str,
    member_usernames: Iterable[str],
    eligible_usernames: Iterable[str],
) -> str:
    payload = {
        "v": 1,
        "account": str(account),
        "snapshotGeneration": str(snapshot_gen),
        "labelId": str(label_id),
        "includeHidden": bool(include_hidden),
        "includeOfficial": bool(include_official),
        "q": str(q),
        "chatType": str(chat_type),
        "memberUsernames": sorted({str(u) for u in member_usernames if str(u)}),
        "eligibleUsernames": sorted({str(u) for u in eligible_usernames if str(u)}),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _open_contact_db_strict(account_dir: Path) -> sqlite3.Connection:
    db_path = resolve_account_database_dir(account_dir) / "contact.db"
    if not db_path.exists():
        raise ContactLabelError(
            "contact_db_not_found",
            404,
            f"contact.db not found for account: {account_dir.name}",
        )
    if not is_usable_sqlite_db(db_path):
        raise ContactLabelError(
            "read_failed",
            500,
            "contact.db 损坏或无法作为 SQLite 数据库读取。",
        )
    try:
        conn = open_sqlite_readonly(db_path)
        conn.row_factory = sqlite3.Row
        conn.text_factory = lambda b: b.decode("utf-8", "replace")
        return conn
    except sqlite3.Error as exc:
        raise ContactLabelError("read_failed", 500, f"无法打开 contact.db: {exc}") from exc


def _resolve_contact_label_roster_unlocked(
    *,
    account_dir: Path,
    label_id: str,
    include_hidden: bool,
    include_official: bool,
    q: str,
    chat_type: str,
    base_url: str,
) -> dict[str, Any]:
    requested_label_id = _text(label_id)
    if not requested_label_id:
        raise ContactLabelError("label_not_found", 404, "标签 ID 不能为空。")
    chat_type_norm = str(chat_type or "all").strip().lower()
    if chat_type_norm not in _VALID_CHAT_TYPES:
        raise ContactLabelError("invalid_filter", 400, f"无效的会话类型筛选：{chat_type}")
    q_norm = _text(q)
    q_lower = q_norm.lower()

    gen = snapshot_generation(account_dir)
    conn = _open_contact_db_strict(account_dir)
    try:
        _labels, labels_by_id, tables_by_lower = read_contact_label_catalog(
            conn,
            require_label_table=True,
        )
        label_entry = labels_by_id.get(requested_label_id) or labels_by_id.get(
            _canonical_label_id(requested_label_id)
        )
        if label_entry is None:
            raise ContactLabelError(
                "label_not_found",
                404,
                f"未在当前账号中找到标签：{requested_label_id}",
            )
        canonical_target_id = _canonical_label_id(label_entry["id"])

        contact_table = tables_by_lower.get("contact")
        if not contact_table:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact.db 缺少 contact 表，无法验证标签成员关系。",
            )
        quoted_contact = _quote_ident(contact_table)
        try:
            contact_col_rows = conn.execute(f"PRAGMA table_info({quoted_contact})").fetchall()
        except sqlite3.Error as exc:
            raise ContactLabelError("read_failed", 500, f"读取 contact 表结构失败: {exc}") from exc

        contact_cols_by_lower = {
            _text(r[1]).lower(): _text(r[1])
            for r in contact_col_rows
            if len(r) > 1 and _text(r[1])
        }
        username_col = contact_cols_by_lower.get("username") or contact_cols_by_lower.get("user_name")
        if not username_col:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact 表缺少 username 字段，无法解析标签成员。",
            )

        explicit_cols = [
            contact_cols_by_lower[c]
            for c in _EXPLICIT_LABEL_COLUMNS
            if c in contact_cols_by_lower
        ]
        extra_buffer_col = next(
            (contact_cols_by_lower[c] for c in _EXTRA_BUFFER_COLUMNS if c in contact_cols_by_lower),
            None,
        )
        if not explicit_cols and not extra_buffer_col:
            raise ContactLabelError(
                "unsupported_schema",
                422,
                "contact 表缺少受支持的标签成员字段（extra_buffer 或 label_id_list/label_ids/label_list），"
                "不会从好友申请表或陌生人表推断成员。",
            )

        schema_sources: list[str] = []
        if extra_buffer_col:
            schema_sources.append("contact.extra_buffer.field_30")
        for col in explicit_cols:
            schema_sources.append(f"contact.{col}")

        select_parts: list[str] = [f"{_quote_ident(username_col)} AS _username"]
        for opt_alias, candidates in (
            ("remark", ("remark", "conremark")),
            ("nick_name", ("nick_name", "nickname")),
            ("alias", ("alias",)),
        ):
            found = next((contact_cols_by_lower[c] for c in candidates if c in contact_cols_by_lower), None)
            if found:
                select_parts.append(f"{_quote_ident(found)} AS {opt_alias}")
            else:
                select_parts.append(f"'' AS {opt_alias}")

        for idx, col in enumerate(explicit_cols):
            select_parts.append(f"{_quote_ident(col)} AS _explicit_label_{idx}")
        if extra_buffer_col:
            select_parts.append(f"{_quote_ident(extra_buffer_col)} AS _extra_buffer")

        try:
            contact_rows = conn.execute(
                f"SELECT {', '.join(select_parts)} FROM {quoted_contact}"
            ).fetchall()
        except sqlite3.Error as exc:
            raise ContactLabelError("read_failed", 500, f"读取 contact 表失败: {exc}") from exc

        # Deduplicate full contact rows by username BEFORE membership filtering, counting, and paging.
        deduped_contacts: dict[str, dict[str, Any]] = {}
        for row in contact_rows:
            uname = _text(row["_username"])
            if not uname:
                continue
            row_label_ids: set[str] = set()
            for idx, col in enumerate(explicit_cols):
                row_label_ids.update(
                    parse_label_id_csv(row[f"_explicit_label_{idx}"], field_source=f"contact.{col}")
                )
            if extra_buffer_col:
                row_label_ids.update(parse_extra_buffer_label_ids(row["_extra_buffer"]))

            remark = _text(row["remark"])
            nick_name = _text(row["nick_name"])
            alias = _text(row["alias"])
            existing = deduped_contacts.get(uname)
            if existing is None:
                deduped_contacts[uname] = {
                    "username": uname,
                    "remark": remark,
                    "nick_name": nick_name,
                    "alias": alias,
                    "label_ids": row_label_ids,
                }
            else:
                existing["label_ids"].update(row_label_ids)
                if not existing["remark"] and remark:
                    existing["remark"] = remark
                if not existing["nick_name"] and nick_name:
                    existing["nick_name"] = nick_name
                if not existing["alias"] and alias:
                    existing["alias"] = alias
    finally:
        conn.close()

    # Resolve full deduplicated member roster for the requested label.
    label_members = [
        info
        for info in deduped_contacts.values()
        if canonical_target_id in info["label_ids"] or label_entry["id"] in info["label_ids"]
    ]

    try:
        targets_preview = build_chat_export_targets_preview(
            account_dir=account_dir,
            source="decrypted",
            include_hidden=bool(include_hidden),
            include_official=bool(include_official),
            base_url=base_url,
        )
        _session_rows, session_hidden_by_username = _load_export_session_targets(account_dir)
    except (sqlite3.Error, OSError) as exc:
        raise ContactLabelError("read_failed", 500, f"读取导出目标会话失败: {exc}") from exc

    self_aliases = {account_dir.name, resolve_account_username(account_dir)}
    direct_targets_by_username: dict[str, dict[str, Any]] = {
        str(item["username"]): item
        for item in (targets_preview.get("targets") or [])
        if item.get("username") and not bool(item.get("isGroup"))
    }
    base = str(base_url or "").rstrip("/")

    all_member_items: list[dict[str, Any]] = []
    for info in label_members:
        uname = info["username"]
        display_name = _pick_display_name(info, uname)
        target = direct_targets_by_username.get(uname)
        is_group = uname.endswith("@chatroom")
        is_hidden = bool(int(session_hidden_by_username.get(uname) or 0) == 1)
        in_session_list = bool(target.get("inSessionList")) if target is not None else False
        avatar_path = _build_avatar_url(account_dir.name, uname)
        avatar = target["avatar"] if target is not None else (f"{base}{avatar_path}" if base else avatar_path)

        eligible = False
        exclude_reason: Optional[str] = None
        if is_group:
            exclude_reason = "group_chat"
        elif uname in self_aliases:
            exclude_reason = "self_account"
        elif not _should_keep_session(uname, include_official=bool(include_official)):
            if uname.startswith("gh_") and not bool(include_official):
                exclude_reason = "official_account"
            else:
                exclude_reason = "system_or_service"
        elif not bool(include_hidden) and is_hidden:
            exclude_reason = "hidden_session"
        elif target is None:
            exclude_reason = "no_chat_history"
        elif chat_type_norm == "groups":
            exclude_reason = "type_filtered"
        else:
            eligible = True

        all_member_items.append(
            {
                "username": uname,
                "name": display_name,
                "displayName": display_name,
                "remark": info["remark"],
                "nickname": info["nick_name"],
                "alias": info["alias"],
                "avatar": avatar,
                "isGroup": is_group,
                "isHidden": is_hidden,
                "inSessionList": in_session_list,
                "eligible": eligible,
                "excludeReason": exclude_reason,
                "excludeReasonLabel": EXCLUDE_REASON_LABELS.get(exclude_reason, "") if exclude_reason else "",
            }
        )

    # Sort deterministically by (displayName, username) so duplicate display names stay distinct and stable.
    all_member_items.sort(key=lambda item: (item["displayName"].casefold(), item["username"]))

    # Apply keyword filter BEFORE counting filtered/eligible/excluded and paging.
    if q_lower:
        filtered_items = [
            item
            for item in all_member_items
            if (
                q_lower in item["displayName"].lower()
                or q_lower in item["remark"].lower()
                or q_lower in item["nickname"].lower()
                or q_lower in item["alias"].lower()
                or q_lower in item["username"].lower()
            )
        ]
    else:
        filtered_items = all_member_items

    eligible_all = [item for item in filtered_items if item["eligible"]]
    excluded_all = [item for item in filtered_items if not item["eligible"]]
    excluded_by_reason: dict[str, int] = {}
    for item in excluded_all:
        reason = item["excludeReason"] or "unknown"
        excluded_by_reason[reason] = excluded_by_reason.get(reason, 0) + 1

    all_member_usernames = [item["username"] for item in all_member_items]
    eligible_usernames = [item["username"] for item in eligible_all]
    excluded_usernames = [item["username"] for item in excluded_all]
    preview_version = compute_label_preview_version(
        account=account_dir.name,
        snapshot_gen=gen,
        label_id=label_entry["id"],
        include_hidden=bool(include_hidden),
        include_official=bool(include_official),
        q=q_norm,
        chat_type=chat_type_norm,
        member_usernames=all_member_usernames,
        eligible_usernames=eligible_usernames,
    )

    return {
        "account": account_dir.name,
        "source": "decrypted",
        "dataSource": "decrypted",
        "snapshotGeneration": gen,
        "label": label_entry,
        "membershipStatus": "empty_label" if len(all_member_items) == 0 else "ok",
        "schemaSources": schema_sources,
        "filters": {
            "includeHidden": bool(include_hidden),
            "includeOfficial": bool(include_official),
            "q": q_norm,
            "chatType": chat_type_norm,
        },
        "labelPreviewVersion": preview_version,
        "totalMembers": len(all_member_items),
        "filteredTotal": len(filtered_items),
        "eligibleTotal": len(eligible_all),
        "excludedTotal": len(excluded_all),
        "excludedByReason": excluded_by_reason,
        "_filteredItems": filtered_items,
        "_eligibleUsernames": eligible_usernames,
        "_excludedUsernames": excluded_usernames,
        "_allAccountTargetUsernames": {
            str(item["username"])
            for item in (targets_preview.get("targets") or [])
            if item.get("username")
        },
    }


def resolve_contact_label_members(
    *,
    account_dir: Path,
    label_id: str,
    include_hidden: bool = True,
    include_official: bool = False,
    q: Optional[str] = None,
    chat_type: str = "all",
    limit: int = 200,
    offset: int = 0,
    base_url: str = "",
) -> dict[str, Any]:
    """Resolve paged contact label members and eligible direct chat targets."""
    limit_clamped = max(1, min(int(limit or 200), 500))
    offset_clamped = max(0, int(offset or 0))
    with account_work(account_dir):
        full = _resolve_contact_label_roster_unlocked(
            account_dir=account_dir,
            label_id=label_id,
            include_hidden=include_hidden,
            include_official=include_official,
            q=q or "",
            chat_type=chat_type,
            base_url=base_url,
        )
    filtered_items: list[dict[str, Any]] = full["_filteredItems"]
    page_items = filtered_items[offset_clamped : offset_clamped + limit_clamped]
    has_more = (offset_clamped + len(page_items)) < len(filtered_items)
    return {
        "status": "success",
        "account": full["account"],
        "source": full["source"],
        "dataSource": full["dataSource"],
        "snapshotGeneration": full["snapshotGeneration"],
        "label": full["label"],
        "membershipStatus": full["membershipStatus"],
        "schemaSources": full["schemaSources"],
        "filters": full["filters"],
        "labelPreviewVersion": full["labelPreviewVersion"],
        "totalMembers": full["totalMembers"],
        "filteredTotal": full["filteredTotal"],
        "eligibleTotal": full["eligibleTotal"],
        "excludedTotal": full["excludedTotal"],
        "excludedByReason": full["excludedByReason"],
        "offset": offset_clamped,
        "limit": limit_clamped,
        "hasMore": has_more,
        "members": page_items,
        "eligibleTargets": [item for item in page_items if item["eligible"]],
        "excludedMembers": [item for item in page_items if not item["eligible"]],
    }


def resolve_contact_label_members_for_export_validation(
    *,
    account_dir: Path,
    label_id: str,
    include_hidden: bool = True,
    include_official: bool = False,
    q: Optional[str] = None,
    chat_type: str = "all",
) -> dict[str, Any]:
    """Return full unpaged label membership & eligibility sets for pre-enqueue validation."""
    with account_work(account_dir):
        full = _resolve_contact_label_roster_unlocked(
            account_dir=account_dir,
            label_id=label_id,
            include_hidden=include_hidden,
            include_official=include_official,
            q=q or "",
            chat_type=chat_type,
            base_url="",
        )
    return {
        "account": full["account"],
        "snapshotGeneration": full["snapshotGeneration"],
        "label": full["label"],
        "membershipStatus": full["membershipStatus"],
        "labelPreviewVersion": full["labelPreviewVersion"],
        "eligibleUsernames": set(full["_eligibleUsernames"]),
        "excludedUsernames": set(full["_excludedUsernames"]),
        "accountTargetUsernames": set(full["_allAccountTargetUsernames"]),
    }
