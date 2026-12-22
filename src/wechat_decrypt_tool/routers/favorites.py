from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree as ET

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from ..chat_accounts import resolve_chat_account_context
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
    _quote_ident,
    _resolve_msg_table_name_by_map,
)
from ..data_source import normalize_data_source
from ..runtime_caches import register_lru_cache
from ..snapshot_registry import account_work, resolve_account_database_dir, snapshot_generation
from ..sqlite_diagnostics import is_usable_sqlite_db, open_sqlite_readonly


router = APIRouter()

_MAX_LIMIT = 200
_MAX_CONTENT_CHARS = 4 * 1024 * 1024
_JS_MAX_SAFE_INTEGER = (1 << 53) - 1
_SQLITE_INT64_MIN = -(1 << 63)
_SQLITE_INT64_MAX = (1 << 63) - 1
_UNSAFE_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_INVALID_XML_CONTROL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_HEX_BYTES_RE = re.compile(r"[0-9a-fA-F]+")
_MD5_RE = re.compile(r"^[0-9a-f]{32}$", re.IGNORECASE)
_INTERNAL_NOTE_FILE_RE = re.compile(r"^[0-9a-f]{32}\.html?$", re.IGNORECASE)
_POSITIVE_INT_RE = re.compile(r"^[1-9]\d*$")
_FAVORITE_ANCHOR_RE = re.compile(r"^favorite:([1-9]\d*):(-?\d+)$", re.IGNORECASE)

_FAVORITE_TYPE_LABELS = {
    1: "文本",
    2: "图片",
    3: "语音",
    4: "视频",
    5: "链接",
    6: "位置",
    7: "音乐",
    8: "文件",
    14: "聊天记录",
    16: "商品",
    18: "笔记",
    20: "视频号",
}

# 笔记和合并聊天记录里的 dataitem 使用 recorditem 编号；普通单条收藏的
# dataitem 则基本跟 favitem.type 一致。3/4/5/6/7 在两套编号里的语义不同。
_RECORD_DATA_TYPE_LABELS = {
    1: "文本",
    2: "图片",
    3: "名片",
    4: "语音",
    5: "视频",
    6: "链接",
    7: "位置",
    8: "文件",
    17: "聊天记录",
    19: "小程序",
    22: "视频号",
    23: "视频号直播",
    29: "音乐",
    36: "小程序/H5",
    37: "表情包",
}

_RECORD_DATA_RENDER_TYPES = {
    1: "text",
    2: "image",
    3: "contact",
    4: "voice",
    5: "video",
    6: "link",
    7: "location",
    8: "file",
    17: "chatHistory",
    19: "link",
    22: "link",
    23: "link",
    29: "link",
    36: "link",
    37: "emoji",
}

_DIRECT_DATA_TYPE_LABELS = {
    1: "文本",
    2: "图片",
    3: "语音",
    4: "视频",
    5: "链接",
    6: "位置",
    7: "音乐",
    8: "文件",
    14: "聊天记录",
    16: "商品",
    18: "笔记",
    20: "视频号",
    37: "表情包",
}

_DIRECT_DATA_RENDER_TYPES = {
    1: "text",
    2: "image",
    3: "voice",
    4: "video",
    5: "link",
    6: "location",
    7: "link",
    8: "file",
    14: "chatHistory",
    16: "link",
    18: "text",
    20: "link",
    37: "emoji",
}


from ..shared_utils import safe_int as _safe_int


def _json_safe_int(value: Any, default: int = 0) -> int | str:
    iv = _safe_int(value, default)
    if abs(iv) > _JS_MAX_SAFE_INTEGER:
        return str(iv)
    return iv


def _sqlite_int_param(value: int) -> int | str:
    if _SQLITE_INT64_MIN <= value <= _SQLITE_INT64_MAX:
        return value
    return str(value)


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
    compact = "".join(text.split())
    if compact.lower().startswith("0x"):
        compact = compact[2:]
    if len(compact) >= 2 and len(compact) % 2 == 0 and _HEX_BYTES_RE.fullmatch(compact):
        try:
            return bytes.fromhex(compact)
        except Exception:
            return b""
    return text.encode("utf-8", "replace")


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
    base = str(base_url or "").rstrip("/")
    out: dict[str, dict[str, Any]] = {}
    for username in uniq:
        display_name = _text(_pick_display_name(contact_rows.get(username), username)) or username
        avatar_path = _build_avatar_url(account_name, username)
        out[username] = {
            "username": username,
            "displayName": display_name,
            "name": display_name,
            "avatar": f"{base}{avatar_path}" if base else avatar_path,
            "isGroup": username.endswith("@chatroom"),
            "hasResolvedName": bool(display_name and display_name != username),
        }
    return out


def _message_lookup_key(username: str, *, server_id: Any = 0, local_id: Any = 0, create_time: Any = 0) -> str:
    u = _text(username)
    sid = _safe_int(server_id, 0)
    lid = _safe_int(local_id, 0)
    ct = _safe_int(create_time, 0) if lid > 0 and sid <= 0 else 0
    return f"{u}|s:{sid}|l:{lid}|t:{ct}"


def _summarize_favorite_anchor_row(row: sqlite3.Row, *, db_stem: str, table_name: str) -> dict[str, Any]:
    local_type = _safe_int(row["local_type"], 0)
    base_type = local_type & 0xFFFFFFFF if local_type > 0xFFFFFFFF else local_type
    raw_text = _decode_message_content(row["compress_content"], row["message_content"]).strip()
    content = ""
    if "<appmsg" in raw_text.lower() or base_type == 49:
        parsed = _parse_app_message(raw_text)
        render_type = _text(parsed.get("renderType")) or "text"
        amount = _text(parsed.get("amount")).replace("￥", "¥").strip()
        content = (
            _text(parsed.get("content"))
            or _text(parsed.get("title"))
            or (f"转账 {amount}" if render_type == "transfer" and amount else "")
        )
        if render_type == "transfer" and not content:
            transfer_status = _infer_transfer_status_text(
                is_sent=False,
                paysubtype=_text(parsed.get("paySubType")),
                receivestatus=_text(parsed.get("receiveStatus")),
                sendertitle=_text(parsed.get("senderTitle")),
                receivertitle=_text(parsed.get("receiverTitle")),
                senderdes=_text(parsed.get("senderDes")),
                receiverdes=_text(parsed.get("receiverDes")),
            )
            content = transfer_status or "转账"
    elif base_type == 10000:
        content = _parse_system_message_content(raw_text)
    elif base_type == 1:
        content = raw_text
    else:
        content = raw_text if (raw_text and not raw_text.lstrip().startswith("<")) else _infer_message_brief_by_local_type(base_type)

    content = _text(content, max_len=180) or _infer_message_brief_by_local_type(base_type)
    local_id = _safe_int(row["local_id"], 0)
    anchor_id = f"{db_stem}:{table_name}:{local_id}" if db_stem and table_name and local_id > 0 else None
    return {
        "localId": local_id,
        "serverId": _json_safe_int(row["server_id"], 0),
        "createTime": _safe_int(row["create_time"], 0),
        "content": content,
        "anchorId": anchor_id,
    }


