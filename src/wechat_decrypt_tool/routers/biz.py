import hashlib
import re
import sqlite3
import time
import urllib
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from ..access_control import local_only
from ..chat_helpers import _make_search_tokens, _make_snippet, _match_tokens, _resolve_account_dir
from ..logging_config import get_logger
from ..snapshot_registry import account_work, resolve_account_database_dir, snapshot_generation
from ..sqlite_diagnostics import open_sqlite_readonly

try:
    import zstandard as zstd
except Exception:
    zstd = None

logger = get_logger(__name__)
router = APIRouter()

WECHAT_PAY_USERNAME = "gh_3dfda90e39d6"
_BIZ_ANCHOR_RE = re.compile(r"^biz:([A-Za-z0-9_.-]+):([A-Za-z0-9_]+):(\d+):(\d+)$")
_UNSAFE_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_INVALID_XML_CONTROL_RE = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
_XML_CDATA_BLOCK_RE = re.compile(r"<!\[CDATA\[[\s\S]*?\]\]>", re.IGNORECASE)
_NONSTANDARD_AMP_RE = re.compile(
    r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)(?:[a-zA-Z][a-zA-Z0-9]*;)?"
)
_VALID_ITEM_KINDS = frozenset({"article", "service_card", "pay_record"})
_BIZ_FIELD_ORDER = ("biz_name", "merchant", "title", "summary", "body", "url")


def _sql_literal(value: Any) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


from ..shared_utils import pick_case_insensitive_value as _pick_case_insensitive_value


def _normalize_biz_source(value: Optional[str]) -> str:
    value = str(value or "").strip().lower()
    if value in {"", "auto", "default", "wechat", "decrypted", "local", "snapshot", "output"}:
        return "decrypted"
    raise HTTPException(status_code=400, detail="Invalid source; only decrypted snapshots are supported.")


def _normalize_pagination(limit: Any, offset: Any, *, max_limit: int = 500) -> tuple[int, int]:
    try:
        normalized_limit = int(limit if limit is not None else 50)
    except Exception:
        normalized_limit = 50
    try:
        normalized_offset = int(offset if offset is not None else 0)
    except Exception:
        normalized_offset = 0
    return max(1, min(normalized_limit, max_limit)), max(0, normalized_offset)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except Exception:
        return default


def _format_biz_time(timestamp: int) -> str:
    if not timestamp or timestamp <= 0:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(timestamp)))
    except Exception:
        return ""


def _msg_table_name_for_username(username: str) -> str:
    return f"Msg_{hashlib.md5(username.encode('utf-8')).hexdigest().lower()}"


def build_biz_anchor(db_stem: str, table_name: str, local_id: int, article_index: int = 0) -> str:
    return f"biz:{db_stem}:{table_name}:{int(local_id)}:{int(article_index)}"


def parse_biz_anchor(anchor: str) -> tuple[str, str, int, int]:
    raw = str(anchor or "").strip()
    match = _BIZ_ANCHOR_RE.fullmatch(raw)
    if not match:
        raise HTTPException(status_code=422, detail="公众号消息定位格式无效")
    db_stem, table_name, local_id_raw, article_index_raw = match.groups()
    if ".." in db_stem or not db_stem.lower().startswith("biz_message"):
        raise HTTPException(status_code=422, detail="公众号消息来源数据库标识无效")
    local_id = int(local_id_raw)
    article_index = int(article_index_raw)
    if local_id < 1 or article_index < 0:
        raise HTTPException(status_code=422, detail="公众号消息条目标识无效")
    return db_stem, table_name, local_id, article_index


def _iter_biz_message_db_paths(account_dir: Path) -> list[Path]:
    database_dir = resolve_account_database_dir(account_dir)
    return sorted(p for p in database_dir.glob("biz_message*.db") if p.is_file())


def _table_names_map(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(row[0]).lower(): str(row[0]) for row in rows if row and row[0]}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return set(_table_names_map(conn).keys())


def _read_failure(what: str, error: Exception) -> HTTPException:
    logger.exception("[biz] %s failed", what)
    return HTTPException(status_code=500, detail=f"{what}失败：{error}")


def _coerce_message_blob_content(value: Any) -> Any:
    """Decode persisted BLOB values represented as bytes or hexadecimal strings."""
    if value is None:
        return value
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, str):
        s = value.strip()
        hex_part = ""
        if s.lower().startswith("0x"):
            hex_part = s[2:]
        elif len(s) >= 8 and len(s) % 2 == 0 and s[:8].lower() == "28b52ffd":
            # zstd frame magic as bare hex.
            hex_part = s
        if hex_part and all(c in "0123456789abcdefABCDEF" for c in hex_part):
            try:
                return bytes.fromhex(hex_part)
            except Exception:
                return value
    return value


def _find_biz_message_dbs_for_table(account_dir: Path, table_name: str) -> list[tuple[Path, str]]:
    table_lower = str(table_name or "").strip().lower()
    if not table_lower:
        return []
    matches: list[tuple[Path, str]] = []
    try:
        for db_file in _iter_biz_message_db_paths(account_dir):
            with closing(open_sqlite_readonly(db_file)) as conn:
                tables = _table_names_map(conn)
                if table_lower in tables:
                    matches.append((db_file, tables[table_lower]))
    except (OSError, sqlite3.Error) as error:
        raise _read_failure("查找服务号消息库", error) from error
    return matches


def _find_biz_message_db_for_table(account_dir: Path, table_name: str) -> Optional[Path]:
    matches = _find_biz_message_dbs_for_table(account_dir, table_name)
    return matches[0][0] if matches else None


def _select_content_column_expr(conn: sqlite3.Connection, table_name: str) -> str:
    cols = {
        str(row[1] or "").strip().lower()
        for row in conn.execute(f"PRAGMA table_info([{table_name}])").fetchall()
        if len(row) > 1
    }
    if "message_content" in cols and "compress_content" in cols:
        return (
            "CASE WHEN message_content IS NOT NULL AND length(message_content) > 0 "
            "THEN message_content ELSE compress_content END"
        )
    if "compress_content" in cols and "message_content" not in cols:
        return "compress_content"
    return "message_content"


def decompress_zstd_content(data: bytes, source_id: str, local_id: int, *, strict: bool = False) -> Optional[bytes]:
    """Zstandard 解压逻辑"""
    if not data or not data.startswith(b"\x28\xb5\x2f\xfd"):
        return None
    if zstd is None:
        error_msg = f"缺少 zstandard 依赖，无法解压服务号消息内容（{source_id}#{local_id}）"
        logger.error("[biz] %s", error_msg)
        if strict:
            raise ValueError(error_msg)
        return None
    try:
        dctx = zstd.ZstdDecompressor()
        return dctx.decompress(data, max_output_size=10 * 1024 * 1024)
    except Exception as e:
        error_msg = f"[解压失败] 服务号id: {source_id}, local_id: {local_id} -> {e}"
        logger.error("[biz] %s", error_msg)
        if strict:
            raise ValueError(f"无法解压服务号消息内容（{source_id}#{local_id}）：{e}") from e
        return None


