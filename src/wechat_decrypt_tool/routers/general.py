from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import parse_qs, quote, unquote, urlsplit
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..access_control import local_only
from ..app_paths import get_output_dir
from ..logging_config import get_logger

logger = get_logger(__name__)
from ..chat_accounts import resolve_chat_account_context
from ..native_send.errors import NativeFriendOutcomeUnknownError, NativeValidationError
from ..native_send.friend_service import (
    check_contact_db_friend_status,
    compute_row_friend_identity,
    evaluate_friend_verification_state,
    get_native_friend_service,
    parse_friend_detail_expired,
    resolve_friend_nickname,
)
from ..native_send.models import FriendAcceptReceipt, is_valid_identifier, validate_friend_labels, validate_friend_remark
from ..data_source import normalize_data_source
from ..chat_helpers import (
    _build_avatar_url,
    _decode_message_content,
    _infer_message_brief_by_local_type,
    _infer_transfer_status_text,
    _iter_message_db_paths,
    _load_contact_rows,
    _parse_app_message,
    _parse_system_message_content,
    _pick_display_name,
    _resolve_msg_table_name_by_map,
)
from ..anti_revoke import get_anti_revoke_db_path
from ..contact_labels import (
    ContactLabelError,
    read_contact_label_catalog,
    resolve_contact_label_members,
)
from ..sqlite_diagnostics import is_usable_sqlite_db, open_sqlite_readonly
from ..snapshot_registry import account_work, resolve_account_database_dir, snapshot_generation

router = APIRouter()

_MAX_LIMIT = 500
_JS_MAX_SAFE_INTEGER = (1 << 53) - 1
_SQLITE_INT64_MIN = -(1 << 63)
_SQLITE_INT64_MAX = (1 << 63) - 1


def _json_safe_int(value: Any, default: int = 0) -> int | str:
    iv = _safe_int(value, default)
    if abs(iv) > _JS_MAX_SAFE_INTEGER:
        return str(iv)
    return iv


def _sqlite_int_param(value: int) -> int | str:
    if _SQLITE_INT64_MIN <= value <= _SQLITE_INT64_MAX:
        return value
    return str(value)


def _clamp_limit(value: int | None, default: int = 80) -> int:
    try:
        v = int(value if value is not None else default)
    except Exception:
        v = default
    if v <= 0:
        return default
    return min(v, _MAX_LIMIT)


def _clamp_offset(value: int | None) -> int:
    try:
        v = int(value or 0)
    except Exception:
        v = 0
    return max(v, 0)


def _general_context(account: Optional[str]):
    ctx = resolve_chat_account_context(account)
    db_path = resolve_account_database_dir(ctx.account_dir) / "general.db"
    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"general.db not found for account: {ctx.name}")
    if not is_usable_sqlite_db(db_path):
        raise HTTPException(status_code=400, detail="general.db is not a usable SQLite database.")
    return ctx, db_path


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    # Some WeChat TEXT columns contain protobuf-ish bytes. Decode lossy so a single
    # bad value does not break list endpoints.
    conn.text_factory = lambda b: b.decode("utf-8", "replace")
    return conn


from ..shared_utils import (
    decode_protobuf_varint as _decode_varint,
    quote_sql_ident as _quote_ident,
    safe_int as _safe_int,
)






class _SQLiteSource:
    source = "decrypted"

    def __init__(self, db_path: Path, *, requested_source: str = "decrypted") -> None:
        self.db_path = Path(db_path)
        self.requested_source = requested_source
        self._conn = _connect(self.db_path)

    def __enter__(self) -> "_SQLiteSource":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def execute(self, *args: Any, **kwargs: Any):
        return self._conn.execute(*args, **kwargs)

    def executemany(self, *args: Any, **kwargs: Any):
        return self._conn.executemany(*args, **kwargs)

    def close(self) -> None:
        self._conn.close()








def _open_db_source(
    ctx: Any, *, source: str = "auto", db_group: str, db_name: str, decrypted_name: str,
) -> _SQLiteSource:
    source_norm = normalize_data_source(source)
    db_path = resolve_account_database_dir(ctx.account_dir) / decrypted_name
    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"{decrypted_name} not found for account: {ctx.name}")
    if not is_usable_sqlite_db(db_path):
        raise HTTPException(status_code=400, detail=f"{decrypted_name} is not a usable SQLite database.")
    return _SQLiteSource(db_path, requested_source=source_norm)


def _open_general_source(ctx: Any, source: str = "auto") -> _SQLiteSource:
    return _open_db_source(
        ctx,
        source=source,
        db_group="general",
        db_name="general.db",
        decrypted_name="general.db",
    )


def _source_meta(conn: Any) -> dict[str, Any]:
    return {"dataSource": conn.source}