def _lookup_messages_for_requests(
    account_dir: Path,
    requests: list[dict[str, Any]],
    *,
    source: str = "decrypted",
) -> dict[str, dict[str, Any]]:
    """Resolve exact, unique message-shard anchors across all shards without importing routers.general."""
    _ = source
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
                    _summarize_favorite_anchor_row(row, db_stem=db_path.stem, table_name=table_name)
                    for row in rows_by_local.values()
                ]
                for req in reqs:
                    sid = int(req["serverId"])
                    lid = int(req["localId"])
                    bucket = candidates_by_key[req["key"]]
                    for m in summarized:
                        matched = _safe_int(m.get("serverId"), 0) == sid if sid > 0 else _safe_int(m.get("localId"), 0) == lid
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


def _text(value: Any, *, max_len: int = 20_000, preserve_lines: bool = False) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    text = value if isinstance(value, str) else str(value)
    if "\x00" in text:
        text = text.replace("\x00", "")
    if preserve_lines:
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if "\n" in text:
            text = "\n".join(line.strip() for line in text.split("\n"))
            if "\n\n\n" in text:
                text = _MULTI_NEWLINE_RE.sub("\n\n", text)
        text = text.strip()
    else:
        text = " ".join(text.split())
    return text[:max_len] if len(text) > max_len else text


def _row_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    try:
        return dict(row)
    except Exception:
        return {}


def _row_value(row: dict[str, Any], name: str, default: Any = None) -> Any:
    if name in row:
        return row.get(name)
    lower = name.lower()
    for key, value in row.items():
        if str(key).lower() == lower:
            return value
    return default


def _time_text(value: Any) -> str:
    timestamp = _safe_int(value, 0)
    if timestamp <= 0:
        return ""
    if timestamp > 10_000_000_000:
        timestamp //= 1000
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _parse_xml(value: Any) -> ET.Element | None:
    text = _text(value, max_len=_MAX_CONTENT_CHARS, preserve_lines=True)
    if not text or ("<!" in text and _UNSAFE_XML_RE.search(text)):
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        pass
    try:
        return ET.fromstring(_INVALID_XML_CONTROL_RE.sub("", text))
    except Exception:
        return None


def _first_children_map(node: ET.Element) -> dict[str, ET.Element]:
    out: dict[str, ET.Element] = {}
    for child in node:
        tag = child.tag
        if tag not in out:
            out[tag] = child
    return out


def _map_node_text(
    node: ET.Element,
    cmap: dict[str, ET.Element],
    *paths: str,
    preserve_lines: bool = False,
) -> str:
    for path in paths:
        if "/" in path:
            parent_tag, leaf = path.split("/", 1)
            sub = cmap.get(parent_tag)
            if sub is None:
                continue
            val = sub.findtext(leaf)
            text = _text(val, preserve_lines=preserve_lines)
            if text:
                return text
            # Handle rare multiple siblings with the same parent_tag identically to ET.findtext.
            try:
                val = node.findtext(path)
            except Exception:
                val = None
            text = _text(val, preserve_lines=preserve_lines)
            if text:
                return text
        else:
            child = cmap.get(path)
            if child is None:
                continue
            text = _text(child.text, preserve_lines=preserve_lines)
            if text:
                return text
    return ""


def _node_text(node: ET.Element | None, *paths: str, preserve_lines: bool = False) -> str:
    if node is None:
        return ""
    for path in paths:
        try:
            value = node.findtext(path)
        except Exception:
            value = None
        text = _text(value, preserve_lines=preserve_lines)
        if text:
            return text
    return ""


def _safe_http_url(value: Any) -> str:
    if not value:
        return ""
    text = _text(value, max_len=2_000)
    return text if text.lower().startswith(("http://", "https://")) else ""


def _parse_location(item: ET.Element, cmap: dict[str, ET.Element] | None = None) -> dict[str, Any] | None:
    node = cmap.get("locitem") if cmap is not None else item.find("locitem")
    if node is None:
        return None
    loc_map = _first_children_map(node)
    latitude = _map_node_text(node, loc_map, "lat", "latitude")
    longitude = _map_node_text(node, loc_map, "lng", "longitude")
    poiname = _map_node_text(node, loc_map, "poiname")
    label = _map_node_text(node, loc_map, "label") or poiname
    address = _map_node_text(node, loc_map, "address")
    if not any((latitude, longitude, poiname, label, address)):
        return None
    return {
        "latitude": latitude,
        "longitude": longitude,
        "poiname": poiname,
        "label": label,
        "address": address,
    }