def extract_xml_from_db_content(content: Any, source_id: str, local_id: int, *, strict: bool = False) -> str:
    """提取并解压数据库内容"""
    if not content:
        return ""

    content = _coerce_message_blob_content(content)

    if isinstance(content, memoryview):
        content = content.tobytes()
    elif isinstance(content, str):
        content = content.encode("utf-8", errors="ignore")

    if isinstance(content, bytes):
        if content.startswith(b"\x28\xb5\x2f\xfd"):
            decompressed = decompress_zstd_content(content, source_id, local_id, strict=strict)
            if decompressed is not None:
                return decompressed.decode("utf-8", errors="ignore")
            return ""
        try:
            return content.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    return ""


def _escape_nonstandard_amps(xml_text: str) -> str:
    parts: list[str] = []
    pos = 0
    for match in _XML_CDATA_BLOCK_RE.finditer(xml_text):
        parts.append(_NONSTANDARD_AMP_RE.sub(lambda m: m.group(0).replace("&", "&amp;"), xml_text[pos:match.start()]))
        parts.append(match.group(0))
        pos = match.end()
    parts.append(_NONSTANDARD_AMP_RE.sub(lambda m: m.group(0).replace("&", "&amp;"), xml_text[pos:]))
    return "".join(parts)


def _parse_xml_root(xml_str: str, source_id: str, local_id: int, *, strict: bool = False) -> Optional[ET.Element]:
    stripped = (xml_str or "").strip()
    if not stripped or not stripped.startswith("<"):
        return None
    if _UNSAFE_XML_RE.search(stripped):
        msg = f"服务号消息 XML 包含不安全声明（{source_id}#{local_id}）"
        logger.error("[biz] %s", msg)
        if strict:
            raise ValueError(msg)
        return None
    cleaned = _INVALID_XML_CONTROL_RE.sub("", stripped)
    try:
        return ET.fromstring(cleaned)
    except ET.ParseError:
        try:
            return ET.fromstring(_escape_nonstandard_amps(cleaned))
        except Exception as e:
            logger.error("[biz] [解析XML失败] 服务号id: %s, local_id: %s -> %s", source_id, local_id, e)
            if strict:
                raise ValueError(f"无法解析服务号消息 XML（{source_id}#{local_id}）：{e}") from e
            return None


def _get_tag_text(element: Optional[ET.Element], path: str, default: str = "") -> str:
    if element is None:
        return default
    node = element.find(path)
    if node is not None and node.text:
        return node.text.strip()
    return default


def _extract_template_card_details(root: ET.Element) -> tuple[str, str, str]:
    """Extract service notification template header/detail fields as readable body lines."""
    header_title = _get_tag_text(root, ".//template_header/title")
    display_name = _get_tag_text(root, ".//template_header/display_name")
    lines: list[str] = []

    first_data = _get_tag_text(root, ".//template_header/first_data")
    if first_data:
        lines.append(first_data)

    for path in (".//template_detail/line_content/topline", ".//template_detail/line_content/lines/line"):
        for node in root.findall(path):
            key_text = _get_tag_text(node, "key/word")
            val_text = _get_tag_text(node, "value/word")
            if key_text and val_text:
                lines.append(f"{key_text}：{val_text}")
            elif val_text:
                lines.append(val_text)
            elif key_text:
                lines.append(key_text)

    if not lines:
        for node in root.findall(".//template_detail//opitem"):
            word = _get_tag_text(node, "word")
            if word:
                lines.append(word)

    deduped: list[str] = []
    for line in lines:
        if line and line not in deduped:
            deduped.append(line)
    return header_title, display_name, "\n".join(deduped)


def parse_wechat_xml_to_struct(
    xml_str: str,
    source_id: str,
    local_id: int,
    *,
    strict: bool = False,
) -> Optional[Dict[str, Any]]:
    """解析微信服务号 XML 到 Dict"""
    root = _parse_xml_root(xml_str, source_id, local_id, strict=strict)
    if root is None:
        return None

    main_cover = _get_tag_text(root, ".//appmsg/thumburl") or _get_tag_text(root, ".//topnew/cover")
    template_title, template_display_name, template_body = _extract_template_card_details(root)

    content_list: list[dict[str, Any]] = []
    for item in root.findall(".//mmreader/category/item"):
        summary = _get_tag_text(item, "summary") or _get_tag_text(item, "digest")
        item_struct = {
            "title": _get_tag_text(item, "title"),
            "url": _get_tag_text(item, "url"),
            "cover": _get_tag_text(item, "cover"),
            "summary": summary,
            "pub_time": _safe_int(_get_tag_text(item, "pub_time"), 0),
        }
        if item_struct["title"] or item_struct["summary"] or item_struct["url"]:
            content_list.append(item_struct)

    title = _get_tag_text(root, ".//appmsg/title") or template_title
    des = _get_tag_text(root, ".//appmsg/des") or _get_tag_text(root, ".//topnew/digest")
    url = _get_tag_text(root, ".//appmsg/url")
    pub_time = _safe_int(_get_tag_text(root, ".//mmreader/category/item/pub_time"), 0) or _safe_int(
        _get_tag_text(root, ".//pub_time"), 0
    )

    if content_list:
        first = content_list[0]
        if not title:
            title = first["title"]
        if not url:
            url = first["url"]
        if not main_cover:
            main_cover = first["cover"]
        if not des:
            des = first["summary"]
        if not pub_time:
            pub_time = first["pub_time"]

    has_template = bool(template_body or template_title or template_display_name or root.find(".//template_detail") is not None)
    if not any((title, des, template_body, content_list)):
        return None

    return {
        "title": title,
        "des": des,
        "url": url,
        "cover": main_cover,
        "pub_time": pub_time,
        "template_display_name": template_display_name,
        "template_body": template_body,
        "is_service_card": bool(has_template and not content_list),
        "content_list": content_list,
    }