def _time_text(value: Any) -> str:
    ts = _safe_int(value, 0)
    if ts <= 0:
        return ""
    if ts > 10_000_000_000:
        ts = ts // 1000
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _text(value: Any, *, max_len: int | None = None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        try:
            out = value.decode("utf-8", "replace")
        except Exception:
            out = ""
    else:
        out = str(value)
    out = out.replace("\x00", "").strip()
    if max_len and len(out) > max_len:
        return out[:max_len] + f"…（len={len(out)}）"
    return out


def _blob_len(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, (bytes, bytearray)):
        return len(value)
    return len(str(value).encode("utf-8", "replace"))


def _json_obj(value: Any) -> dict[str, Any]:
    raw = _text(value)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _coerce_blob_bytes(value: Any) -> bytes:
    if value is None:
        return b""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    text = str(value or "").strip()
    if not text:
        return b""
    compact = re.sub(r"\s+", "", text)
    if compact.lower().startswith("0x"):
        compact = compact[2:]
    if len(compact) >= 2 and len(compact) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            return bytes.fromhex(compact)
        except Exception:
            return b""
    return text.encode("utf-8", "replace")


def _parse_friend_verification_detail_expired(detail_buffer: Any) -> bool | None:
    return parse_friend_detail_expired(detail_buffer)


def _decode_probable_utf8(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        text = raw.decode("utf-8", "replace").replace("\x00", "").strip()
    except Exception:
        return ""
    if not text:
        return ""
    printable = sum(1 for ch in text if ch.isprintable())
    if printable / max(len(text), 1) < 0.75:
        return ""
    return text


def _parse_finder_userpage_extra_buffer(extra_buffer: Any) -> dict[str, Any]:
    """Parse the small protobuf-like header in general.wcfinderuserpage.extra_buffer.

    Observed fields in the decrypted DB:
      field 2 = video-account nickname / display alias
      field 5 = last update timestamp
      field 6 = channels profile URL containing username=v2_...@finder

    Larger buffers may continue with cached feed objects after this header; this
    parser intentionally only extracts the stable top-level metadata needed by
    the UI and skips unknown fields.
    """
    raw = _coerce_blob_bytes(extra_buffer)
    out: dict[str, Any] = {
        "nickname": "",
        "signature": "",
        "description": "",
        "updateTime": 0,
        "updateTimeText": "",
        "profileUrl": "",
        "finderUsername": "",
        "hasProfile": False,
    }
    if not raw:
        return out

    idx = 0
    while idx < len(raw):
        tag, next_idx = _decode_varint(raw, idx)
        if tag is None or tag == 0:
            break
        idx = next_idx
        field_no = tag >> 3
        wire_type = tag & 0x7

        if wire_type == 0:
            val, next_idx = _decode_varint(raw, idx)
            if val is None:
                break
            idx = next_idx
            if field_no == 5:
                out["updateTime"] = int(val)
                out["updateTimeText"] = _time_text(val)
            continue

        if wire_type == 2:
            size, next_idx = _decode_varint(raw, idx)
            if size is None:
                break
            idx = next_idx
            end = idx + int(size)
            if end > len(raw):
                break
            chunk = raw[idx:end]
            idx = end
            text = _decode_probable_utf8(chunk)
            if field_no == 2 and text:
                out["nickname"] = text
            elif field_no == 3 and text:
                out["signature"] = text
            elif field_no == 4 and text:
                out["description"] = text
            elif field_no == 6 and text:
                out["profileUrl"] = text
                out["finderUsername"] = _extract_finder_username_from_url(text)
            continue

        if wire_type == 1:
            idx += 8
            continue
        if wire_type == 5:
            idx += 4
            continue
        break

    out["hasProfile"] = bool(out.get("nickname") or out.get("profileUrl") or out.get("finderUsername"))
    return out


def _extract_finder_username_from_url(url: Any) -> str:
    raw = _text(url)
    if not raw:
        return ""
    try:
        query = parse_qs(urlsplit(raw).query)
        username = _text((query.get("username") or [""])[0])
        if username:
            return unquote(username)
    except Exception:
        pass
    match = re.search(r"(v2_[^&\s\"'<>]+@finder)", raw)
    return unquote(match.group(1)) if match else ""


def _finder_profile_url(username: Any) -> str:
    value = _text(username)
    if not value:
        return ""
    return f"https://channels.weixin.qq.com/web/pages/profile?username={quote(value, safe='@_')}"


def _finder_live_url(export_id: Any) -> str:
    value = _text(export_id)
    if not value:
        return ""
    # The WeChat Channels web live page uses eid=export/... .  Only records
    # carrying finder_export_id can be opened directly; finder_live_id alone is
    # not enough to reconstruct this URL.
    return f"https://channels.weixin.qq.com/web/pages/live?eid={quote(value, safe='')}"


def _finder_identity_from_parts(
    *,
    username: str = "",
    display_name: str = "",
    avatar: str = "",
    profile_url: str = "",
    description: str = "",
    source: str = "",
    owner_username: str = "",
) -> dict[str, Any]:
    username = _text(username)
    display_name = _text(display_name)
    avatar = _text(avatar)
    profile_url = _text(profile_url) or _finder_profile_url(username)
    description = _text(description, max_len=220)
    return {
        "username": username,
        "displayName": display_name or (username if username else "未知视频号"),
        "name": display_name or (username if username else "未知视频号"),
        "nickname": display_name,
        "avatar": avatar,
        "avatarUrl": avatar,
        "profileUrl": profile_url,
        "description": description,
        "source": source,
        "ownerUsername": _text(owner_username),
        "isFinder": True,
        "hasResolvedName": bool(display_name and display_name != username),
    }


def _xml_text(element: ET.Element | None, *names: str) -> str:
    if element is None:
        return ""
    lowered = {name.lower() for name in names if name}
    for child in element.iter():
        if child.tag.lower() in lowered:
            return _text(child.text)
    return ""


def _parse_sns_finder_identity_from_xml(raw_content: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    text = _text(raw_content)
    if not text or "finder" not in text.lower():
        return [], []

    try:
        root = ET.fromstring(text)
    except Exception:
        # Some timeline XML can be partially malformed. Regex fallback still
        # extracts the fields that make the UI human-readable.
        return _parse_sns_finder_identity_by_regex(text)

    identities: list[dict[str, Any]] = []
    live_infos: list[dict[str, Any]] = []

    for node in root.iter():
        tag = str(node.tag or "").lower()
        if tag == "finderlive":
            finder_username = _xml_text(node, "finderUsername", "username")
            live_id = _xml_text(node, "finderLiveID", "liveId")
            nickname = _xml_text(node, "nickname")
            head_url = _xml_text(node, "headUrl", "avatar")
            desc = _xml_text(node, "desc", "description", "liveDescription")
            cover_url = _xml_text(node, "coverUrl", "coverurl", "avatar")
            object_id = _xml_text(node, "finderObjectID", "objectId")
            if finder_username or nickname or live_id:
                identity = _finder_identity_from_parts(
                    username=finder_username,
                    display_name=nickname,
                    avatar=head_url,
                    description=desc,
                    source="sns.finderLive",
                )
                if identity.get("username") or identity.get("hasResolvedName"):
                    identities.append(identity)
                live_infos.append({
                    "finderLiveId": _safe_int(live_id, 0),
                    "finderUsername": finder_username,
                    "nickname": nickname,
                    "headUrl": head_url,
                    "coverUrl": cover_url,
                    "desc": desc,
                    "objectId": object_id,
                    "source": "sns.finderLive",
                })
        elif tag == "finderfeed":
            finder_username = _xml_text(node, "username", "finderUsername")
            nickname = _xml_text(node, "nickname", "findernickname")
            head_url = _xml_text(node, "avatar", "headUrl")
            desc = _xml_text(node, "desc", "description")
            object_id = _xml_text(node, "objectId", "finderObjectID")
            nonce_id = _xml_text(node, "objectNonceId")
            if finder_username or nickname:
                identities.append(_finder_identity_from_parts(
                    username=finder_username,
                    display_name=nickname,
                    avatar=head_url,
                    description=desc,
                    source="sns.finderFeed",
                ) | {
                    "objectId": object_id,
                    "objectNonceId": nonce_id,
                })

    return identities, live_infos


def _regex_tag_text(text: str, tag: str) -> str:
    match = re.search(rf"<{re.escape(tag)}(?:\s[^>]*)?>(.*?)</{re.escape(tag)}>", text, re.I | re.S)
    if not match:
        return ""
    value = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", match.group(1).strip(), flags=re.S)
    return _text(value)


def _parse_sns_finder_identity_by_regex(text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    identities: list[dict[str, Any]] = []
    live_infos: list[dict[str, Any]] = []
    for match in re.finditer(r"<finderLive\b[^>]*>(.*?)</finderLive>", text, re.I | re.S):
        block = match.group(1)
        finder_username = _regex_tag_text(block, "finderUsername") or _regex_tag_text(block, "username")
        live_id = _regex_tag_text(block, "finderLiveID") or _regex_tag_text(block, "liveId")
        nickname = _regex_tag_text(block, "nickname")
        head_url = _regex_tag_text(block, "headUrl") or _regex_tag_text(block, "avatar")
        desc = _regex_tag_text(block, "desc") or _regex_tag_text(block, "description")
        cover_url = _regex_tag_text(block, "coverUrl")
        object_id = _regex_tag_text(block, "finderObjectID") or _regex_tag_text(block, "objectId")
        identities.append(_finder_identity_from_parts(
            username=finder_username,
            display_name=nickname,
            avatar=head_url,
            description=desc,
            source="sns.finderLive",
        ))
        live_infos.append({
            "finderLiveId": _safe_int(live_id, 0),
            "finderUsername": finder_username,
            "nickname": nickname,
            "headUrl": head_url,
            "coverUrl": cover_url,
            "desc": desc,
            "objectId": object_id,
            "source": "sns.finderLive",
        })

    for match in re.finditer(r"<finderFeed\b[^>]*>(.*?)</finderFeed>", text, re.I | re.S):
        block = match.group(1)
        finder_username = _regex_tag_text(block, "username") or _regex_tag_text(block, "finderUsername")
        identities.append(_finder_identity_from_parts(
            username=finder_username,
            display_name=_regex_tag_text(block, "nickname") or _regex_tag_text(block, "findernickname"),
            avatar=_regex_tag_text(block, "avatar") or _regex_tag_text(block, "headUrl"),
            description=_regex_tag_text(block, "desc") or _regex_tag_text(block, "description"),
            source="sns.finderFeed",
        ) | {
            "objectId": _regex_tag_text(block, "objectId") or _regex_tag_text(block, "finderObjectID"),
            "objectNonceId": _regex_tag_text(block, "objectNonceId"),
        })
    return identities, live_infos


def _load_finder_sns_maps(ctx: Any, *, source: str = "decrypted") -> tuple[dict[str, dict[str, Any]], dict[int, dict[str, Any]]]:
    by_username: dict[str, dict[str, Any]] = {}
    by_live_id: dict[int, dict[str, Any]] = {}
    try:
        sns_path = resolve_account_database_dir(ctx.account_dir) / "sns.db"
        if not sns_path.exists() or not is_usable_sqlite_db(sns_path):
            return {}, {}
        conn_cm = _SQLiteSource(sns_path)

        with conn_cm as conn:
            rows = conn.execute(
                """
                SELECT content
                FROM SnsTimeLine
                WHERE CAST(content AS TEXT) LIKE '%finderLive%'
                   OR CAST(content AS TEXT) LIKE '%finderFeed%'
                """
            ).fetchall()
            for row in rows:
                identities, live_infos = _parse_sns_finder_identity_from_xml(row["content"])
                for identity in identities:
                    username = _text(identity.get("username"))
                    if not username:
                        continue
                    prev = by_username.get(username, {})
                    # Prefer entries with a readable nickname/avatar over bare IDs.
                    if (not prev.get("hasResolvedName")) or identity.get("avatar") or identity.get("description"):
                        by_username[username] = {**prev, **identity}
                for live in live_infos:
                    live_id = _safe_int(live.get("finderLiveId"), 0)
                    if live_id <= 0:
                        continue
                    by_live_id[live_id] = live
    except Exception:
        return by_username, by_live_id

    return by_username, by_live_id


def _merge_finder_identity(primary: dict[str, Any] | None, fallback: dict[str, Any] | None) -> dict[str, Any] | None:
    if primary and fallback:
        merged = {**fallback, **primary}
        for key in ("displayName", "name", "nickname"):
            if not _text(primary.get(key)) or _text(primary.get(key)) == _text(primary.get("username")):
                if _text(fallback.get(key)):
                    merged[key] = fallback.get(key)
        for key in ("avatar", "avatarUrl", "description", "profileUrl"):
            if not _text(primary.get(key)) and _text(fallback.get(key)):
                merged[key] = fallback.get(key)
        merged["hasResolvedName"] = bool(
            _text(merged.get("displayName")) and _text(merged.get("displayName")) != _text(merged.get("username"))
        )
        return merged
    return primary or fallback


def _compact_parts(*parts: str) -> str:
    return " · ".join([_text(part) for part in parts if _text(part)])


def _extract_search_payload_summary(value: Any) -> dict[str, Any]:
    data = _json_obj(value)
    if not data:
        return {
            "hotword": "",
            "scene": None,
            "businessType": None,
            "source": "",
            "docPullType": "",
            "parentType": None,
            "opType": None,
            "fromTagSearch": None,
            "id": "",
            "searchId": "",
            "requestId": "",
            "summaryText": "",
            "fields": [],
        }

    scene = data.get("scene")
    business_type = data.get("businesstype")
    parent_type = data.get("parentType")
    op_type = data.get("optype")
    from_tag_search = data.get("fromTagSearch")
    source = _text(data.get("source"))
    doc_pull_type = _text(data.get("docPullType"))
    hotword = _text(data.get("hotword"))
    request_id = _text(data.get("requestId"))
    search_id = _text(data.get("searchId"))
    record_id = _text(data.get("id"))

    fields: list[dict[str, str]] = []
    if scene is not None:
        fields.append({"label": "场景", "value": _text(scene)})
    if business_type is not None:
        fields.append({"label": "业务", "value": _text(business_type)})
    if parent_type is not None:
        fields.append({"label": "父类型", "value": _text(parent_type)})
    if op_type is not None:
        fields.append({"label": "操作", "value": _text(op_type)})
    if source:
        fields.append({"label": "来源", "value": source})
    if doc_pull_type:
        fields.append({"label": "拉取", "value": doc_pull_type})
    if from_tag_search is not None:
        fields.append({"label": "标签搜索", "value": _text(from_tag_search)})

    return {
        "hotword": hotword,
        "scene": _safe_int(scene, 0) if scene is not None else None,
        "businessType": _safe_int(business_type, 0) if business_type is not None else None,
        "source": source,
        "docPullType": doc_pull_type,
        "parentType": _safe_int(parent_type, 0) if parent_type is not None else None,
        "opType": _safe_int(op_type, 0) if op_type is not None else None,
        "fromTagSearch": _safe_int(from_tag_search, 0) if from_tag_search is not None else None,
        "id": record_id,
        "searchId": search_id,
        "requestId": request_id,
        "summaryText": _compact_parts(*[f"{x['label']} {x['value']}" for x in fields[:4]]),
        "fields": fields,
    }


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
        name = _text(row[0])
        if not name:
            continue
        try:
            out[name] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] or 0)
        except Exception:
            out[name] = 0
    return out


def _contains_keyword(item: dict[str, Any], keyword: str, fields: Iterable[str]) -> bool:
    kw = str(keyword or "").strip().lower()
    if not kw:
        return True
    for field in fields:
        value = item.get(field)
        if isinstance(value, list):
            hay = " ".join(_text(x) for x in value)
        elif isinstance(value, dict):
            hay = json.dumps(value, ensure_ascii=False)
        else:
            hay = _text(value)
        if kw in hay.lower():
            return True
    return False


def _page(items: list[dict[str, Any]], *, limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
    return items[offset:offset + limit], offset + limit < len(items)




def _resolve_general_contacts(
    *,
    account_dir: Path,
    account_name: str,
    usernames: list[str],
    base_url: str,
) -> dict[str, dict[str, Any]]:
    uniq = list(dict.fromkeys([_text(u) for u in usernames if _text(u)]))
    if not uniq:
        return {}

    contact_rows = _load_contact_rows(resolve_account_database_dir(account_dir) / "contact.db", uniq)
    unresolved_names: list[str] = []
    preliminary_names: dict[str, str] = {}
    for username in uniq:
        display_name = _text(_pick_display_name(contact_rows.get(username), username))
        preliminary_names[username] = display_name
        if (not display_name) or display_name == username:
            unresolved_names.append(username)

    base = str(base_url or "").rstrip("/")
    out: dict[str, dict[str, Any]] = {}
    for username in uniq:
        display_name = preliminary_names.get(username) or username
        avatar_path = _build_avatar_url(account_name, username)
        out[username] = {
            "username": username,
            "displayName": display_name or username,
            "name": display_name or username,
            "avatar": f"{base}{avatar_path}" if base else avatar_path,
            "isGroup": username.endswith("@chatroom"),
            "hasResolvedName": bool(display_name and display_name != username),
        }
    return out


def _load_friend_verification_contact_memberships(
    ctx: Any,
    *,
    source: str,
    usernames: list[str],
) -> tuple[dict[str, bool], bool]:
    _ = source
    contact_db = resolve_account_database_dir(ctx.account_dir) / "contact.db"
    return check_contact_db_friend_status(contact_db, usernames)


def _friend_verification_state(
    *,
    is_sender: bool,
    type_value: int,
    timestamp: int,
    detail_expired: bool | None,
    contact_membership_available: bool,
    contact_added: bool,
    now_ts: float,
) -> tuple[str, bool]:
    return evaluate_friend_verification_state(
        is_sender=is_sender,
        type_value=type_value,
        timestamp=timestamp,
        detail_expired=detail_expired,
        contact_membership_available=contact_membership_available,
        contact_added=contact_added,
        now_ts=now_ts,
    )


def _attach_contact(
    item: dict[str, Any],
    contact_map: dict[str, dict[str, Any]],
    source_field: str,
    target_field: str,
) -> None:
    username = _text(item.get(source_field))
    if username and username in contact_map:
        item[target_field] = contact_map[username]


def _message_base_type(local_type: Any) -> int:
    value = _safe_int(local_type, 0)
    return value & 0xFFFFFFFF if value > 0xFFFFFFFF else value


def _format_amount_text(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    text = text.replace("￥", "¥").strip()
    return text


def _transfer_table_state(item: dict[str, Any], *, now_ts: int | None = None) -> tuple[str, str]:
    pay_sub_type = _safe_int(item.get("paySubType"), 0)
    if pay_sub_type == 4:
        return "returned", "已退还"
    if pay_sub_type == 3:
        return "received", "已收款"
    if pay_sub_type == 2:
        current = int(now_ts if now_ts is not None else datetime.now().timestamp())
        invalid_time = _safe_int(item.get("invalidTime"), 0)
        if invalid_time > 0 and invalid_time <= current:
            return "expired", "已过期"
        return "pending", "待收款"
    return "unknown", "状态未记录"


def _apply_transfer_table_state(item: dict[str, Any], *, now_ts: int | None = None) -> None:
    state, label = _transfer_table_state(item, now_ts=now_ts)
    item["transferState"] = state
    item["transferStatus"] = label


def _summarize_message_row(
    row: sqlite3.Row,
    *,
    db_stem: str = "",
    table_name: str = "",
) -> dict[str, Any]:
    local_type = _safe_int(row["local_type"], 0)
    base_type = _message_base_type(local_type)
    raw_text = _decode_message_content(row["compress_content"], row["message_content"]).strip()
    parsed: dict[str, Any] = {}
    render_type = "text"
    content = ""
    amount = ""
    pay_sub_type = ""
    transfer_status = ""
    transfer_id = ""
    transfer_memo = ""

    if "<appmsg" in raw_text.lower() or base_type == 49:
        parsed = _parse_app_message(raw_text)
        render_type = _text(parsed.get("renderType")) or "text"
        amount = _format_amount_text(parsed.get("amount"))
        pay_sub_type = _text(parsed.get("paySubType"))
        transfer_id = _text(parsed.get("transferId"))
        if render_type == "transfer":
            transfer_memo = _text(parsed.get("content"))
        content = (
            _text(parsed.get("content"))
            or _text(parsed.get("title"))
            or (f"转账 {amount}" if render_type == "transfer" and amount else "")
        )
        if render_type == "transfer":
            transfer_status = _infer_transfer_status_text(
                is_sent=False,
                paysubtype=pay_sub_type,
                receivestatus=_text(parsed.get("receiveStatus")),
                sendertitle=_text(parsed.get("senderTitle")),
                receivertitle=_text(parsed.get("receiverTitle")),
                senderdes=_text(parsed.get("senderDes")),
                receiverdes=_text(parsed.get("receiverDes")),
            )
            if not content:
                content = transfer_status or "转账"
    elif base_type == 10000:
        render_type = "system"
        content = _parse_system_message_content(raw_text)
    elif base_type == 1:
        render_type = "text"
        content = raw_text
    else:
        render_type = _text(_infer_message_brief_by_local_type(base_type)) or "message"
        if raw_text and not raw_text.lstrip().startswith("<"):
            content = raw_text
        else:
            content = _infer_message_brief_by_local_type(base_type)

    content = _text(content, max_len=180) or _infer_message_brief_by_local_type(base_type)
    local_id = _safe_int(row["local_id"], 0)
    anchor_id = f"{db_stem}:{table_name}:{local_id}" if db_stem and table_name and local_id > 0 else None
    out: dict[str, Any] = {
        "localId": local_id,
        "serverId": _json_safe_int(row["server_id"], 0),
        "localType": local_type,
        "baseType": base_type,
        "createTime": _safe_int(row["create_time"], 0),
        "createTimeText": _time_text(row["create_time"]),
        "renderType": render_type,
        "content": content,
        "amount": amount,
        "amountText": amount,
        "paySubType": pay_sub_type,
        "transferStatus": transfer_status,
        "transferId": transfer_id,
        "transferMemo": transfer_memo,
        "anchorId": anchor_id,
    }
    if db_stem:
        out["db"] = db_stem
    if table_name:
        out["table"] = table_name
    return out


def _message_lookup_key(username: str, *, server_id: Any = 0, local_id: Any = 0, create_time: Any = 0) -> str:
    u = _text(username)
    sid = _safe_int(server_id, 0)
    lid = _safe_int(local_id, 0)
    ct = _safe_int(create_time, 0) if lid > 0 and sid <= 0 else 0
    return f"{u}|s:{sid}|l:{lid}|t:{ct}"


def _lookup_messages_for_requests(
    account_dir: Path,
    requests: list[dict[str, Any]],
    *,
    source: str = "decrypted",
) -> dict[str, dict[str, Any]]:
    """Resolve exact, unique message-shard anchors across all shards without text guessing."""
    normalized: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for req in requests:
        username = _text(req.get("username"))
        if not username:
            continue
        server_id = _safe_int(req.get("serverId"), 0)
        local_id = _safe_int(req.get("localId"), 0)
        create_time = _safe_int(req.get("createTime"), 0)
        if server_id <= 0 and local_id <= 0:
            continue
        key = _message_lookup_key(username, server_id=server_id, local_id=local_id, create_time=create_time)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        normalized.append({
            "username": username,
            "serverId": server_id,
            "localId": local_id,
            "createTime": create_time,
            "key": key,
        })
    if not normalized:
        return {}

    grouped: dict[str, list[dict[str, Any]]] = {}
    for req in normalized:
        grouped.setdefault(req["username"], []).append(req)

    candidates_by_key: dict[str, dict[str, dict[str, Any]]] = {req["key"]: {} for req in normalized}

    for db_path in _iter_message_db_paths(account_dir):
        with closing(open_sqlite_readonly(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            conn.text_factory = bytes
            lower_to_actual: dict[str, str] = {}
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                name = _text(row[0])
                if name:
                    lower_to_actual[name.lower()] = name

            for username, reqs in grouped.items():
                table_name = _resolve_msg_table_name_by_map(lower_to_actual, username)
                if not table_name:
                    continue
                quoted_table = _quote_ident(table_name)

                server_ids = sorted({int(req["serverId"]) for req in reqs if int(req["serverId"]) > 0})
                local_ids = sorted({int(req["localId"]) for req in reqs if int(req["localId"]) > 0})
                rows_by_local: dict[int, sqlite3.Row] = {}

                for chunk_start in range(0, len(server_ids), 500):
                    chunk = [_sqlite_int_param(sid) for sid in server_ids[chunk_start:chunk_start + 500]]
                    placeholders = ",".join("?" for _ in chunk)
                    fetched = conn.execute(
                        f"SELECT local_id, server_id, local_type, create_time, message_content, compress_content "
                        f"FROM {quoted_table} WHERE server_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for r in fetched:
                        lid_i = _safe_int(r["local_id"], 0)
                        if lid_i > 0:
                            rows_by_local[lid_i] = r

                for chunk_start in range(0, len(local_ids), 500):
                    chunk = [_sqlite_int_param(lid) for lid in local_ids[chunk_start:chunk_start + 500]]
                    placeholders = ",".join("?" for _ in chunk)
                    fetched = conn.execute(
                        f"SELECT local_id, server_id, local_type, create_time, message_content, compress_content "
                        f"FROM {quoted_table} WHERE local_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for r in fetched:
                        lid_i = _safe_int(r["local_id"], 0)
                        if lid_i > 0:
                            rows_by_local[lid_i] = r

                if not rows_by_local:
                    continue

                summarized = [
                    _summarize_message_row(row, db_stem=db_path.stem, table_name=table_name)
                    for row in rows_by_local.values()
                ]
                for req in reqs:
                    sid = int(req["serverId"])
                    lid = int(req["localId"])
                    bucket = candidates_by_key[req["key"]]
                    for m in summarized:
                        matched = False
                        if sid > 0:
                            matched = _safe_int(m.get("serverId"), 0) == sid
                        elif lid > 0:
                            matched = _safe_int(m.get("localId"), 0) == lid
                        if matched and m.get("anchorId"):
                            bucket[str(m["anchorId"])] = m

    out: dict[str, dict[str, Any]] = {}
    for req in normalized:
        matches = list(candidates_by_key[req["key"]].values())
        if len(matches) > 1 and req["serverId"] <= 0 and req["localId"] > 0 and req["createTime"] > 0:
            exact_time = [m for m in matches if _safe_int(m.get("createTime"), 0) == int(req["createTime"])]
            if exact_time:
                matches = exact_time
        if len(matches) == 1:
            out[req["key"]] = {"status": "available", "detail": matches[0], "reason": ""}
        elif len(matches) > 1:
            reason = (
                "消息库中存在多条相同服务端 ID 的记录，无法唯一定位原消息。"
                if req["serverId"] > 0
                else "多个消息分片存在相同的 local_id，无法唯一定位原消息。"
            )
            out[req["key"]] = {"status": "ambiguous", "detail": None, "reason": reason}
        else:
            out[req["key"]] = {"status": "missing", "detail": None, "reason": ""}
    return out


def _summarize_anti_revoke_row(row: sqlite3.Row, *, fallback_username: str, col_names: set[str]) -> dict[str, Any]:
    local_type = _safe_int(row["local_type"], 0)
    base_type = _message_base_type(local_type)
    raw_content = _text(row["content"])
    extra: dict[str, Any] = {}
    if "extra_json" in col_names and row["extra_json"]:
        parsed_extra = _json_obj(row["extra_json"])
        if parsed_extra:
            extra = parsed_extra
    render_type = _text(extra.get("renderType")) or "text"
    content = _text(extra.get("content")) or raw_content
    if content and "<appmsg" in content.lower():
        parsed_app = _parse_app_message(content)
        if parsed_app:
            if parsed_app.get("renderType"):
                render_type = _text(parsed_app.get("renderType")) or render_type
            content = _text(parsed_app.get("content")) or _text(parsed_app.get("title")) or content
    if not content:
        content = _infer_message_brief_by_local_type(base_type)
    content = _text(content, max_len=180) or _infer_message_brief_by_local_type(base_type)
    local_id = _safe_int(row["local_id"], 0)
    server_id_int = _safe_int(row["server_id"], 0)
    create_time = _safe_int(row["create_time"], 0)
    uname = _text(row["username"]) or fallback_username
    source_db = _text(row["source_db"]) if "source_db" in col_names else ""
    source_table = _text(row["source_table"]) if "source_table" in col_names else ""
    source_id = (
        str(server_id_int)
        if server_id_int > 0
        else (f"{source_db}:{source_table}:{local_id}" if source_db and source_table else str(local_id))
    )
    return {
        "localId": local_id,
        "serverId": _json_safe_int(server_id_int, 0),
        "localType": local_type,
        "baseType": base_type,
        "createTime": create_time,
        "createTimeText": _time_text(create_time),
        "renderType": render_type,
        "content": content,
        "source": "anti_revoke",
        "isRevoked": True,
        "anchorId": None,
        "antiRevokeId": f"anti_revoke:{uname}:{source_id}",
    }


def _lookup_anti_revoke_for_requests(
    account_dir: Path,
    account_name: str,
    requests: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Read-only lookup in anti_revoke.db for revoked records missing from message shards."""
    if not requests:
        return {}
    db_path = get_anti_revoke_db_path(account_dir)
    if not db_path.is_file():
        return {}

    out: dict[str, dict[str, Any]] = {}
    with closing(open_sqlite_readonly(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.text_factory = lambda b: b.decode("utf-8", "replace")
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='revoked_messages'"
        ).fetchone()
        if not table_exists:
            return {}
        col_names = {str(r[1] or "").strip().lower() for r in conn.execute("PRAGMA table_info(revoked_messages)").fetchall()}
        if not {"username", "server_id", "local_id", "create_time", "is_revoked", "local_type", "content"} <= col_names:
            return {}

        has_account_col = "account" in col_names
        account_clause = " AND (account = ? OR account = '')" if has_account_col else ""

        for req in requests:
            key = req["key"]
            if key in out:
                continue
            username = _text(req.get("username"))
            server_id = _safe_int(req.get("serverId"), 0)
            local_id = _safe_int(req.get("localId"), 0)
            create_time = _safe_int(req.get("createTime"), 0)
            if not username or (server_id <= 0 and local_id <= 0):
                continue

            params: list[Any] = []
            if has_account_col:
                params.append(account_name)
            if server_id > 0:
                sql = (
                    "SELECT * FROM revoked_messages "
                    f"WHERE is_revoked = 1 AND local_type != 10000{account_clause} "
                    "AND server_id = ? AND (username = ? OR username = '')"
                )
                params.extend([str(server_id), username])
            else:
                sql = (
                    "SELECT * FROM revoked_messages "
                    f"WHERE is_revoked = 1 AND local_type != 10000{account_clause} "
                    "AND local_id = ? AND username = ?"
                )
                params.extend([local_id, username])

            raw_rows = conn.execute(sql, params).fetchall()
            valid_rows = [
                r for r in raw_rows
                if _text(r["content"]) not in ("你撤回了一条消息", "对方撤回了一条消息")
                and not _text(r["content"]).startswith("<sysmsg")
            ]
            exact_user_rows = [r for r in valid_rows if _text(r["username"]) == username]
            candidates = exact_user_rows or valid_rows
            if len(candidates) > 1 and server_id <= 0 and create_time > 0:
                exact_time = [r for r in candidates if _safe_int(r["create_time"], 0) == create_time]
                if exact_time:
                    candidates = exact_time

            if len(candidates) == 1:
                out[key] = {
                    "status": "available",
                    "detail": _summarize_anti_revoke_row(
                        candidates[0], fallback_username=username, col_names=col_names
                    ),
                }
            elif len(candidates) > 1:
                out[key] = {"status": "ambiguous", "detail": None}
            else:
                out[key] = {"status": "missing", "detail": None}
    return out


def _attach_payment_message_details(account_dir: Path, items: list[dict[str, Any]], *, source: str = "decrypted") -> None:
    requests: list[dict[str, Any]] = []
    item_keys: list[tuple[dict[str, Any], str, str | None, str | None]] = []
    for item in items:
        item["anchorId"] = None
        item["anchorStatus"] = "missing"
        item["anchorSource"] = "none"
        item["anchorReason"] = ""
        item["canSaveSource"] = False
        session_name = _text(item.get("sessionName"))
        primary_sid = _safe_int(item.get("messageServerId"), 0)
        secondary_sid = _safe_int(item.get("secondMessageServerId"), 0) if item.get("kind") == "transfer" else 0
        if not session_name:
            item["anchorReason"] = "该记录缺少所属会话标识，无法定位原消息。"
            continue
        primary_key: str | None = None
        secondary_key: str | None = None
        if primary_sid > 0:
            primary_key = _message_lookup_key(session_name, server_id=primary_sid)
            requests.append({"username": session_name, "serverId": primary_sid, "localId": 0, "createTime": 0})
        if secondary_sid > 0:
            secondary_key = _message_lookup_key(session_name, server_id=secondary_sid)
            requests.append({"username": session_name, "serverId": secondary_sid, "localId": 0, "createTime": 0})
        if primary_key is None and secondary_key is None:
            item["anchorReason"] = "该记录缺少服务端消息 ID，无法定位原消息。"
            continue
        item_keys.append((item, session_name, primary_key, secondary_key))

    results = _lookup_messages_for_requests(account_dir, requests, source=source)
    for item, session_name, primary_key, secondary_key in item_keys:
        primary_res = results.get(primary_key) if primary_key else None
        secondary_res = results.get(secondary_key) if secondary_key else None

        if primary_res and primary_res["status"] == "available" and primary_res["detail"]:
            detail = primary_res["detail"]
            item["initialMessage"] = detail
            item["message"] = detail
            item["messageSummary"] = _text(detail.get("content"), max_len=180)
            message_create_time = _safe_int(detail.get("createTime"), 0)
            if message_create_time > 0:
                item["messageCreateTime"] = message_create_time
                item["messageCreateTimeText"] = _text(detail.get("createTimeText")) or _time_text(message_create_time)
                if item.get("kind") == "redpacket":
                    item["sortTime"] = message_create_time
            amount = _format_amount_text(detail.get("amount"))
            if amount and not item.get("amount"):
                item["amount"] = amount
                item["amountText"] = amount
            elif item.get("kind") == "redpacket":
                item["amountUnavailableReason"] = "红包金额未保存在 redEnvelopeTable/native_url/消息 XML 中。"
            if detail.get("transferStatus") and not item.get("transferStatus"):
                item["transferStatus"] = detail.get("transferStatus")
            if detail.get("transferMemo"):
                item["transferMemo"] = detail.get("transferMemo")
        elif item.get("kind") == "redpacket":
            item["amountUnavailableReason"] = "redEnvelopeTable 未包含金额字段，且未在消息库中找到对应红包 XML。"

        if secondary_res and secondary_res["status"] == "available" and secondary_res["detail"]:
            detail = secondary_res["detail"]
            item["statusMessage"] = detail
            amount = _format_amount_text(detail.get("amount"))
            if amount and not item.get("amount"):
                item["amount"] = amount
                item["amountText"] = amount
            if detail.get("transferStatus"):
                item["transferStatus"] = detail.get("transferStatus")

        if primary_res and primary_res["status"] == "available" and primary_res["detail"].get("anchorId"):
            item["anchorId"] = primary_res["detail"]["anchorId"]
            item["anchorStatus"] = "available"
            item["anchorSource"] = "message_db"
            item["anchorReason"] = ""
            item["canSaveSource"] = bool(session_name and item["anchorId"])
        elif primary_res and primary_res["status"] == "ambiguous":
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = primary_res["reason"]
        elif secondary_res and secondary_res["status"] == "available" and secondary_res["detail"].get("anchorId"):
            item["anchorId"] = secondary_res["detail"]["anchorId"]
            item["anchorStatus"] = "available"
            item["anchorSource"] = "message_db"
            item["anchorReason"] = ""
            item["canSaveSource"] = bool(session_name and item["anchorId"])
        elif secondary_res and secondary_res["status"] == "ambiguous":
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = secondary_res["reason"]
        else:
            item["anchorStatus"] = "missing"
            item["anchorReason"] = "当前快照的消息库中未找到该记录对应的唯一原消息。"

    now_ts = int(datetime.now().timestamp())
    for item in items:
        if item.get("kind") != "transfer":
            continue
        _apply_transfer_table_state(item, now_ts=now_ts)
        pay_sub_type = _safe_int(item.get("paySubType"), 0)
        status_message = item.get("statusMessage") if isinstance(item.get("statusMessage"), dict) else {}
        message_status = _text(status_message.get("transferStatus"))
        if pay_sub_type == 4 or "退" in message_status:
            item["transferState"] = "returned"
            item["transferStatus"] = message_status or "已退还"
        elif pay_sub_type == 3 or "收款" in message_status:
            item["transferState"] = "received"
            item["transferStatus"] = message_status or "已收款"


def _hydrate_and_sort_payment_items(
    account_dir: Path,
    items: list[dict[str, Any]],
    *,
    source: str,
) -> None:
    """Resolve message timestamps before ordering the mixed payment ledger."""
    red_packets = [item for item in items if item.get("kind") == "redpacket"]
    _attach_payment_message_details(account_dir, red_packets, source=source)
    items.sort(
        key=lambda item: (
            _safe_int(item.get("sortTime"), 0),
            _safe_int(item.get("messageServerId"), 0),
        ),
        reverse=True,
    )


def _attach_revoke_message_details(
    account_dir: Path,
    items: list[dict[str, Any]],
    *,
    account_name: str = "",
    source: str = "decrypted",
) -> None:
    requests: list[dict[str, Any]] = []
    request_targets: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
    for item in items:
        item["anchorId"] = None
        item["anchorStatus"] = "missing"
        item["anchorSource"] = "none"
        item["anchorReason"] = ""
        item["canSaveSource"] = False
        if item.get("kind") == "batch":
            username = _text(item.get("sessionName"))
            local_id = _safe_int(item.get("msgLocalId"), 0)
            create_time = _safe_int(item.get("msgCreateTime"), 0)
            if username and local_id > 0:
                key = _message_lookup_key(username, local_id=local_id, create_time=create_time)
                req = {"username": username, "serverId": 0, "localId": local_id, "createTime": create_time, "key": key}
                requests.append(req)
                request_targets.append((item, username, req))
            else:
                item["anchorReason"] = "该撤回候选缺少会话或本地消息 ID，无法定位原消息。"
        else:
            username = _text(item.get("toUserName"))
            server_id = _safe_int(item.get("svrId"), 0)
            if username and server_id > 0:
                key = _message_lookup_key(username, server_id=server_id)
                req = {"username": username, "serverId": server_id, "localId": 0, "createTime": 0, "key": key}
                requests.append(req)
                request_targets.append((item, username, req))
            else:
                item["anchorReason"] = "该撤回记录缺少会话或服务端消息 ID，无法定位原消息。"

    results = _lookup_messages_for_requests(account_dir, requests, source=source)

    anti_revoke_requests: list[dict[str, Any]] = []
    for item, _username, req in request_targets:
        res = results.get(req["key"])
        if not res or res["status"] == "missing":
            anti_revoke_requests.append(req)
        elif res["status"] == "available" and res["detail"] and _safe_int(res["detail"].get("baseType"), 0) == 10000:
            anti_revoke_requests.append(req)

    anti_revoke_results = _lookup_anti_revoke_for_requests(
        account_dir, account_name or account_dir.name, anti_revoke_requests
    )

    for item, username, req in request_targets:
        key = req["key"]
        res = results.get(key)
        ar_res = anti_revoke_results.get(key)
        if res and res["status"] == "available" and res["detail"]:
            detail = res["detail"]
            item["message"] = detail
            item["messageSummary"] = _text(detail.get("content"), max_len=180)
            item["anchorId"] = detail.get("anchorId")
            item["anchorStatus"] = "available"
            item["anchorSource"] = "message_db"
            item["anchorReason"] = ""
            item["canSaveSource"] = bool(username and item["anchorId"])
            if (
                _safe_int(detail.get("baseType"), 0) == 10000
                and ar_res
                and ar_res["status"] == "available"
                and ar_res["detail"]
            ):
                archived_text = _text(ar_res["detail"].get("content"), max_len=180)
                if archived_text:
                    item["archivedSummary"] = archived_text
                    if not item["messageSummary"]:
                        item["messageSummary"] = archived_text
        elif res and res["status"] == "ambiguous":
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = res["reason"]
        elif ar_res and ar_res["status"] == "available" and ar_res["detail"]:
            ar_detail = ar_res["detail"]
            item["message"] = ar_detail
            item["messageSummary"] = _text(ar_detail.get("content"), max_len=180)
            item["anchorId"] = None
            item["anchorStatus"] = "anti_revoke_only"
            item["anchorSource"] = "anti_revoke"
            item["antiRevokeId"] = ar_detail.get("antiRevokeId")
            item["anchorReason"] = (
                "原消息仅保存在防撤回归档（anti_revoke.db）中，已不在当前微信消息库分片内，"
                "无法按原消息锚点定位或直接存为可溯源事项/资料夹。"
            )
            item["canSaveSource"] = False
        elif ar_res and ar_res["status"] == "ambiguous":
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = "防撤回归档中存在多条相同标识的记录，无法唯一定位原消息。"
        else:
            item["anchorStatus"] = "missing"
            item["anchorReason"] = "当前快照的消息库及防撤回归档中均未找到该记录对应的唯一原消息。"


@router.get("/api/general/overview", summary="general.db 概览")
def get_general_overview(
    account: Optional[str] = None,
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
):
    ctx, _db_path = _general_context(account)
    account_name = ctx.name
    meta: dict[str, str] = {}
    with _open_general_source(ctx, source) as conn:
        counts = _table_counts(conn)
        meta = _source_meta(conn)
    return {
        "status": "success",
        "account": account_name,
        "tableCounts": counts,
        **meta,
    }


class FriendVerificationProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account: Optional[str] = Field(None, description="微信账号标识")


class FriendVerificationAcceptRequest(BaseModel):
    """Strict accept payload (Spec Section 7.1): NEVER accepts raw client ticket or encrypt_user_name."""

    model_config = ConfigDict(extra="forbid")

    account: str = Field(..., min_length=1, max_length=256)
    request_id: str = Field(..., min_length=1, max_length=256)
    fingerprint: str = Field(..., min_length=64, max_length=64)
    operation_id: Optional[str] = Field(None, min_length=1, max_length=128)
    remark: str = Field(default="", max_length=512)
    labels: list[str] = Field(default_factory=list)

    @field_validator("account", "request_id", "fingerprint")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("字段不能为空")
        return cleaned

    @field_validator("remark")
    @classmethod
    def _validate_remark(cls, value: str) -> str:
        try:
            return validate_friend_remark(value)
        except NativeValidationError as exc:
            raise ValueError(exc.detail) from exc

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, value: list[str]) -> list[str]:
        try:
            return list(validate_friend_labels(value))
        except NativeValidationError as exc:
            raise ValueError(exc.detail) from exc


@router.get(
    "/api/general/friend-verifications",
    dependencies=[Depends(local_only)],
    summary="好友验证/陌生人验证记录",
)
def list_friend_verifications(
    request: Request,
    account: Optional[str] = None,
    q: str = "",
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(80, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
    pendingOnly: bool = False,
):
    ctx, db_path = _general_context(account)
    account_name = ctx.name
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    items: list[dict[str, Any]] = []
    usernames: list[str] = []
    verification_details: list[tuple[dict[str, Any], bool | None, int, str, str]] = []
    meta: dict[str, str] = {}
    with _open_general_source(ctx, source) as conn:
        meta = _source_meta(conn)
        rows = conn.execute(
            """
            SELECT rowid AS row_id_, user_name_, type_, timestamp_, encrypt_user_name_, content_, is_sender_,
                   ticket_, scene_, length(CAST(fmessage_detail_buf_ AS BLOB)) AS fmessage_detail_size_,
                   hex(CAST(fmessage_detail_buf_ AS BLOB)) AS fmessage_detail_hex_,
                   remark_, label_ids_
            FROM FMessageTable
            ORDER BY timestamp_ DESC, rowid DESC
            """
        ).fetchall()
        for r in rows:
            user_name = _text(r["user_name_"])
            if user_name:
                usernames.append(user_name)
            row_id = _safe_int(r["row_id_"], 0)
            encrypt_user_raw = _text(r["encrypt_user_name_"])
            ticket_raw = _text(r["ticket_"])
            item = {
                "userName": user_name,
                "type": _safe_int(r["type_"], 0),
                "timestamp": _safe_int(r["timestamp_"], 0),
                "timeText": _time_text(r["timestamp_"]),
                "encryptUserName": _text(r["encrypt_user_name_"], max_len=260),
                "content": _text(r["content_"]),
                "isSender": bool(_safe_int(r["is_sender_"], 0)),
                "ticket": _text(r["ticket_"], max_len=260),
                "scene": _safe_int(r["scene_"], 0),
                "detailSize": _safe_int(r["fmessage_detail_size_"], 0),
                "remark": _text(r["remark_"]),
                "labelIds": _text(r["label_ids_"]),
                "requestId": None,
                "fingerprint": None,
            }
            items.append(item)
            verification_details.append(
                (item, parse_friend_detail_expired(r["fmessage_detail_hex_"]), row_id, encrypt_user_raw, ticket_raw)
            )

    contact_memberships, contact_membership_available = (
        _load_friend_verification_contact_memberships(
            ctx,
            source=meta["dataSource"],
            usernames=usernames,
        )
    )
    contact_rows = _load_contact_rows(resolve_account_database_dir(ctx.account_dir) / "contact.db", usernames)
    now_ts = datetime.now().timestamp()
    for item, detail_expired, row_id, encrypt_user_raw, ticket_raw in verification_details:
        uname = _text(item.get("userName"))
        verification_state, is_pending = _friend_verification_state(
            is_sender=bool(item.get("isSender")),
            type_value=_safe_int(item.get("type"), 0),
            timestamp=_safe_int(item.get("timestamp"), 0),
            detail_expired=detail_expired,
            contact_membership_available=contact_membership_available,
            contact_added=contact_memberships.get(uname, False),
            now_ts=now_ts,
        )
        item["verificationState"] = verification_state
        item["isPending"] = is_pending
        if is_pending and _safe_int(item.get("type"), 0) == 37 and not bool(item.get("isSender")) and uname:
            nickname = resolve_friend_nickname(contact_rows.get(uname), uname)
            req_id, fp = compute_row_friend_identity(
                account=account_name,
                row_id=row_id,
                username=uname,
                encrypt_user_name=encrypt_user_raw,
                timestamp=_safe_int(item.get("timestamp"), 0),
                nickname=nickname,
                verification=_text(item.get("content")),
                ticket=ticket_raw,
                scene=_safe_int(item.get("scene"), 0),
                remark=_text(item.get("remark")),
                label_ids=_text(item.get("labelIds")),
            )
            item["requestId"] = req_id
            item["fingerprint"] = fp

    if pendingOnly:
        items = [item for item in items if item.get("isPending")]

    contact_map = _resolve_general_contacts(
        account_dir=ctx.account_dir,
        account_name=account_name,
        usernames=usernames,
        base_url=str(request.base_url).rstrip("/"),
    )
    for item in items:
        _attach_contact(item, contact_map, "userName", "contact")
    items = [item for item in items if _contains_keyword(item, q, ["userName", "content", "remark", "scene", "contact"])]
    sliced, has_more = _page(items, limit=limit, offset=offset)
    return {"status": "success", "account": account_name, "total": len(items), "hasMore": has_more, "items": sliced, **meta}


@router.post(
    "/api/general/friend-verifications/probe",
    dependencies=[Depends(local_only)],
    summary="探测原生好友通过通道（只读自检，不通过好友）",
)
async def probe_friend_verification_channel(
    req: Optional[FriendVerificationProbeRequest] = Body(default=None),
):
    account = req.account if req is not None else None
    report = await get_native_friend_service().probe(account=account)
    return report.to_dict()


@router.get(
    "/api/general/contact-labels",
    dependencies=[Depends(local_only)],
    summary="获取联系人标签字典（来自本地 contact.db）",
)
def list_contact_labels(
    account: Optional[str] = None,
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
):
    ctx = resolve_chat_account_context(account)
    account_name = ctx.name
    labels: list[dict[str, Any]] = []
    meta: dict[str, str] = {}

    with _open_db_source(
        ctx,
        source=source,
        db_group="contact",
        db_name="contact.db",
        decrypted_name="contact.db",
    ) as conn:
        meta = _source_meta(conn)
        try:
            labels, _by_id, _tables = read_contact_label_catalog(
                conn._conn,
                require_label_table=False,
            )
        except ContactLabelError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=exc.message,
            ) from exc

    return {
        "status": "success",
        "account": account_name,
        "total": len(labels),
        "labels": labels,
        **meta,
    }


@router.get(
    "/api/general/contact-labels/{label_id}/members",
    dependencies=[Depends(local_only)],
    summary="按稳定标签 ID 读取当前成员及可导出私聊交集（来自本地 contact.db）",
)
def list_contact_label_members(
    label_id: str,
    request: Request,
    account: Optional[str] = None,
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    include_hidden: bool = Query(True),
    include_official: bool = Query(False),
    q: Optional[str] = Query(None),
    chat_type: str = Query("all", pattern="^(all|singles|groups)$"),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    normalize_data_source(source)
    try:
        ctx = resolve_chat_account_context(account)
        account_dir = ctx.account_dir
    except HTTPException as exc:
        clean_acct = str(account or "").strip()
        if (
            exc.status_code == 404
            and clean_acct
            and clean_acct not in {".", ".."}
            and "/" not in clean_acct
            and "\\" not in clean_acct
        ):
            databases_root = (get_output_dir() / "databases").resolve()
            candidate = (databases_root / clean_acct).resolve()
            if candidate.parent == databases_root and candidate.is_dir():
                account_dir = candidate
            else:
                raise
        else:
            raise
    base_url = str(request.base_url).rstrip("/")
    try:
        return resolve_contact_label_members(
            account_dir=account_dir,
            label_id=label_id,
            include_hidden=bool(include_hidden),
            include_official=bool(include_official),
            q=q,
            chat_type=chat_type,
            limit=limit,
            offset=offset,
            base_url=base_url,
        )
    except ContactLabelError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.to_http_detail(),
        ) from exc


@router.post(
    "/api/general/friend-verifications/accept",
    dependencies=[Depends(local_only)],
    summary="通过待处理的好友验证请求（服务端实时重读凭证）",
)
async def accept_friend_verification(req: FriendVerificationAcceptRequest):
    receipt = await get_native_friend_service().accept(
        account=req.account,
        request_id=req.request_id,
        fingerprint=req.fingerprint,
        operation_id=req.operation_id,
        remark=req.remark if "remark" in req.model_fields_set else None,
        labels=req.labels if "labels" in req.model_fields_set else None,
    )
    if (
        not isinstance(receipt, FriendAcceptReceipt)
        or receipt.account != req.account or receipt.request_id != req.request_id
        or not is_valid_identifier(receipt.operation_id) or not is_valid_identifier(receipt.username)
        or (req.operation_id is not None and receipt.operation_id != req.operation_id.strip())
        or (receipt.state != "outcome_unknown" and receipt.needs_review is not False)
        or (receipt.state in ("confirmed_contact", "server_accepted") and receipt.error_code)
    ):
        raise NativeFriendOutcomeUnknownError("回执与好友验证申请不一致，请人工核对", stage="receipt.validate")
    return receipt.to_dict()


def _extract_weapp_summary(external_info: Any) -> dict[str, Any]:
    data = _json_obj(external_info)
    if not data:
        return {"keys": [], "registerBody": "", "bindEntries": [], "bindEntryCount": 0, "categories": []}

    register = data.get("RegisterSource") if isinstance(data.get("RegisterSource"), dict) else {}
    bind = data.get("BindWxaInfo") if isinstance(data.get("BindWxaInfo"), dict) else {}
    dynamic = data.get("WxaAppDynamic") if isinstance(data.get("WxaAppDynamic"), dict) else {}
    entries = []
    for raw in bind.get("bizEntryInfo") or []:
        if not isinstance(raw, dict):
            continue
        entries.append({
            "title": _text(raw.get("title")),
            "username": _text(raw.get("username")),
            "iconUrl": _text(raw.get("icon_url")),
        })
    wxa_entries = []
    for raw in bind.get("wxaEntryInfo") or []:
        if not isinstance(raw, dict):
            continue
        wxa_entries.append({
            "title": _text(raw.get("title") or raw.get("nickname") or raw.get("name")),
            "username": _text(raw.get("username") or raw.get("user_name")),
            "appId": _text(raw.get("appid") or raw.get("app_id")),
            "iconUrl": _text(raw.get("icon_url") or raw.get("iconUrl")),
        })
    categories = []
    for raw in dynamic.get("NewCategories") or []:
        if isinstance(raw, str):
            categories.append(raw)
        elif isinstance(raw, dict):
            name = raw.get("name") or raw.get("category") or raw.get("category_name")
            if name:
                categories.append(_text(name))
    return {
        "keys": list(data.keys()),
        "registerBody": _text(register.get("RegisterBody")),
        "bindEntries": entries[:6],
        "bindEntryCount": len(entries),
        "wxaEntries": wxa_entries[:6],
        "wxaEntryCount": len(wxa_entries),
        "categories": categories[:8],
    }


def _build_mini_program_item(r: sqlite3.Row) -> dict[str, Any]:
    summary = _extract_weapp_summary(r["external_info"])
    titles = [x.get("title", "") for x in summary.get("bindEntries", []) if x.get("title")]
    titles.extend([x.get("title", "") for x in summary.get("wxaEntries", []) if x.get("title")])
    return {
        "userName": _text(r["user_name"]),
        "type": _safe_int(r["type"], 0),
        "brandIconUrl": _text(r["brand_icon_url"]),
        "externalInfoSize": _blob_len(r["external_info"]),
        "contactPackDataSize": _blob_len(r["contact_pack_data"]),
        "wxAppOpt": _safe_int(r["wx_app_opt"], 0),
        "headImageStatus": _text(r["head_image_status"]),
        "appId": _text(r["app_id"]),
        "lastUpdateTime": _safe_int(r["last_update_time"], 0),
        "lastUpdateText": _time_text(r["last_update_time"]),
        "versionSize": _safe_int(r["version_size"], 0),
        "summary": summary,
        "titles": titles[:8],
    }


@router.get("/api/general/mini-programs", summary="小程序/WA 联系人信息")
def list_mini_programs(
    account: Optional[str] = None,
    q: str = "",
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(80, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
):
    ctx, _db_path = _general_context(account)
    account_name = ctx.name
    limit = _clamp_limit(limit)
    offset = _clamp_offset(offset)
    kw = str(q or "").strip()
    base_sql = """
        SELECT w.user_name, w.type, w.brand_icon_url, w.external_info, w.contact_pack_data,
               w.wx_app_opt, w.head_image_status, w.app_id,
               a.last_update_time, length(a.version) AS version_size
        FROM wacontact w
        LEFT JOIN WeAppBizAttrSyncBufferTableV02 a ON a.user_name = w.user_name
        ORDER BY COALESCE(a.last_update_time, 0) DESC, w.user_name ASC
    """
    sliced: list[dict[str, Any]] = []
    total = 0
    has_more = False
    meta: dict[str, str] = {}
    with _open_general_source(ctx, source) as conn:
        meta = _source_meta(conn)
        if not kw:
            total = int(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM wacontact w
                    LEFT JOIN WeAppBizAttrSyncBufferTableV02 a ON a.user_name = w.user_name
                    """
                ).fetchone()[0]
                or 0
            )
            rows = conn.execute(base_sql + " LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
            has_more = len(rows) > limit
            sliced = [_build_mini_program_item(r) for r in rows[:limit]]
        else:
            matched = 0
            for r in conn.execute(base_sql):
                item = _build_mini_program_item(r)
                if not _contains_keyword(item, kw, ["userName", "appId", "brandIconUrl", "titles", "summary"]):
                    continue
                if offset <= matched < offset + limit:
                    sliced.append(item)
                matched += 1
            total = matched
            has_more = offset + limit < total
    return {"status": "success", "account": account_name, "total": total, "hasMore": has_more, "items": sliced, **meta}


def _build_finder_live_item(r: sqlite3.Row) -> dict[str, Any]:
    finder_username = _text(r["finder_username"])
    finder_export_id = _text(r["finder_export_id"], max_len=260)
    live_url = _finder_live_url(finder_export_id)
    return {
        "kind": "live",
        "finderLiveId": _safe_int(r["finder_live_id"], 0),
        "finderUsername": finder_username,
        "finderExportId": finder_export_id,
        "liveUrl": live_url,
        "jumpUrl": live_url,
        "canOpenLive": bool(live_url),
        "openLiveHint": "可通过 finder_export_id 打开直播页" if live_url else "该记录未保存 finder_export_id，无法可靠构造直播页直达链接",
        "profileUrl": _finder_profile_url(finder_username),
        "liveStatus": _safe_int(r["live_status"], 0),
        "replayStatus": _safe_int(r["replay_status"], 0),
        "chargeFlag": _safe_int(r["charge_flag"], 0),
    }


def _enrich_finder_live_items(
    items: list[dict[str, Any]],
    *,
    ctx: Any,
    account_name: str,
    base_url: str,
    data_source: str,
    page_finder_map: dict[str, dict[str, Any]],
    page_usernames: list[str],
) -> None:
    if not items:
        return
    sns_finder_map, sns_live_map = _load_finder_sns_maps(ctx, source=data_source)
    finder_map: dict[str, dict[str, Any]] = dict(page_finder_map)
    for username, identity in sns_finder_map.items():
        finder_map[username] = _merge_finder_identity(identity, finder_map.get(username)) or identity

    contact_map = _resolve_general_contacts(
        account_dir=ctx.account_dir,
        account_name=account_name,
        usernames=page_usernames,
        base_url=base_url,
    )
    for item in items:
        live_info = sns_live_map.get(_safe_int(item.get("finderLiveId"), 0), {})
        if live_info:
            item["liveInfo"] = live_info
            if not _text(item.get("finderUsername")) and _text(live_info.get("finderUsername")):
                item["finderUsername"] = _text(live_info.get("finderUsername"))
            if _text(live_info.get("desc")):
                item["description"] = _text(live_info.get("desc"), max_len=220)
            if _text(live_info.get("coverUrl")):
                item["coverUrl"] = _text(live_info.get("coverUrl"))
            if _text(live_info.get("objectId")):
                item["objectId"] = _text(live_info.get("objectId"))
        finder_username = _text(item.get("finderUsername"))
        identity = finder_map.get(finder_username)
        if not identity and live_info:
            identity = _finder_identity_from_parts(
                username=finder_username or _text(live_info.get("finderUsername")),
                display_name=_text(live_info.get("nickname")),
                avatar=_text(live_info.get("headUrl")),
                description=_text(live_info.get("desc"), max_len=220),
                source=_text(live_info.get("source")) or "sns.finderLive",
            )
        if identity:
            item["contact"] = identity
            if not _text(item.get("profileUrl")):
                item["profileUrl"] = _text(identity.get("profileUrl"))
        else:
            _attach_contact(item, contact_map, "finderUsername", "contact")


def _load_finder_userpage_maps(conn: Any) -> tuple[dict[str, dict[str, Any]], list[str]]:
    page_finder_map: dict[str, dict[str, Any]] = {}
    usernames: list[str] = []
    for r in conn.execute("SELECT username, extra_buffer FROM wcfinderuserpage ORDER BY username ASC").fetchall():
        username = _text(r["username"])
        if username:
            usernames.append(username)
        profile = _parse_finder_userpage_extra_buffer(r["extra_buffer"])
        finder_username = _text(profile.get("finderUsername"))
        if finder_username:
            page_finder_map[finder_username] = _finder_identity_from_parts(
                username=finder_username,
                display_name=_text(profile.get("nickname")),
                profile_url=_text(profile.get("profileUrl")),
                description=_compact_parts(
                    _text(profile.get("signature")),
                    _text(profile.get("description")),
                ),
                source="general.wcfinderuserpage",
                owner_username=username,
            )
    return page_finder_map, usernames


@router.get("/api/general/finder", summary="视频号/直播缓存")
def list_finder_records(
    request: Request,
    account: Optional[str] = None,
    q: str = "",
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(100, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
):
    ctx, _db_path = _general_context(account)
    account_name = ctx.name
    limit = _clamp_limit(limit, 100)
    offset = _clamp_offset(offset)
    kw = str(q or "").strip()
    base_url = str(request.base_url).rstrip("/")
    meta: dict[str, str] = {}
    counts: list[dict[str, Any]] = []
    page_finder_map: dict[str, dict[str, Any]] = {}
    page_usernames: list[str] = []

    live_select = """
        SELECT finder_live_id, finder_username, finder_export_id, live_status, replay_status, charge_flag
        FROM wcfinderlivestatus
        WHERE live_status IN (1, 2)
        ORDER BY finder_live_id DESC
    """
    with _open_general_source(ctx, source) as conn:
        meta = _source_meta(conn)
        counts = [dict(row) for row in conn.execute(
            """
            SELECT live_status AS liveStatus, replay_status AS replayStatus, charge_flag AS chargeFlag, COUNT(*) AS count
            FROM wcfinderlivestatus
            WHERE live_status IN (1, 2)
            GROUP BY live_status, replay_status, charge_flag
            ORDER BY count DESC
            """
        ).fetchall()]
        if not kw:
            agg = conn.execute(
                """
                SELECT COUNT(*) AS total,
                       COALESCE(SUM(
                           CASE WHEN trim(replace(COALESCE(CAST(finder_export_id AS TEXT), ''), char(0), '')) <> ''
                           THEN 1 ELSE 0 END
                       ), 0) AS openable_total
                FROM wcfinderlivestatus
                WHERE live_status IN (1, 2)
                """
            ).fetchone()
            total = int(agg["total"] or 0)
            openable_total = int(agg["openable_total"] or 0)
            rows = conn.execute(live_select + " LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
            has_more = len(rows) > limit
            sliced = [_build_finder_live_item(r) for r in rows[:limit]]
            if sliced:
                page_finder_map, page_usernames = _load_finder_userpage_maps(conn)
        else:
            rows = conn.execute(live_select).fetchall()
            combined = [_build_finder_live_item(r) for r in rows]
            if combined:
                page_finder_map, page_usernames = _load_finder_userpage_maps(conn)

    if not kw:
        _enrich_finder_live_items(
            sliced,
            ctx=ctx,
            account_name=account_name,
            base_url=base_url,
            data_source=meta["dataSource"],
            page_finder_map=page_finder_map,
            page_usernames=page_usernames,
        )
        live_total = total
    else:
        _enrich_finder_live_items(
            combined,
            ctx=ctx,
            account_name=account_name,
            base_url=base_url,
            data_source=meta["dataSource"],
            page_finder_map=page_finder_map,
            page_usernames=page_usernames,
        )
        combined = [
            item for item in combined
            if _contains_keyword(item, kw, [
                "finderUsername", "finderExportId", "finderLiveId", "username", "contact",
                "profile", "profileUrl", "description", "liveInfo",
            ])
        ]
        total = len(combined)
        live_total = total
        openable_total = sum(1 for item in combined if item.get("canOpenLive"))
        sliced, has_more = _page(combined, limit=limit, offset=offset)

    return {
        "status": "success",
        "account": account_name,
        "total": total,
        "hasMore": has_more,
        "counts": counts,
        "liveTotal": live_total,
        "userPageTotal": 0,
        "openableTotal": openable_total,
        "items": sliced,
        **meta,
    }


def _transfer_status_sql(status: str, now_ts: int) -> tuple[str, list[Any]]:
    if status == "returned":
        return "COALESCE(CAST(pay_sub_type AS INTEGER), 0) = 4", []
    if status == "received":
        return "COALESCE(CAST(pay_sub_type AS INTEGER), 0) = 3", []
    if status == "expired":
        return (
            "COALESCE(CAST(pay_sub_type AS INTEGER), 0) = 2 "
            "AND COALESCE(CAST(invalid_time AS INTEGER), 0) > 0 "
            "AND COALESCE(CAST(invalid_time AS INTEGER), 0) <= ?",
            [now_ts],
        )
    if status == "pending":
        return (
            "COALESCE(CAST(pay_sub_type AS INTEGER), 0) = 2 "
            "AND (COALESCE(CAST(invalid_time AS INTEGER), 0) <= 0 "
            "OR COALESCE(CAST(invalid_time AS INTEGER), 0) > ?)",
            [now_ts],
        )
    if status == "unknown":
        return "COALESCE(CAST(pay_sub_type AS INTEGER), 0) NOT IN (2, 3, 4)", []
    return "", []


def _lookup_redpacket_create_times(
    account_dir: Path,
    pairs: list[tuple[str, int]],
) -> dict[tuple[str, int], int]:
    """Fetch only integer create_time for red-packet rows so SQLite UNION ALL can order without XML parsing."""
    grouped: dict[str, set[int]] = {}
    for session_name, server_id in pairs:
        u = _text(session_name)
        sid = _safe_int(server_id, 0)
        if u and sid > 0:
            grouped.setdefault(u, set()).add(sid)
    if not grouped:
        return {}

    pending = {(u, sid) for u, sids in grouped.items() for sid in sids}
    out: dict[tuple[str, int], int] = {}
    for db_path in _iter_message_db_paths(account_dir):
        if not pending:
            break
        with closing(open_sqlite_readonly(db_path)) as conn:
            conn.text_factory = lambda b: b.decode("utf-8", "replace")
            lower_to_actual: dict[str, str] = {}
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                name = _text(row[0])
                if name:
                    lower_to_actual[name.lower()] = name
            for username, sids in grouped.items():
                wanted = [sid for sid in sids if (username, sid) in pending]
                if not wanted:
                    continue
                table_name = _resolve_msg_table_name_by_map(lower_to_actual, username)
                if not table_name:
                    continue
                quoted_table = _quote_ident(table_name)
                for chunk_start in range(0, len(wanted), 500):
                    chunk = [_sqlite_int_param(sid) for sid in wanted[chunk_start:chunk_start + 500]]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT server_id, create_time FROM {quoted_table} WHERE server_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                    for r_sid, r_ct in rows:
                        sid_i = _safe_int(r_sid, 0)
                        ct_i = _safe_int(r_ct, 0)
                        if (username, sid_i) in pending:
                            out[(username, sid_i)] = ct_i
                            pending.discard((username, sid_i))
    return out


def _build_payment_item(r: sqlite3.Row, *, now_ts: int) -> tuple[dict[str, Any], list[str]]:
    if r["kind"] == "transfer":
        session_name = _text(r["session_name"])
        pay_receiver = _text(r["pay_receiver"])
        pay_payer = _text(r["pay_payer"])
        item = {
            "kind": "transfer",
            "transferId": _text(r["transfer_id"]),
            "transactionId": _text(r["transcation_id"]),
            "messageServerId": _json_safe_int(r["message_server_id"], 0),
            "secondMessageServerId": _json_safe_int(r["second_message_server_id"], 0),
            "sessionName": session_name,
            "paySubType": _safe_int(r["pay_sub_type"], 0),
            "payReceiver": pay_receiver,
            "payPayer": pay_payer,
            "beginTransferTime": _safe_int(r["begin_transfer_time"], 0),
            "beginTransferTimeText": _time_text(r["begin_transfer_time"]),
            "lastModifiedTime": _safe_int(r["last_modified_time"], 0),
            "lastModifiedTimeText": _time_text(r["last_modified_time"]),
            "invalidTime": _safe_int(r["invalid_time"], 0),
            "invalidTimeText": _time_text(r["invalid_time"]),
            "lastUpdateTime": _safe_int(r["last_update_time"], 0),
            "lastUpdateTimeText": _time_text(r["last_update_time"]),
            "delayConfirmFlag": _safe_int(r["delay_confirm_flag"], 0),
            "bubbleClickedFlag": r["bubble_clicked_flag"] if r["bubble_clicked_flag"] is not None else None,
            "sortTime": _safe_int(r["sort_time"], 0),
        }
        _apply_transfer_table_state(item, now_ts=now_ts)
        return item, [session_name, pay_receiver, pay_payer]

    session_name = _text(r["session_name"])
    sender_user_name = _text(r["sender_user_name"])
    item = {
        "kind": "redpacket",
        "messageServerId": _json_safe_int(r["message_server_id"], 0),
        "sessionName": session_name,
        "senderUserName": sender_user_name,
        "nativeUrl": _text(r["native_url"], max_len=260),
        "sendId": _text(r["send_id"]),
        "sceneId": _safe_int(r["scene_id"], 0),
        "hbStatus": _safe_int(r["hb_status"], 0),
        "hbType": _safe_int(r["hb_type"], 0),
        "receiveStatus": _safe_int(r["receive_status"], 0),
        "sortTime": _safe_int(r["sort_time"], 0),
    }
    return item, [session_name, sender_user_name]


@router.get("/api/general/payments", summary="转账和红包记录")
def list_payment_records(
    request: Request,
    account: Optional[str] = None,
    q: str = "",
    kind: str = Query("all", pattern="^(all|transfer|redpacket)$"),
    status: str = Query("all", pattern="^(all|pending|received|returned|expired|unknown)$"),
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(120, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
):
    if not isinstance(status, str) or status not in {"all", "pending", "received", "returned", "expired", "unknown"}:
        status = "all"
    ctx, _db_path = _general_context(account)
    account_name = ctx.name
    limit = _clamp_limit(limit, 120)
    offset = _clamp_offset(offset)
    kw = str(q or "").strip()
    now_ts = int(datetime.now().timestamp())
    include_transfer = kind in {"all", "transfer"}
    include_redpacket = kind in {"all", "redpacket"} and status == "all"
    stats: dict[str, Any] = {}
    meta: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    usernames: list[str] = []
    total = 0
    has_more = False

    with account_work(ctx.account_dir):
        generation = snapshot_generation(ctx.account_dir)
        with _open_general_source(ctx, source) as conn:
            meta = _source_meta(conn)
            try:
                stats["transferCount"] = int(conn.execute("SELECT COUNT(*) FROM transferTable").fetchone()[0] or 0)
                stats["redPacketCount"] = int(conn.execute("SELECT COUNT(*) FROM redEnvelopeTable").fetchone()[0] or 0)
                stats["transferSessions"] = int(conn.execute("SELECT COUNT(DISTINCT session_name) FROM transferTable").fetchone()[0] or 0)
                stats["redPacketSessions"] = int(conn.execute("SELECT COUNT(DISTINCT session_name) FROM redEnvelopeTable").fetchone()[0] or 0)
            except sqlite3.Error as exc:
                logger.warning("Failed to query payment summary stats for account=%s: %s", ctx.name, exc)

            arms: list[str] = []
            arm_params: list[Any] = []
            count_total = 0

            if include_transfer:
                st_clause, st_params = _transfer_status_sql(status, now_ts)
                where_sql = f"WHERE {st_clause}" if st_clause else ""
                if not kw:
                    count_total += int(conn.execute(f"SELECT COUNT(*) FROM transferTable {where_sql}", st_params).fetchone()[0] or 0)
                arms.append(
                    f"""
                    SELECT 'transfer' AS kind,
                           COALESCE(CAST(begin_transfer_time AS INTEGER), 0) AS sort_time,
                           COALESCE(CAST(message_server_id AS INTEGER), 0) AS sort_server_id,
                           transfer_id, transcation_id, message_server_id, second_message_server_id,
                           session_name, pay_sub_type, pay_receiver, pay_payer, begin_transfer_time,
                           last_modified_time, invalid_time, last_update_time, delay_confirm_flag, bubble_clicked_flag,
                           NULL AS sender_user_name, NULL AS native_url, NULL AS send_id,
                           NULL AS scene_id, NULL AS hb_status, NULL AS hb_type, NULL AS receive_status
                    FROM transferTable
                    {where_sql}
                    """
                )
                arm_params.extend(st_params)

            if include_redpacket:
                rp_pairs = [
                    (_text(r[0]), _safe_int(r[1], 0))
                    for r in conn.execute("SELECT session_name, message_server_id FROM redEnvelopeTable").fetchall()
                ]
                if not kw:
                    count_total += len(rp_pairs)
                conn.execute(
                    "CREATE TEMP TABLE IF NOT EXISTS _general_rp_times("
                    "session_name TEXT NOT NULL, server_id TEXT NOT NULL, create_time INTEGER NOT NULL, "
                    "PRIMARY KEY(session_name, server_id)) WITHOUT ROWID"
                )
                conn.execute("DELETE FROM _general_rp_times")
                if rp_pairs:
                    rp_times = _lookup_redpacket_create_times(ctx.account_dir, rp_pairs)
                    if rp_times:
                        conn.executemany(
                            "INSERT OR REPLACE INTO _general_rp_times VALUES(?,?,?)",
                            [(u, str(sid), ct) for (u, sid), ct in rp_times.items() if ct > 0],
                        )
                arms.append(
                    """
                    SELECT 'redpacket' AS kind,
                           COALESCE(t.create_time, 0) AS sort_time,
                           COALESCE(CAST(r.message_server_id AS INTEGER), 0) AS sort_server_id,
                           NULL AS transfer_id, NULL AS transcation_id, r.message_server_id, NULL AS second_message_server_id,
                           r.session_name, NULL AS pay_sub_type, NULL AS pay_receiver, NULL AS pay_payer, NULL AS begin_transfer_time,
                           NULL AS last_modified_time, NULL AS invalid_time, NULL AS last_update_time, NULL AS delay_confirm_flag,
                           NULL AS bubble_clicked_flag,
                           r.sender_user_name, r.native_url, r.send_id,
                           r.scene_id, r.hb_status, r.hb_type, r.receive_status
                    FROM redEnvelopeTable r
                    LEFT JOIN temp._general_rp_times t
                      ON t.session_name = trim(replace(COALESCE(CAST(r.session_name AS TEXT), ''), char(0), ''))
                     AND t.server_id = trim(replace(COALESCE(CAST(r.message_server_id AS TEXT), ''), char(0), ''))
                    """
                )

            if arms:
                union_sql = (
                    "SELECT * FROM ("
                    + " UNION ALL ".join(arms)
                    + ") ORDER BY sort_time DESC, sort_server_id DESC"
                )
                if not kw:
                    rows = conn.execute(union_sql + " LIMIT ? OFFSET ?", [*arm_params, limit + 1, offset]).fetchall()
                    has_more = len(rows) > limit
                    total = count_total
                    for r in rows[:limit]:
                        item, names = _build_payment_item(r, now_ts=now_ts)
                        items.append(item)
                        usernames.extend(names)
                else:
                    for r in conn.execute(union_sql, arm_params).fetchall():
                        item, names = _build_payment_item(r, now_ts=now_ts)
                        items.append(item)
                        usernames.extend(names)

        contact_map = _resolve_general_contacts(
            account_dir=ctx.account_dir,
            account_name=account_name,
            usernames=usernames,
            base_url=str(request.base_url).rstrip("/"),
        )
        for item in items:
            _attach_contact(item, contact_map, "sessionName", "sessionContact")
            if item.get("kind") == "transfer":
                _attach_contact(item, contact_map, "payPayer", "payerContact")
                _attach_contact(item, contact_map, "payReceiver", "receiverContact")
            else:
                _attach_contact(item, contact_map, "senderUserName", "senderContact")

        if kw:
            items = [
                item for item in items
                if _contains_keyword(
                    item,
                    kw,
                    [
                        "transferId", "transactionId", "messageServerId", "secondMessageServerId",
                        "sessionName", "payReceiver", "payPayer",
                        "senderUserName", "sendId", "nativeUrl", "sessionContact", "payerContact",
                        "receiverContact", "senderContact",
                    ],
                )
            ]
            total = len(items)
            sliced, has_more = _page(items, limit=limit, offset=offset)
        else:
            sliced = items

        _attach_payment_message_details(
            ctx.account_dir,
            sliced,
            source=meta["dataSource"],
        )
    return {
        "status": "success",
        "account": account_name,
        "snapshotGeneration": generation,
        "total": total,
        "hasMore": has_more,
        "stats": stats,
        "items": sliced,
        **meta,
    }


def _build_revoke_item(r: sqlite3.Row) -> tuple[dict[str, Any], str]:
    if r["kind"] == "batch":
        session_name = _text(r["session_name"])
        return {
            "kind": "batch",
            "recordType": "batch_revoke_candidate",
            "recordTypeLabel": "可批量撤回缓存",
            "semantic": "revokebatchmessage 记录的是本机发送消息的批量撤回候选/索引，不等同于已经撤回。",
            "isActualRevoke": False,
            "localId": _safe_int(r["local_id"], 0),
            "batchId": _safe_int(r["batch_id"], 0),
            "msgUniqueId": _text(r["msg_unique_id"]),
            "sessionName": session_name,
            "msgLocalId": _safe_int(r["msg_local_id"], 0),
            "msgCreateTime": _safe_int(r["msg_create_time"], 0),
            "msgCreateTimeText": _time_text(r["msg_create_time"]),
        }, session_name

    to_user_name = _text(r["to_user_name"])
    return {
        "kind": "single",
        "recordType": "actual_revoke",
        "recordTypeLabel": "已撤回",
        "semantic": "revokemessage 记录实际撤回通知。",
        "isActualRevoke": True,
        "toUserName": to_user_name,
        "svrId": _json_safe_int(r["svr_id"], 0),
        "messageType": _safe_int(r["message_type"], 0),
        "revokeTime": _safe_int(r["revoke_time"], 0),
        "revokeTimeText": _time_text(r["revoke_time"]),
        "content": _text(r["content"], max_len=320),
        "atUserList": _text(r["at_user_list"], max_len=320),
    }, to_user_name


@router.get("/api/general/revokes", summary="撤回/可撤回缓存")
def list_revoke_records(
    request: Request,
    account: Optional[str] = None,
    q: str = "",
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(100, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
):
    ctx, _db_path = _general_context(account)
    account_name = ctx.name
    limit = _clamp_limit(limit, 100)
    offset = _clamp_offset(offset)
    kw = str(q or "").strip()
    items: list[dict[str, Any]] = []
    usernames: list[str] = []
    meta: dict[str, str] = {}
    total = actual_total = candidate_total = 0
    has_more = False

    union_sql = """
        SELECT kind, sort_time, tie_id,
               local_id, batch_id, msg_unique_id, session_name, msg_local_id, msg_create_time,
               to_user_name, svr_id, message_type, revoke_time, content, at_user_list
        FROM (
            SELECT 'batch' AS kind,
                   COALESCE(CAST(msg_create_time AS INTEGER), 0) AS sort_time,
                   COALESCE(CAST(local_id AS INTEGER), 0) AS tie_id,
                   local_id, batch_id, msg_unique_id, session_name, msg_local_id, msg_create_time,
                   NULL AS to_user_name, NULL AS svr_id, NULL AS message_type,
                   NULL AS revoke_time, NULL AS content, NULL AS at_user_list
            FROM revokebatchmessage
            UNION ALL
            SELECT 'single' AS kind,
                   COALESCE(CAST(revoke_time AS INTEGER), 0) AS sort_time,
                   COALESCE(CAST(svr_id AS INTEGER), 0) AS tie_id,
                   NULL AS local_id, NULL AS batch_id, NULL AS msg_unique_id,
                   NULL AS session_name, NULL AS msg_local_id, NULL AS msg_create_time,
                   to_user_name, svr_id, message_type, revoke_time, content, at_user_list
            FROM revokemessage
        )
        ORDER BY sort_time DESC, CASE kind WHEN 'batch' THEN 0 ELSE 1 END ASC, tie_id DESC
    """
    with account_work(ctx.account_dir):
        generation = snapshot_generation(ctx.account_dir)
        with _open_general_source(ctx, source) as conn:
            meta = _source_meta(conn)
            if not kw:
                candidate_total = int(conn.execute("SELECT COUNT(*) FROM revokebatchmessage").fetchone()[0] or 0)
                actual_total = int(conn.execute("SELECT COUNT(*) FROM revokemessage").fetchone()[0] or 0)
                total = candidate_total + actual_total
                rows = conn.execute(union_sql + " LIMIT ? OFFSET ?", (limit + 1, offset)).fetchall()
                has_more = len(rows) > limit
                for r in rows[:limit]:
                    item, uname = _build_revoke_item(r)
                    items.append(item)
                    if uname:
                        usernames.append(uname)
            else:
                for r in conn.execute(union_sql).fetchall():
                    item, uname = _build_revoke_item(r)
                    items.append(item)
                    if uname:
                        usernames.append(uname)

        contact_map = _resolve_general_contacts(
            account_dir=ctx.account_dir,
            account_name=account_name,
            usernames=usernames,
            base_url=str(request.base_url).rstrip("/"),
        )
        for item in items:
            if item.get("kind") == "batch":
                _attach_contact(item, contact_map, "sessionName", "sessionContact")
            else:
                _attach_contact(item, contact_map, "toUserName", "sessionContact")

        if kw:
            items = [
                item for item in items
                if _contains_keyword(
                    item,
                    kw,
                    ["msgUniqueId", "sessionName", "batchId", "msgLocalId", "toUserName", "svrId", "content", "atUserList", "sessionContact"],
                )
            ]
            total = len(items)
            actual_total = sum(1 for item in items if item.get("isActualRevoke"))
            candidate_total = sum(1 for item in items if item.get("recordType") == "batch_revoke_candidate")
            sliced, has_more = _page(items, limit=limit, offset=offset)
        else:
            sliced = items

        _attach_revoke_message_details(
            ctx.account_dir,
            sliced,
            account_name=account_name,
            source=meta["dataSource"],
        )
    return {
        "status": "success",
        "account": account_name,
        "snapshotGeneration": generation,
        "total": total,
        "actualTotal": actual_total,
        "candidateTotal": candidate_total,
        "hasMore": has_more,
        "items": sliced,
        **meta,
    }


@router.get("/api/general/search-records", summary="首页搜索框相关历史记录")
def list_search_records(
    request: Request,
    account: Optional[str] = None,
    source: str = Query("auto", pattern="^(auto|decrypted)$"),
    limit: int = Query(30, ge=1, le=100),
):
    ctx, db_path = _general_context(account)
    account_name = ctx.name
    limit = min(max(int(limit or 30), 1), 100)
    items: list[dict[str, Any]] = []
    chat_usernames: list[str] = []
    meta: dict[str, str] = {}
    with _open_general_source(ctx, source) as conn:
        meta = _source_meta(conn)
        for r in conn.execute("SELECT username, query, score, last_click_time FROM SearchRecent").fetchall():
            username = _text(r["username"])
            if username:
                chat_usernames.append(username)
            items.append({
                "source": "聊天搜索",
                "keyword": _text(r["query"]),
                "username": username,
                "score": _safe_int(r["score"], 0),
                "timestamp": _safe_int(r["last_click_time"], 0),
                "timeText": _time_text(r["last_click_time"]),
            })
        for table, source in (("brand_search_record", "品牌搜索"), ("websearch_record", "网页搜索")):
            for r in conn.execute(f'SELECT keyword, pay_load_, create_time FROM "{table}"').fetchall():
                payload_summary = _extract_search_payload_summary(r["pay_load_"])
                items.append({
                    "source": source,
                    "keyword": _text(r["keyword"]) or _text(payload_summary.get("hotword")),
                    "payload": _text(r["pay_load_"], max_len=260),
                    "payloadSummary": payload_summary,
                    "summaryText": _text(payload_summary.get("summaryText")),
                    "timestamp": _safe_int(r["create_time"], 0),
                    "timeText": _time_text(r["create_time"]),
                })
    contact_map = _resolve_general_contacts(
        account_dir=ctx.account_dir,
        account_name=account_name,
        usernames=chat_usernames,
        base_url=str(request.base_url).rstrip("/"),
    )
    for item in items:
        if item.get("source") != "聊天搜索":
            continue
        username = _text(item.get("username"))
        if username and username in contact_map:
            item["contact"] = contact_map[username]
    items.sort(key=lambda x: _safe_int(x.get("timestamp"), 0), reverse=True)
    return {"status": "success", "account": account_name, "total": len(items), "items": items[:limit], **meta}