def _parse_data_item(item: ET.Element, *, favorite_type: int) -> dict[str, Any]:
    cmap = _first_children_map(item)
    data_type = _safe_int(item.get("datatype") or _map_node_text(item, cmap, "datatype"), 0)
    is_record_item = favorite_type in {14, 18}
    type_labels = _RECORD_DATA_TYPE_LABELS if is_record_item else _DIRECT_DATA_TYPE_LABELS
    render_types = _RECORD_DATA_RENDER_TYPES if is_record_item else _DIRECT_DATA_RENDER_TYPES
    title = _map_node_text(item, cmap, "datatitle", "title")
    description = _map_node_text(item, cmap, "datadesc", "description", preserve_lines=data_type == 1)
    data_format = _map_node_text(item, cmap, "datafmt", "fileext")
    media_extension = data_format.lower().lstrip(".")
    if media_extension in {"mp4", "mov", "m4v", "avi", "mkv", "webm"}:
        type_label = "视频"
        render_type = "video"
    elif media_extension in {"silk", "slk", "amr", "mp3", "m4a", "aac", "wav", "ogg", "opus"}:
        type_label = "语音"
        render_type = "voice"
    else:
        type_label = type_labels.get(data_type, f"类型 {data_type}" if data_type else "附件")
        render_type = render_types.get(data_type, "text")
    full_md5 = _map_node_text(item, cmap, "fullmd5", "md5").lower()
    if full_md5 and not _MD5_RE.fullmatch(full_md5):
        full_md5 = ""
    full_size = _safe_int(_map_node_text(item, cmap, "fullsize", "filesize"), 0)
    thumb_md5 = _map_node_text(item, cmap, "thumbfullmd5", "cdnthumbmd5", "thumbmd5").lower()
    if thumb_md5 and not _MD5_RE.fullmatch(thumb_md5):
        thumb_md5 = ""
    url = _safe_http_url(
        _map_node_text(
            item,
            cmap,
            "weburlitem/link",
            "weburlitem/url",
            "url",
            "stream_weburl",
        )
    )
    source_name = _map_node_text(item, cmap, "sourcename", "sourcedisplayname")
    source_username = _map_node_text(item, cmap, "sourceusername", "sourceusrname", "fromusr")
    source_avatar = _safe_http_url(
        _map_node_text(item, cmap, "sourceavatar", "sourceheadurl", "sourceheadimgurl", "avatar")
    )
    source_time = _map_node_text(item, cmap, "sourcetime")
    is_internal = bool(
        favorite_type == 18
        and data_type == 8
        and _INTERNAL_NOTE_FILE_RE.fullmatch(title)
    )
    return {
        "dataId": _text(item.get("dataid"), max_len=180),
        "htmlId": _text(item.get("htmlid"), max_len=180),
        "dataType": data_type,
        "typeLabel": type_label,
        "renderType": render_type,
        "title": title,
        "description": description,
        "dataFormat": data_format,
        "fullSize": full_size,
        "fullMd5": full_md5,
        "thumbMd5": thumb_md5,
        "url": url,
        "duration": _safe_int(
            _map_node_text(item, cmap, "duration", "voicelength", "voiceitem/voicelength", "videoduration"),
            0,
        ),
        "sourceName": source_name,
        "sourceUsername": source_username,
        "sourceAvatar": source_avatar,
        "sourceTime": source_time,
        "location": _parse_location(item, cmap),
        "hasRemoteResource": bool(_map_node_text(item, cmap, "cdn_dataurl", "cdn_thumburl")),
        "isInternal": is_internal,
    }