def parse_pay_xml(xml_str: str, local_id: int, *, strict: bool = False) -> Optional[Dict[str, Any]]:
    """解析微信支付 XML"""
    root = _parse_xml_root(xml_str, WECHAT_PAY_USERNAME, local_id, strict=strict)
    if root is None:
        return None

    template_title, template_display_name, template_body = _extract_template_card_details(root)
    title = _get_tag_text(root, ".//appmsg/title") or template_title
    description = _get_tag_text(root, ".//appmsg/des")
    if template_body:
        if not description:
            description = template_body
        elif template_body not in description:
            description = f"{description}\n{template_body}"
    merchant_name = _get_tag_text(root, ".//template_header/display_name") or template_display_name
    merchant_icon = _get_tag_text(root, ".//template_header/icon_url")
    url = _get_tag_text(root, ".//appmsg/url")
    timestamp = _safe_int(_get_tag_text(root, ".//pub_time"), 0)

    if not any((title, description, merchant_name)):
        return None

    return {
        "title": title,
        "description": description,
        "merchant_name": merchant_name,
        "merchant_icon": merchant_icon,
        "url": url,
        "timestamp": timestamp,
        "formatted_time": "",
    }


def _load_biz_contact_metadata(
    account_dir: Path,
    biz_ids: set[str],
    *,
    allow_contact_warning: bool = False,
) -> tuple[dict[str, dict[str, Any]], Optional[str]]:
    contact_db_path = resolve_account_database_dir(account_dir) / "contact.db"
    contact_info: dict[str, dict[str, Any]] = {}
    warning: Optional[str] = None
    if contact_db_path.exists() and biz_ids:
        sorted_ids = sorted(biz_ids)
        try:
            with closing(open_sqlite_readonly(contact_db_path)) as conn:
                tables = _table_names(conn)
                has_biz_info = "biz_info" in tables
                for start in range(0, len(sorted_ids), 500):
                    chunk = sorted_ids[start : start + 500]
                    placeholders = ",".join(["?"] * len(chunk))
                    query_contact = (
                        f"SELECT username, remark, nick_name, alias, big_head_url "
                        f"FROM contact WHERE username IN ({placeholders})"
                    )
                    for r in conn.execute(query_contact, chunk).fetchall():
                        uname = r[0]
                        contact_info[uname] = {
                            "username": uname,
                            "name": r[1] or r[2] or r[3] or uname,
                            "avatar": r[4] or "",
                            "type": 3,
                        }
                    if has_biz_info:
                        query_biz = f"SELECT username, type FROM biz_info WHERE username IN ({placeholders})"
                        for uname, biz_type in conn.execute(query_biz, chunk).fetchall():
                            if uname in contact_info:
                                contact_info[uname]["type"] = biz_type if biz_type in (0, 1, 2) else 3
        except (OSError, sqlite3.Error) as error:
            if allow_contact_warning:
                warning = f"联系人名称读取失败，已保留公众号原始标识：{error}"
            else:
                raise _read_failure("读取 contact.db 服务号资料", error) from error

    resolved: dict[str, dict[str, Any]] = {}
    for uid in biz_ids:
        info = dict(
            contact_info.get(uid)
            or {
                "username": uid,
                "name": uid,
                "avatar": "",
                "type": 1 if str(uid or "").startswith("gh_") else 3,
            }
        )
        raw_type = info.get("type")
        if int(raw_type if raw_type is not None else 3) == 3 and str(uid or "").startswith("gh_"):
            info["type"] = 1
        resolved[uid] = info
    return resolved, warning


def _format_authoritative_biz_text(
    *,
    biz_name: str,
    title: str,
    summary: str,
    body: str,
    merchant_name: str,
    url: str,
) -> str:
    lines: list[str] = []
    if biz_name:
        lines.append(f"公众号：{biz_name}")
    if merchant_name and merchant_name != biz_name:
        lines.append(f"商户：{merchant_name}")
    if title:
        lines.append(title)
    if summary:
        lines.append(summary)
    if body and body != summary:
        lines.append(body)
    if url:
        lines.append(f"链接：{url}")
    return "\n".join(lines).strip()


def _classify_non_pay_item_kind(struct_data: Mapping[str, Any], biz_type: int, url: str) -> str:
    if struct_data.get("content_list"):
        return "article"
    if struct_data.get("is_service_card") or struct_data.get("template_body"):
        return "service_card"
    url_lc = str(url or "").lower()
    if "mp.weixin.qq.com" in url_lc:
        return "article"
    if biz_type == 1:
        return "service_card"
    return "article"