def _merge_non_empty(target: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    for key, value in values.items():
        if value not in (None, "", [], {}):
            target[key] = value
    return target


def _top_level_display_items(
    root: ET.Element | None,
    *,
    favorite_type: int,
    data_items: list[dict[str, Any]],
    root_cmap: dict[str, ET.Element] | None = None,
) -> list[dict[str, Any]]:
    if root is None:
        return data_items
    cmap = root_cmap if root_cmap is not None else _first_children_map(root)

    if favorite_type == 5:
        item = next((row for row in data_items if _safe_int(row.get("dataType"), 0) == 5), None)
        if item is None:
            item = _parse_data_item(ET.Element("dataitem", {"datatype": "5"}), favorite_type=favorite_type)
            data_items.append(item)
        _merge_non_empty(
            item,
            {
                "title": _map_node_text(root, cmap, "weburlitem/pagetitle", "title"),
                "description": _map_node_text(root, cmap, "weburlitem/pagedesc", "desc", preserve_lines=True),
                "url": _safe_http_url(
                    _map_node_text(root, cmap, "weburlitem/clean_url", "weburlitem/link", "source/link", "link")
                ),
                "preview": _safe_http_url(
                    _map_node_text(root, cmap, "weburlitem/thumburl", "weburlitem/coverurl")
                ),
                "linkType": "link",
            },
        )

    if favorite_type == 6:
        location = _parse_location(root, cmap)
        if location:
            data_items.append(
                {
                    "dataId": "",
                    "htmlId": "",
                    "dataType": 6,
                    "typeLabel": "位置",
                    "renderType": "location",
                    "title": location.get("poiname") or location.get("label") or "位置",
                    "description": location.get("label") or location.get("address") or "",
                    "dataFormat": "",
                    "fullSize": 0,
                    "fullMd5": "",
                    "thumbMd5": "",
                    "url": "",
                    "duration": 0,
                    "sourceName": "",
                    "sourceTime": "",
                    "location": location,
                    "hasRemoteResource": False,
                    "isInternal": False,
                }
            )

    if favorite_type == 7:
        data_items.append(
            {
                "dataId": "",
                "htmlId": "",
                "dataType": 7,
                "typeLabel": "音乐",
                "renderType": "link",
                "title": _map_node_text(root, cmap, "musicitem/title", "title") or "音乐",
                "description": _map_node_text(root, cmap, "musicitem/desc", "musicitem/singer", "desc"),
                "dataFormat": "",
                "fullSize": 0,
                "fullMd5": "",
                "thumbMd5": "",
                "url": _safe_http_url(_map_node_text(root, cmap, "musicitem/link", "musicitem/url", "source/link")),
                "preview": _safe_http_url(_map_node_text(root, cmap, "musicitem/thumburl", "musicitem/coverurl")),
                "duration": 0,
                "sourceName": _map_node_text(root, cmap, "musicitem/singer"),
                "sourceTime": "",
                "location": None,
                "linkType": "music",
                "hasRemoteResource": False,
                "isInternal": False,
            }
        )

    if favorite_type == 20:
        finder = cmap.get("finderFeed")
        media = finder.find("mediaList/media") if finder is not None else None
        if finder is not None:
            media_url = _safe_http_url(_node_text(media, "url"))
            preview = _safe_http_url(_node_text(media, "coverUrl", "thumbUrl"))
            finder_username = _node_text(finder, "username")
            object_id = _node_text(finder, "objectId")
            profile_url = (
                "https://channels.weixin.qq.com/web/pages/profile?username=" + finder_username
                if finder_username
                else ""
            )
            data_items.append(
                {
                    "dataId": object_id,
                    "htmlId": "",
                    "dataType": 20,
                    "typeLabel": "视频号",
                    "renderType": "link",
                    "title": _node_text(finder, "desc") or _map_node_text(root, cmap, "title") or "视频号",
                    "description": _node_text(finder, "desc", preserve_lines=True),
                    "dataFormat": "",
                    "fullSize": 0,
                    "fullMd5": "",
                    "thumbMd5": "",
                    "url": media_url or profile_url,
                    "preview": preview,
                    "duration": _safe_int(_node_text(media, "videoPlayDuration"), 0),
                    "sourceName": _node_text(finder, "nickname") or "视频号",
                    "sourceAvatar": _safe_http_url(_node_text(finder, "avatar")),
                    "sourceTime": "",
                    "location": None,
                    "linkType": "finder",
                    "finderUsername": finder_username,
                    "objectId": object_id,
                    "mediaUrl": media_url,
                    "hasRemoteResource": bool(media_url or preview),
                    "isInternal": False,
                }
            )

    return data_items


def _favorite_text_parts(
    root: ET.Element | None,
    data_items: list[dict[str, Any]],
    root_cmap: dict[str, ET.Element] | None = None,
) -> list[str]:
    parts: list[str] = []
    for item in data_items:
        if _safe_int(item.get("dataType"), 0) == 1:
            value = _text(item.get("description"), preserve_lines=True)
            if value and value not in parts:
                parts.append(value)
    if root is not None:
        cmap = root_cmap if root_cmap is not None else _first_children_map(root)
        for value in (
            _map_node_text(root, cmap, "desc", "description", "content", preserve_lines=True),
            _map_node_text(root, cmap, "weburlitem/desc", preserve_lines=True),
        ):
            if value and value not in parts:
                parts.append(value)
    return parts


def _favorite_title(
    root: ET.Element | None,
    favorite_type: int,
    data_items: list[dict[str, Any]],
    root_cmap: dict[str, ET.Element] | None = None,
) -> str:
    if root is not None:
        cmap = root_cmap if root_cmap is not None else _first_children_map(root)
        title = _map_node_text(root, cmap, "title", "favtitle", "weburlitem/title", "musicitem/title")
        if title:
            return title
    if favorite_type != 18:
        for item in data_items:
            item_title = _text(item.get("title"), max_len=300)
            if item_title and not item.get("isInternal"):
                return item_title
    return _FAVORITE_TYPE_LABELS.get(favorite_type, "收藏内容")


def _parse_favorite_row(row: Any, tags: list[dict[str, Any]], *, account_name: str = "") -> dict[str, Any]:
    data = _row_dict(row)
    favorite_type = _safe_int(_row_value(data, "type"), 0)
    root = _parse_xml(_row_value(data, "content"))
    if root is None:
        raise HTTPException(status_code=500, detail=f"收藏内容无法解析，记录标识：{_row_value(data, 'local_id')}")
    root_cmap = _first_children_map(root)
    data_items = [
        _parse_data_item(node, favorite_type=favorite_type)
        for node in root.iter("dataitem")
        if node is not root
    ]
    data_items = _top_level_display_items(root, favorite_type=favorite_type, data_items=data_items, root_cmap=root_cmap)
    text_parts = _favorite_text_parts(root, data_items, root_cmap=root_cmap)
    attachments = [item for item in data_items if item.get("dataType") != 1 and not item.get("isInternal")]
    summary = _text("\n".join(text_parts), max_len=600, preserve_lines=True)
    if not summary:
        summary = next(
            (
                _text(item.get("description") or item.get("title"), max_len=600, preserve_lines=True)
                for item in attachments
                if _text(item.get("description") or item.get("title"), max_len=600)
            ),
            "",
        )

    from_user = _text(
        _row_value(data, "fromusr")
        or _map_node_text(root, root_cmap, "source/fromusr", "fromusr"),
        max_len=260,
    )
    source_chat = _text(
        _row_value(data, "realchatname")
        or _map_node_text(root, root_cmap, "source/realchatname", "realchatname"),
        max_len=260,
    )
    to_user = _text(_map_node_text(root, root_cmap, "source/tousr", "tousr"), max_len=260)
    if from_user.endswith("@chatroom"):
        conversation_username = from_user
        sender_username = source_chat or from_user
    elif to_user.endswith("@chatroom"):
        conversation_username = to_user
        sender_username = source_chat or from_user
    elif source_chat.endswith("@chatroom"):
        conversation_username = source_chat
        sender_username = from_user or to_user or source_chat
    elif account_name and from_user == account_name:
        conversation_username = to_user or source_chat or from_user
        sender_username = from_user
    else:
        conversation_username = from_user or to_user or source_chat
        sender_username = source_chat or from_user or to_user
    source_name = _map_node_text(root, root_cmap, "source/sourcename", "sourcename")
    update_time = _safe_int(_row_value(data, "update_time"), 0)
    local_id = _safe_int(_row_value(data, "local_id"), 0)
    server_id_raw = _safe_int(_row_value(data, "server_id"), 0)
    server_id_str = str(server_id_raw)
    favorite_id = f"{local_id}:{server_id_str}"
    favorite_anchor = f"favorite:{favorite_id}"
    favorite_source_username = conversation_username or favorite_anchor

    raw_source_id = _text(_row_value(data, "source_id"), max_len=260)
    xml_msg_id = _map_node_text(root, root_cmap, "source/msgid", "msgid")
    xml_source_id = _map_node_text(root, root_cmap, "source/sourceid", "sourceid")
    candidate_msg_ids: list[str] = []
    for raw_candidate in (raw_source_id, xml_msg_id, xml_source_id):
        cleaned = _text(raw_candidate, max_len=64)
        if cleaned and _POSITIVE_INT_RE.fullmatch(cleaned):
            if cleaned not in candidate_msg_ids:
                candidate_msg_ids.append(cleaned)
    source_msg_id_conflict = len(candidate_msg_ids) > 1
    source_msg_server_id = candidate_msg_ids[0] if len(candidate_msg_ids) == 1 else ""

    return {
        "localId": local_id,
        "serverId": _json_safe_int(server_id_raw, 0),
        "serverIdStr": server_id_str,
        "favoriteId": favorite_id,
        "favoriteAnchor": favorite_anchor,
        "favoriteSourceUsername": favorite_source_username,
        "type": favorite_type,
        "typeLabel": _FAVORITE_TYPE_LABELS.get(
            favorite_type,
            f"其他类型 {favorite_type}" if favorite_type else "其他收藏",
        ),
        "title": _favorite_title(root, favorite_type, data_items, root_cmap=root_cmap),
        "summary": summary,
        "textBlocks": text_parts,
        "attachments": attachments,
        "displayItems": [item for item in data_items if not item.get("isInternal")],
        "itemCount": len(data_items),
        "updateTime": update_time,
        "updateTimeText": _time_text(update_time),
        "sourceUsername": from_user,
        "sourceChatUsername": source_chat,
        "sourceToUsername": to_user,
        "senderUsername": sender_username,
        "conversationUsername": conversation_username,
        "sourceName": source_name,
        "sourceId": raw_source_id,
        "sourceMessageServerId": source_msg_server_id,
        "sourceMessageIdConflict": source_msg_id_conflict,
        "tags": tags,
        "tagIds": [_safe_int(tag.get("localId"), 0) for tag in tags],
        "syncStatus": _safe_int(_row_value(data, "sync_status"), 0),
        "uploadStatus": _safe_int(_row_value(data, "upload_status"), 0),
        "parsed": root is not None,
    }


def _optional_rows(conn: Any, table: str, sql: str) -> list[dict[str, Any]]:
    """Rows of a table that older favorite databases may lack; other read errors propagate."""
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    if not exists:
        return []
    return [_row_dict(row) for row in conn.execute(sql).fetchall()]


def _open_readonly_db(db_path: Path, *, account_name: str, db_label: str) -> sqlite3.Connection:
    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"{db_label} not found for account: {account_name}")
    if not is_usable_sqlite_db(db_path):
        raise HTTPException(status_code=400, detail=f"{db_label} is not a usable SQLite database.")
    try:
        conn = open_sqlite_readonly(db_path)
    except sqlite3.Error as exc:
        raise HTTPException(status_code=500, detail=f"打开 {db_label} 失败：{exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.text_factory = lambda b: b.decode("utf-8", "replace")
    return conn


def _normalize_unix_seconds(value: Any) -> int:
    ts = _safe_int(value, 0)
    if ts <= 0:
        return 0
    if ts > 10_000_000_000:
        ts //= 1000
    return max(0, ts)


def _attach_favorite_anchors(account_dir: Path, items: list[dict[str, Any]], *, account_name: str = "") -> None:
    """Resolve exact original chat message anchors for favorites without text guessing."""
    if not items:
        return
    message_dbs = _iter_message_db_paths(account_dir)
    has_message_dbs = bool(message_dbs)
    requests: list[dict[str, Any]] = []
    pending: list[tuple[dict[str, Any], str, str]] = []

    for item in items:
        item["anchorId"] = None
        item["anchorUsername"] = ""
        item["anchorStatus"] = "missing"
        item["anchorSource"] = "none"
        item["anchorReason"] = ""
        item["originalMessagePreview"] = ""

        favorite_type = _safe_int(item.get("type"), 0)
        conversation = _text(item.get("conversationUsername"), max_len=260)
        msg_sid = _text(item.get("sourceMessageServerId"), max_len=64)
        conflict = bool(item.get("sourceMessageIdConflict"))

        if conflict:
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = "该收藏记录中的原始消息标识前后不一致，无法安全定位原消息。"
            continue
        if not msg_sid or not _POSITIVE_INT_RE.fullmatch(msg_sid):
            if favorite_type == 18:
                item["anchorReason"] = "该收藏为本地笔记，没有对应的单条聊天原消息。"
            else:
                item["anchorReason"] = "该收藏未记录原始聊天消息 ID，无法精确定位原消息。"
            continue
        if not conversation or (account_name and conversation == account_name):
            item["anchorReason"] = "该收藏缺少可核实的原始聊天会话标识，无法定位原消息。"
            continue
        if not has_message_dbs:
            item["anchorReason"] = "当前账号尚未导入聊天消息库，无法核实并定位原消息。"
            continue

        sid_int = _safe_int(msg_sid, 0)
        if sid_int <= 0:
            item["anchorReason"] = "该收藏的原始聊天消息 ID 无效，无法定位原消息。"
            continue
        key = _message_lookup_key(conversation, server_id=sid_int)
        requests.append({"username": conversation, "serverId": sid_int, "localId": 0, "createTime": 0})
        pending.append((item, conversation, key))

    if not requests:
        return

    try:
        results = _lookup_messages_for_requests(account_dir, requests, source="decrypted")
    except sqlite3.Error as exc:
        raise HTTPException(status_code=500, detail=f"读取消息库核对收藏原消息锚点失败：{exc}") from exc

    for item, conversation, key in pending:
        res = results.get(key)
        if res and res.get("status") == "available" and res.get("detail") and res["detail"].get("anchorId"):
            detail = res["detail"]
            item["anchorId"] = str(detail["anchorId"])
            item["anchorUsername"] = conversation
            item["anchorStatus"] = "available"
            item["anchorSource"] = "message_db"
            item["anchorReason"] = ""
            item["originalMessagePreview"] = _text(detail.get("content"), max_len=180)
        elif res and res.get("status") == "ambiguous":
            item["anchorStatus"] = "ambiguous"
            item["anchorReason"] = str(res.get("reason") or "消息库中存在多条相同服务端 ID 的记录，无法唯一定位原消息。")
        else:
            item["anchorStatus"] = "missing"
            item["anchorReason"] = "当前快照的消息库中未找到该收藏对应的原消息（原消息可能已被删除或不在当前快照范围内）。"


def _build_favorite_archive_text(item: dict[str, Any]) -> tuple[str, str]:
    """Build deterministic plain-text archive body and primary safe URL for a favorite item."""
    lines: list[str] = []

    def add_line(value: str) -> None:
        cleaned = _text(value, max_len=20_000, preserve_lines=True)
        if cleaned and cleaned not in lines:
            lines.append(cleaned)

    title = _text(item.get("title"), max_len=300)
    type_label = _text(item.get("typeLabel"), max_len=80)
    text_blocks = [t for t in (item.get("textBlocks") or []) if _text(t, preserve_lines=True)]
    if title and title != type_label and not any(title in block for block in text_blocks):
        add_line(title)
    for block in text_blocks:
        add_line(block)

    primary_url = ""
    favorite_type = _safe_int(item.get("type"), 0)
    for att in item.get("displayItems") or []:
        if not isinstance(att, dict):
            continue
        url = _safe_http_url(att.get("url") or att.get("mediaUrl"))
        if url and not primary_url:
            primary_url = url
        att_type = _safe_int(att.get("dataType"), 0)
        if att_type == 1 and favorite_type != 14:
            continue
        att_label = _text(att.get("typeLabel") or "附件", max_len=80)
        att_title = _text(att.get("title"), max_len=300)
        att_desc = _text(att.get("description"), max_len=2000, preserve_lines=True)
        if favorite_type == 14:
            prefix_parts = [p for p in (_text(att.get("sourceName"), max_len=120), _text(att.get("sourceTime"), max_len=80)) if p]
            body = att_desc or att_title or f"[{att_label}]"
            entry = f"{' · '.join(prefix_parts)}：{body}" if prefix_parts else body
            if url:
                entry = f"{entry}\n链接：{url}"
            add_line(entry)
            continue
        location = att.get("location") if isinstance(att.get("location"), dict) else None
        if location:
            loc_parts = [p for p in (location.get("poiname"), location.get("label"), location.get("address")) if _text(p)]
            add_line(f"[位置] {' · '.join(dict.fromkeys(_text(p) for p in loc_parts))}")
            continue
        render_type = _text(att.get("renderType"), max_len=40)
        if render_type == "file" or att_type == 8:
            meta_parts = []
            fmt = _text(att.get("dataFormat"), max_len=32)
            size = _safe_int(att.get("fullSize"), 0)
            if fmt:
                meta_parts.append(fmt.upper())
            if size > 0:
                meta_parts.append(f"{size} 字节")
            suffix = f"（{' · '.join(meta_parts)}）" if meta_parts else ""
            add_line(f"[文件] {att_title or '未命名文件'}{suffix}")
            if att_desc and att_desc != att_title:
                add_line(att_desc)
            continue
        if render_type == "link" or url:
            if att_title:
                add_line(f"[{att_label}] {att_title}")
            if att_desc and att_desc != att_title:
                add_line(att_desc)
            if url:
                add_line(f"链接：{url}")
            continue
        detail = att_desc or att_title
        add_line(f"[{att_label}] {detail}" if detail and detail != att_label else f"[{att_label}]")

    if not lines:
        add_line(_text(item.get("summary") or title or type_label or "微信收藏", preserve_lines=True))
    return "\n\n".join(lines), primary_url


def resolve_favorite_source(
    account_dir: Path,
    account_name: str,
    username: str,
    anchor: str,
    expected: dict[str, Any] | None = None,
    *,
    mismatch_status: int = 409,
) -> dict[str, Any]:
    """Authoritatively verify a WeChat favorite record from read-only favorite.db."""
    match = _FAVORITE_ANCHOR_RE.fullmatch(str(anchor or "").strip())
    if not match:
        raise HTTPException(status_code=422, detail="收藏来源定位标识无效。")
    local_id = int(match.group(1))
    server_id_str = match.group(2)

    database_dir = resolve_account_database_dir(account_dir)
    fav_db_path = database_dir / "favorite.db"
    if not fav_db_path.exists():
        raise HTTPException(status_code=404, detail="当前账号未找到 favorite.db，无法核实原收藏。")
    if not is_usable_sqlite_db(fav_db_path):
        raise HTTPException(status_code=500, detail="当前账号的 favorite.db 损坏或不可读，无法核实原收藏。")

    try:
        with closing(_open_readonly_db(fav_db_path, account_name=account_name, db_label="favorite.db")) as conn:
            _, tags_by_favorite = _load_tags(conn)
            row = conn.execute(
                "SELECT local_id, server_id, type, update_time, "
                "CAST(content AS BLOB) AS content, CAST(source_id AS BLOB) AS source_id, "
                "sync_status, upload_status, CAST(fromusr AS BLOB) AS fromusr, "
                "CAST(realchatname AS BLOB) AS realchatname "
                "FROM fav_db_item WHERE local_id = ?",
                (local_id,),
            ).fetchone()
    except HTTPException:
        raise
    except sqlite3.Error as exc:
        raise HTTPException(status_code=500, detail=f"读取 favorite.db 核对收藏失败：{exc}") from exc

    if row is None:
        raise HTTPException(status_code=404, detail="原收藏不存在或已不在当前快照中。")

    row_dict = _row_dict(row)
    actual_server_id_str = str(_safe_int(_row_value(row_dict, "server_id"), 0))
    if actual_server_id_str != server_id_str:
        raise HTTPException(status_code=404, detail="原收藏标识不匹配或已变化。")

    parsed = _parse_favorite_row(row_dict, tags_by_favorite.get(local_id, []), account_name=account_name)
    canonical_username = str(parsed["favoriteSourceUsername"])
    if str(username or "").strip() != canonical_username:
        raise HTTPException(status_code=422, detail="收藏来源会话与记录不一致。")

    _attach_favorite_anchors(account_dir, [parsed], account_name=account_name)

    sender_username = _text(parsed.get("senderUsername") or parsed.get("sourceUsername"), max_len=260)
    sender_label = _text(parsed.get("sourceName"), max_len=200)
    contact_db_path = database_dir / "contact.db"
    if sender_username and contact_db_path.is_file():
        try:
            contact_rows = _load_contact_rows(contact_db_path, [sender_username])
            picked = _pick_display_name(contact_rows.get(sender_username), "")
            if picked:
                sender_label = picked
        except sqlite3.Error as exc:
            raise HTTPException(status_code=500, detail=f"读取 contact.db 核对收藏来源联系人失败：{exc}") from exc
    if not sender_label:
        sender_label = sender_username or "微信收藏"

    content_text, primary_url = _build_favorite_archive_text(parsed)
    canonical_anchor = f"favorite:{local_id}:{actual_server_id_str}"
    result: dict[str, Any] = {
        "source_kind": "favorite",
        "favorite_id": f"{local_id}:{actual_server_id_str}",
        "local_id": local_id,
        "server_id": actual_server_id_str,
        "favorite_type": int(parsed["type"]),
        "type_label": str(parsed["typeLabel"]),
        "username": canonical_username,
        "anchor": canonical_anchor,
        "title": str(parsed["title"]),
        "text": content_text,
        "sender": sender_label,
        "create_time": _normalize_unix_seconds(parsed.get("updateTime")),
        "render_type": "favorite",
        "url": primary_url,
    }
    if parsed.get("anchorStatus") == "available" and parsed.get("anchorId") and parsed.get("anchorUsername"):
        result["original_chat"] = {
            "username": str(parsed["anchorUsername"]),
            "anchor": str(parsed["anchorId"]),
            "server_id": str(parsed.get("sourceMessageServerId") or ""),
        }

    if expected:
        for key, value in expected.items():
            if value is None or key in ("anchor", "username"):
                continue
            if result.get(key) != value:
                raise HTTPException(status_code=mismatch_status, detail="原收藏内容或来源已变化，请重新查看后确认。")

    return result


@router.get("/api/favorites/media/voice", summary="读取收藏语音")
def get_favorite_voice(server_id: int = Query(..., gt=0), account: Optional[str] = None):
    ctx = resolve_chat_account_context(account)
    with account_work(ctx.account_dir):
        database_dir = resolve_account_database_dir(ctx.account_dir)
        db_paths = sorted(path for path in database_dir.glob("media_*.db") if path.is_file())
        source_active = "decrypted"
        if not db_paths:
            raise HTTPException(status_code=404, detail="No decrypted media database exists for this account.")

        voice_data = b""
        for db_path in db_paths:
            if not is_usable_sqlite_db(db_path):
                raise HTTPException(status_code=500, detail=f"语音数据库 {db_path.name} 损坏或不可读。")
            try:
                with closing(open_sqlite_readonly(db_path)) as conn:
                    has_table = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='VoiceInfo'"
                    ).fetchone()
                    row = (
                        conn.execute(
                            "SELECT voice_data FROM VoiceInfo WHERE svr_id = ? ORDER BY create_time DESC LIMIT 1",
                            (_sqlite_int_param(int(server_id)),),
                        ).fetchone()
                        if has_table
                        else None
                    )
            except sqlite3.Error as exc:
                raise HTTPException(status_code=500, detail=f"读取语音数据库 {db_path.name} 失败：{exc}") from exc
            if row:
                voice_data = _coerce_blob_bytes(row[0])
            if voice_data:
                break

        if not voice_data:
            raise HTTPException(status_code=404, detail="实时语音数据不存在或尚未缓存。")

        from .chat_media import _convert_silk_to_browser_audio

        payload, extension, media_type = _convert_silk_to_browser_audio(voice_data, preferred_format="mp3")
        if not payload:
            payload, extension, media_type = voice_data, "silk", "application/octet-stream"
        return Response(
            content=payload,
            media_type=media_type,
            headers={
                "Content-Disposition": f"inline; filename=favorite_voice_{int(server_id)}.{extension}",
                "X-WeChat-Data-Source": source_active,
            },
        )


def _load_tags(conn: Any) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    # TEXT 中也可能包含非 UTF-8 字节；保留到 _text 中容错解码，避免标签整批丢失。
    tag_rows = _optional_rows(
        conn,
        "fav_tag_db_item",
        "SELECT local_id, server_id, CAST(name AS BLOB) AS name, seq "
        "FROM fav_tag_db_item ORDER BY seq ASC, local_id ASC",
    )
    tags: list[dict[str, Any]] = []
    tags_by_local_id: dict[int, dict[str, Any]] = {}
    for row in tag_rows:
        tag = {
            "localId": _safe_int(_row_value(row, "local_id"), 0),
            "serverId": _safe_int(_row_value(row, "server_id"), 0),
            "name": _text(_row_value(row, "name"), max_len=160),
            "seq": _safe_int(_row_value(row, "seq"), 0),
        }
        tags.append(tag)
        if tag["localId"]:
            tags_by_local_id[tag["localId"]] = tag

    bindings = _optional_rows(
        conn,
        "fav_bind_tag_db_item",
        "SELECT tag_local_id, tag_server_id, fav_local_id, fav_server_id, op_code "
        "FROM fav_bind_tag_db_item",
    )
    by_favorite: dict[int, list[dict[str, Any]]] = {}
    for row in bindings:
        favorite_id = _safe_int(_row_value(row, "fav_local_id"), 0)
        tag_id = _safe_int(_row_value(row, "tag_local_id"), 0)
        tag = tags_by_local_id.get(tag_id)
        if favorite_id and tag and tag not in by_favorite.setdefault(favorite_id, []):
            by_favorite[favorite_id].append(tag)
    return tags, by_favorite