def _expand_biz_row_items(
    *,
    db_stem: str,
    table_name: str,
    username: str,
    biz_meta: Mapping[str, Any],
    local_id: int,
    create_time: int,
    raw_content: Any,
    strict: bool = True,
) -> list[dict[str, Any]]:
    raw_xml = extract_xml_from_db_content(raw_content, username, local_id, strict=strict)
    if not raw_xml.strip():
        return []

    biz_name = str(biz_meta.get("name") or username)
    biz_type = int(biz_meta.get("type") if biz_meta.get("type") is not None else (1 if username.startswith("gh_") else 3))

    if username == WECHAT_PAY_USERNAME:
        parsed = parse_pay_xml(raw_xml, local_id, strict=strict)
        if not parsed:
            return []
        publish_time = int(parsed.get("timestamp") or create_time or 0)
        title = str(parsed.get("title") or parsed.get("merchant_name") or "微信支付通知").strip()
        body = str(parsed.get("description") or "").strip()
        merchant_name = str(parsed.get("merchant_name") or "").strip()
        url = str(parsed.get("url") or "").strip()
        anchor = build_biz_anchor(db_stem, table_name, local_id, 0)
        fields = {
            "biz_name": biz_name,
            "merchant": merchant_name,
            "title": title,
            "body": body,
            "url": url,
        }
        return [
            {
                "anchor": anchor,
                "db_stem": db_stem,
                "table_name": table_name,
                "username": username,
                "biz_name": biz_name,
                "biz_type": biz_type,
                "item_kind": "pay_record",
                "render_type": "biz_pay_record",
                "local_id": int(local_id),
                "article_index": 0,
                "title": title,
                "summary": body,
                "body": body,
                "merchant_name": merchant_name,
                "url": url,
                "cover": str(parsed.get("merchant_icon") or ""),
                "create_time": int(create_time or 0),
                "timestamp": publish_time,
                "formatted_time": _format_biz_time(publish_time),
                "fields": {k: v for k, v in fields.items() if v},
                "authoritative_text": _format_authoritative_biz_text(
                    biz_name=biz_name,
                    title=title,
                    summary="",
                    body=body,
                    merchant_name=merchant_name,
                    url=url,
                ),
            }
        ]

    struct_data = parse_wechat_xml_to_struct(raw_xml, username, local_id, strict=strict)
    if not struct_data:
        return []

    content_list = list(struct_data.get("content_list") or [])
    entries: list[dict[str, Any]] = []

    # Entry 0: main headline article or service card.
    first_sub = content_list[0] if content_list else None
    title_0 = str(struct_data.get("title") or (first_sub.get("title") if first_sub else "") or "").strip()
    des_0 = str(struct_data.get("des") or "").strip()
    sub_summary_0 = str(first_sub.get("summary") or "").strip() if first_sub else ""
    template_body_0 = str(struct_data.get("template_body") or "").strip()
    url_0 = str(struct_data.get("url") or (first_sub.get("url") if first_sub else "") or "").strip()
    cover_0 = str(struct_data.get("cover") or (first_sub.get("cover") if first_sub else "") or "").strip()
    pub_time_0 = int(
        (first_sub.get("pub_time") if first_sub and first_sub.get("pub_time") else 0)
        or struct_data.get("pub_time")
        or create_time
        or 0
    )
    item_kind_0 = _classify_non_pay_item_kind(struct_data, biz_type, url_0)
    render_type_0 = "biz_service_card" if item_kind_0 == "service_card" else "biz_article"

    if item_kind_0 == "service_card":
        body_parts = [part for part in (des_0, template_body_0) if part]
        body_0 = "\n".join(dict.fromkeys(body_parts))
        summary_0 = body_0
        fields_0 = {
            "biz_name": biz_name,
            "merchant": str(struct_data.get("template_display_name") or "").strip(),
            "title": title_0,
            "body": body_0,
            "url": url_0,
        }
    else:
        summary_parts = [part for part in (des_0, sub_summary_0) if part]
        summary_0 = "\n".join(dict.fromkeys(summary_parts))
        body_0 = template_body_0
        fields_0 = {
            "biz_name": biz_name,
            "title": title_0,
            "summary": summary_0,
            "body": body_0,
            "url": url_0,
        }

    entries.append(
        {
            "anchor": build_biz_anchor(db_stem, table_name, local_id, 0),
            "db_stem": db_stem,
            "table_name": table_name,
            "username": username,
            "biz_name": biz_name,
            "biz_type": biz_type,
            "item_kind": item_kind_0,
            "render_type": render_type_0,
            "local_id": int(local_id),
            "article_index": 0,
            "title": title_0 or biz_name,
            "summary": summary_0,
            "body": body_0,
            "merchant_name": str(struct_data.get("template_display_name") or "").strip(),
            "url": url_0,
            "cover": cover_0,
            "create_time": int(create_time or 0),
            "timestamp": pub_time_0,
            "formatted_time": _format_biz_time(pub_time_0),
            "fields": {k: v for k, v in fields_0.items() if v},
            "authoritative_text": _format_authoritative_biz_text(
                biz_name=biz_name,
                title=title_0,
                summary=summary_0 if item_kind_0 == "article" else "",
                body=body_0,
                merchant_name=str(struct_data.get("template_display_name") or "").strip(),
                url=url_0,
            ),
        }
    )

    # Sub-articles (index 1..N-1).
    for idx, sub in enumerate(content_list[1:], start=1):
        sub_title = str(sub.get("title") or "").strip()
        sub_summary = str(sub.get("summary") or "").strip()
        sub_url = str(sub.get("url") or "").strip()
        sub_cover = str(sub.get("cover") or "").strip()
        sub_pub = int(sub.get("pub_time") or struct_data.get("pub_time") or create_time or 0)
        sub_fields = {
            "biz_name": biz_name,
            "title": sub_title,
            "summary": sub_summary,
            "url": sub_url,
        }
        entries.append(
            {
                "anchor": build_biz_anchor(db_stem, table_name, local_id, idx),
                "db_stem": db_stem,
                "table_name": table_name,
                "username": username,
                "biz_name": biz_name,
                "biz_type": biz_type,
                "item_kind": "article",
                "render_type": "biz_article",
                "local_id": int(local_id),
                "article_index": idx,
                "title": sub_title or biz_name,
                "summary": sub_summary,
                "body": "",
                "merchant_name": "",
                "url": sub_url,
                "cover": sub_cover,
                "create_time": int(create_time or 0),
                "timestamp": sub_pub,
                "formatted_time": _format_biz_time(sub_pub),
                "fields": {k: v for k, v in sub_fields.items() if v},
                "authoritative_text": _format_authoritative_biz_text(
                    biz_name=biz_name,
                    title=sub_title,
                    summary=sub_summary,
                    body="",
                    merchant_name="",
                    url=sub_url,
                ),
            }
        )
    return entries


def _matched_biz_fields(fields: Mapping[str, str], tokens: list[str]) -> list[str]:
    lowered = [token.lower() for token in tokens]
    return [
        key
        for key in _BIZ_FIELD_ORDER
        if key in fields and any(token in fields[key].lower() for token in lowered)
    ]


def _build_search_hit(entry: Mapping[str, Any], tokens: list[str]) -> dict[str, Any]:
    fields = entry["fields"]
    snippet_parts = [fields[k] for k in ("title", "merchant", "summary", "body", "url") if fields.get(k)]
    text = "\n".join(snippet_parts) or entry["biz_name"]
    return {
        "id": entry["anchor"],
        "source": "biz",
        "anchor": entry["anchor"],
        "username": entry["username"],
        "biz_name": entry["biz_name"],
        "conversation_name": entry["biz_name"],
        "sender": entry["username"],
        "sender_name": entry["biz_name"],
        "biz_type": entry["biz_type"],
        "item_kind": entry["item_kind"],
        "local_id": entry["local_id"],
        "article_index": entry["article_index"],
        "title": entry["title"],
        "summary": entry["summary"],
        "snippet": _make_snippet(text, tokens, max_len=240),
        "url": entry["url"],
        "timestamp": entry["timestamp"],
        "formatted_time": entry["formatted_time"],
        "matched_fields": _matched_biz_fields(fields, tokens),
    }


def _enumerate_biz_tables_in_db(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Return [(username, actual_table_name)] for every biz account in this shard."""
    tables = _table_names_map(conn)
    if "name2id" not in tables:
        return []
    name2id_table = tables["name2id"]
    cols = [str(row[1]).lower() for row in conn.execute(f"PRAGMA table_info([{name2id_table}])").fetchall()]
    user_col = "username" if "username" in cols else "user_name" if "user_name" in cols else ""
    if not user_col:
        return []
    pairs: list[tuple[str, str]] = []
    seen_users: set[str] = set()
    for (uname,) in conn.execute(f"SELECT {user_col} FROM [{name2id_table}]").fetchall():
        username = str(uname or "").strip()
        if not username or username in seen_users:
            continue
        seen_users.add(username)
        expected_table = _msg_table_name_for_username(username).lower()
        actual_table = tables.get(expected_table)
        if actual_table:
            pairs.append((username, actual_table))
    return pairs


def search_biz_records(
    account_dir: Path,
    *,
    q: str,
    username: Optional[str] = None,
    item_kind: Optional[str] = None,
    offset: int = 0,
    limit: int = 20,
    start_time: Optional[int] = None,
    end_time: Optional[int] = None,
    allow_contact_warning: bool = False,
) -> Dict[str, Any]:
    """Read-only search over all official/service accounts under one WeChat account.

    Caller must hold `account_work(account_dir)`.
    """
    started = time.perf_counter()
    query_text = str(q or "").strip()
    tokens = _make_search_tokens(query_text)
    if not tokens or len(tokens) > 8:
        raise ValueError("请输入关键词；空格分隔的关键词最多 8 个，所有关键词须同时匹配。")
    if start_time is not None and end_time is not None and start_time > end_time:
        raise ValueError("开始时间不能晚于结束时间")
    target_kind = str(item_kind or "").strip().lower()
    if target_kind in {"", "all"}:
        target_kind = ""
    elif target_kind not in _VALID_ITEM_KINDS:
        raise ValueError(f"不支持的公众号检索类型：{item_kind}")
    target_username = str(username or "").strip() or None

    generation = snapshot_generation(account_dir)
    db_paths = _iter_biz_message_db_paths(account_dir)
    if not db_paths:
        return {
            "status": "unavailable",
            "account": account_dir.name,
            "source": "biz",
            "snapshotGeneration": generation,
            "query": query_text,
            "total": 0,
            "items": [],
            "offset": offset,
            "limit": limit,
            "has_more": False,
            "next_offset": offset,
            "query_mode": "biz_scan",
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
            "coverage": {
                "available": None,
                "searched": None,
                "accounts_scanned": 0,
                "skipped_non_card": 0,
                "message": "当前账号尚未导入服务号/公众号消息库（biz_message*.db），此来源不可用。",
            },
        }

    # Pass 1: discover all biz accounts & tables across shards (strictly read-only).
    shard_tables: list[tuple[Path, list[tuple[str, str]]]] = []
    discovered_users: set[str] = set()
    for db_path in db_paths:
        with closing(open_sqlite_readonly(db_path)) as conn:
            pairs = _enumerate_biz_tables_in_db(conn)
            if target_username is not None:
                pairs = [pair for pair in pairs if pair[0] == target_username]
            shard_tables.append((db_path, pairs))
            discovered_users.update(uname for uname, _ in pairs)

    biz_metadata, contact_warning = _load_biz_contact_metadata(
        account_dir,
        discovered_users,
        allow_contact_warning=allow_contact_warning,
    )

    available = 0
    searched = 0
    skipped_non_card = 0
    seen_anchors: set[str] = set()
    matched_entries: list[dict[str, Any]] = []

    for db_path, pairs in shard_tables:
        if not pairs:
            continue
        db_stem = db_path.stem
        with closing(open_sqlite_readonly(db_path)) as conn:
            for uname, actual_table in pairs:
                where = "local_type = 21474836529 OR local_type != 1" if uname == WECHAT_PAY_USERNAME else "local_type != 1"
                content_expr = _select_content_column_expr(conn, actual_table)
                query = (
                    f"SELECT local_id, create_time, {content_expr} AS message_content "
                    f"FROM [{actual_table}] WHERE {where} ORDER BY create_time DESC, local_id DESC"
                )
                biz_meta = biz_metadata.get(uname) or {
                    "username": uname,
                    "name": uname,
                    "avatar": "",
                    "type": 1 if uname.startswith("gh_") else 3,
                }
                for local_id, c_time, raw_content in conn.execute(query):
                    entries = _expand_biz_row_items(
                        db_stem=db_stem,
                        table_name=actual_table,
                        username=uname,
                        biz_meta=biz_meta,
                        local_id=int(local_id),
                        create_time=int(c_time or 0),
                        raw_content=raw_content,
                        strict=True,
                    )
                    if not entries:
                        skipped_non_card += 1
                        continue
                    for entry in entries:
                        if entry["anchor"] in seen_anchors:
                            continue
                        seen_anchors.add(entry["anchor"])
                        if target_kind and entry["item_kind"] != target_kind:
                            continue
                        ts = entry["timestamp"]
                        if start_time is not None or end_time is not None:
                            if not ts or (start_time is not None and ts < start_time) or (end_time is not None and ts > end_time):
                                continue
                        available += 1
                        searched += 1
                        combined_text = "\n".join(entry["fields"].values())
                        if _match_tokens(combined_text, tokens):
                            matched_entries.append(entry)

    matched_entries.sort(
        key=lambda e: (-int(e["timestamp"]), -int(e["create_time"]), str(e["username"]), -int(e["local_id"]), int(e["article_index"]))
    )
    total = len(matched_entries)
    page_entries = matched_entries[offset : offset + limit]
    items = [_build_search_hit(entry, tokens) for entry in page_entries]
    has_more = (offset + len(items)) < total

    scope_desc = (
        f"仅检索公众号 {biz_metadata[target_username]['name']}"
        if target_username and target_username in biz_metadata
        else f"已只读检索当前账号下 {len(discovered_users)} 个公众号/服务号的文章标题、摘要与服务卡片正文"
    )
    coverage: dict[str, Any] = {
        "available": available,
        "searched": searched,
        "accounts_scanned": len(discovered_users),
        "skipped_non_card": skipped_non_card,
        "message": f"{scope_desc}，按发布时间筛选，不影响默认聊天搜索。",
    }
    if contact_warning:
        coverage["identity_warning"] = contact_warning

    return {
        "status": "ready",
        "account": account_dir.name,
        "source": "biz",
        "snapshotGeneration": generation,
        "query": query_text,
        "total": total,
        "items": items,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": offset + len(items),
        "query_mode": "biz_scan",
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "coverage": coverage,
    }


def resolve_biz_source(
    account_dir: Path,
    username: str,
    anchor: str,
    expected: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Read-only authoritative verification of a biz article/service card provenance anchor.

    Returns a dict strictly matching the shared Library/Matter `Source` contract.
    Caller must hold `account_work(account_dir)`.
    """
    target_username = str(username or "").strip()
    if not target_username:
        raise HTTPException(status_code=422, detail="公众号标识不能为空")

    db_stem, table_name, local_id, article_index = parse_biz_anchor(anchor)
    expected_table = _msg_table_name_for_username(target_username)
    if table_name.casefold() != expected_table.casefold():
        raise HTTPException(status_code=422, detail="公众号消息来源不属于指定公众号")

    db_path = resolve_account_database_dir(account_dir) / f"{db_stem}.db"
    if not db_path.is_file():
        raise HTTPException(status_code=404, detail="公众号消息数据库不存在")

    try:
        with closing(open_sqlite_readonly(db_path)) as conn:
            tables = _table_names_map(conn)
            actual_table = tables.get(expected_table.lower())
            if not actual_table:
                raise HTTPException(status_code=404, detail="公众号消息表不存在")
            content_expr = _select_content_column_expr(conn, actual_table)
            row = conn.execute(
                f"SELECT local_id, create_time, {content_expr} AS message_content "
                f"FROM [{actual_table}] WHERE local_id = ? LIMIT 1",
                (local_id,),
            ).fetchone()
    except HTTPException:
        raise
    except (OSError, sqlite3.Error) as error:
        raise _read_failure(f"读取公众号消息库 {db_path.name}", error) from error

    if row is None:
        raise HTTPException(status_code=404, detail="原始公众号文章或服务卡片不存在")

    biz_metadata, _ = _load_biz_contact_metadata(account_dir, {target_username}, allow_contact_warning=False)
    biz_meta = biz_metadata[target_username]
    try:
        entries = _expand_biz_row_items(
            db_stem=db_stem,
            table_name=actual_table,
            username=target_username,
            biz_meta=biz_meta,
            local_id=int(row[0]),
            create_time=int(row[1] or 0),
            raw_content=row[2],
            strict=True,
        )
    except ValueError as error:
        raise HTTPException(status_code=500, detail=f"原始公众号消息内容损坏：{error}") from error

    matched = next((entry for entry in entries if entry["article_index"] == article_index), None)
    if matched is None:
        raise HTTPException(status_code=404, detail="原始公众号子文章或卡片条目不存在")

    result: Dict[str, Any] = {
        "source_kind": "biz",
        "username": target_username,
        "anchor": matched["anchor"],
        "sender": matched["biz_name"],
        "biz_name": matched["biz_name"],
        "biz_type": matched["biz_type"],
        "item_kind": matched["item_kind"],
        "create_time": max(0, int(matched["timestamp"])),
        "render_type": matched["render_type"],
        "title": matched["title"],
        "text": matched["authoritative_text"],
        "url": matched["url"],
        "local_id": int(matched["local_id"]),
        "article_index": int(matched["article_index"]),
    }

    if expected:
        for key, value in expected.items():
            if value is None:
                continue
            if key == "anchor":
                if str(value).casefold() != result["anchor"].casefold():
                    raise HTTPException(status_code=409, detail="原始公众号定位已变化，请重新查看后确认")
                continue
            if key not in result or result[key] != value:
                raise HTTPException(status_code=409, detail="原始公众号内容已变化，请重新查看后确认")

    return result


@router.get("/api/biz/proxy_image", summary="代理请求微信服务号图片")
def proxy_biz_image(url: str):
    if not url:
        return Response(status_code=400)
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
            },
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            content = response.read()
            content_type = response.headers.get("Content-Type", "image/jpeg")
            return Response(content=content, media_type=content_type)
    except Exception as e:
        logger.error(f"[biz] 代理图片失败: {url} -> {e}")
        return Response(status_code=500)