def _fav_file_version(path: Path) -> tuple[int, int, int, int, bytes]:
    p = Path(path)
    wal_p = Path(f"{p}-wal")
    values: list[int] = []
    for candidate in (p, wal_p):
        try:
            st = candidate.stat()
            values.extend((int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            values.extend((0, 0))
    hdr_parts: list[bytes] = []
    try:
        with p.open("rb") as fh:
            hdr = fh.read(28)
        if len(hdr) >= 28:
            hdr_parts.append(hdr[24:28])
    except OSError:
        pass
    if values[3] > 0:
        try:
            with wal_p.open("rb") as fh:
                wh = fh.read(24)
            if len(wh) >= 24:
                hdr_parts.append(wh[8:24])
        except OSError:
            pass
        try:
            with Path(f"{p}-shm").open("rb") as fh:
                sh = fh.read(32)
            if len(sh) >= 32:
                hdr_parts.append(sh[16:32])
        except OSError:
            pass
    return values[0], values[1], values[2], values[3], b"".join(hdr_parts)


def _build_base_search_blob(item: dict[str, Any]) -> str:
    return json.dumps(
        {
            "type": item.get("typeLabel"),
            "title": item.get("title"),
            "summary": item.get("summary"),
            "text": item.get("textBlocks"),
            "attachments": item.get("attachments"),
            "source": item.get("sourceName"),
            "tags": item.get("tags"),
        },
        ensure_ascii=False,
        default=str,
    ).lower()


class _LazySearchBlobs:
    """Compute and memoize per-favorite lowercase search blobs only when q is non-empty."""

    __slots__ = ("_items", "_cache")

    def __init__(self, items: tuple[dict[str, Any], ...]) -> None:
        self._items = items
        self._cache: list[str | None] = [None] * len(items)

    def __len__(self) -> int:
        return len(self._items)

    def __getitem__(self, idx: int) -> str:
        val = self._cache[idx]
        if val is None:
            val = _build_base_search_blob(self._items[idx])
            self._cache[idx] = val
        return val


def _matches_contact_query(contact: dict[str, Any] | None, needle: str) -> bool:
    if not contact or not isinstance(contact, dict):
        return False
    for key in ("displayName", "name", "username"):
        val = contact.get(key)
        if val and needle in str(val).lower():
            return True
    return False


def _matches_query(item: dict[str, Any], query: str, *, base_blob: str | None = None) -> bool:
    needle = _text(query, max_len=300).lower()
    if not needle:
        return True
    if base_blob is not None:
        if needle in base_blob:
            return True
        return (
            _matches_contact_query(item.get("sourceContact"), needle)
            or _matches_contact_query(item.get("sourceChatContact"), needle)
        )
    haystack = json.dumps(
        {
            "type": item.get("typeLabel"),
            "title": item.get("title"),
            "summary": item.get("summary"),
            "text": item.get("textBlocks"),
            "attachments": item.get("attachments"),
            "source": item.get("sourceName"),
            "sourceContact": item.get("sourceContact"),
            "sourceChatContact": item.get("sourceChatContact"),
            "tags": item.get("tags"),
        },
        ensure_ascii=False,
        default=str,
    ).lower()
    return needle in haystack


@lru_cache(maxsize=16)
def _read_favorite_snapshot_cached(
    db_path_str: str,
    _mtime_ns: int,
    _size: int,
    _wal_mtime_ns: int,
    _wal_size: int,
    _hdr_token: bytes,
    account_name: str,
) -> tuple[tuple[dict[str, Any], ...], _LazySearchBlobs, tuple[dict[str, Any], ...], tuple[tuple[str, int], ...]]:
    db_path = Path(db_path_str)
    try:
        with closing(_open_readonly_db(db_path, account_name=account_name, db_label="favorite.db")) as conn:
            tags, tags_by_favorite = _load_tags(conn)
            # 微信的 TEXT 值不一定是合法 UTF-8。按字节传输，交给现有 _text/_parse_xml
            # 容错处理，避免原生查询解码单个值失败时中断整个收藏列表。
            rows = conn.execute(
                "SELECT local_id, server_id, type, update_time, "
                "CAST(content AS BLOB) AS content, CAST(source_id AS BLOB) AS source_id, "
                "sync_status, upload_status, CAST(fromusr AS BLOB) AS fromusr, "
                "CAST(realchatname AS BLOB) AS realchatname "
                "FROM fav_db_item ORDER BY update_time DESC, local_id DESC"
            ).fetchall()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"读取 favorite.db 收藏记录失败：{exc}",
        ) from exc

    items: list[dict[str, Any]] = []
    type_counts: dict[str, int] = {}
    for row in rows:
        row_dict = _row_dict(row)
        local_id = _safe_int(_row_value(row_dict, "local_id"), 0)
        parsed = _parse_favorite_row(
            row_dict,
            tags_by_favorite.get(local_id, []),
            account_name=account_name,
        )
        items.append(parsed)
        key = str(_safe_int(parsed.get("type"), 0))
        type_counts[key] = type_counts.get(key, 0) + 1

    frozen_items = tuple(items)
    return frozen_items, _LazySearchBlobs(frozen_items), tuple(tags), tuple(type_counts.items())


register_lru_cache("favorites.snapshot", _read_favorite_snapshot_cached)


def _load_favorite_snapshot(ctx, source):
    normalize_data_source(source)
    db_path = resolve_account_database_dir(ctx.account_dir) / "favorite.db"
    if not db_path.exists():
        raise HTTPException(status_code=404, detail=f"favorite.db not found for account: {ctx.name}")
    ver = _fav_file_version(db_path)
    return _read_favorite_snapshot_cached(str(db_path), *ver, ctx.name)


def read_favorite_items(ctx, source):
    cached_items, _blobs, cached_tags, _type_counts = _load_favorite_snapshot(ctx, source)
    return [dict(item) for item in cached_items], [dict(tag) for tag in cached_tags], {"dataSource": "decrypted"}


def _attach_contacts_to_favorites(
    items: list[dict[str, Any]],
    *,
    account_dir: Path,
    account_name: str,
    base_url: str,
) -> None:
    if not items:
        return
    usernames = [
        username
        for item in items
        for username in (
            item.get("sourceUsername"),
            item.get("sourceChatUsername"),
            item.get("sourceToUsername"),
            item.get("senderUsername"),
            item.get("conversationUsername"),
        )
        if _text(username, max_len=260)
    ]
    contact_map = _resolve_general_contacts(
        account_dir=account_dir,
        account_name=account_name,
        usernames=usernames,
        base_url=base_url,
    )
    for item in items:
        source_username = _text(item.get("sourceUsername"), max_len=260)
        source_chat = _text(item.get("sourceChatUsername"), max_len=260)
        if source_username and source_username in contact_map:
            item["sourceContact"] = contact_map[source_username]
        if source_chat and source_chat in contact_map:
            item["sourceChatContact"] = contact_map[source_chat]
        sender_username = _text(item.get("senderUsername"), max_len=260)
        conversation_username = _text(item.get("conversationUsername"), max_len=260)
        if sender_username and sender_username in contact_map:
            item["senderContact"] = contact_map[sender_username]
        if conversation_username and conversation_username in contact_map:
            item["conversationContact"] = contact_map[conversation_username]


@router.get("/api/favorites", summary="获取微信收藏列表")
def list_favorites(
    request: Request,
    account: Optional[str] = None,
    q: str = "",
    kind: str = "all",
    tag_id: int = Query(0, ge=0),
    source: str = Query("decrypted", pattern="^(auto|decrypted)$"),
    limit: int = Query(80, ge=1, le=_MAX_LIMIT),
    offset: int = Query(0, ge=0),
    target_local_id: Optional[int] = None,
    target_server_id: Optional[str] = None,
):
    if target_local_id is not None or target_server_id is not None:
        if not target_local_id or target_local_id < 1 or not target_server_id or not target_server_id.removeprefix("-").isdigit():
            raise HTTPException(status_code=422, detail="请同时提供有效的收藏本地和服务端标识。")
    ctx = resolve_chat_account_context(account)
    base_url = str(request.base_url).rstrip("/")
    with account_work(ctx.account_dir):
        cached_items, cached_blobs, cached_tags, cached_type_counts = _load_favorite_snapshot(ctx, source)
        type_counts = dict(cached_type_counts)
        tags = [dict(tag) for tag in cached_tags]

        kind_norm = _text(kind, max_len=40).lower() or "all"
        wanted_type: Optional[int] = None
        if kind_norm != "all":
            try:
                wanted_type = int(kind_norm)
            except Exception:
                wanted_type = -1

        needle = _text(q, max_len=300).lower()

        filtered_indices: list[int] = []
        for idx, item in enumerate(cached_items):
            if target_local_id is not None and (item["localId"] != target_local_id or item["serverIdStr"] != target_server_id):
                continue
            if wanted_type is not None and _safe_int(item.get("type"), 0) != wanted_type:
                continue
            if tag_id > 0 and tag_id not in (item.get("tagIds") or ()):
                continue
            filtered_indices.append(idx)

        if needle:
            # Fast substring check on precomputed text first; only resolve contacts for non-matching candidates.
            contact_check_indices: list[int] = []
            matched_indices: list[int] = []
            for idx in filtered_indices:
                if needle in cached_blobs[idx]:
                    matched_indices.append(idx)
                else:
                    contact_check_indices.append(idx)
            if contact_check_indices:
                need_usernames = [
                    u
                    for idx in contact_check_indices
                    for u in (cached_items[idx].get("sourceUsername"), cached_items[idx].get("sourceChatUsername"))
                    if _text(u, max_len=260)
                ]
                search_contacts = _resolve_general_contacts(
                    account_dir=ctx.account_dir,
                    account_name=ctx.name,
                    usernames=need_usernames,
                    base_url=base_url,
                )
                extra_matched: set[int] = set()
                for idx in contact_check_indices:
                    item = cached_items[idx]
                    su = _text(item.get("sourceUsername"), max_len=260)
                    sc = _text(item.get("sourceChatUsername"), max_len=260)
                    if _matches_contact_query(search_contacts.get(su), needle) or _matches_contact_query(search_contacts.get(sc), needle):
                        extra_matched.add(idx)
                if extra_matched:
                    matched_set = set(matched_indices) | extra_matched
                    filtered_indices = [idx for idx in filtered_indices if idx in matched_set]
                else:
                    filtered_indices = matched_indices
            else:
                filtered_indices = matched_indices

        total = len(filtered_indices)
        page_indices = filtered_indices[offset:offset + limit]
        page_items = [dict(cached_items[idx]) for idx in page_indices]
        _attach_contacts_to_favorites(
            page_items,
            account_dir=ctx.account_dir,
            account_name=ctx.name,
            base_url=base_url,
        )
        _attach_favorite_anchors(ctx.account_dir, page_items, account_name=ctx.name)
        return {
            "status": "success",
            "account": ctx.name,
            "snapshotGeneration": snapshot_generation(ctx.account_dir),
            "total": total,
            "databaseTotal": sum(type_counts.values()),
            "hasMore": offset + limit < total,
            "items": page_items,
            "tags": tags,
            "typeCounts": type_counts,
            "dataSource": "decrypted",
        }