# 接口 1：获取全部的服务号/公众号的信息
@router.get("/api/biz/list", summary="获取全部服务号/公众号列表")
def get_biz_account_list(account: Optional[str] = None, source: Optional[str] = None):
    account_dir = _resolve_account_dir(account)
    source_norm = _normalize_biz_source(source)

    with account_work(account_dir):
        generation = snapshot_generation(account_dir)
        biz_ids: set[str] = set()
        biz_latest_time: dict[str, int] = {}

        # 1. 遍历 biz_message_*.db；任何库读取失败都直接报错，不能显示为空列表。
        db_file: Optional[Path] = None
        try:
            for db_file in _iter_biz_message_db_paths(account_dir):
                with closing(open_sqlite_readonly(db_file)) as conn:
                    tables = _table_names_map(conn)
                    if "name2id" not in tables:
                        continue
                    name2id_table = tables["name2id"]
                    cols = [row[1].lower() for row in conn.execute(f"PRAGMA table_info([{name2id_table}])").fetchall()]
                    user_col = "username" if "username" in cols else "user_name" if "user_name" in cols else ""
                    if not user_col:
                        continue
                    for (uname,) in conn.execute(f"SELECT {user_col} FROM [{name2id_table}]").fetchall():
                        if not uname:
                            continue
                        biz_ids.add(uname)
                        table_key = _msg_table_name_for_username(uname).lower()
                        actual_table = tables.get(table_key)
                        if not actual_table:
                            continue
                        time_res = conn.execute(f"SELECT MAX(create_time) FROM [{actual_table}]").fetchone()
                        if time_res and time_res[0]:
                            biz_latest_time[uname] = max(biz_latest_time.get(uname, 0), int(time_res[0]))
        except (OSError, sqlite3.Error) as error:
            name = db_file.name if db_file is not None else "服务号消息库目录"
            raise _read_failure(f"读取服务号消息库 {name}", error) from error

        # 2. 补充 contact.db 资料
        contact_info, _ = _load_biz_contact_metadata(account_dir, biz_ids, allow_contact_warning=False)

        # 3. 组装结果并按最后一条消息时间降序排列
        result = []
        for uid in biz_ids:
            info = dict(contact_info[uid])
            info["last_time"] = biz_latest_time.get(uid, 0)
            if info["last_time"]:
                info["formatted_last_time"] = time.strftime("%Y-%m-%d", time.localtime(info["last_time"]))
            else:
                info["formatted_last_time"] = ""
            result.append(info)

        result.sort(key=lambda x: x.get("last_time", 0), reverse=True)

        return {
            "status": "success",
            "account": account_dir.name,
            "source": source_norm,
            "snapshotGeneration": generation,
            "total": len(result),
            "data": result,
        }


# 接口 1.5：跨公众号/服务号文章及服务卡片只读检索
@router.get("/api/biz/search", summary="跨公众号文章及服务卡片只读检索", dependencies=[Depends(local_only)])
def search_biz_messages(
    q: str = Query(min_length=1),
    account: Optional[str] = None,
    username: Optional[str] = None,
    item_kind: Optional[str] = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    start_time: Optional[int] = Query(None, ge=0),
    end_time: Optional[int] = Query(None, ge=0),
    source: Optional[str] = None,
):
    q_clean = str(q or "").strip()
    if not q_clean or len(q_clean.split()) > 8:
        raise HTTPException(status_code=422, detail="请输入关键词；空格分隔的关键词最多 8 个，所有关键词须同时匹配。")
    if start_time is not None and end_time is not None and start_time > end_time:
        raise HTTPException(status_code=422, detail="开始时间不能晚于结束时间")
    normalized_kind = str(item_kind or "").strip().lower()
    if normalized_kind and normalized_kind != "all" and normalized_kind not in _VALID_ITEM_KINDS:
        raise HTTPException(status_code=422, detail=f"不支持的公众号检索类型：{item_kind}")

    _normalize_biz_source(source)
    account_dir = _resolve_account_dir(account)

    try:
        with account_work(account_dir):
            return search_biz_records(
                account_dir,
                q=q_clean,
                username=username,
                item_kind=normalized_kind or None,
                offset=offset,
                limit=limit,
                start_time=start_time,
                end_time=end_time,
                allow_contact_warning=False,
            )
    except HTTPException:
        raise
    except (ValueError, sqlite3.Error, OSError) as error:
        raise _read_failure("检索公众号与服务号消息", error) from error


def _read_biz_history_window(
    account_dir: Path,
    username: str,
    where: str,
    limit: int,
    offset: int,
    target_local_id: Optional[int] = None,
    target_db_stem: Optional[str] = None,
) -> tuple[list[tuple[Path, str, int, int, Any]], int, bool, Optional[bool], Optional[int], bool]:
    """Read paginated or target-centered rows strictly read-only across matching shards."""
    table_name = _msg_table_name_for_username(username)
    shard_matches = _find_biz_message_dbs_for_table(account_dir, table_name)
    if not shard_matches:
        return [], 0, False, (False if target_local_id is not None else None), None, False

    if target_local_id is not None:
        if int(target_local_id) < 1:
            raise HTTPException(status_code=422, detail="target_local_id 必须为正整数")
        desired_stem = str(target_db_stem or "").strip()
        if desired_stem and (".." in desired_stem or "/" in desired_stem or "\\" in desired_stem or not desired_stem.lower().startswith("biz_message")):
            raise HTTPException(status_code=422, detail="target_db_stem 格式无效")
        candidate_shards = (
            [(p, t) for p, t in shard_matches if p.stem == desired_stem]
            if desired_stem
            else shard_matches
        )
        target_hit: Optional[tuple[Path, str, int, int]] = None
        for db_path, actual_table in candidate_shards:
            try:
                with closing(open_sqlite_readonly(db_path)) as conn:
                    row = conn.execute(
                        f"SELECT local_id, create_time FROM [{actual_table}] WHERE ({where}) AND local_id = ? LIMIT 1",
                        (int(target_local_id),),
                    ).fetchone()
                    if row is not None:
                        target_hit = (db_path, actual_table, int(row[0]), int(row[1] or 0))
                        break
            except sqlite3.Error as error:
                raise _read_failure(f"读取 {db_path.name}", error) from error

        if target_hit is None:
            return [], 0, False, False, None, False

        target_db, target_table, hit_local_id, hit_create_time = target_hit
        try:
            with closing(open_sqlite_readonly(target_db)) as conn:
                newer_count = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM [{target_table}] WHERE ({where}) "
                        f"AND (create_time > ? OR (create_time = ? AND local_id > ?))",
                        (hit_create_time, hit_create_time, hit_local_id),
                    ).fetchone()[0]
                )
                window_offset = max(0, newer_count - limit // 2)
                content_expr = _select_content_column_expr(conn, target_table)
                raw_rows = conn.execute(
                    f"SELECT local_id, create_time, {content_expr} AS message_content "
                    f"FROM [{target_table}] WHERE {where} "
                    f"ORDER BY create_time DESC, local_id DESC LIMIT ? OFFSET ?",
                    (limit + 1, window_offset),
                ).fetchall()
        except sqlite3.Error as error:
            raise _read_failure(f"读取 {target_db.name}", error) from error

        has_more = len(raw_rows) > limit
        page_rows = raw_rows[:limit]
        tagged = [(target_db, target_table, int(r[0]), int(r[1] or 0), r[2]) for r in page_rows]
        return tagged, len(page_rows), has_more, True, window_offset, window_offset > 0

    if len(shard_matches) == 1:
        target_db, actual_table = shard_matches[0]
        raw_rows = _read_history_rows(target_db, actual_table, where, limit + 1, offset)
        has_more = len(raw_rows) > limit
        page_rows = raw_rows[:limit]
        tagged = [(target_db, actual_table, int(r[0]), int(r[1] or 0), r[2]) for r in page_rows]
        return tagged, len(page_rows), has_more, None, None, False

    # Multi-shard fallback for accounts split across biz_message_*.db
    merged_rows: list[tuple[Path, str, int, int, Any]] = []
    for db_path, actual_table in shard_matches:
        raw_rows = _read_history_rows(db_path, actual_table, where, offset + limit + 1, 0)
        merged_rows.extend((db_path, actual_table, int(r[0]), int(r[1] or 0), r[2]) for r in raw_rows)
    merged_rows.sort(key=lambda item: (-item[3], -item[2], item[0].stem))
    page_rows = merged_rows[offset : offset + limit]
    has_more = len(merged_rows) > offset + limit
    return page_rows, len(page_rows), has_more, None, None, False


# 接口 2：获取普通服务号/公众号的 json 消息
@router.get("/api/biz/messages", summary="获取指定服务号的消息")
def get_biz_messages(
    username: str,
    account: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    source: Optional[str] = None,
    target_local_id: Optional[int] = None,
    target_db_stem: Optional[str] = None,
):
    if username == WECHAT_PAY_USERNAME:
        raise HTTPException(status_code=400, detail="微信支付记录请请求 /api/biz/pay_records 接口")
    limit, offset = _normalize_pagination(limit, offset)
    account_dir = _resolve_account_dir(account)
    source_norm = _normalize_biz_source(source)

    with account_work(account_dir):
        generation = snapshot_generation(account_dir)
        rows, scanned, has_more, target_found, window_offset, has_newer = _read_biz_history_window(
            account_dir,
            username,
            "local_type != 1",
            limit,
            offset,
            target_local_id=target_local_id,
            target_db_stem=target_db_stem,
        )
        if not rows and target_found is None:
            return _empty_history(account_dir, source_norm, f"未找到 {username} 的消息历史", generation=generation)
        if target_found is False:
            return _empty_history(
                account_dir,
                source_norm,
                f"未找到 {username} 的指定文章或服务卡片（local_id={target_local_id}）",
                generation=generation,
                target_found=False,
            )

        biz_metadata, _ = _load_biz_contact_metadata(account_dir, {username}, allow_contact_warning=False)
        biz_meta = biz_metadata[username]
        biz_name = str(biz_meta.get("name") or username)
        biz_type = int(biz_meta.get("type") if biz_meta.get("type") is not None else 3)

        messages = []
        target_id_int = int(target_local_id) if target_local_id is not None else None
        for db_path, actual_table, local_id, c_time, content in rows:
            is_target = target_id_int is not None and int(local_id) == target_id_int
            try:
                raw_xml = extract_xml_from_db_content(content, username, local_id, strict=is_target)
                if not raw_xml:
                    continue
                struct_data = parse_wechat_xml_to_struct(raw_xml, username, local_id, strict=is_target)
            except ValueError as error:
                raise HTTPException(status_code=500, detail=f"原始公众号消息内容损坏：{error}") from error
            if struct_data:
                publish_time = int(struct_data.get("pub_time") or c_time or 0)
                item_kind = _classify_non_pay_item_kind(struct_data, biz_type, str(struct_data.get("url") or ""))
                struct_data["local_id"] = local_id
                struct_data["create_time"] = c_time
                struct_data["timestamp"] = publish_time
                struct_data["formatted_time"] = _format_biz_time(publish_time)
                struct_data["db_stem"] = db_path.stem
                struct_data["table_name"] = actual_table
                struct_data["anchor"] = build_biz_anchor(db_path.stem, actual_table, local_id, 0)
                struct_data["article_index"] = 0
                struct_data["item_kind"] = item_kind
                struct_data["biz_name"] = biz_name
                enriched_list = []
                for idx, sub in enumerate(struct_data.get("content_list") or []):
                    sub_pub = int(sub.get("pub_time") or publish_time or 0)
                    enriched_list.append(
                        {
                            **sub,
                            "article_index": idx,
                            "anchor": build_biz_anchor(db_path.stem, actual_table, local_id, idx),
                            "timestamp": sub_pub,
                            "formatted_time": _format_biz_time(sub_pub),
                        }
                    )
                struct_data["content_list"] = enriched_list
                messages.append(struct_data)

        if target_id_int is not None and not any(int(m.get("local_id") or 0) == target_id_int for m in messages):
            return _empty_history(
                account_dir,
                source_norm,
                f"未找到 {username} 的指定文章或服务卡片（local_id={target_local_id}）",
                generation=generation,
                target_found=False,
            )

        return _history_page(
            account_dir,
            source_norm,
            messages,
            scanned,
            limit,
            generation=generation,
            has_more_override=has_more,
            target_found=target_found,
            window_offset=window_offset,
            has_newer=has_newer,
        )


# 接口 3：返回微信支付的 json 消息
@router.get("/api/biz/pay_records", summary="获取微信支付记录")
def get_wechat_pay_records(
    account: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    source: Optional[str] = None,
    target_local_id: Optional[int] = None,
    target_db_stem: Optional[str] = None,
):
    username = WECHAT_PAY_USERNAME
    limit, offset = _normalize_pagination(limit, offset)
    account_dir = _resolve_account_dir(account)
    source_norm = _normalize_biz_source(source)

    with account_work(account_dir):
        generation = snapshot_generation(account_dir)
        rows, scanned, has_more, target_found, window_offset, has_newer = _read_biz_history_window(
            account_dir,
            username,
            "local_type = 21474836529 OR local_type != 1",
            limit,
            offset,
            target_local_id=target_local_id,
            target_db_stem=target_db_stem,
        )
        if not rows and target_found is None:
            return _empty_history(account_dir, source_norm, "未找到微信支付的消息历史", generation=generation)
        if target_found is False:
            return _empty_history(
                account_dir,
                source_norm,
                f"未找到指定的微信支付记录（local_id={target_local_id}）",
                generation=generation,
                target_found=False,
            )

        biz_metadata, _ = _load_biz_contact_metadata(account_dir, {username}, allow_contact_warning=False)
        biz_name = str(biz_metadata[username].get("name") or "微信支付")

        messages = []
        target_id_int = int(target_local_id) if target_local_id is not None else None
        for db_path, actual_table, local_id, c_time, content in rows:
            is_target = target_id_int is not None and int(local_id) == target_id_int
            try:
                raw_xml = extract_xml_from_db_content(content, username, local_id, strict=is_target)
                if not raw_xml:
                    continue
                parsed_data = parse_pay_xml(raw_xml, local_id, strict=is_target)
            except ValueError as error:
                raise HTTPException(status_code=500, detail=f"原始微信支付消息内容损坏：{error}") from error
            if parsed_data:
                parsed_data["local_id"] = local_id
                parsed_data["create_time"] = c_time
                if not parsed_data["timestamp"]:
                    parsed_data["timestamp"] = c_time
                parsed_data["formatted_time"] = _format_biz_time(parsed_data["timestamp"])
                parsed_data["db_stem"] = db_path.stem
                parsed_data["table_name"] = actual_table
                parsed_data["anchor"] = build_biz_anchor(db_path.stem, actual_table, local_id, 0)
                parsed_data["article_index"] = 0
                parsed_data["item_kind"] = "pay_record"
                parsed_data["biz_name"] = biz_name
                messages.append(parsed_data)

        if target_id_int is not None and not any(int(m.get("local_id") or 0) == target_id_int for m in messages):
            return _empty_history(
                account_dir,
                source_norm,
                f"未找到指定的微信支付记录（local_id={target_local_id}）",
                generation=generation,
                target_found=False,
            )

        return _history_page(
            account_dir,
            source_norm,
            messages,
            scanned,
            limit,
            generation=generation,
            has_more_override=has_more,
            target_found=target_found,
            window_offset=window_offset,
            has_newer=has_newer,
        )


def _read_history_rows(target_db: Path, table_name: str, where: str, limit: int, offset: int) -> list:
    try:
        with closing(open_sqlite_readonly(target_db)) as conn:
            content_expr = _select_content_column_expr(conn, table_name)
            query = f"""
                SELECT local_id, create_time, {content_expr} AS message_content
                FROM [{table_name}]
                WHERE {where}
                ORDER BY create_time DESC, local_id DESC
                LIMIT ? OFFSET ?
            """
            return conn.execute(query, (limit, offset)).fetchall()
    except sqlite3.Error as error:
        raise _read_failure(f"读取 {target_db.name}", error) from error


def _empty_history(
    account_dir: Path,
    source_norm: str,
    message: str,
    *,
    generation: Optional[str] = None,
    target_found: Optional[bool] = None,
) -> dict:
    payload: dict[str, Any] = {
        "status": "success",
        "account": account_dir.name,
        "source": source_norm,
        "snapshotGeneration": generation if generation is not None else snapshot_generation(account_dir),
        "data": [],
        "scanned": 0,
        "hasMore": False,
        "message": message,
    }
    if target_found is not None:
        payload["targetFound"] = target_found
    return payload


def _history_page(
    account_dir: Path,
    source_norm: str,
    messages: list,
    scanned: int,
    limit: int,
    *,
    generation: Optional[str] = None,
    has_more_override: Optional[bool] = None,
    target_found: Optional[bool] = None,
    window_offset: Optional[int] = None,
    has_newer: bool = False,
) -> dict:
    payload: dict[str, Any] = {
        "status": "success",
        "account": account_dir.name,
        "source": source_norm,
        "snapshotGeneration": generation if generation is not None else snapshot_generation(account_dir),
        "data": messages,
        "scanned": scanned,
        "hasMore": bool(has_more_override) if has_more_override is not None else scanned >= limit,
    }
    if target_found is not None:
        payload["targetFound"] = target_found
    if window_offset is not None:
        payload["windowOffset"] = window_offset
        payload["hasNewer"] = has_newer
    return payload
